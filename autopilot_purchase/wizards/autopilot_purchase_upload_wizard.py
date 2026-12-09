from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.autopilot_purchase_inbound_file import FLOWS


class AutopilotPurchaseUploadWizard(models.TransientModel):
    """For a vendor who emails their files: no connection needed."""

    _name = "autopilot_purchase.upload.wizard"
    _description = "Purchase EDI File Upload"

    backend_id = fields.Many2one("autopilot_purchase.backend", required=True)
    supports_asn = fields.Boolean(related="backend_id.supports_asn")
    supports_invoice = fields.Boolean(related="backend_id.supports_invoice")
    flow = fields.Selection(FLOWS, string="Type", required=True)
    data = fields.Binary(string="File", required=True)
    filename = fields.Char()

    @api.onchange("backend_id")
    def _onchange_backend_id(self):
        supported = [f for f, _l in FLOWS if self.backend_id[f"supports_{f}"]]
        if len(supported) == 1:
            self.flow = supported[0]

    def action_upload(self):
        self.ensure_one()
        if not self.backend_id._dialect_supports(self.flow):
            raise UserError(
                self.env._(
                    "Dialect %r does not import these files.",
                    self.backend_id.dialect,
                )
            )
        file = self.env["autopilot_purchase.inbound.file"].create(
            {
                "backend_id": self.backend_id.id,
                "flow": self.flow,
                "source": "upload",
                "filename": self.filename,
                "data": self.data,
            }
        )
        file._enqueue()
        return {
            "type": "ir.actions.act_window",
            "res_model": "autopilot_purchase.inbound.file",
            "res_id": file.id,
            "view_mode": "form",
            "target": "current",
        }
