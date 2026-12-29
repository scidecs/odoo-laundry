# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestPlant(LaundryCommon):

    def scan(self, code, mode="next", user=None, **kw):
        return self.env(user=user or self.washer)["laundry.piece"].scan(code, mode, branch_id=self.branch.id, **kw)

    def test_way_of_a_service(self):
        ironing = self.stages.filtered(lambda s: s.name == "Ironing")
        self.iron.stage_ids = ironing | self.wash_stage
        piece = self.order((self.shirt, self.iron, 1)).piece_ids
        seen = []
        for _i in range(12):
            card = self.scan(piece.name)
            if card.get("error"):
                break
            seen.append(piece.stage_id.name)
        self.assertEqual(seen[:2], ["Washing", "Ironing"])
        self.assertEqual(piece.stage_id.kind, "rack")
        self.assertEqual(piece.move_ids.staff_id, self.ravi)

    def test_missing_pieces_are_named(self):
        order = self.order((self.shirt, self.iron, 3))
        rack = self.env["laundry.rack"].create({"name": "A-12", "branch_id": self.branch.id, "company_id": self.company.id})
        self.assertEqual(self.scan(rack._code())["rack"]["name"], "A-12")
        first = self.scan(order.piece_ids[0].name.lower(), "rack", rack_id=rack.id)
        self.assertEqual({m["code"] for m in first["missing"]}, set(order.piece_ids[1:].mapped("name")))
        self.assertFalse(first["complete"])
        self.assertTrue(first["skipped"])
        self.scan(order.piece_ids[1].name, "rack", rack_id=rack.id)
        self.assertFalse(order.all_ready)
        last = self.scan(order.piece_ids[2].name, "rack", rack_id=rack.id)
        self.assertTrue(last["complete"])
        self.assertEqual((order.state, order.all_ready), ("ready", True))
        self.assertIn("A-12", self.env["laundry.counter"].order(order.id)["racks"])
        self.assertTrue(self.scan(order.piece_ids[2].name, "rack", rack_id=rack.id)["same"])

    def test_rewash(self):
        order = self.finish_work(self.order((self.shirt, self.iron, 2)))
        self.assertEqual(order.state, "ready")
        card = self.scan(order.piece_ids[0].name, "rewash", reason="Collar still dirty")
        self.assertIn("Back to", card["done"])
        self.assertEqual((order.state, order.piece_ids[0].rewash_count), ("work", 1))
        self.assertEqual(order.piece_ids[0].move_ids.sorted("id")[-1].reason, "Collar still dirty")

    def test_unknown_codes(self):
        for code in ("", "NOPE", "RACK-999999", "RACK-x"):
            self.assertIn("error", self.scan(code))

    def test_load_takes_chemicals(self):
        self.env["stock.quant"]._update_available_quantity(self.soap, self.branch._stock_location(), 10)
        machine = self.env["laundry.machine"].create({"name": "Washer 1", "capacity": 12, "branch_id": self.branch.id, "company_id": self.company.id})
        program = self.env["laundry.program"].create({"name": "White", "stage_id": self.wash_stage.id, "company_id": self.company.id,
                                                      "chemical_ids": [(0, 0, {"product_id": self.soap.id, "per_load": 0.5, "per_kg": 0.1})]})
        order = self.order({"garment_id": self.bag.id, "service_id": self.iron.id, "pieces": 20, "weight": 10})
        load = self.env(user=self.washer)["laundry.batch"].create({"machine_id": machine.id, "program_id": program.id, "branch_id": self.branch.id})
        with self.assertRaises(UserError):
            load.action_start()
        card = load.scan(order.piece_ids.name)
        self.assertEqual((card["total"], card["weight"], card["too_heavy"]), (20, 10, False))
        self.assertTrue(load.scan(order.piece_ids.name)["same"])
        load.action_start()
        self.assertEqual(order.piece_ids.stage_id, self.wash_stage)
        self.assertEqual(load.chemical_ids.quantity, 1.5)
        second = self.env["laundry.batch"].create({"machine_id": machine.id, "program_id": program.id, "branch_id": self.branch.id, "piece_ids": [(6, 0, order.piece_ids.ids)]})
        with self.assertRaises(UserError):
            second.action_start()
        load.action_finish()
        self.assertEqual((load.state, self.stock(self.soap), load.sudo().chemical_ids.cost), ("done", 8.5, 150))
        with self.assertRaises(UserError):
            load.action_finish()

    def _places(self):
        plant = self.env["laundry.branch"].create({"name": "Plant", "kind": "plant", "company_id": self.company.id})
        self.branch.write({"kind": "shop", "plant_id": plant.id})
        return plant

    def test_transfer_out_and_back(self):
        plant = self._places()
        order = self.order((self.shirt, self.iron, 3))
        out = self.env["laundry.transfer"].create({"from_branch_id": self.branch.id})
        self.assertEqual(out.to_branch_id, plant)
        out.action_fill()
        self.assertEqual(out.sent_count, 3)
        out.action_send()
        self.assertIn("error", self.scan(order.piece_ids[0].name))
        with self.assertRaises(UserError):
            out._receive_count(2)
        out._receive_count(3)
        self.assertEqual((out.state, order.piece_ids.branch_id), ("done", plant))
        self.assertIn("error", self.scan(order.piece_ids[0].name))
        self.finish_work(order)
        self.assertEqual(order.state, "work")
        back = self.env["laundry.transfer"].create({"from_branch_id": plant.id, "to_branch_id": self.branch.id})
        back.action_fill()
        back.action_send()
        for piece in order.piece_ids:
            card = back.with_user(self.washer).scan(piece.name)
        self.assertTrue(card["complete"])
        self.assertEqual((order.state, back.state), ("ready", "done"))

    def test_transfer_with_a_piece_missing(self):
        plant = self._places()
        order = self.order((self.shirt, self.iron, 2))
        out = self.env["laundry.transfer"].create({"from_branch_id": self.branch.id, "to_branch_id": plant.id})
        self.assertEqual(out.scan(order.piece_ids[0].name)["total"], 1)
        out.scan(order.piece_ids[1].name)
        out.action_send()
        out.scan(order.piece_ids[0].name)
        self.assertEqual(out.state, "sent")
        out.action_close_short()
        self.assertEqual((out.state, out.missing_count), ("done", 1))
        self.assertTrue(order.piece_ids[1].missing)
        self.assertEqual({s["key"]: s["count"] for s in self.env["laundry.counter"].get_data(self.branch.id)["stats"]}["missing"], 1)
        order.piece_ids[1].action_found()
        self.assertFalse(order.piece_ids[1].missing)

    def test_other_cleaner(self):
        order = self.order((self.shirt, self.dry, 1))
        cleaner = self.env["res.partner"].create({"name": "Leather Care"})
        sheet = self.env["laundry.transfer"].create({"kind": "outside", "from_branch_id": self.branch.id, "partner_id": cleaner.id, "line_ids": [(0, 0, {"piece_id": order.piece_ids.id, "cost": 60})]})
        sheet.action_send()
        self.assertIn("Leather Care", order.piece_ids.where)
        sheet._receive_count(1)
        self.assertEqual((order.piece_ids.branch_id, order.piece_ids.stage_id.kind), (self.branch, "check"))
        sheet.action_vendor_bill()
        self.assertEqual((sheet.invoice_id.move_type, sheet.invoice_id.state, sheet.invoice_id.amount_total), ("in_invoice", "draft", 60))
        with self.assertRaises(UserError):
            sheet.action_vendor_bill()

    def test_split_a_bag(self):
        order = self.order((self.sheet, self.iron, 100))
        tag = order.piece_ids
        new = tag._split(40)
        self.assertEqual((tag.count, new.count), (60, 40))
        self.assertAlmostEqual(tag.weight + new.weight, 60, 2)
        for wrong in (0, 60, -1):
            with self.assertRaises(UserError):
                tag._split(wrong)

    def test_stages_that_must_stay(self):
        with self.assertRaises(UserError):
            self.start.unlink()
        extra = self.env["laundry.stage"].create({"name": "Mending", "kind": "work", "sequence": 35, "company_id": self.company.id})
        piece = self.order((self.shirt, self.iron, 1)).piece_ids
        self.assertFalse(self.scan(piece.name, "stage", stage_id=extra.id).get("error"))
        self.assertEqual(piece.stage_id, extra)
