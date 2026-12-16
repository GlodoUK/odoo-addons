import pytz

from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    show_warning_resource_calendar = fields.Boolean(
        compute="_compute_show_warning_resource_calendar",
        search="_search_show_warning_resource_calendar",
        string="Calendar Warning",
    )

    next_dispatch_date = fields.Date(
        compute="_compute_show_warning_resource_calendar",
        string="Next Available Dispatch Date",
    )

    show_warning_resource_calendar_pickings = fields.Boolean(
        compute="_compute_show_warning_resource_calendar",
        string="Picking Warning",
    )

    @api.depends("commitment_date", "partner_shipping_id.delivery_resource_calendar_id")
    def _compute_show_warning_resource_calendar(self):
        for order in self:
            order.show_warning_resource_calendar = (
                order._show_warning_resource_calendar()
            )
            order.next_dispatch_date = order._get_next_dispatch_date()
            order.show_warning_resource_calendar_pickings = (
                any(order.picking_ids.mapped("show_warning_resource_calendar"))
                if hasattr(order, "picking_ids") and order.picking_ids
                else False
            )

    def _search_show_warning_resource_calendar(self, operator, value):
        if operator != "in":
            return NotImplemented

        order_ids = self.search(
            [
                ("commitment_date", "!=", False),
                ("partner_shipping_id.delivery_resource_calendar_id", "!=", False),
            ]
        )

        warning_ids = order_ids.filtered(
            lambda o: o._show_warning_resource_calendar()
        ).ids

        return [("id", "in", warning_ids)]

    def _get_next_dispatch_date(self):
        """First date on or after the commitment date the calendar can use."""
        self.ensure_one()

        calendar = self.partner_shipping_id.delivery_resource_calendar_id
        if not calendar or not self.commitment_date:
            return False

        tz = pytz.timezone(calendar.tz or "UTC")
        check_dt = pytz.utc.localize(self.commitment_date).astimezone(tz)
        planned = calendar.plan_days(1, check_dt, compute_leaves=True)
        return planned.astimezone(tz).date() if planned else False

    def _show_warning_resource_calendar(self):
        self.ensure_one()

        if hasattr(self, "picking_ids") and self.picking_ids:
            if any(self.picking_ids.mapped("show_warning_resource_calendar")):
                return True

        calendar = self.partner_shipping_id.delivery_resource_calendar_id
        if not self.commitment_date or not calendar:
            return False

        check_date = self.commitment_date

        tz = pytz.timezone(calendar.tz or "UTC")
        local_day = pytz.utc.localize(check_date).astimezone(tz).date()

        return self._get_next_dispatch_date() != local_day
