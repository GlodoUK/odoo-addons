from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    partner_invoice_id = fields.Many2one(
        tracking=True,
    )

    partner_shipping_id = fields.Many2one(
        tracking=True,
    )
