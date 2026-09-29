from odoo import fields, models


class HelpdeskTicket(models.Model):
    _inherit = "helpdesk.ticket"

    ticket_categ_id = fields.Many2one(
        "helpdesk.ticket.category",
        "Category",
        tracking=True,
    )
