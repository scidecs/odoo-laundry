# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LaundryCommon

PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


@tagged("post_install", "-at_install")
class TestOrder(LaundryCommon):

    def test_tags_for_every_part(self):
        order = self.order((self.shirt, self.iron, 3), (self.suit, self.dry, 1))
        self.assertEqual(order.state, "work")
        self.assertEqual(sorted(order.piece_ids.mapped("part")), ["Jacket", "Shirt", "Shirt", "Shirt", "Trousers"])
        self.assertEqual(len(set(order.piece_ids.mapped("name"))), 5)
        self.assertEqual(order.piece_count, 4)
        self.assertAlmostEqual(order.amount_total, 800 * 1.18, 2)
        self.assertEqual(order.piece_ids.stage_id, self.start)

    def test_weight_and_area(self):
        order = self.order({"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 22, "weight": 6.4},
                           {"garment_id": self.carpet.id, "service_id": self.dry.id, "width": 2, "length": 3})
        bag, carpet = order.line_ids
        self.assertEqual((bag.quantity, carpet.quantity), (6.4, 6))
        self.assertAlmostEqual(order.amount_untaxed, 6.4 * 80 + 6 * 150, 2)
        tag = bag.piece_ids
        self.assertEqual((len(tag), tag.count, tag.weight), (1, 22, 6.4))

    def test_smallest_weight(self):
        order = self.order({"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 4, "weight": 1.2})
        self.assertEqual(order.line_ids.quantity, 3)
        self.assertEqual(order.piece_ids.weight, 1.2)

    def test_weight_is_needed(self):
        for line in ({"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 4}, {"garment_id": self.carpet.id, "service_id": self.dry.id, "width": 2}):
            with self.assertRaises(UserError):
                self.order(line)

    def test_express_and_dates(self):
        self.branch.write({"express_percent": 50, "express_days": 1, **{"open_%s" % d: True for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}})
        plain, fast = self.order((self.shirt, self.dry, 1)), self.order((self.shirt, self.dry, 1), express=True)
        today = self.branch._today()
        self.assertEqual(self.branch._local(plain.promised_at).date(), today + timedelta(days=4))
        self.assertEqual(self.branch._local(fast.promised_at).date(), today + timedelta(days=1))
        self.assertAlmostEqual(fast.amount_untaxed, 300, 2)

    def test_closed_days_do_not_count(self):
        day = self.branch._today() + timedelta(days=2)
        self.branch["open_%s" % ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[day.weekday()]] = False
        after = day + timedelta(days=1)
        self.branch["open_%s" % ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[after.weekday()]] = True
        order = self.order((self.shirt, self.iron, 1))
        self.assertEqual(self.branch._local(order.promised_at).date(), after)

    def test_extras(self):
        order = self.order({"garment_id": self.shirt.id, "service_id": self.iron.id, "pieces": 2, "extra_ids": [(6, 0, (self.starch | self.hanger).ids)]})
        self.assertAlmostEqual(order.amount_untaxed, 220, 2)

    def test_change_after_receiving(self):
        order = self.order((self.shirt, self.iron, 2))
        order.line_ids.pieces = 4
        self.assertEqual(len(order.piece_ids), 4)
        order.line_ids.pieces = 3
        self.assertEqual(len(order.piece_ids), 3)
        order.piece_ids[-1]._put(self.wash_stage)
        with self.assertRaises(UserError):
            order.line_ids.pieces = 1

    def test_cancel(self):
        order = self.order((self.shirt, self.iron, 2))
        order._register_payment(100, self.cash)
        order.action_cancel()
        self.assertEqual(order.balance, -100)
        order._register_payment(100, self.cash, inbound=False)
        self.assertEqual((order.state, order.balance, self.receivable(self.customer)), ("cancelled", 0, 0))
        self.assertEqual(set(order.piece_ids.mapped("gone")), {"cancelled"})
        self.assertIn("error", self.env["laundry.piece"].scan(order.piece_ids[0].name, "next"))
        order.action_back_to_new()
        order.action_receive()
        self.assertEqual(len(order.piece_ids.filtered(lambda p: not p.gone)), 2)

    def test_empty_or_received_twice(self):
        with self.assertRaises(UserError):
            self.order()
        order = self.order((self.shirt, self.iron, 1))
        with self.assertRaises(UserError):
            order.action_receive()
        with self.assertRaises(UserError):
            order.unlink()

    def test_whatsapp_and_storage(self):
        self.branch.write({"storage_free_days": 10, "storage_fee": 5, "wait_days": 7})
        order = self.finish_work(self.order((self.shirt, self.iron, 1)))
        url = order.action_whatsapp_ready()["url"]
        self.assertIn("919000012345", url)
        self.assertIn(order.name, url)
        self.assertTrue(order.ready_told)
        self.assertEqual(order.storage_due, 0)
        with self.later(15):
            stats = {s["key"]: s["count"] for s in self.env["laundry.counter"].get_data(self.branch.id)["stats"]}
            self.assertEqual(stats["waiting"], 1)
            self.assertEqual((order.storage_days, order.storage_due), (5, 25))
            order.action_storage_fee()
            self.assertEqual(order.storage_due, 0)
            self.assertAlmostEqual(order.amount_untaxed, 125, 2)
            order.action_whatsapp_remind()
            self.assertEqual(order.remind_count, 1)
        with self.assertRaises(UserError):
            self.finish_work(self.order((self.shirt, self.iron, 1), customer=self.other)).action_whatsapp_ready()

    # ------------------------------------------------------------------ the counter screen
    def _vals(self, *items, **vals):
        return dict({"customer_id": self.customer.id, "branch_id": self.branch.id, "items": [dict({"garment_id": g.id, "service_id": s.id, "pieces": n}, **more) for g, s, n, more in items]}, **vals)

    def test_counter(self):
        counter = self.env(user=self.counter)["laundry.counter"]
        self.assertTrue(counter.get_data()["has_prices"])
        for text in ("Customer One", "9000012345", "90000 12345", "+91 90000"):
            self.assertIn(self.customer.id, [c["id"] for c in counter.find(text, self.branch.id)["customers"]], text)
        catalog = counter.catalog(self.customer.id, self.branch.id)
        self.assertEqual({g["name"]: g["prices"] for g in catalog["garments"]}["Shirt"], {self.iron.id: 100, self.dry.id: 200})
        vals = self._vals((self.shirt, self.iron, 3, {"extra_ids": [self.starch.id]}), (self.suit, self.dry, 1, {}), note="Fold")
        count = self.env["laundry.order"].search_count([])
        quote = counter.quote(vals)
        self.assertEqual(self.env["laundry.order"].search_count([]), count)
        self.assertEqual(len(quote["lines"]), 2)
        card = counter.receive(vals)
        self.assertEqual(card["total"], quote["total"])
        self.assertEqual((len(card["tags"]), card["pieces"], card["note"]), (5, 4, "Fold"))
        self.assertFalse(card["can_deliver"])
        order = self.env["laundry.order"].browse(card["id"])
        piece = order.piece_ids[0]
        photo = counter.add_photo(piece.id, PIXEL)
        self.assertEqual(piece.photo_ids.id, photo)
        stain = self.env["laundry.defect"].create({"name": "Wine", "company_id": self.company.id})
        piece.with_user(self.counter).write({"color": "White", "brand": "Acme", "defect_ids": [(6, 0, stain.ids)], "note": "Left sleeve"})
        self.assertIn("White", piece._what())
        self.assertEqual(counter.find(piece.name.lower())["orders"][0]["id"], order.id)
        self.assertEqual(counter.find(order.name)["orders"][0]["id"], order.id)

    def test_counter_time_as_typed(self):
        card = self.env["laundry.counter"].receive(self._vals((self.shirt, self.iron, 1, {}), promised="2027-03-05T17:30"))
        self.assertEqual(str(self.env["laundry.order"].browse(card["id"]).promised_at), "2027-03-05 12:00:00")

    def test_counter_bad_input(self):
        counter = self.env["laundry.counter"]
        self.assertIn("error", counter.quote(self._vals((self.bag, self.iron, 3, {}))))
        with self.assertRaises(UserError):
            counter.receive(self._vals())
        with self.assertRaises(UserError):
            counter.add_customer("  ", "1")
        self.assertEqual(counter.find("x"), {"customers": [], "orders": []})
        self.assertEqual(counter.find("'; DROP TABLE x")["customers"], [])
        self.assertFalse(counter.customer(99999999))

    def test_every_list_opens(self):
        counter = self.env(user=self.counter)["laundry.counter"]
        for stat in counter.get_data()["stats"]:
            action = counter.open_list(stat["key"], self.branch.id)
            self.assertEqual(self.env(user=self.counter)[action["res_model"]].search_count(action["domain"]), stat["count"])

    def test_no_price_for_this_service(self):
        with self.assertRaises(UserError):
            self.order((self.suit, self.iron, 1))

    def test_empty_company(self):
        company = self.env["res.company"].create({"name": "Fresh Laundry"})
        env = self.env(context=dict(self.env.context, allowed_company_ids=[company.id]))
        self.env.user.company_ids = [(4, company.id)]
        self.assertFalse(env["laundry.counter"].get_data()["has_prices"])
        self.assertTrue(env["laundry.counter"].load_starter())
        self.assertFalse(env["laundry.counter"].load_starter())
        self.assertTrue(env["laundry.counter"].get_data()["has_prices"])
