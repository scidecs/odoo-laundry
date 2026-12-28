# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestPay(LaundryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ironing = cls.stages.filtered(lambda s: s.name == "Ironing")
        rule = lambda **v: (0, 0, v)
        cls.piece_plan = cls.env["laundry.pay.plan"].create({"name": "Ironer", "terms": "work", "company_id": cls.company.id, "rule_ids": [
            rule(applies="work", stage_ids=[(6, 0, cls.ironing.ids)], pay="each", value=4),
            rule(applies="work", stage_ids=[(6, 0, cls.ironing.ids)], category_ids=[(6, 0, cls.home.ids)], pay="each", value=6),
            rule(applies="work", stage_ids=[(6, 0, cls.wash_stage.ids)], pay="kg", value=10)]})
        cls.ravi.plan_id = cls.piece_plan

    def earned(self, staff=None):
        self.env.invalidate_all()
        return sum(self.env["laundry.commission"].search([("staff_id", "=", (staff or self.ravi).id)]).mapped("amount"))

    def test_paid_per_piece_and_kg(self):
        order = self.order((self.shirt, self.iron, 2), {"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 10, "weight": 5})
        for piece in order.piece_ids:
            piece.with_user(self.washer)._put(self.wash_stage)
        self.assertAlmostEqual(self.earned(), 2 * 0.25 * 10 + 50, 2)
        for piece in order.piece_ids:
            piece.with_user(self.washer)._put(self.ironing)
        self.assertAlmostEqual(self.earned(), 55 + 2 * 4 + 10 * 6, 2)

    def test_small_amounts_stay_exact(self):
        """100 light shirts at 0.25 kg and 0.15 per kg earn 3.75, not 100 times 0.04."""
        self.piece_plan.rule_ids.filtered(lambda r: r.pay == "kg").value = 0.15
        for piece in self.order((self.shirt, self.iron, 100)).piece_ids:
            piece.with_user(self.washer)._put(self.wash_stage)
        today = self.branch._today()
        record = self.env["laundry.pay.statement"].create({"staff_id": self.ravi.id, "date_from": today.replace(day=1), "date_to": today})
        record.action_calculate()
        self.assertEqual(record.earned, 3.75)
        self.assertEqual([(r["quantity"], round(r["amount"], 4)) for r in record._detail()], [("25", 3.75)])

    def test_paid_once(self):
        piece = self.order((self.shirt, self.iron, 1)).piece_ids
        piece.with_user(self.washer)._put(self.ironing)
        piece.with_user(self.washer)._rewash("Creased")
        piece.with_user(self.washer)._put(self.ironing)
        self.assertEqual(self.earned(), 4)
        self.branch.pay_rework = True
        piece.with_user(self.washer)._rewash("Creased")
        piece.with_user(self.washer)._put(self.ironing)
        self.assertEqual(self.earned(), 8)

    def test_split_is_not_paid_twice(self):
        tag = self.order((self.sheet, self.iron, 10)).piece_ids
        tag.with_user(self.washer)._put(self.ironing)
        new = tag._split(4)
        new._rewash("Creased", staff=self.ravi)
        new.with_user(self.washer)._put(self.ironing)
        self.assertEqual(self.earned(), 60)

    def test_delivery_and_sales(self):
        self.dev.plan_id = self.env["laundry.pay.plan"].create({"name": "Driver", "company_id": self.company.id, "rule_ids": [(0, 0, {"applies": "delivery", "pay": "each", "value": 30})]})
        self.asha.plan_id = self.env["laundry.pay.plan"].create({"name": "Counter", "company_id": self.company.id, "rule_ids": [(0, 0, {"applies": "service", "pay": "percent", "value": 5})]})
        stop = self.env["laundry.stop"].create({"customer_id": self.customer.id, "branch_id": self.branch.id, "staff_id": self.dev.id})
        stop.with_user(self.driver)._picked_up(1, 0)
        self.assertEqual(self.earned(self.dev), 30)
        self.pay(self.order((self.shirt, self.iron, 2)))
        self.assertEqual(self.earned(self.asha), 10)

    def test_statement(self):
        self.piece_plan.write({"terms": "both", "minimum": 0})
        self.ravi.salary = 9000
        for piece in self.order((self.shirt, self.iron, 5)).piece_ids:
            piece.with_user(self.washer)._put(self.ironing)
        self.env["laundry.staff.payment"].create({"staff_id": self.ravi.id, "amount": 1000, "journal_id": self.cash.id}).action_pay()
        today = self.branch._today()
        start = today.replace(day=1)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        record = self.env["laundry.pay.statement"].create({"staff_id": self.ravi.id, "date_from": start, "date_to": end})
        record.action_calculate()
        self.assertEqual((record.earned, record.advances, record.to_pay), (9020, 1000, 8020))
        self.env["laundry.pay.statement.line"].create({"statement_id": record.id, "name": "Broken iron", "amount": -20})
        record.action_calculate()
        self.assertEqual(record.earned, 9000)
        record.action_confirm()
        self.assertEqual(record.move_id.state, "posted")
        with self.assertRaises(UserError):
            record.line_ids[0].amount = 1
        self.env["laundry.staff.payment"].create({"statement_id": record.id, "journal_id": self.cash.id}).action_pay()
        self.assertEqual(record.state, "paid")
        owed = self.env["account.move.line"].search([("partner_id", "=", self.ravi.partner_id.id), ("account_id.account_type", "=", "liability_payable"), ("parent_state", "=", "posted")])
        self.assertAlmostEqual(sum(owed.mapped("balance")), 0, 2)

    def test_minimum(self):
        self.piece_plan.minimum = 500
        self.order((self.shirt, self.iron, 1)).piece_ids.with_user(self.washer)._put(self.ironing)
        today = self.branch._today()
        start = today.replace(day=1)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        record = self.env["laundry.pay.statement"].create({"staff_id": self.ravi.id, "date_from": start, "date_to": end})
        record.action_calculate()
        self.assertEqual(record.earned, 500)

    def test_wrong_rates(self):
        for vals in ({"applies": "work", "pay": "each", "value": 1}, {"applies": "delivery", "pay": "percent", "value": 1}, {"applies": "service", "pay": "percent", "value": 101}):
            with self.assertRaises(ValidationError):
                self.env["laundry.pay.rule"].create(dict(vals, plan_id=self.piece_plan.id))
