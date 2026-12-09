import logging
from contextlib import contextmanager

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.autopilot import cron, tools
from odoo.addons.queue_job import identity_exact

_logger = logging.getLogger(__name__)


class AutopilotPurchaseBackend(models.Model):
    """Sends one vendor's confirmed purchase orders as files in their format.

    A dialect adds a ``dialect`` value plus
    ``autopilot_purchase.order.file._<dialect>_render()`` (the file's bytes)
    and, to put several orders in one file, ``_<dialect>_batch(bindings)``.

    Files sent back (despatch notes, invoices) are opt-in per flow:
    ``_<dialect>_compute_supports_<flow>()`` returning True, and
    ``_<dialect>_import_<flow>(file)`` to handle one. The engine fetches,
    keeps and queues the file; what it does to Odoo is the dialect's.
    """

    _name = "autopilot_purchase.backend"
    _description = "Purchase EDI Backend"
    _inherit = ["mail.thread", "autopilot.mixin"]

    name = fields.Char(required=True, tracking=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
        tracking=True,
    )
    active = fields.Boolean(default=True, tracking=True)
    partner_id = fields.Many2one(
        "res.partner",
        string="Vendor",
        required=True,
        tracking=True,
        help="Orders confirmed to this vendor or its contacts are sent "
        "through this backend.",
    )
    restrict_group_ids = fields.Many2many(
        "res.groups",
        "autopilot_purchase_backend_group_rel",
        "backend_id",
        "group_id",
        string="Access Groups",
        help="Restrict this backend and its bindings to members of these "
        "security groups. Empty leaves the normal access rights in force.",
    )
    notify_user_ids = fields.Many2many(
        "res.users",
        "autopilot_purchase_backend_user_rel",
        "backend_id",
        "user_id",
        string="Notified Users",
        help="Follow this backend, so they hear about its activity.",
    )

    dialect = fields.Selection(
        selection=[],
        required=True,
        tracking=True,
        help="The vendor's file format.",
    )

    supports_asn = fields.Boolean(compute="_compute_supports_asn")
    supports_invoice = fields.Boolean(compute="_compute_supports_invoice")

    order_export_cron_id = fields.Many2one("ir.cron", copy=False, readonly=True)
    asn_import_cron_id = fields.Many2one("ir.cron", copy=False, readonly=True)
    invoice_import_cron_id = fields.Many2one("ir.cron", copy=False, readonly=True)

    order_binding_ids = fields.One2many(
        "autopilot_purchase.order", "backend_id", string="Orders"
    )
    order_count = fields.Integer(compute="_compute_counts")
    order_file_ids = fields.One2many(
        "autopilot_purchase.order.file", "backend_id", string="Order Files"
    )
    order_file_count = fields.Integer(compute="_compute_counts")
    inbound_file_ids = fields.One2many(
        "autopilot_purchase.inbound.file", "backend_id", string="Inbound Files"
    )
    asn_file_count = fields.Integer(compute="_compute_inbound_counts")
    invoice_file_count = fields.Integer(compute="_compute_inbound_counts")

    connection_id = fields.Many2one(
        "autopilot.connection",
        ondelete="restrict",
        tracking=True,
        help="Where order files are written. Empty pauses sending.",
    )
    order_export_path = fields.Char(
        string="Orders Path",
        help="Full path, filename included. {record.*} is the order file, so "
        "{record.purchase_order_ids[0].name} is its first order. "
        "{datetime:FORMAT} is the time. Keep it unique per file, or files "
        "overwrite each other. E.g. "
        "/out/ypo/orders/{record.id}-{datetime:%Y%m%dT%H%M%S}.csv",
    )
    order_export_channel = fields.Char(
        string="Orders Channel",
        help="Job channel for sending files, e.g. root.edi.purchase. Empty uses root.",
    )

    import_after = fields.Selection(
        [("move", "Move to Processed Path"), ("delete", "Delete")],
        string="After Pick-up",
        default="move",
        required=True,
        help="Move: picked-up files go to the flow's Processed Path. Delete: "
        "for folders that can't hold one; each file is copied into Odoo and "
        "deleted once that is saved.",
    )
    asn_import_path = fields.Char(
        string="Despatch Notes Source Path",
        help="Glob of the despatch note files to pick up, e.g. "
        "/in/acme/asn/*.csv. May use {datetime:%Y}-style tokens.",
    )
    asn_import_processed_path = fields.Char(
        string="Despatch Notes Processed Path",
        help="Folder picked-up despatch notes are moved into.",
    )
    invoice_import_path = fields.Char(
        string="Invoices Source Path",
        help="Glob of the invoice files to pick up, e.g. /in/acme/inv/*.csv.",
    )
    invoice_import_processed_path = fields.Char(
        string="Invoices Processed Path",
        help="Folder picked-up invoices are moved into.",
    )
    asn_import_channel = fields.Char(
        string="Despatch Notes Channel",
        help="Job channel for despatch notes. Empty uses root.",
    )
    invoice_import_channel = fields.Char(
        string="Invoices Channel",
        help="Job channel for invoices. Empty uses root.",
    )

    @api.depends("dialect")
    def _compute_supports_asn(self):
        for backend in self:
            backend.supports_asn = backend._dialect_supports("asn")

    @api.depends("dialect")
    def _compute_supports_invoice(self):
        for backend in self:
            backend.supports_invoice = backend._dialect_supports("invoice")

    def _dialect_supports(self, flow):
        self.ensure_one()
        method = getattr(self, f"_{self.dialect}_compute_supports_{flow}", None)
        return bool(method()) if method else False

    def _compute_inbound_counts(self):
        counts = {
            (backend.id, flow): count
            for backend, flow, count in self.env[
                "autopilot_purchase.inbound.file"
            ]._read_group(
                [("backend_id", "in", self.ids)],
                groupby=["backend_id", "flow"],
                aggregates=["__count"],
            )
        }
        for backend in self:
            backend.asn_file_count = counts.get((backend.id, "asn"), 0)
            backend.invoice_file_count = counts.get((backend.id, "invoice"), 0)

    @api.constrains(
        "import_after",
        "asn_import_path",
        "asn_import_processed_path",
        "invoice_import_path",
        "invoice_import_processed_path",
    )
    def _check_import_paths(self):
        for backend in self:
            if backend.import_after != "move":
                continue
            for flow in ("asn", "invoice"):
                if (
                    backend[f"{flow}_import_path"]
                    and not backend[f"{flow}_import_processed_path"]
                ):
                    raise ValidationError(
                        self.env._(
                            "Backend %(backend)s picks up %(field)s, so it "
                            "needs a Processed Path for them.",
                            backend=backend.name,
                            field=backend._fields[f"{flow}_import_path"].string,
                        )
                    )

    def _compute_counts(self):
        for model, field in (
            ("autopilot_purchase.order", "order_count"),
            ("autopilot_purchase.order.file", "order_file_count"),
        ):
            counts = dict(
                self.env[model]._read_group(
                    [("backend_id", "in", self.ids)],
                    groupby=["backend_id"],
                    aggregates=["__count"],
                )
            )
            for backend in self:
                backend[field] = counts.get(backend, 0)

    @api.model_create_multi
    def create(self, vals_list):
        backends = super().create(vals_list)
        backends._subscribe_notified_users()
        return backends

    def write(self, vals):
        result = super().write(vals)
        if "notify_user_ids" in vals:
            self._subscribe_notified_users()
        return result

    def _subscribe_notified_users(self):
        for backend in self:
            partners = backend.notify_user_ids.partner_id
            if partners:
                backend.message_subscribe(partner_ids=partners.ids)

    def _delay(self, records, channel=None):
        self.ensure_one()
        options = {"identity_key": identity_exact}
        channel = (channel or "").strip()
        if channel:
            options["channel"] = channel
        return records.with_delay(**options)

    @contextmanager
    def _place(self, template, record=None):
        """Yield ``(handle, target)`` for writing at the rendered
        ``template``."""
        self.ensure_one()
        if not self.connection_id:
            raise UserError(self.env._("Backend %s has no Connection.", self.name))
        if not template:
            raise UserError(self.env._("Backend %s has no Orders Path.", self.name))
        target = tools.files.render_path(template, record)
        with self.connection_id._opened(target) as handle:
            yield handle, target

    @cron(
        "order_export_cron_id",
        interval_number=15,
        interval_type="minutes",
        active=lambda backend: backend.active and backend.connection_id,
    )
    def _export_orders(self):
        """An order cancelled after binding waits; it goes if re-confirmed."""
        self.ensure_one()
        self.env["autopilot_purchase.order"].search(
            [
                ("backend_id", "=", self.id),
                ("state", "=", "to_send"),
                ("odoo_id.state", "=", "purchase"),
            ],
            order="id",
        )._send()

    @api.model
    def _bind(self, orders):
        """Bind confirmed ``orders`` to their vendor's backends. Runs as
        superuser, as the purchaser confirming may not see the backend."""
        Binding = self.env["autopilot_purchase.order"].sudo()
        vals_list = []
        for order in orders:
            backends = self.sudo().search(
                [
                    ("company_id", "=", order.company_id.id),
                    (
                        "partner_id.commercial_partner_id",
                        "=",
                        order.partner_id.commercial_partner_id.id,
                    ),
                ]
            )
            backends -= order.sudo().autopilot_purchase_binding_ids.backend_id
            vals_list += [
                {"backend_id": backend.id, "odoo_id": order.id} for backend in backends
            ]
        return Binding.create(vals_list)

    @cron(
        "asn_import_cron_id",
        interval_number=15,
        interval_type="minutes",
        active=lambda backend: (
            backend.active and backend.supports_asn and backend.connection_id
        ),
    )
    def _import_asns(self):
        self._import_flow("asn")

    @cron(
        "invoice_import_cron_id",
        interval_number=15,
        interval_type="minutes",
        active=lambda backend: (
            backend.active and backend.supports_invoice and backend.connection_id
        ),
    )
    def _import_invoices(self):
        self._import_flow("invoice")

    def _import_flow(self, flow):
        """Each file is queued on its own record, where a failure shows and
        can be retried. Move mode claims a file by moving it, so an
        overlapping poll never reads it twice."""
        self.ensure_one()
        pattern = self[f"{flow}_import_path"]
        if not (self.connection_id and pattern and self._dialect_supports(flow)):
            return
        File = self.env["autopilot_purchase.inbound.file"]
        pattern = tools.files.render_path(pattern)
        if self.import_after == "delete":
            collected = self.connection_id._collect(pattern)
            for path, data in collected:
                File.create(File._vals_from_data(self, flow, path, data))._enqueue()
            self.connection_id._remove_after_commit(collected)
            return
        processed = tools.files.render_path(self[f"{flow}_import_processed_path"])
        for path in self.connection_id._sweep(pattern, processed):
            File.create(File._vals_from_connection(self, flow, path))._enqueue()

    def _batch(self, bindings):
        """The recordsets that each become one file: the dialect's
        ``_<dialect>_batch(bindings)``, else one per order."""
        self.ensure_one()
        method = getattr(self, f"_{self.dialect}_batch", None)
        if method:
            return method(bindings)
        return list(bindings)

    def action_export_orders(self):
        self.ensure_one()
        if not self.connection_id:
            raise UserError(self.env._("This backend has no Connection."))
        self._export_orders()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": self.env._("Export run"),
                "message": self.env._("Orders to send have been queued."),
                "sticky": False,
            },
        }

    def _action_import(self, flow):
        self.ensure_one()
        if not self._dialect_supports(flow):
            raise UserError(
                self.env._("Dialect %r does not import these files.", self.dialect)
            )
        if not self.connection_id:
            raise UserError(self.env._("This backend has no Connection."))
        self._import_flow(flow)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": self.env._("Import run"),
                "message": self.env._("Files found have been queued."),
                "sticky": False,
            },
        }

    def action_import_asns(self):
        return self._action_import("asn")

    def action_import_invoices(self):
        return self._action_import("invoice")

    def action_upload_file(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Upload File"),
            "res_model": "autopilot_purchase.upload.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_backend_id": self.id},
        }

    def _action_view(self, name, model):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "view_mode": "list,form",
            "domain": [("backend_id", "=", self.id)],
            "context": {"default_backend_id": self.id},
        }

    def action_view_orders(self):
        return self._action_view(self.env._("Orders"), "autopilot_purchase.order")

    def action_view_files(self):
        return self._action_view(
            self.env._("Order Files"), "autopilot_purchase.order.file"
        )

    def _action_view_inbound(self, name, flow):
        action = self._action_view(name, "autopilot_purchase.inbound.file")
        action["domain"] = [("backend_id", "=", self.id), ("flow", "=", flow)]
        action["context"] = {"default_backend_id": self.id, "default_flow": flow}
        return action

    def action_view_asn_files(self):
        return self._action_view_inbound(self.env._("Despatch Notes"), "asn")

    def action_view_invoice_files(self):
        return self._action_view_inbound(self.env._("Invoices"), "invoice")
