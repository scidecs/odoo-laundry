# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestDelivery(LaundryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.route = cls.env["laundry.route"].create({"name": "North", "staff_id": cls.dev.id, "company_id": cls.company.id})
        cls.customer.write({"street": "12 Lake Road", "route_id": cls.route.id, "door_note": "Ring twice"})

    def stop(self, user=None, **vals):
        return self.env(user=user or self.counter)["laundry.stop"].create(dict({"customer_id": self.customer.id, "branch_id": self.branch.id}, **vals))

    def test_pickup_becomes_an_order(self):
        self.branch.write({"delivery_fee": 50, "free_delivery_from": 1000})
        stop = self.stop()
        self.assertEqual((stop.staff_id, stop.address, stop.phone, stop.door_note), (self.dev, "12 Lake Road", self.customer.phone, "Ring twice"))
        mine = stop.with_user(self.driver)
        self.assertIn("12%20Lake", mine.action_map()["url"])
        self.assertEqual(mine.action_call()["url"], "tel:+919000012345")
        wizard = self.env(user=self.driver)["laundry.stop.done"].create({"stop_id": stop.id, "bags": 2, "pieces": 14})
        wizard.action_done()
        self.assertEqual((stop.state, stop.bags, stop.pieces), ("done", 2, 14))
        params = stop.with_user(self.counter).action_make_order()["params"]
        card = self.env(user=self.counter)["laundry.counter"].receive({"customer_id": params["customer_id"], "branch_id": self.branch.id, "stop_id": params["stop_id"],
                                                                         "items": [{"garment_id": self.shirt.id, "service_id": self.iron.id, "pieces": 2}]})
        order = self.env["laundry.order"].browse(card["id"])
        self.assertEqual(stop.order_id, order)
        self.assertAlmostEqual(order.amount_untaxed, 250, 2)
        with self.assertRaises(UserError):
            self.env["laundry.counter"].receive({"customer_id": params["customer_id"], "branch_id": self.branch.id, "stop_id": stop.id,
                                                 "items": [{"garment_id": self.shirt.id, "service_id": self.iron.id, "pieces": 2}]})

    def test_full_slot(self):
        slot = self.env["laundry.slot"].create({"hour_from": 9, "hour_to": 11, "max_stops": 1, "company_id": self.company.id})
        self.stop(slot_id=slot.id)
        with self.assertRaises(ValidationError):
            self.stop(slot_id=slot.id)
        self.stop(slot_id=slot.id, date=self.branch._today() + timedelta(days=1))

    def test_delivery_with_cash(self):
        order = self.finish_work(self.order((self.shirt, self.iron, 2)))
        stop = self.stop(kind="delivery", order_id=order.id)
        self.assertEqual((stop.to_collect, stop.is_ready), (236, True))
        env = self.env(user=self.driver)
        wizard = env["laundry.stop.done"].with_context(default_stop_id=stop.id).create({"way": str(self.cash.id), "receiver": "Neighbour"})
        self.assertEqual(wizard.amount, 236)
        wizard.action_done()
        self.assertEqual((order.state, order.balance, order.bill_state, order.receiver), ("delivered", 0, "done", "Neighbour"))
        self.assertEqual((stop.state, stop.collected, stop.journal_id), ("done", 236, self.cash))
        self.check_invoice(order)

    def test_driver_needs_the_money(self):
        order = self.finish_work(self.order((self.shirt, self.iron, 2)))
        stop = self.stop(kind="delivery", order_id=order.id)
        env = self.env(user=self.driver)
        with self.assertRaises(UserError):
            env["laundry.stop.done"].create({"stop_id": stop.id, "amount": 0}).action_done()
        self.customer.pay_later_limit = 500
        env["laundry.stop.done"].create({"stop_id": stop.id, "amount": 0}).action_done()
        self.assertEqual((order.state, order.balance), ("delivered", 236))
        self.assertEqual(self.customer.owes, 236)

    def test_nobody_home(self):
        stop = self.stop()
        env = self.env(user=self.driver)
        tomorrow = self.branch._today() + timedelta(days=1)
        env["laundry.stop.failed"].create({"stop_id": stop.id, "why": "home", "date": tomorrow}).action_apply()
        self.assertEqual((stop.state, stop.attempts, stop.date), ("planned", 1, tomorrow))
        with self.assertRaises(UserError):
            env["laundry.stop.failed"].create({"stop_id": stop.id, "why": "home", "date": self.branch._today() - timedelta(days=3)}).action_apply()
        env["laundry.stop.failed"].create({"stop_id": stop.id, "why": "address"}).action_apply()
        self.assertEqual((stop.state, stop.attempts), ("failed", 2))

    def test_part_delivery(self):
        order = self.finish_work(self.order((self.shirt, self.iron, 5)))
        first = order.piece_ids[:3]
        with self.assertRaises(UserError):
            order.with_user(self.counter)._deliver(first)
        order._register_payment(354, self.cash)
        order.with_user(self.counter)._deliver(first)
        self.assertEqual((order.state, order.bill_state, order.balance), ("part", "open", 236))
        self.assertEqual(self.customer.owes, 0)
        order._register_payment(236, self.cash)
        order.with_user(self.counter)._deliver(order.piece_ids[3:])
        self.assertEqual((order.state, order.bill_state), ("delivered", "done"))
        self.check_invoice(order)

    def test_not_ready(self):
        order = self.order((self.shirt, self.iron, 2))
        with self.assertRaises(UserError):
            order._deliver(order.piece_ids)
        with self.assertRaises(UserError):
            self.stop(kind="delivery")

    def test_own_stops_only(self):
        mine = self.stop()
        theirs = self.stop(staff_id=self.ravi.id)
        env = self.env(user=self.driver)
        self.assertEqual(env["laundry.stop"].search([]), mine)
        with self.assertRaises(AccessError):
            theirs.with_user(self.driver).action_done()

    def test_comes_back_after_delivery(self):
        order = self.pay(self.finish_work(self.order((self.shirt, self.iron, 2))))
        order._deliver(order.piece_ids)
        hours = order.hours
        order.piece_ids[0].with_user(self.counter)._rewash("Still a stain")
        self.assertEqual((order.state, order.piece_ids[0].stage_id.kind), ("part", "work"))
        order.piece_ids[0]._put(self.rack_stage)
        self.assertTrue(order.all_ready)
        order.with_user(self.counter)._deliver(order.piece_ids[0])
        self.assertEqual((order.state, order.balance, order.hours), ("delivered", 0, hours))
