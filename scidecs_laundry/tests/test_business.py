# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestBusiness(LaundryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agreement = cls.env["laundry.price.list"].create({"name": "Hotel", "discount": 10, "company_id": cls.company.id,
                                                             "line_ids": [(0, 0, {"garment_id": cls.sheet.id, "service_id": cls.iron.id, "price": 25, "company_id": cls.company.id})]})
        cls.hotel = cls.env["laundry.customer"].create({"name": "Lake Hotel", "kind": "business", "monthly": True, "price_list_id": cls.agreement.id, "company_id": cls.company.id})

    def test_agreed_prices(self):
        order = self.order((self.sheet, self.iron, 10), (self.shirt, self.iron, 1), customer=self.hotel)
        self.assertEqual(order.line_ids.mapped("price_unit"), [25, 90])
        catalog = self.env["laundry.counter"].catalog(self.hotel.id, self.branch.id)
        prices = {g["name"]: g["prices"] for g in catalog["garments"]}
        self.assertEqual((prices["Bed Sheet"][self.iron.id], prices["Shirt"][self.iron.id]), (25, 90))

    def test_linen_balance(self):
        self.env["laundry.linen"].create({"customer_id": self.hotel.id, "garment_id": self.sheet.id, "kind": "start", "quantity": 300})
        balance = lambda: self.env["laundry.linen"]._balance(self.hotel)[self.sheet]
        order = self.order((self.sheet, self.iron, 120), customer=self.hotel)
        self.assertEqual(balance(), (120, 180))
        tag = order.piece_ids
        rest = tag._split(2)
        tag._put(self.rack_stage)
        order.with_user(self.counter)._deliver(tag)
        self.assertEqual((order.state, balance()), ("part", (2, 298)))
        self.sheet.replace_price = 400
        wizard = self.env["laundry.linen.count"].create({"customer_id": self.hotel.id, "charge": True, "line_ids": [(0, 0, {"garment_id": self.sheet.id, "counted": 290, "price": 400})]})
        wizard.action_apply()
        self.assertEqual(balance(), (2, 290))
        fee = self.env["laundry.order"].search([("customer_id", "=", self.hotel.id)], limit=1)
        self.assertEqual((fee.amount_untaxed, fee.monthly), (3200, True))
        rest._put(self.rack_stage)
        order._deliver(rest)
        self.assertEqual(order.state, "delivered")

    def test_one_invoice_a_month(self):
        orders = self.env["laundry.order"]
        for number in (100, 50):
            order = self.finish_work(self.order((self.sheet, self.iron, number), customer=self.hotel))
            order.with_user(self.counter)._deliver(order.piece_ids)
            self.assertEqual((order.state, order.bill_state, order.balance), ("delivered", "open", 0))
            with self.assertRaises(UserError):
                order.action_finish()
            orders |= order
        waiting = self.order((self.sheet, self.iron, 5), customer=self.hotel)
        today = self.branch._today()
        month = self.env["laundry.monthly"].create({"customer_id": self.hotel.id, "date_from": today.replace(day=1), "date_to": today})
        month.action_collect()
        self.assertEqual(month.order_ids, orders)
        with self.assertRaises(AccessError):
            month.with_user(self.counter).action_invoice()
        month.action_invoice()
        self.assertEqual((month.state, len(month.invoice_id.invoice_line_ids), month.invoice_id.invoice_line_ids.quantity), ("done", 1, 150))
        self.assertAlmostEqual(month.balance, 150 * 25 * 1.18, 2)
        self.assertEqual(set(orders.mapped("bill_state")), {"done"})
        self.assertEqual(waiting.bill_state, "open")
        self.assertAlmostEqual(self.hotel.owes, month.balance, 2)
        wizard = self.env(user=self.counter)["laundry.payment"].with_context(default_monthly_id=month.id).create({})
        wizard.action_pay()
        self.assertEqual((month.balance, self.receivable(self.hotel)), (0, 0))

    def test_reopen_a_month(self):
        order = self.finish_work(self.order((self.sheet, self.iron, 10), customer=self.hotel))
        order._deliver(order.piece_ids)
        today = self.branch._today()
        month = self.env["laundry.monthly"].create({"customer_id": self.hotel.id, "date_from": today.replace(day=1), "date_to": today})
        month.action_collect()
        month.action_invoice()
        with self.assertRaises(UserError):
            month.action_reopen()
        month.invoice_id.button_draft()
        month.invoice_id.button_cancel()
        month.action_reopen()
        self.assertEqual((month.state, order.bill_state), ("draft", "open"))
        month.action_invoice()
        self.assertAlmostEqual(month.balance, 295, 2)
