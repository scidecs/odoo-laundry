# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools.convert import convert_file


@tagged("post_install", "-at_install")
class TestDemo(TransactionCase):
    """The demo laundry loads, whatever the hour."""

    def setUp(self):
        super().setUp()
        if self.env["laundry.order"].search_count([]):
            self.skipTest("Needs an empty laundry.")

    def _load(self, hours=0):
        now = fields.Datetime.now() + timedelta(hours=hours)
        with patch.object(type(self.env["laundry.branch"]), "_now", lambda branch: now):
            convert_file(self.env, "scidecs_laundry", "demo/laundry_demo.xml", {}, "init", noupdate=True)
            data = self.env["laundry.counter"].get_data()
        self.assertTrue(data["has_prices"])
        self.assertGreaterEqual(len(data["soon"]), 3)
        self.assertGreaterEqual(len(data["ready"]), 2)

    def test_demo(self):
        self._load()

    def test_demo_other_hour(self):
        self._load(11)


@tagged("post_install", "-at_install")
class TestCron(TransactionCase):

    def test_scheduled_actions_repeat(self):
        cron = self.env.ref("scidecs_laundry.cron_scidecs_usage")
        self.assertTrue(cron.active)
        if "numbercall" in cron._fields:
            self.assertEqual(cron.numbercall, -1)
