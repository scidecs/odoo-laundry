# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestAccess(LaundryCommon):

    def test_plant_staff(self):
        """Plant staff scan and see tags, never orders, money or phone numbers."""
        order = self.order((self.shirt, self.iron, 1))
        env = self.env(user=self.washer)
        self.assertEqual(env["laundry.piece"].search([]), order.piece_ids)
        self.assertFalse(env["laundry.piece"].scan(order.piece_ids.name, "next", branch_id=self.branch.id).get("error"))
        for model in ("laundry.order", "laundry.order.line", "laundry.customer", "laundry.credit", "laundry.pay.plan", "laundry.claim", "laundry.monthly"):
            with self.assertRaises(AccessError):
                env[model].search([])
        with self.assertRaises(AccessError):
            env["laundry.counter"].get_data()
        with self.assertRaises(AccessError):
            self.asha.with_user(self.washer).read(["salary"])
        with self.assertRaises(AccessError):
            env["laundry.piece"].create({"name": "X", "order_id": order.id, "line_id": order.line_ids.id, "stage_id": self.start.id, "branch_id": self.branch.id})
        with self.assertRaises(AccessError):
            order.piece_ids.with_user(self.washer).stage_id = self.rack_stage

    def test_staff_see_own_pay(self):
        plan = self.env["laundry.pay.plan"].create({"name": "P", "company_id": self.company.id, "rule_ids": [(0, 0, {"stage_ids": [(6, 0, self.wash_stage.ids)], "value": 1})]})
        (self.ravi | self.asha).plan_id = plan
        order = self.order((self.shirt, self.iron, 2))
        order.piece_ids[0]._put(self.wash_stage, staff=self.ravi)
        order.piece_ids[1]._put(self.wash_stage, staff=self.asha)
        env = self.env(user=self.washer)
        self.assertEqual(env["laundry.commission"].search([]).staff_id, self.ravi)
        self.ravi.salary = 1000
        record = self.env["laundry.pay.statement"].create({"staff_id": self.ravi.id})
        self.env["laundry.pay.statement.line"].create({"statement_id": record.id, "name": "Bonus", "amount": 10})
        self.assertFalse(env["laundry.pay.statement"].search([]))
        record.action_confirm()
        env.invalidate_all()
        self.assertEqual(env["laundry.pay.statement"].search([]).line_ids.amount, 10)
        with self.assertRaises(AccessError):
            env["laundry.pay.statement"].search([]).line_ids.amount = 5000

    def test_counter_cannot_touch_prices_or_pay(self):
        env = self.env(user=self.counter)
        for model, vals in (("laundry.offer", {"name": "Free", "value": 100}), ("laundry.pay.statement", {"staff_id": self.asha.id}), ("laundry.package", {"name": "P", "price": 1}),
                            ("laundry.price", {"garment_id": self.shirt.id, "service_id": self.iron.id, "price": 1}),
                            ("laundry.monthly", {"customer_id": self.customer.id}),
                            ("laundry.credit", {"name": "Free", "customer_id": self.customer.id, "kind": "bonus", "reason": "goodwill", "date": "2027-01-01", "amount": 999})):
            with self.assertRaises(AccessError):
                env[model].create(vals)
        for field, value in (("pay_later_limit", 9999), ("monthly", True)):
            with self.assertRaises(AccessError):
                self.customer.with_user(self.counter)[field] = value
        with self.assertRaises(AccessError):
            self.asha.with_user(self.counter).read(["salary"])

    def test_fields_the_app_sets(self):
        order = self.order((self.shirt, self.iron, 1), user=self.counter, receive=False, state="delivered", bill_state="done", amount_total=1)
        self.assertEqual((order.state, order.bill_state, order.amount_total), ("draft", "open", 118))
        for field, value in (("state", "delivered"), ("bill_state", "done"), ("amount_total", 1)):
            with self.assertRaises(AccessError):
                order[field] = value
        with self.assertRaises(AccessError):
            order.line_ids.net_unit = 1
        with self.assertRaises(UserError):
            order.line_ids.price_unit = 1
            self.env.flush_all()
        with self.assertRaises(AccessError):
            order.with_user(self.washer).action_finish()

    def test_full_day_at_the_counter(self):
        """Everything a counter person does in a day, with counter rights only."""
        env = self.env(user=self.counter)
        customer = env["laundry.counter"].add_customer("New One", "+91 98888 00000", self.branch.id)
        card = env["laundry.counter"].receive({"customer_id": customer["id"], "branch_id": self.branch.id, "items": [{"garment_id": self.shirt.id, "service_id": self.iron.id, "pieces": 2}]})
        order = env["laundry.order"].browse(card["id"])
        self.finish_work(order.sudo())
        env["laundry.payment"].with_context(default_order_id=order.id).create({}).action_pay()
        env["laundry.handover"].with_context(default_order_id=order.id).create({}).action_done()
        self.assertEqual((order.state, order.bill_state, order.balance), ("delivered", "done", 0))

    def test_companies_are_separate(self):
        other = self.env["res.company"].create({"name": "Second Laundry"})
        branch = self.env["laundry.branch"]._get(other)
        customer = self.env["laundry.customer"].create({"name": "Elsewhere", "company_id": other.id, "branch_id": branch.id})
        self.assertNotIn(customer, self.env(user=self.boss)["laundry.customer"].search([]))
        with self.assertRaises(UserError):
            self.order((self.shirt, self.iron, 1), customer=customer)
