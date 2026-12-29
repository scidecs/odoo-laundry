# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

DAY_FIELDS = ("on_mon", "on_tue", "on_wed", "on_thu", "on_fri", "on_sat", "on_sun")


class LaundryOffer(models.Model):
    """A price reduction with its conditions. Offers without a code apply by themselves; the best one wins."""
    _name = "laundry.offer"
    _description = "Offer"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    code = fields.Char(help="Leave empty to apply the offer to every order that fits.", tracking=True)
    kind = fields.Selection([("percent", "Percentage Off"), ("amount", "Amount Off the Order"), ("price", "Fixed Price for Each"), ("buy_get", "Buy Some, Get Some Free")],
                            string="Offer", required=True, default="percent", tracking=True)
    value = fields.Float(string="Value", tracking=True, help="Percentage, amount or price, depending on the offer.")
    buy_qty = fields.Integer(string="Buy", default=4)
    get_qty = fields.Integer(string="Get Free", default=1)
    scope = fields.Selection([("services", "Garments"), ("products", "Products"), ("packages", "Packages"), ("plans", "Member Plans"), ("all", "Everything")],
                             string="Applies To", required=True, default="services")
    service_ids = fields.Many2many("laundry.service", string="Only These Services", check_company=True)
    category_ids = fields.Many2many("laundry.garment.category", string="Only These Categories", check_company=True)
    garment_ids = fields.Many2many("laundry.garment", string="Only These Garments", check_company=True)

    # When
    date_from = fields.Date(string="From")
    date_to = fields.Date(string="Until")
    hour_from = fields.Float(string="Between")
    hour_to = fields.Float(string="And", default=24.0)
    on_mon = fields.Boolean(string="Monday", default=True)
    on_tue = fields.Boolean(string="Tuesday", default=True)
    on_wed = fields.Boolean(string="Wednesday", default=True)
    on_thu = fields.Boolean(string="Thursday", default=True)
    on_fri = fields.Boolean(string="Friday", default=True)
    on_sat = fields.Boolean(string="Saturday", default=True)
    on_sun = fields.Boolean(string="Sunday", default=True)
    branch_ids = fields.Many2many("laundry.branch", string="Only at These Shops", check_company=True)

    # Who
    who = fields.Selection([("all", "Everyone"), ("first", "First Order"), ("lapsed", "Not Seen for a While"), ("member", "Customers With a Member Plan")], required=True, default="all")
    lapsed_days = fields.Integer(string="Not Seen For (days)", default=60)
    min_amount = fields.Monetary(string="Order of At Least")
    min_pieces = fields.Integer(string="Pieces, At Least")
    limit_total = fields.Integer(string="Uses in Total", help="0: no limit.")
    limit_member = fields.Integer(string="Uses per Customer", help="0: no limit.")
    with_member = fields.Boolean(string="Adds to the Member Discount",
                                 help="Off: the customer gets whichever is better, the offer or the member discount.")
    used_count = fields.Integer(string="Used", compute="_compute_used_count")

    @api.constrains("kind", "value", "buy_qty", "get_qty", "date_from", "date_to", "hour_from", "hour_to", "code")
    def _check_offer(self):
        for offer in self:
            if offer.value < 0 or (offer.kind == "percent" and offer.value > 100):
                raise ValidationError(self.env._("Check the value of %s.", offer.name))
            if offer.kind == "buy_get" and (offer.buy_qty < 1 or offer.get_qty < 1):
                raise ValidationError(self.env._("Buy and Get Free must be at least 1."))
            if offer.date_from and offer.date_to and offer.date_from > offer.date_to:
                raise ValidationError(self.env._("%s ends before it starts.", offer.name))
            if not 0 <= offer.hour_from < offer.hour_to <= 24:
                raise ValidationError(self.env._("The hours of %s are not right.", offer.name))
            if offer.code and offer._with_code(offer.code, offer.company_id) - offer:
                raise ValidationError(self.env._("Another offer already uses this code."))

    def _compute_used_count(self):
        for offer in self:
            offer.used_count = self.env["laundry.order"].sudo().search_count([("offer_id", "=", offer.id), ("bill_state", "=", "done")])

    # ------------------------------------------------------------------ does it fit this bill?
    def _why_not(self, bill):
        """Reason in words when the offer can't be used on a bill, or False."""
        self.ensure_one()
        branch, customer = bill.branch_id, bill.customer_id
        local = branch._local(bill.received_at or fields.Datetime.now())
        day, hour = local.date(), local.hour + local.minute / 60.0
        if self.branch_ids and branch not in self.branch_ids:
            return self.env._("not at this shop")
        if (self.date_from and day < self.date_from) or (self.date_to and day > self.date_to):
            return self.env._("not on this date")
        if not self[DAY_FIELDS[day.weekday()]] or not self.hour_from <= hour < self.hour_to:
            return self.env._("not at this day or time")
        if self.min_amount and sum(l._open_qty() * l.price_unit for l in bill._priced_lines()) < self.min_amount:
            return self.env._("the order is too small")
        if self.min_pieces and sum(l.pieces for l in bill.line_ids if l.kind == "service") < self.min_pieces:
            return self.env._("not enough pieces")
        if self.who != "all" and not customer:
            return self.env._("choose the customer first")
        person = customer.sudo()._origin
        done = self.env["laundry.order"].sudo().search([("customer_id", "=", person.id), ("state", "not in", ("draft", "cancelled"))]) if person else self.env["laundry.order"]
        done -= bill._origin
        if self.who == "first" and done:
            return self.env._("only for the first order")
        if self.who == "lapsed":
            last = max(done.mapped("received_at"), default=False)
            if not last or branch._local(last).date() + timedelta(days=self.lapsed_days) > day:
                return self.env._("the customer was here recently")
        if self.who == "member" and not person._membership(day):
            return self.env._("only with a member plan")
        if self.limit_member and len(done.filtered(lambda b: b.offer_id == self._origin)) >= self.limit_member:
            return self.env._("already used by this customer")
        if self.limit_total and self.env["laundry.order"].sudo().search_count([
                ("offer_id", "=", self._origin.id), ("bill_state", "=", "done"), ("id", "!=", bill._origin.id or 0)]) >= self.limit_total:
            return self.env._("used up")
        return False

    def _covers(self, line):
        if line.kind == "service":
            if self.scope not in ("all", "services"):
                return False
            garment = line.garment_id
            return (not self.service_ids or line.service_id in self.service_ids) and (
                not (self.garment_ids or self.category_ids) or garment in self.garment_ids or garment.category_id in self.category_ids)
        return self.scope == "all" or {"product": "products", "package": "packages", "plan": "plans"}.get(line.kind) == self.scope

    def _amounts(self, lines, rest):
        """What the offer takes off each line. ``rest`` is what each line still costs, before tax settings."""
        self.ensure_one()
        lines = [line for line in lines if self._covers(line) and rest[line] > 0]
        off = {}
        if self.kind == "percent":
            off = {line: rest[line] * self.value / 100.0 for line in lines}
        elif self.kind == "amount":
            total = sum(rest[line] for line in lines)
            cut = min(self.value, total)
            off = {line: cut * rest[line] / total for line in lines} if total else {}
        elif self.kind == "price":
            off = {line: max(rest[line] - self.value * line._open_qty(), 0.0) for line in lines}
        elif self.kind == "buy_get":
            # The cheapest ones are free: list every unit from dear to cheap.
            units = sorted(((rest[line] / line._open_qty(), i) for i, line in enumerate(lines) if line.kind != "service" or line.unit == "piece" for _n in range(int(line._open_qty()))), reverse=True)
            free = len(units) // (self.buy_qty + self.get_qty) * self.get_qty
            for price, i in (units[-free:] if free else []):
                off[lines[i]] = off.get(lines[i], 0.0) + price
        return off

    @api.model
    def _with_code(self, code, company):
        code = (code or "").strip().lower()
        return self.search([("code", "!=", False), ("company_id", "=", company.id)]).filtered(
            lambda o: o.code.strip().lower() == code)

    @api.model
    def _find_code(self, code, company):
        offer = self._with_code(code, company)[:1]
        if not offer:
            raise UserError(self.env._("No offer has the code %s.", code))
        return offer
