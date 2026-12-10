import base64
import io
import logging
import posixpath

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

FLOWS = [
    ("asn", "Despatch Note"),
    ("invoice", "Invoice"),
]


class AutopilotPurchaseInboundFile(models.Model):
    """One file a vendor sent back, and the job handing it to the dialect.

    The engine only fetches and keeps it. The dialect's
    ``backend._<dialect>_import_<flow>(file)`` does everything else.
    """

    _name = "autopilot_purchase.inbound.file"
    _inherit = ["autopilot_purchase.job.mixin"]
    _description = "Purchase EDI Inbound File"
    _order = "id desc"

    backend_id = fields.Many2one(
        "autopilot_purchase.backend",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        related="backend_id.company_id", store=True, index=True
    )
    flow = fields.Selection(FLOWS, required=True, readonly=True, index=True)
    source = fields.Selection(
        [("connection", "Connection"), ("upload", "Upload")],
        default="connection",
        required=True,
        readonly=True,
    )
    path = fields.Char(
        readonly=True,
        help="Where the file was picked up. Empty for an upload.",
    )
    filename = fields.Char(readonly=True)
    data = fields.Binary(
        string="File",
        attachment=True,
        readonly=True,
        copy=False,
    )
    purchase_order_ids = fields.Many2many(
        "purchase.order",
        "autopilot_purchase_inbound_file_order_rel",
        "file_id",
        "order_id",
        string="Purchase Orders",
        readonly=True,
        copy=False,
        help="Set by the dialect: the orders this file concerned.",
    )

    @api.depends("backend_id.name", "filename", "path")
    def _compute_display_name(self):
        for file in self:
            name = file.filename or file.path or "?"
            file.display_name = f"{file.backend_id.name or '?'}/{name}"

    def _open(self):
        """``with file._open() as handle``, wherever the file came from."""
        self.ensure_one()
        data = self.with_context(bin_size=False).data
        if data:
            return io.BytesIO(base64.b64decode(data))
        if self.path:
            return self.backend_id.connection_id._open(self.path)
        raise UserError(self.env._("%s has no content to import.", self.display_name))

    @api.model
    def _vals_from_connection(self, backend, flow, path):
        """The file is already moved aside, so a failed copy must not lose it:
        the record is made without one and its job reads the path."""
        vals = {
            "backend_id": backend.id,
            "flow": flow,
            "source": "connection",
            "path": path,
            "filename": posixpath.basename(path),
        }
        try:
            with backend.connection_id._open(path) as handle:
                vals["data"] = base64.b64encode(handle.read())
        except Exception:
            _logger.exception(
                "Purchase EDI %s: could not copy %s; its job will read it.",
                backend.name,
                path,
            )
        return vals

    @api.model
    def _vals_from_data(self, backend, flow, path, data):
        """For a file already read, which will be deleted from ``path``."""
        return {
            "backend_id": backend.id,
            "flow": flow,
            "source": "connection",
            "path": path,
            "filename": posixpath.basename(path),
            "data": base64.b64encode(data),
        }

    def _enqueue(self):
        for file in self:
            file._queue("_import", f"{file.flow}_import_channel")

    def _requeue(self):
        self._enqueue()

    def _import(self):
        self._run(self._handle)

    def _handle(self):
        self.ensure_one()
        backend = self.backend_id
        method = getattr(backend, f"_{backend.dialect}_import_{self.flow}", None)
        if not method:
            raise UserError(
                self.env._(
                    "Dialect %(dialect)r does not import %(flow)s files.",
                    dialect=backend.dialect,
                    flow=dict(FLOWS)[self.flow],
                )
            )
        method(self)

    def action_view_purchase_orders(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Purchase Orders"),
            "res_model": "purchase.order",
            "view_mode": "list,form",
            "domain": [("id", "in", self.purchase_order_ids.ids)],
        }
