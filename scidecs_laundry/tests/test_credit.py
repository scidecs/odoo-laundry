# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestCredit(LaundryCommon):

    def test_topup_with_extra(self):
        plan = self.env["laundry.topup.plan"].create({"name": "5,000", "pay": 5000, "bonus": 1000, "bonus_days": 30, "company_id": self.company.id})
        self.env(user=self.counter)["laundry.topup"].create({"customer_id": self.customer.id, "plan_id": plan.id, "journal_id": self.cash.id}).action_topup()
        self.assertEqual((self.customer.credit_paid, self.customer.credit_bonus), (5000, 1000))
        self.assertEqual(self.receivable(self.customer), -5000)
        order = self.order((self.suit, self.dry, 3))
        order.action_use_credit()
        self.assertAlmostEqual(order.bonus_applied, 1000, 1)
        self.assertAlmostEqual(order.balance, 0, 2)
        self.pay(order)
        self.env.invalidate_all()
        self.assertAlmostEqual(self.customer.credit_paid, 5000 - order.amount_total, 2)
        self.assertAlmostEqual(self.receivable(self.customer), -self.customer.credit_paid, 2)
        with self.later(31):
            self.assertEqual(self.customer.credit_bonus, 0)
            self.assertGreater(self.customer.credit_paid, 0)

    def test_credit_from_the_counter(self):
        self.topup(1000)
        order = self.order((self.shirt, self.iron, 1), user=self.counter)
        card = self.env(user=self.counter)["laundry.counter"].use_credit(order.id)
        self.assertFalse(card["can_pay"])
        self.finish_work(order)
        order.with_user(self.counter)._deliver(order.piece_ids)
        self.env.invalidate_all()
        self.assertEqual((order.bill_state, self.customer.credit_paid), ("done", 882))

    def test_same_credit_twice(self):
        self.topup(118)
        one, two = self.order((self.shirt, self.iron, 1)), self.order((self.shirt, self.iron, 1))
        for order in (one, two):
            order.action_use_credit()
        self.pay(one)
        with self.assertRaises(UserError):
            two.action_finish()

    def test_change_credit(self):
        self.topup(1000)
        Change = self.env(user=self.boss)["laundry.credit.change"]
        Change.create({"customer_id": self.customer.id, "what": "transfer", "amount": 300, "target_id": self.other.id}).action_apply()
        self.assertEqual((self.customer.credit_paid, self.other.credit_paid), (700, 300))
        self.assertEqual((self.receivable(self.customer), self.receivable(self.other)), (-700, -300))
        Change.create({"customer_id": self.customer.id, "what": "refund", "amount": 200, "journal_id": self.cash.id}).action_apply()
        self.env.invalidate_all()
        self.assertEqual((self.customer.credit_paid, self.receivable(self.customer)), (500, -500))
        Change.create({"customer_id": self.customer.id, "what": "bonus", "amount": 50, "reason": "Sorry"}).action_apply()
        self.env.invalidate_all()
        self.assertEqual(self.customer.credit_bonus, 50)
        with self.assertRaises(AccessError):
            self.env(user=self.counter)["laundry.credit.change"].create({"customer_id": self.customer.id, "what": "bonus", "amount": 50}).action_apply()

    def _package(self, **vals):
        return self.env["laundry.package"].create(dict({"name": "60 Pieces", "unit": "piece", "quantity": 60, "price": 3000, "valid_days": 30, "service_ids": [(6, 0, self.iron.ids)],
                                                        "tax_ids": [(6, 0, self.tax18.ids)], "company_id": self.company.id}, **vals))

    def test_package_by_pieces(self):
        package = self._package(quantity=5)
        self.pay(self.order({"kind": "package", "package_sold_id": package.id}))
        self.env.invalidate_all()
        mine = self.customer.package_ids
        self.assertEqual((mine.left, mine.state), (5, "active"))
        order = self.order({"garment_id": self.shirt.id, "service_id": self.iron.id, "pieces": 7, "extra_ids": [(6, 0, self.starch.ids)]}, receive=False)
        order.action_use_packages()
        order.action_receive()
        # Two shirts at the full price, and starch for all seven.
        self.assertAlmostEqual(order.amount_untaxed, 2 * 110 + 5 * 10, 2)
        self.assertEqual(mine.left, 0)
        self.pay(order)
        self.assertFalse(self.customer._package_for(self.shirt, self.iron))

    def test_package_by_weight_and_end(self):
        self.pay(self.order({"kind": "package", "package_sold_id": self._package(unit="kg", quantity=30).id}))
        self.env.invalidate_all()
        card = self.env["laundry.counter"].receive({"customer_id": self.customer.id, "branch_id": self.branch.id,
                                                     "items": [{"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 12, "weight": 6.5}]})
        order = self.env["laundry.order"].browse(card["id"])
        self.assertEqual((order.amount_total, self.customer.package_ids.left), (0, 23.5))
        order.action_cancel()
        self.assertEqual(self.customer.package_ids.left, 30)
        with self.later(40):
            self.assertEqual(self.customer.package_ids.state, "expired")
            self.assertFalse(self.customer._package_for(self.bag, self.iron))

    def test_member_plan(self):
        self.branch.write({"express_percent": 50, "delivery_fee": 40})
        plan = self.env["laundry.plan"].create({"name": "Gold", "months": 3, "price": 999, "discount": 20, "free_express": True, "free_delivery": True, "tax_ids": [(6, 0, self.tax18.ids)], "company_id": self.company.id})
        self.pay(self.order({"kind": "plan", "plan_id": plan.id}))
        self.env.invalidate_all()
        order = self.order((self.shirt, self.iron, 2), express=True)
        self.assertAlmostEqual(order.amount_untaxed, 160, 2)
        self.env["laundry.stop"].create({"kind": "delivery", "customer_id": self.customer.id, "order_id": order.id, "branch_id": self.branch.id})
        self.assertAlmostEqual(order.amount_untaxed, 160, 2)
        with self.later(120):
            self.assertAlmostEqual(self.order((self.shirt, self.iron, 2)).amount_untaxed, 200, 2)

    def test_cashback(self):
        self.branch.write({"cashback_percent": 10, "cashback_days": 60})
        self.pay(self.order((self.shirt, self.iron, 5)))
        self.env.invalidate_all()
        self.assertAlmostEqual(self.customer.credit_bonus, 59, 2)
