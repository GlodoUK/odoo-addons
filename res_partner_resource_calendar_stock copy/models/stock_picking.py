import pytz

from odoo import api, fields, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    show_warning_resource_calendar = fields.Boolean(
        compute="_compute_show_warning_resource_calendar",
        search="_search_show_warning_resource_calendar",
        string="Calendar Warning",
    )

    next_dispatch_date = fields.Date(
        compute="_compute_show_warning_resource_calendar",
        string="Next Available Dispatch Date",
    )

    @api.depends("date_deadline", "partner_id.delivery_resource_calendar_id")
    def _compute_show_warning_resource_calendar(self):
        for picking in self:
            picking.show_warning_resource_calendar = (
                picking._show_warning_resource_calendar()
            )
            picking.next_dispatch_date = picking._get_next_dispatch_date()

    def _search_show_warning_resource_calendar(self, operator, value):
        if operator != "in":
            return NotImplemented

        picking_ids = self.search(
            [
                ("date_deadline", "!=", False),
                ("partner_id.delivery_resource_calendar_id", "!=", False),
            ]
        )

        warning_ids = picking_ids.filtered(
            lambda p: p._show_warning_resource_calendar()
        ).ids

        return [("id", "in", warning_ids)]

    def _get_resource_calendar_check_date(self):
        """Naive UTC datetime the dispatch is expected to happen at."""
        self.ensure_one()

        now = fields.Datetime.now()
        candidates = [d for d in (self.date_deadline, self.scheduled_date) if d]
        check_date = max(candidates, default=now)

        products_availability_state = self.products_availability_state or ""

        if products_availability_state == "available":
            check_date = max(check_date, now)
        else:
            forecast_dates = self.move_ids.filtered("forecast_expected_date").mapped(
                "forecast_expected_date"
            )
            if forecast_dates:
                check_date = max(check_date, *forecast_dates)
                check_date = max(check_date, now)

        return check_date

    def _get_next_dispatch_date(self):
        """First date on or after the check date the calendar can dispatch on."""
        self.ensure_one()

        calendar = self.partner_id.delivery_resource_calendar_id
        if not calendar:
            return False

        tz = pytz.timezone(calendar.tz or "UTC")
        check_dt = pytz.utc.localize(self._get_resource_calendar_check_date())
        planned = calendar.plan_days(1, check_dt.astimezone(tz), compute_leaves=True)
        return planned.astimezone(tz).date() if planned else False

    def _show_warning_resource_calendar(self):
        self.ensure_one()

        calendar = self.partner_id.delivery_resource_calendar_id
        if not calendar:
            return False

        check_date = self._get_resource_calendar_check_date()

        tz = pytz.timezone(calendar.tz or "UTC")
        local_day = pytz.utc.localize(check_date).astimezone(tz).date()

        return self._get_next_dispatch_date() != local_day
