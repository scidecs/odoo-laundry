# -*- coding: utf-8 -*-
from odoo.tests import Form, tagged

from ..models import code128
from .common import LaundryCommon


@tagged("post_install", "-at_install")
class TestScreens(LaundryCommon):

    def test_all_views_load(self):
        """Every action in the app menu opens for the people who see it."""
        root = self.env.ref("scidecs_laundry.menu_scidecs_laundry_root")
        for user in (self.washer, self.counter, self.boss):
            env = self.env(user=user)
            for menu in env["ir.ui.menu"].search([("id", "child_of", root.id), ("id", "in", list(env["ir.ui.menu"]._visible_menu_ids()))]):
                action = menu.sudo().action
                if not action or action._name != "ir.actions.act_window" or not action.res_model.startswith("laundry."):
                    continue
                views = [(False, mode) for mode in action.view_mode.split(",")] + [(False, "search")]
                with self.subTest(user=user.login, menu=menu.name):
                    env[action.res_model].get_views(views)
                    if action.target != "new":
                        env[action.res_model].search([], limit=5).read()

    def test_order_form(self):
        with Form(self.env(user=self.counter)["laundry.order"]) as form:
            form.customer_id = self.customer
            with form.line_ids.new() as line:
                line.garment_id = self.shirt
                line.service_id = self.iron
                line.pieces = 3
                self.assertEqual((line.price_unit, line.quantity), (100, 3))
            with form.line_ids.new() as line:
                line.garment_id = self.carpet
                line.service_id = self.dry
                line.width, line.length = 2, 3
                self.assertEqual(line.quantity, 6)
            self.assertAlmostEqual(form.amount_total, 1416, 2)
        self.assertAlmostEqual(form.record.amount_total, 1416, 2)
        form.record.action_receive()
        self.assertEqual(len(form.record.piece_ids), 4)

    def test_dialogs(self):
        order = self.finish_work(self.order((self.shirt, self.iron, 2), user=self.counter))
        env = self.env(user=self.counter)
        with Form(env["laundry.payment"].with_context(default_order_id=order.id)) as form:
            self.assertEqual((form.balance, form.left), (236, 0))
        form.record.action_pay()
        with Form(env["laundry.handover"].with_context(default_order_id=order.id)) as form:
            self.assertEqual(len(form.piece_ids), 2)
        form.record.action_done()
        self.assertEqual(order.state, "delivered")

    def test_forms_of_the_plant(self):
        order = self.order((self.shirt, self.iron, 1), (self.sheet, self.iron, 5))
        env = self.env(user=self.washer)
        machine = self.env["laundry.machine"].create({"name": "W", "branch_id": self.branch.id, "company_id": self.company.id})
        program = self.env["laundry.program"].create({"name": "P", "company_id": self.company.id})
        with Form(env["laundry.batch"]) as form:
            form.machine_id, form.program_id = machine, program
        form.record.scan(order.piece_ids[0].name)
        with Form(env["laundry.split"].with_context(default_piece_id=order.piece_ids[1].id)) as form:
            form.number = 2
        form.record.action_apply()
        self.assertEqual(sorted(order.piece_ids.mapped("count")), [1, 2, 3])
        with Form(env["laundry.rewash"].with_context(default_piece_ids=[(6, 0, order.piece_ids[0].ids)])) as form:
            form.reason = "Spot"
        form.record.action_apply()
        with Form(self.env(user=self.boss)["laundry.linen.count"]) as form:
            hotel = self.env["laundry.customer"].create({"name": "Hotel", "kind": "business", "company_id": self.company.id})
            self.env["laundry.linen"].create({"customer_id": hotel.id, "garment_id": self.sheet.id, "kind": "start", "quantity": 20})
            form.customer_id = hotel
            self.assertEqual(len(form.line_ids), 1)
            with form.line_ids.edit(0) as line:
                line.counted = 18
        form.record.action_apply()
        self.assertEqual(self.env["laundry.linen"]._balance(hotel)[self.sheet], (0, 18))

    def test_stop_form(self):
        with Form(self.env(user=self.counter)["laundry.stop"]) as form:
            form.customer_id = self.customer
            form.staff_id = self.dev
        with Form(self.env(user=self.driver)["laundry.stop.done"].with_context(default_stop_id=form.record.id)) as done:
            done.pieces = 4
        done.record.action_done()
        self.assertEqual(form.record.state, "done")

    def test_reports_render(self):
        order = self.order((self.shirt, self.iron, 1), {"garment_id": self.carpet.id, "service_id": self.dry.id, "width": 2, "length": 1}, express=True)
        rack = self.env["laundry.rack"].create({"name": "A-1", "branch_id": self.branch.id, "company_id": self.company.id})
        sheet = self.env["laundry.transfer"].create({"kind": "outside", "from_branch_id": self.branch.id, "partner_id": self.customer.partner_id.id, "line_ids": [(0, 0, {"piece_id": order.piece_ids[0].id})]})
        month = self.env["laundry.monthly"].create({"customer_id": self.customer.id})
        self.ravi.write({"plan_id": self.env["laundry.pay.plan"].create({"name": "P", "company_id": self.company.id}).id, "salary": 10})
        statement = self.env["laundry.pay.statement"].create({"staff_id": self.ravi.id})
        statement.action_calculate()
        for name, record in (("receipt", order), ("bill", order), ("tag", order.piece_ids), ("rack", rack), ("transfer", sheet), ("monthly", month), ("statement", statement)):
            with self.subTest(report=name):
                html = self.env["ir.actions.report"]._render_qweb_html("scidecs_laundry.report_" + name, record.ids)[0].decode()
                self.assertIn(order.name if name in ("receipt", "bill", "transfer") else order.piece_ids[0].name if name == "tag" else "A-1" if name == "rack" else self.customer.name if name == "monthly" else "Ravi", html)
                # The barcode is part of the page: nothing has to be fetched while printing.
                if name in ("receipt", "tag", "rack"):
                    self.assertIn("data:image/svg+xml;base64", html)

    def test_barcode(self):
        """Start, the text, the check digit and stop, as the standard sets them."""
        self.assertEqual(code128.signs("PJJ123C"), [104, 48, 42, 42, 17, 18, 19, 35, 55, 106])
        self.assertFalse(code128.picture("\u0634"))
        self.assertTrue(all(sum(map(int, sign)) == (13 if len(sign) == 7 else 11) for sign in code128.SIGNS))
        with self.assertRaises(ValueError):
            code128.signs("\u0634")

    def test_styles_compile(self):
        """One mistake in a style sheet takes the colours of the whole database away."""
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend", css=True, js=False)
        bundle.preprocess_css()
        self.assertFalse(bundle.css_errors)
