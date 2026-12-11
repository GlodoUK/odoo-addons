from odoo.fields import Command
from odoo.tests import tagged

from odoo.addons.sale.tests.common import SaleCommon


@tagged("post_install", "-at_install")
class TestSaleStockPickingMerge(SaleCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.so1, cls.so2 = cls.env["sale.order"].create(
            [
                {
                    "partner_id": cls.partner.id,
                    "order_line": [Command.create({"product_id": cls.product.id})],
                }
            ]
            * 2
        )
        (cls.so1 | cls.so2).action_confirm()
        cls.so1.picking_ids.picking_type_id.allow_merge = True

    def test_merged_picking_visible_on_both_orders(self):
        p1, p2 = self.so1.picking_ids, self.so2.picking_ids
        self.assertEqual(len(p1), 1)
        self.assertEqual(len(p2), 1)

        target = (p1 | p2)._action_merge(p1)

        for order in self.so1 | self.so2:
            self.assertIn(target, order.picking_ids | order._get_merged_pickings())
            self.assertEqual(order.delivery_count, 1)
            self.assertEqual(order.action_view_delivery()["res_id"], target.id)

    def test_no_merge_unchanged(self):
        self.assertFalse(self.so1._get_merged_pickings())
        self.assertEqual(self.so1.delivery_count, 1)

    def test_merged_picking_drives_delivery_status(self):
        p1, p2 = self.so1.picking_ids, self.so2.picking_ids
        target = (p1 | p2)._action_merge(p1)
        for order in self.so1 | self.so2:
            self.assertEqual(order.delivery_status, "pending")

        target.move_ids.quantity = 1
        target.move_ids.picked = True
        target.button_validate()

        for order in self.so1 | self.so2:
            self.assertEqual(order.delivery_status, "full")
            self.assertEqual(order.effective_date, target.date_done)
