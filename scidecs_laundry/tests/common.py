# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

from ..models import compat


class LaundryCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id,
                            compat.OWN_GROUPS_FIELD: [(4, cls.env.ref("scidecs_laundry.group_laundry_manager").id)]})
        env = cls.env
        cls.branch = env["laundry.branch"]._get(cls.company)
        cls.branch.write({"tz": "Asia/Kolkata", "pay_account_id": cls.company_data["default_account_expense"].id})
        cls.tax18 = env["account.tax"].create({"name": "T18", "amount": 18, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.tax5 = env["account.tax"].create({"name": "T5", "amount": 5, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.stages = env["laundry.stage"]._get(cls.company)
        cls.start = cls.stages.filtered(lambda s: s.kind == "start")[:1]
        cls.rack_stage = cls.stages.filtered(lambda s: s.kind == "rack")[:1]
        cls.pack_stage = cls.stages.filtered(lambda s: s.kind == "pack")[:1]
        cls.wash_stage = cls.stages.filtered("has_loads")[:1]
        cls.tops = env["laundry.garment.category"].create({"name": "Tops", "company_id": cls.company.id})
        cls.home = env["laundry.garment.category"].create({"name": "Household", "company_id": cls.company.id})
        cls.iron = env["laundry.service"].create({"name": "Wash and Iron", "days": 2, "tax_ids": [(6, 0, cls.tax18.ids)], "company_id": cls.company.id})
        cls.dry = env["laundry.service"].create({"name": "Dry Clean", "days": 4, "tax_ids": [(6, 0, cls.tax18.ids)], "company_id": cls.company.id})
        cls.shirt = cls._garment("Shirt", cls.tops, {cls.iron: 100, cls.dry: 200}, weight=0.25)
        cls.suit = cls._garment("Suit", cls.tops, {cls.dry: 500}, parts="Jacket, Trousers", weight=1.2)
        cls.bag = cls._garment("Mixed Washing", cls.home, {cls.iron: 80}, unit="kg", min_qty=3, one_tag=True)
        cls.carpet = cls._garment("Carpet", cls.home, {cls.dry: 150}, unit="sqm")
        cls.sheet = cls._garment("Bed Sheet", cls.home, {cls.iron: 40}, one_tag=True, linen=True, weight=0.6)
        cls.starch = env["laundry.extra"].create({"name": "Starch", "price": 10, "company_id": cls.company.id})
        cls.hanger = env["laundry.extra"].create({"name": "Hanger", "company_id": cls.company.id})
        cls.soap = env["product.product"].create(dict(compat.storable_values(env), name="Detergent", standard_price=100, list_price=150, taxes_id=[(6, 0, cls.tax18.ids)]))
        cls.asha = cls._staff("Asha", "counter")
        cls.ravi = cls._staff("Ravi", "ironer")
        cls.dev = cls._staff("Dev", "driver")
        cls.customer = env["laundry.customer"].create({"name": "Customer One", "phone": "+91 90000 12345", "company_id": cls.company.id})
        cls.other = env["laundry.customer"].create({"name": "Customer Two", "company_id": cls.company.id})
        cls.cash = cls.company_data["default_journal_cash"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.counter = cls._user("laundry_counter", "counter")
        cls.boss = cls._user("laundry_boss", "manager")
        cls.washer = cls._user("laundry_washer", "staff")
        cls.driver = cls._user("laundry_driver", "staff")
        cls.ravi.user_id, cls.dev.user_id = cls.washer, cls.driver

    @classmethod
    def _user(cls, login, group):
        return new_test_user(cls.env, login=login, groups="scidecs_laundry.group_laundry_" + group, company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    @classmethod
    def _garment(cls, name, category, prices, **vals):
        return cls.env["laundry.garment"].create(dict({"name": name, "category_id": category.id, "company_id": cls.company.id,
                                                        "price_ids": [(0, 0, {"service_id": s.id, "price": p, "company_id": cls.company.id}) for s, p in prices.items()]}, **vals))

    @classmethod
    def _staff(cls, name, role, **vals):
        return cls.env["laundry.staff"].create(dict({"name": name, "role": role, "branch_ids": [(6, 0, cls.branch.ids)], "company_id": cls.company.id}, **vals))

    def order(self, *lines, customer=None, user=None, receive=True, **vals):
        """lines: (garment, service, pieces) or a dict."""
        env, out = self.env(user=user) if user else self.env, []
        for l in lines:
            out.append((0, 0, l if isinstance(l, dict) else {"garment_id": l[0].id, "service_id": l[1].id, "pieces": l[2] if len(l) > 2 else 1}))
        order = env["laundry.order"].create(dict({"customer_id": (customer or self.customer).id, "branch_id": self.branch.id, "staff_id": self.asha.id, "line_ids": out}, **vals))
        if receive:
            order.action_receive()
        return order

    def finish_work(self, order):
        """Every tag goes to the rack."""
        for piece in order.piece_ids:
            piece._put(self.rack_stage)
        self.env.invalidate_all()
        return order

    def pay(self, order, journal=None):
        if order.balance > 0:
            order._register_payment(order.balance, journal or self.cash)
        if order.bill_state == "open":
            order.action_finish()
        self.assertEqual(order.bill_state, "done")
        self.check_invoice(order)
        return order

    def check_invoice(self, order):
        move = order.sudo().invoice_id
        if move:
            self.assertEqual(move.state, "posted")
            self.assertAlmostEqual(move.amount_total, order.amount_total, 2)
            self.assertAlmostEqual(move.amount_untaxed, order.amount_untaxed, 2)
            self.assertAlmostEqual(move.amount_residual, max(order.balance, 0), 2)

    def topup(self, amount=5000, customer=None, **kw):
        return self.env["laundry.credit"]._topup(customer or self.customer, amount, self.cash, **kw)

    def receivable(self, customer):
        """What accounting says the customer owes; below zero is an advance."""
        lines = self.env["account.move.line"].search([("partner_id", "=", customer.partner_id.id), ("account_id.account_type", "=", "asset_receivable"), ("parent_state", "=", "posted")])
        return round(sum(lines.mapped("balance")), 2)

    def stock(self, product):
        self.env.invalidate_all()
        return product.with_context(location=self.branch._stock_location().id).qty_available

    def later(self, days):
        """Pretend some days have passed."""
        self.env.invalidate_all()
        now = fields.Datetime.now() + timedelta(days=days)
        return patch.object(type(self.env["laundry.branch"]), "_now", lambda branch: now)
