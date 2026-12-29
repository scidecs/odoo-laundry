# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestClaim(LaundryCommon):

    def claim(self, piece, **vals):
        return self.env(user=self.counter)["laundry.claim"].create(dict({"order_id": piece.order_id.id, "piece_id": piece.id, "kind": "damaged", "amount": 500}, **vals))

    def test_lost_piece_as_credit(self):
        self.branch.claim_times = 10
        order = self.order((self.shirt, self.iron, 2))
        order.piece_ids[1]._put(self.rack_stage)
        order.piece_ids[0].action_missing()
        claim = self.claim(order.piece_ids[0], kind="lost")
        self.assertEqual(claim.limit, 1000)
        with self.assertRaises(AccessError):
            claim.action_approve()
        claim = claim.with_user(self.boss)
        claim.action_approve()
        self.assertEqual((order.piece_ids[0].gone, order.state), ("lost", "ready"))
        claim.action_settle()
        self.assertEqual((claim.state, self.customer.credit_bonus), ("settled", 500))
        with self.assertRaises(UserError):
            claim.action_approve()

    def test_money_back(self):
        order = self.pay(self.finish_work(self.order((self.shirt, self.iron, 2))))
        claim = self.claim(order.piece_ids[0], settle="money", amount=150).with_user(self.boss)
        claim.action_approve()
        self.env(user=self.boss)["laundry.claim.settle"].create({"claim_id": claim.id, "journal_id": self.cash.id}).action_apply()
        self.assertEqual((claim.state, claim.invoice_id.move_type, claim.invoice_id.amount_total), ("settled", "out_refund", 150))
        self.assertEqual(self.receivable(self.customer), 0)
        self.assertEqual(claim.payment_id.amount, 150)

    def test_off_an_unpaid_invoice(self):
        self.customer.pay_later_limit = 1000
        order = self.finish_work(self.order((self.shirt, self.iron, 2)))
        order._deliver(order.piece_ids)
        self.assertEqual(order.balance, 236)
        claim = self.claim(order.piece_ids[0], settle="money", amount=100).with_user(self.boss)
        claim.action_approve()
        claim._settle(self.cash)
        self.assertEqual((order.balance, bool(claim.payment_id)), (136, False))

    def test_wrong_input(self):
        order, other = self.order((self.shirt, self.iron, 1)), self.order((self.shirt, self.iron, 1))
        for vals in ({"order_id": other.id}, {"amount": -1}, {"count": 2}):
            with self.assertRaises(UserError):
                self.claim(order.piece_ids, **vals)
        claim = self.claim(order.piece_ids, amount=0).with_user(self.boss)
        with self.assertRaises(UserError):
            claim.action_approve()
        claim.settle = "none"
        claim.action_approve()
        claim.action_settle()
        self.assertEqual(claim.state, "settled")
        rejected = self.claim(order.piece_ids).with_user(self.boss)
        rejected.action_reject()
        with self.assertRaises(UserError):
            rejected.unlink()
