from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import freeze_time

from odoo.addons.sale.tests import test_accrued_sale_orders
from odoo.addons.sale_account_accountant.tests import test_sale_order


class TestAccruedSaleOrdersForceInvoicedQuantity(
    test_accrued_sale_orders.TestAccruedSaleOrders
):
    def test_accrued_order_sale_force_invoiced_quantity(self):
        self.wizard.date = fields.Date.today()
        # nothing to invoice : no entries to be created
        with self.assertRaises(UserError):
            self.wizard.create_entries()

        # 5 qty of each product invoiceable, 1 of each invoiced outside Odoo
        self.sale_order.order_line.qty_delivered = 5
        self.sale_order.order_line.force_invoiced_quantity = 1
        account_move = self.env["account.move"].search(
            self.wizard.create_entries()["domain"]
        )
        self.assertRecordValues(
            account_move.line_ids,
            [
                # reverse move lines
                {"account_id": self.account_revenue.id, "debit": 4000, "credit": 0},
                {"account_id": self.alt_inc_account.id, "debit": 800, "credit": 0},
                {"account_id": self.wizard.account_id.id, "debit": 0, "credit": 4800},
                # move lines
                {"account_id": self.account_revenue.id, "debit": 0, "credit": 4000},
                {"account_id": self.alt_inc_account.id, "debit": 0, "credit": 800},
                {"account_id": self.wizard.account_id.id, "debit": 4800, "credit": 0},
            ],
        )

        # delivered products invoiced, nothing to invoice left
        invoices = self.sale_order._create_invoices()
        invoices.action_post()
        with self.assertRaises(UserError):
            self.wizard.create_entries()
        self.assertTrue(self.wizard.display_amount)

    def test_accrued_account_types_invoice_to_be_issued_sale_force_invoiced_quantity(
        self,
    ):
        """When all lines are delivered ahead of invoicing, in or outside Odoo,
        only the asset account type should be proposed (invoice to be issued)."""
        self.sale_order.order_line.qty_delivered = 5
        self.sale_order.order_line.force_invoiced_quantity = 2
        self._assert_account_domain(self.sale_order, {"asset_current"})

    def test_accrued_account_types_deferred_revenue_sale_force_invoiced_quantity(
        self,
    ):
        """When all lines are invoiced, in and outside Odoo, ahead of delivery,
        only the liability account type should be proposed (deferred revenue)."""
        self.sale_order.order_line.qty_delivered = 10
        self.sale_order.order_line.force_invoiced_quantity = 2
        invoices = self.sale_order._create_invoices()
        invoices.invoice_date = fields.Date.today()
        invoices.action_post()
        self.sale_order.order_line.qty_delivered = 0

        self._assert_account_domain(self.sale_order, {"liability_current"})

    def test_accrued_account_types_mixed_lines_sale_force_invoiced_quantity(self):
        """When having mixed lines, both account types should be proposed."""
        sale_order_line_a, sale_order_line_b = self.sale_order.order_line
        self.sale_order.order_line.qty_delivered = 10
        self.sale_order.order_line.force_invoiced_quantity = 2
        invoices = self.sale_order._create_invoices()
        invoices.invoice_date = fields.Date.today()
        invoices.action_post()

        # invoice to be issued
        sale_order_line_a.qty_delivered = 15
        # invoiced not delivered
        sale_order_line_b.qty_delivered = 5

        self._assert_account_domain(
            self.sale_order, {"asset_current", "liability_current"}
        )

    def test_accrued_account_types_default_no_movement_sale_force_invoiced_quantity(
        self,
    ):
        """When everything delivered was invoiced outside Odoo, both account
        types should be proposed by default."""
        self.sale_order.order_line.qty_delivered = 5
        self.sale_order.order_line.force_invoiced_quantity = 5
        self._assert_account_domain(
            self.sale_order, {"asset_current", "liability_current"}
        )

    def test_accrued_entries_with_discount_sale_force_invoiced_quantity(self):
        sale_order = (
            self.env["sale.order"]
            .with_context(tracking_disable=True)
            .create(
                {
                    "partner_id": self.partner_a.id,
                    "order_line": [
                        Command.create(
                            {
                                "name": self.product_a.name,
                                "product_id": self.product_a.id,
                                "product_uom_qty": 10.0,
                                "price_unit": 10.0,
                                "tax_ids": False,
                                "discount": 10,
                            }
                        ),
                    ],
                }
            )
        )
        sale_order.action_confirm()
        sale_order.order_line.qty_delivered = 10
        sale_order.order_line.force_invoiced_quantity = 4
        accrued_wizard = (
            self.env["account.accrued.orders.wizard"]
            .with_context(
                active_model="sale.order",
                active_ids=sale_order.ids,
            )
            .create(
                {
                    "account_id": self.account_expense.id,
                    "date": fields.Date.today(),
                }
            )
        )
        res = (
            self.env["account.move"]
            .search(accrued_wizard.create_entries()["domain"])
            .line_ids
        )
        self.assertRecordValues(
            res,
            [
                {"debit": 54.0, "credit": 0.0},
                {"debit": 0.0, "credit": 54.0},
                {"debit": 0.0, "credit": 54.0},
                {"debit": 54.0, "credit": 0.0},
            ],
        )


class TestSaleOrderForceInvoicedQuantity(test_sale_order.TestSaleOrder):
    def test_excluded_from_invoice_to_be_issued_sale_force_invoiced_quantity(self):
        """A line force invoiced in full is not listed in the Invoice to be Issued
        report."""
        sale_order = (
            self.env["sale.order"]
            .with_context(tracking_disable=True)
            .sudo()
            .create(
                {
                    "partner_id": self.partner.id,
                    "order_line": [
                        Command.create(
                            {
                                "product_id": self.product_a.id,
                                "product_uom_qty": 1,
                                "price_unit": 100.0,
                            }
                        ),
                        Command.create(
                            {
                                "product_id": self.product_a.id,
                                "product_uom_qty": 1,
                                "price_unit": 100.0,
                            }
                        ),
                    ],
                }
            )
        )
        sale_order.action_confirm()
        sale_order.order_line.qty_delivered = 1
        forced_line, unforced_line = sale_order.order_line
        forced_line.force_invoiced_quantity = 1

        to_be_issued_ids = self.env["sale.order.line"]._get_accrual_line_ids(
            "invoice_issued"
        )
        self.assertIn(unforced_line.id, to_be_issued_ids)
        self.assertNotIn(
            forced_line.id,
            to_be_issued_ids,
            "Force invoiced line must be excluded from the Invoice to be Issued "
            "report.",
        )

    @freeze_time("2020-01-15")
    def test_excluded_from_invoiced_not_delivered_sale_force_invoiced_quantity(self):
        """A line force invoiced in full is not listed in the Invoiced Not Delivered
        report at a past date, when its manual delivered quantity reads 0."""
        sale_order = (
            self.env["sale.order"]
            .with_context(tracking_disable=True)
            .sudo()
            .create(
                {
                    "partner_id": self.partner.id,
                    "order_line": [
                        Command.create(
                            {
                                "product_id": self.product_a.id,
                                "product_uom_qty": 1,
                                "price_unit": 100.0,
                            }
                        )
                    ],
                }
            )
        )
        sale_order.action_confirm()
        sale_order.date_order = "2020-01-01 12:00:00"
        sale_order.order_line.qty_delivered = 1
        sale_order.order_line.force_invoiced_quantity = 1

        deferred_ids = (
            self.env["sale.order.line"]
            .with_context(accrual_entry_date="2020-01-10")
            ._get_accrual_line_ids("deferred")
        )
        self.assertNotIn(
            sale_order.order_line.id,
            deferred_ids,
            "Force invoiced line must be excluded from the Invoiced Not Delivered "
            "report.",
        )

    def test_added_line_invoice_to_be_issued_sale_force_invoiced_quantity(self):
        """A line added to a force invoiced order is listed in the Invoice to be
        Issued report."""
        sale_order = (
            self.env["sale.order"]
            .with_context(tracking_disable=True)
            .sudo()
            .create(
                {
                    "partner_id": self.partner.id,
                    "order_line": [
                        Command.create(
                            {
                                "product_id": self.product_a.id,
                                "product_uom_qty": 1,
                                "price_unit": 100.0,
                            }
                        )
                    ],
                }
            )
        )
        sale_order.action_confirm()
        forced_line = sale_order.order_line
        forced_line.force_invoiced_quantity = 1
        sale_order.force_invoiced = True
        added_line = (
            self.env["sale.order.line"]
            .sudo()
            .create(
                {
                    "order_id": sale_order.id,
                    "product_id": self.product_a.id,
                    "product_uom_qty": 1,
                    "price_unit": 100.0,
                }
            )
        )
        sale_order.order_line.qty_delivered = 1

        to_be_issued_ids = self.env["sale.order.line"]._get_accrual_line_ids(
            "invoice_issued"
        )
        self.assertNotIn(forced_line.id, to_be_issued_ids)
        self.assertIn(
            added_line.id,
            to_be_issued_ids,
            "Line added to a force invoiced order must be listed in the Invoice to "
            "be Issued report.",
        )

    @freeze_time("2020-01-15")
    def test_read_group_accrual_sale_order_line_sale_force_invoiced_quantity(self):
        """Test the aggregation of non-stored accrual fields for SO lines."""

        sale_order = (
            self.env["sale.order"]
            .sudo()
            .create(
                {
                    "partner_id": self.partner.id,
                    "date_order": "2020-01-01 12:00:00",
                    "order_line": [
                        Command.create(
                            {
                                "product_id": self.product_a.id,
                                "product_uom_qty": 10.0,
                                "price_unit": 100.0,
                            }
                        )
                    ],
                }
            )
        )
        sale_order.action_confirm()
        sale_order.order_line.qty_delivered = 4.0
        sale_order.order_line.force_invoiced_quantity = 1.0
        domain = [("order_id", "=", sale_order.id)]
        aggregates = [
            "qty_delivered_at_date:sum",
            "qty_invoiced_at_date:sum",
            "amount_to_invoice_at_date:sum",
        ]
        ctx = {"accrual_entry_date": "2020-01-15"}
        result1, result2 = [
            self.env["sale.order.line"]
            .with_context(**ctx)
            ._read_group(domain=domain, groupby=[groupby], aggregates=aggregates)
            for groupby in ["order_partner_id", "create_date:year"]
        ]
        _partner_group, sum_delivered, sum_invoiced, sum_amount = result1[0]

        self.assertEqual(sum_delivered, 4.0)
        self.assertEqual(sum_invoiced, 1.0)
        self.assertEqual(sum_amount, 300.0)
        self.assertEqual(result1[0][1:], result2[0][1:])
