# -*- coding: utf-8 -*-
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import code128, compat

OPEN = ("open_mon", "open_tue", "open_wed", "open_thu", "open_fri", "open_sat", "open_sun")
STAGE_KINDS = [("start", "Received"), ("work", "Work"), ("check", "Quality Check"), ("pack", "Packed"), ("rack", "On Rack"), ("done", "Delivered")]
READY = ("pack", "rack")
READY_TEXT = "Hello {customer}, your order {order} is ready at {shop}. To pay: {amount}. Thank you."
REMIND_TEXT = "Hello {customer}, your order {order} has been waiting at {shop} since {date}. To pay: {amount}. Please collect it soon."


class LaundryBranch(models.Model):
    """A shop where customers come, a plant where the work is done, or both in one."""
    _name = "laundry.branch"
    _description = "Shop or Plant"
    _order = "sequence, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    kind = fields.Selection([("both", "Shop With Its Own Plant"), ("shop", "Shop Only"), ("plant", "Plant Only")], string="Type", required=True, default="both")
    plant_id = fields.Many2one("laundry.branch", string="Sends To", check_company=True, domain="[('kind', '!=', 'shop'), ('company_id', '=', company_id)]",
                               help="The plant that does the work of this shop.")
    phone = fields.Char()
    tz = fields.Selection(lambda self: [(tz, tz) for tz in pytz.common_timezones], string="Time Zone", required=True,
                          default=lambda self: self.env.user.tz or "UTC")
    open_from = fields.Float(string="Opens", default=9.0, required=True)
    open_to = fields.Float(string="Closes", default=20.0, required=True)
    open_mon = fields.Boolean(string="Monday", default=True)
    open_tue = fields.Boolean(string="Tuesday", default=True)
    open_wed = fields.Boolean(string="Wednesday", default=True)
    open_thu = fields.Boolean(string="Thursday", default=True)
    open_fri = fields.Boolean(string="Friday", default=True)
    open_sat = fields.Boolean(string="Saturday", default=True)
    open_sun = fields.Boolean(string="Sunday", default=True)
    location_id = fields.Many2one("stock.location", string="Stock Taken From", check_company=True,
                                  domain="[('usage', '=', 'internal'), ('company_id', '=', company_id)]",
                                  help="Products sold and chemicals used leave this location.")

    # House rules
    express_percent = fields.Float(string="Express Surcharge (%)", default=50.0)
    express_days = fields.Integer(string="Express Ready After (days)", default=1)
    discount_limit = fields.Float(string="Discount the Counter May Give (%)", default=10.0)
    fee_tax_ids = fields.Many2many("account.tax", "laundry_branch_fee_tax_rel", string="Taxes on Fees", check_company=True,
                                   domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]", help="For delivery, storage and other fees.")
    delivery_fee = fields.Monetary(string="Pickup and Delivery Fee")
    free_delivery_from = fields.Monetary(string="Free From an Order Of", help="0: the fee is always charged.")
    cashback_percent = fields.Float(string="Credit Back on Each Order (%)", help="Given as extra credit on what the customer really paid for services and products.")
    cashback_days = fields.Integer(string="Credit Back Valid For (days)", default=90)
    pay_rework = fields.Boolean(string="Pay Work Again After a Rewash")
    claim_times = fields.Float(string="Claim Limit (times the cleaning price)", default=10.0, help="The highest amount for a lost or damaged piece, as printed on the receipt.")
    wait_days = fields.Integer(string="Remind When Waiting For (days)", default=7)
    storage_free_days = fields.Integer(string="Storage Is Free For (days)", default=30)
    storage_fee = fields.Monetary(string="Storage Fee per Day", help="0: no storage fee.")
    terms = fields.Text(string="Text on the Receipt", help="For example your terms for claims and uncollected clothes.")
    ready_text = fields.Text(string="Ready Message", default=READY_TEXT, help="You can use {customer}, {order}, {shop}, {amount} and {date}.")
    remind_text = fields.Text(string="Reminder Message", default=REMIND_TEXT, help="You can use {customer}, {order}, {shop}, {amount} and {date}.")

    # Staff pay
    pay_journal_id = fields.Many2one("account.journal", string="Pay Journal", check_company=True, domain="[('type', '=', 'general'), ('company_id', '=', company_id)]")
    pay_account_id = fields.Many2one("account.account", string="Staff Cost Account", domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]")

    @api.constrains("open_from", "open_to", *OPEN)
    def _check_hours(self):
        for branch in self:
            if not 0 <= branch.open_from < branch.open_to <= 24:
                raise ValidationError(self.env._("%s must open before it closes.", branch.name))
            if not any(branch[day] for day in OPEN):
                raise ValidationError(self.env._("%s needs at least one open day.", branch.name))

    @api.constrains("discount_limit", "cashback_percent", "express_percent", "express_days", "delivery_fee", "claim_times", "wait_days", "storage_free_days", "storage_fee")
    def _check_rules(self):
        for branch in self:
            if any(not 0 <= value <= 100 for value in (branch.discount_limit, branch.cashback_percent)) or min(
                    branch.express_percent, branch.express_days, branch.delivery_fee, branch.claim_times, branch.wait_days, branch.storage_free_days, branch.storage_fee) < 0:
                raise ValidationError(self.env._("Percentages go from 0 to 100, and days and amounts can't be negative."))

    @api.constrains("plant_id")
    def _check_plant(self):
        for branch in self:
            if branch.plant_id == branch:
                raise ValidationError(self.env._("%s can't send to itself.", branch.name))

    # ------------------------------------------------------------------ set-up
    @api.model
    def _setup_all(self):
        """Every company starts with one shop and the usual stages, so the first screen works right after installing."""
        for company in self.env["res.company"].sudo().search([]):
            self._get(company)
            self.env["laundry.stage"]._get(company)

    @api.model
    def _get(self, company=None):
        company = company or self.env.company
        branch = self.search([("company_id", "=", company.id)], limit=1)
        if not branch:
            tz = company.partner_id.tz or self.env.user.tz
            branch = self.sudo().create({"name": company.name, "company_id": company.id,
                                         "tz": tz if tz in pytz.all_timezones_set else "UTC"}).with_env(self.env)
        return branch

    def _stock_location(self):
        self.ensure_one()
        location = self.sudo().location_id or self.env["stock.warehouse"].sudo().search([("company_id", "=", self.company_id.id)], limit=1).lot_stock_id
        if not location:
            raise UserError(self.env._("Choose the stock location of %s in Settings, Shops and Plants.", self.name))
        return location

    def _stock_out(self, items, origin, usage="customer", back=False):
        """Take sold products or used chemicals from stock. ``back`` returns them."""
        self.ensure_one()
        items = [(product, quantity) for product, quantity in items if compat.is_stocked(product) and quantity > 0]
        if not items:
            return self.env["stock.move"].sudo()
        source = self._stock_location()
        Location = self.env["stock.location"].sudo()
        company = [("company_id", "in", (self.company_id.id, False))]
        target = Location.search([("usage", "=", usage)] + company, limit=1) or Location.search([("usage", "=", "inventory")] + company, limit=1)
        if back:
            source, target = target, source
        Move = self.env["stock.move"].sudo().with_company(self.company_id)
        moves = Move
        for product, quantity in items:
            vals = {"product_id": product.id, "product_uom_qty": quantity, compat.move_uom_field(self.env): product.uom_id.id,
                    "location_id": source.id, "location_dest_id": target.id, "company_id": self.company_id.id, "origin": origin}
            if compat.has_field(self.env, "stock.move", "name"):
                vals["name"] = origin
            moves |= Move.create(vals)
        moves._action_confirm(merge=False)
        moves._action_assign()
        for move in moves:
            move.quantity = move.product_uom_qty
            move.picked = True
        moves._action_done()
        return moves

    # ------------------------------------------------------------------ time
    @api.model
    def _now(self):
        return fields.Datetime.now()

    def _today(self):
        return self._local(self._now()).date()

    def _zone(self):
        return pytz.timezone(self.tz or "UTC") if self else pytz.utc

    def _local(self, moment):
        """A stored UTC moment as the clock on the wall of the shop shows it."""
        return pytz.utc.localize(moment).astimezone(self._zone()).replace(tzinfo=None)

    def _utc(self, moment):
        zone = self._zone()
        return zone.normalize(zone.localize(moment)).astimezone(pytz.utc).replace(tzinfo=None)

    def _at(self, day, hour):
        """UTC moment of a time given as a number, such as 9.5 for 09:30, on a day at the shop."""
        return self._utc(datetime.combine(day, time()) + timedelta(minutes=int(round(hour * 60))))

    def _is_open(self, day):
        return bool(self[OPEN[day.weekday()]])

    def _promise(self, days, start=None):
        """An hour before closing, so many days after ``start``, on a day the shop is open."""
        self.ensure_one()
        day = self._local(start or self._now()).date() + timedelta(days=max(days, 0))
        for _i in range(7):
            if self._is_open(day):
                break
            day += timedelta(days=1)
        return self._at(day, max(self.open_to - 1, self.open_from))

    def _clock(self, moment):
        return self._local(moment).strftime("%H:%M") if moment else ""


class LaundryStage(models.Model):
    """The way of a piece through the plant. Work stages can be added, renamed and put in another order."""
    _name = "laundry.stage"
    _description = "Stage"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=50)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    kind = fields.Selection(STAGE_KINDS, string="Type", required=True, default="work",
                            help="Received is where pieces start and Delivered is where they end. An order is ready when all its pieces are packed or on a rack.")
    has_loads = fields.Boolean(string="Done in Machine Loads")
    fold = fields.Boolean(string="Folded on the Board", compute="_compute_fold", store=True)

    @api.depends("kind")
    def _compute_fold(self):
        for stage in self:
            stage.fold = stage.kind == "done"

    @api.constrains("kind", "active", "company_id")
    def _check_ends(self):
        for company in self.company_id:
            kinds = self.search([("company_id", "=", company.id)]).mapped("kind")
            if kinds.count("start") != 1 or kinds.count("done") != 1 or not set(kinds) & set(READY):
                raise ValidationError(self.env._("Keep one stage of type Received, one of type Delivered, and at least one of type Packed or On Rack."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_needed(self):
        if any(stage.kind in ("start", "done") for stage in self):
            raise UserError(self.env._("The first and the last stage can be renamed but not deleted."))

    @api.model
    def _get(self, company=None):
        company = company or self.env.company
        stages = self.search([("company_id", "=", company.id)])
        if not stages:
            names = (("Received", "start", False), ("Sorting", "work", False), ("Washing", "work", True), ("Dry Cleaning", "work", True), ("Spotting", "work", False),
                     ("Drying", "work", True), ("Ironing", "work", False), ("Quality Check", "check", False), ("Packed", "pack", False), ("On Rack", "rack", False),
                     ("Delivered", "done", False))
            stages = self.sudo().create([{"name": n, "kind": k, "has_loads": loads, "sequence": (i + 1) * 10, "company_id": company.id}
                                         for i, (n, k, loads) in enumerate(names)]).with_env(self.env)
        return stages

    @api.model
    def _kind(self, kind, company):
        return self._get(company).filtered(lambda s: s.kind == kind)[:1]


class LaundryRack(models.Model):
    _name = "laundry.rack"
    _description = "Rack"
    _order = "branch_id, name"
    _check_company_auto = True

    name = fields.Char(string="Number", required=True)
    active = fields.Boolean(default=True)
    branch_id = fields.Many2one("laundry.branch", required=True, ondelete="cascade", index=True, check_company=True, default=lambda self: self.env["laundry.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    piece_ids = fields.One2many("laundry.piece", "rack_id", string="Pieces")
    piece_count = fields.Integer(string="Tags Here", compute="_compute_piece_count")

    compat.sql_constraints(locals(), ("name_uniq", "unique(name, branch_id)", "This rack number already exists here."))

    @api.depends("piece_ids")
    def _compute_piece_count(self):
        for rack in self:
            rack.piece_count = len(rack.piece_ids)

    def _barcode(self):
        return code128.picture(self._code())

    def _code(self):
        return "RACK-%s" % self.id

    def action_print(self):
        return self.env.ref("scidecs_laundry.report_rack").report_action(self)
