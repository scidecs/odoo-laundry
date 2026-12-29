# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestBill(LaundryCommon):

    def test_advance_and_rest(self):
        order = self.order((self.shirt, self.iron, 3), (self.suit, self.dry, 1))
        order._register_payment(400, self.cash)
        self.assertEqual(order.balance, 544)
        self.assertEqual(self.receivable(self.customer), -400)
        self.finish_work(order)
        order._register_payment(544, self.bank)
        order.with_user(self.counter)._deliver(order.piece_ids)
        self.assertEqual((order.state, order.bill_state, order.balance), ("delivered", "done", 0))
        self.check_invoice(order)
        self.assertEqual(self.receivable(self.customer), 0)
        self.assertEqual(order.invoice_id.payment_state in ("paid", "in_payment"), True)

    def test_awkward_numbers(self):
        """The invoice is the same as the order, to the last cent."""
        self.shirt.price_ids.filtered(lambda p: p.service_id == self.iron).price = 33.33
        self.bag.price_ids.price = 7.77
        self.iron.tax_ids = self.tax18 | self.tax5
        self.env["laundry.offer"].create({"name": "7 off", "kind": "percent", "value": 7, "company_id": self.company.id})
        order = self.order((self.shirt, self.iron, 7), {"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 9, "weight": 4.37}, (self.carpet, self.dry, 1) and {
            "garment_id": self.carpet.id, "service_id": self.dry.id, "width": 1.37, "length": 2.11})
        self.assertTrue(order.offer_id)
        self.pay(order)

    def test_offers(self):
        Offer = self.env["laundry.offer"]
        five = Offer.create({"name": "5 for 4", "kind": "buy_get", "buy_qty": 4, "get_qty": 1, "garment_ids": [(6, 0, self.shirt.ids)], "company_id": self.company.id})
        order = self.order((self.shirt, self.iron, 5))
        self.assertEqual(order.offer_id, five)
        self.assertAlmostEqual(order.amount_untaxed, 400, 2)
        self.assertFalse(self.order((self.shirt, self.iron, 4)).offer_id)
        first = Offer.create({"name": "Hello", "kind": "percent", "value": 50, "who": "first", "company_id": self.company.id})
        new = self.order((self.shirt, self.iron, 1), customer=self.other)
        self.assertEqual(new.offer_id, first)
        self.assertFalse(self.order((self.shirt, self.iron, 1)).offer_id)
        code = Offer.create({"name": "Friend", "kind": "amount", "value": 30, "code": "FRIEND", "company_id": self.company.id})
        order = self.order((self.shirt, self.iron, 1))
        order._use_code(" friend ")
        self.assertEqual(order.offer_id, code)
        self.assertAlmostEqual(order.amount_untaxed, 70, 2)
        with self.assertRaises(UserError):
            order._use_code("NOPE")
        self.pay(order)

    def test_offer_price_and_day(self):
        today = self.branch._today()
        offer = self.env["laundry.offer"].create({"name": "Suit Day", "kind": "price", "value": 300, "garment_ids": [(6, 0, self.suit.ids)], "date_from": today, "date_to": today, "company_id": self.company.id})
        order = self.order((self.suit, self.dry, 1))
        self.assertEqual((order.offer_id, order.amount_untaxed), (offer, 300))
        with self.later(2):
            self.assertFalse(self.order((self.suit, self.dry, 1)).offer_id)
        with self.assertRaises(ValidationError):
            offer.date_to = today - timedelta(days=1)

    def test_products_leave_stock(self):
        self.env["stock.quant"]._update_available_quantity(self.soap, self.branch._stock_location(), 10)
        order = self.order((self.shirt, self.iron, 1), {"kind": "product", "product_id": self.soap.id, "quantity": 2})
        self.assertAlmostEqual(order.amount_untaxed, 400, 2)
        self.pay(order)
        self.assertEqual(self.stock(self.soap), 8)

    def test_reopen(self):
        self.env["stock.quant"]._update_available_quantity(self.soap, self.branch._stock_location(), 10)
        order = self.pay(self.order((self.shirt, self.iron, 1), {"kind": "product", "product_id": self.soap.id, "quantity": 2}))
        with self.assertRaises(UserError):
            order.action_reopen()
        order.invoice_id.line_ids.remove_move_reconcile()
        order.invoice_id.button_draft()
        order.invoice_id.button_cancel()
        order.action_reopen()
        self.assertEqual((order.bill_state, order.state, self.stock(self.soap)), ("open", "work", 10))
        self.assertAlmostEqual(order.balance, 0, 2)
        order.action_finish()
        self.check_invoice(order)
        self.assertEqual(order.balance, 0)

    def test_payments_checked(self):
        order = self.order((self.shirt, self.iron, 1))
        for amount in (0, -5, 5000):
            with self.assertRaises(UserError):
                order._register_payment(amount, self.cash)

    def test_free_order(self):
        order = self.order({"garment_id": self.shirt.id, "service_id": self.iron.id, "pieces": 1, "price_unit": 0})
        self.finish_work(order)
        order._deliver(order.piece_ids)
        self.assertEqual((order.state, order.bill_state), ("delivered", "done"))
        self.assertFalse(order.invoice_id)

    def test_tax_included(self):
        if "price_include_override" in self.env["account.tax"]._fields:
            self.tax18.price_include_override = "tax_included"
        else:
            self.tax18.price_include = True
        order = self.order((self.shirt, self.iron, 3))
        self.assertAlmostEqual(order.amount_total, 300, 2)
        self.pay(order)

    def test_discount_limit(self):
        self.branch.discount_limit = 10
        order = self.order((self.shirt, self.iron, 1), user=self.counter, receive=False)
        order.line_ids.discount = 10
        with self.assertRaises(UserError):
            order.line_ids.discount = 20
            self.env.flush_all()
        order.with_user(self.boss).line_ids.discount = 20

    def test_no_change_after_the_invoice(self):
        order = self.pay(self.order((self.shirt, self.iron, 1)))
        with self.assertRaises(UserError):
            order.with_user(self.counter).line_ids.pieces = 2
        with self.assertRaises(UserError):
            order.action_finish()
