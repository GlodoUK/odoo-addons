from odoo import api, models
from odoo.fields import Domain
from odoo.tools import SQL


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    @api.model
    def _get_accrual_domain(self):
        # Adding the forced quantity to what is invoiced is not enough for a
        # fully forced line: at a past date its manually delivered quantity
        # reads 0, so it would show as invoiced not delivered
        return Domain(super()._get_accrual_domain()) & Domain.custom(
            to_sql=lambda model, alias, query: SQL(
                "(COALESCE(%(forced)s, 0) = 0 OR %(forced)s < %(ordered)s)",
                forced=SQL.identifier(alias, "force_invoiced_quantity"),
                ordered=SQL.identifier(alias, "product_uom_qty"),
            ),
            predicate=lambda line: (
                not line.force_invoiced_quantity
                or line.force_invoiced_quantity < line.product_uom_qty
            ),
        )

    @api.depends("force_invoiced_quantity")
    def _compute_qty_invoiced_at_date(self):
        res = super()._compute_qty_invoiced_at_date()
        for line in self:
            line.qty_invoiced_at_date += line.force_invoiced_quantity
        return res
