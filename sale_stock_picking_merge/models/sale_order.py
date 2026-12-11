import json

from odoo import api, models
from odoo.fields import Domain
from odoo.tools import float_is_zero


class SaleOrder(models.Model):
    _inherit = "sale.order"

    def _get_merged_pickings(self):
        # stock.picking.sale_id only holds one order, so a picking merged across
        # orders is missing from picking_ids on the others. The moves still
        # carry sale_line_id, so find it through them.
        return self.order_line.move_ids.picking_id - self.picking_ids

    @api.depends("order_line.move_ids.picking_id")
    def _compute_picking_ids(self):
        res = super()._compute_picking_ids()
        for order in self:
            merged = order._get_merged_pickings()
            # XXX: I dont want a glue module for the glue module, yes this is weird
            # Not added to dropship_picking_count: stock_dropshipping assigns
            # it, so it may overwrite us depending on load order.
            if "is_dropship" in merged._fields:
                merged = merged.filtered(lambda p: not p.is_dropship)
            order.delivery_count += len(merged)
        return res

    def action_view_delivery(self):
        # The flag is also set on the button: stock_dropshipping replaces this
        # method without calling super, but still ends in
        # _get_action_view_picking, so the merged pickings are added there.
        return super(
            SaleOrder, self.with_context(sale_stock_picking_merge_view=True)
        ).action_view_delivery()

    def _get_action_view_picking(self, pickings):
        if self.env.context.get("sale_stock_picking_merge_view"):
            merged = self._get_merged_pickings()
            # XXX: I dont want a glue module for the glue module, yes this is weird
            if "is_dropship" in merged._fields:
                # stock_dropshipping shows dropships under their own button
                merged = merged.filtered(lambda p: not p.is_dropship)
            pickings |= merged
        return super()._get_action_view_picking(pickings)

    @api.depends("order_line.move_ids.picking_id.date_done")
    def _compute_effective_date(self):
        res = super()._compute_effective_date()
        for order in self:
            dates = (
                order._get_merged_pickings()
                .filtered(
                    lambda p: (
                        p.state == "done" and p.location_dest_id.usage == "customer"
                    )
                )
                .mapped("date_done")
            )
            if dates:
                order.effective_date = min(filter(None, [order.effective_date, *dates]))
        return res

    @api.depends("order_line.move_ids.picking_id.products_availability_state")
    def _compute_late_availability(self):
        res = super()._compute_late_availability()
        for order in self:
            order.late_availability = order.late_availability or any(
                p.products_availability_state == "late"
                for p in order._get_merged_pickings()
            )
        return res

    def _search_late_availability(self, operator, value):
        domain = super()._search_late_availability(operator, value)
        if domain is NotImplemented:
            return domain
        late = self.env["stock.picking"]._search(
            [("products_availability_state", operator, "late")]
        )
        return Domain(domain) | Domain("order_line.move_ids.picking_id", "in", late)

    def _compute_json_popover(self):
        res = super()._compute_json_popover()
        for order in self:
            late = order._get_merged_pickings().filtered("delay_alert_date")
            if not late:
                continue
            popover = json.loads(order.json_popover)
            popover["late_elements"] += [
                {"id": p.id, "name": p.display_name, "model": "stock.picking"}
                for p in late
            ]
            order.json_popover = json.dumps(popover)
            order.show_json_popover = True
        return res

    @api.depends("order_line.move_ids.picking_id.state")
    def _compute_delivery_status(self):
        res = super()._compute_delivery_status()
        for order in self:
            merged = order._get_merged_pickings()
            if merged:
                order.delivery_status = order._get_delivery_status(
                    order.picking_ids | merged
                )
        return res

    def _get_delivery_status(self, pickings):
        # Mirrors sale_stock's _compute_delivery_status, which can't be fed an
        # arbitrary set of pickings.
        self.ensure_one()
        stock_lines = self.order_line.filtered(
            lambda line: line.qty_delivered_method == "stock_move"
        )
        delivered = any(
            not float_is_zero(
                line.qty_delivered, precision_rounding=line.product_uom_id.rounding
            )
            for line in stock_lines
        )
        if all(p.state == "cancel" for p in pickings):
            return "cancel"
        if all(p.state in ("done", "cancel") for p in pickings):
            return "full" if delivered else False
        if any(p.state == "done" for p in pickings):
            return "partial" if delivered else "started"
        return "pending"
