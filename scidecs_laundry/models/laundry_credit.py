# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from . import compat

REASONS = [("topup", "Top-up"), ("plan", "Extra Credit"), ("transfer", "Transfer"), ("goodwill", "Given by Manager"), ("claim", "Claim"), ("cashback", "Credit Back")]


class LaundryTopupPlan(models.Model):
    """Pay 5,000 and get 6,000 to spend."""
    _name = "laundry.topup.plan"
    _description = "Top-up Plan"
    _order = "sequence, pay"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    pay = fields.Monetary(string="Customer Pays", required=True)
    bonus = fields.Monetary(string="Extra Credit")
    bonus_days = fields.Integer(string="Extra Credit Valid For (days)", default=180, help="0: never expires.")
    total = fields.Monetary(string="Customer Can Spend", compute="_compute_total")

    compat.sql_constraints(locals(), (
        "positive", "CHECK(pay > 0 AND bonus >= 0 AND bonus_days >= 0)", "The customer must pay something, and extra credit can't be negative."))

    @api.depends("pay", "bonus")
    def _compute_total(self):
        for plan in self:
            plan.total = plan.pay + plan.bonus


class LaundryCredit(models.Model):
    """An amount a customer can spend.

    Paid credit is money already received: a customer advance in accounting, which settles an invoice and never expires.
    Extra credit was given by the shop: it lowers a bill like a discount and may expire.
    """
    _name = "laundry.credit"
    _description = "Customer Credit"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Description", required=True, readonly=True)
    customer_id = fields.Many2one("laundry.customer", required=True, readonly=True, index=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="customer_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    kind = fields.Selection([("paid", "Paid"), ("bonus", "Extra")], required=True, readonly=True)
    reason = fields.Selection(REASONS, required=True, readonly=True)
    date = fields.Date(required=True, readonly=True)
    expiry = fields.Date(readonly=True)
    amount = fields.Monetary(required=True, readonly=True)
    use_ids = fields.One2many("laundry.credit.use", "credit_id", readonly=True)
    left = fields.Monetary(compute="_compute_left", store=True)
    state = fields.Selection([("open", "Available"), ("used", "Used"), ("expired", "Expired")], string="Status", compute="_compute_state",
                             search="_search_state")
    order_id = fields.Many2one("laundry.order", string="From Order", readonly=True, ondelete="set null", index="btree_not_null")
    staff_id = fields.Many2one("laundry.staff", string="Sold By", readonly=True)
    advance_ids = fields.Many2many("account.move.line", string="Advance in Accounting", readonly=True,
                                   groups="account.group_account_invoice")
    payment_id = fields.Many2one("account.payment", readonly=True, groups="account.group_account_invoice")

    compat.sql_constraints(locals(), (
        "amounts", "CHECK(amount >= 0 AND \"left\" >= 0)", "There is not enough credit left."))

    @api.depends("amount", "use_ids.amount")
    def _compute_left(self):
        for lot in self:
            lot.left = lot.currency_id.round(lot.amount - sum(lot.use_ids.mapped("amount")))

    @api.depends("left", "expiry")
    def _compute_state(self):
        today = compat.today(self)
        for lot in self:
            lot.state = "used" if lot.left <= 0 else "expired" if lot.expiry and lot.expiry < today else "open"

    @api.model
    def _search_state(self, operator, value):
        values = {value} if isinstance(value, (str, bool)) else set(value)
        today = compat.today(self)
        domains = {"used": [("left", "<=", 0)], "expired": ["&", ("left", ">", 0), ("expiry", "<", today)],
                   "open": ["&", ("left", ">", 0), "|", ("expiry", "=", False), ("expiry", ">=", today)]}
        fits = [d for key, d in domains.items() if (key in values) == (operator in ("=", "in"))]
        return ["|"] * (len(fits) - 1) + sum(fits, []) if fits else [("id", "=", 0)]

    @api.model
    def _give_bonus(self, customer, amount, reason, name, days=0, **extra):
        owner = customer
        branch = customer.branch_id or self.env["laundry.branch"].sudo()._get(customer.company_id)
        today = branch._today()
        amount = owner.currency_id.round(amount)
        if amount <= 0:
            return self.browse()
        return self.sudo().create(dict({
            "name": name, "customer_id": owner.id, "kind": "bonus", "reason": reason, "date": today, "amount": amount,
            "expiry": today + timedelta(days=days) if days else False}, **extra))

    @api.model
    def _topup(self, customer, amount, journal, plan=None, reason="topup", branch=None, reference="", **extra):
        """Take money now for services later."""
        compat.check_access(customer, "read")
        if not self.env.su and not self.env.user.has_group("scidecs_laundry.group_laundry_counter"):
            raise AccessError(self.env._("Only counter staff and managers can take payments."))
        branch = branch or customer.branch_id or self.env["laundry.branch"]._get(customer.company_id)
        label = plan.name if plan else dict(self._fields["reason"]._description_selection(self.env))[reason]
        partner = customer.sudo().partner_id
        payment = branch._pay(partner, amount, journal, " ".join(filter(None, [label, customer.name, reference])))
        lot = self.sudo().create(dict({
            "name": label, "customer_id": customer.id, "kind": "paid", "reason": reason, "date": branch._today(), "amount": amount,
            "payment_id": payment.id, "advance_ids": [(6, 0, payment._laundry_party_line().ids)]}, **extra))
        if plan and plan.bonus:
            self._give_bonus(customer, plan.bonus, "plan", self.env._("Extra credit: %s", plan.name), plan.bonus_days)
        customer.message_post(body=self.env._("%(label)s: %(amount)s received (%(journal)s).", label=label,
                                            amount=branch._money(amount), journal=journal.sudo().name))
        if lot.staff_id:
            self.env["laundry.commission"]._from_topup(lot, branch)
        return lot

    def _spend(self, amount, why, bill=None, customer=None):
        """Use up to ``amount`` from these lots in order. Returns [(lot, amount)]."""
        # Two people at the counter can't spend the same credit: the second one waits here and then sees what is left.
        if self:
            self.env.cr.execute("UPDATE laundry_credit SET write_date = write_date WHERE id IN %s", [tuple(self.ids)])
        used = []
        for lot in self.sudo():
            take = min(lot.left, amount)
            if lot.currency_id.compare_amounts(take, 0) <= 0:
                continue
            self.env["laundry.credit.use"].sudo().create({
                "credit_id": lot.id, "amount": take, "why": why, "order_id": bill.id if bill else False,
                "used_by_id": customer.id if customer else lot.customer_id.id})
            used.append((lot, take))
            amount = lot.currency_id.round(amount - take)
        if (self.currency_id[:1] or self.env.company.currency_id).compare_amounts(amount, 0) > 0:
            raise UserError(self.env._("There is not enough credit left."))
        return used

    def _advance_parts(self, amount):
        """The open advance lines of a paid lot that make up ``amount``: [(line, part)]."""
        self.ensure_one()
        parts = []
        for line in self.sudo().advance_ids.filtered(lambda l: not l.reconciled and l.amount_residual < 0).sorted("id"):
            part = min(-line.amount_residual, amount)
            if self.currency_id.compare_amounts(part, 0) > 0:
                parts.append((line, part))
                amount = self.currency_id.round(amount - part)
        if self.currency_id.compare_amounts(amount, 0) > 0:
            raise UserError(self.env._("The advance behind this credit was changed in accounting. Ask your accountant to check %s.",
                                       self.customer_id.name))
        return parts

    def _settle(self, invoice, amount, branch):
        """Pay exactly ``amount`` of an invoice from this lot's advance."""
        for line, part in self._advance_parts(amount):
            owed = invoice.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled)
            if self.currency_id.compare_amounts(part, -line.amount_residual) and self.currency_id.compare_amounts(
                    part, sum(owed.mapped("amount_residual"))):
                # Only part of the advance pays only part of the invoice: cut that part off first.
                line = branch._move_advance(line, line.partner_id, part, self.name)
                self.sudo().advance_ids |= line
            (line | owed).reconcile()

    def _refund(self, customer, amount, journal):
        """Give unused paid credit back as money."""
        branch = customer.branch_id or self.env["laundry.branch"]._get(customer.company_id)
        lots = customer.sudo()._open_lots().filtered(lambda l: l.kind == "paid")
        if customer.currency_id.compare_amounts(amount, sum(lots.mapped("left"))) > 0:
            raise UserError(self.env._("Only paid credit can be given back, and there is not that much of it."))
        used = lots._spend(amount, "refund", customer=customer)
        payment = branch._pay(customer.sudo().partner_id, amount, journal, self.env._("Credit given back %s", customer.name), inbound=False)
        out = payment._laundry_party_line()
        for lot, take in used:
            for line, _part in lot._advance_parts(take):
                (line | out).reconcile()
        customer.message_post(body=self.env._("%s of credit given back.", branch._money(amount)))
        return payment

    def _transfer(self, customer, target, amount):
        """Give paid credit to someone else."""
        if customer == target or customer.company_id != target.company_id:
            raise UserError(self.env._("Choose another customer of the same company."))
        branch = customer.branch_id or self.env["laundry.branch"]._get(customer.company_id)
        lots = customer.sudo()._open_lots().filtered(lambda l: l.kind == "paid")
        memo = self.env._("Credit from %(giver)s to %(receiver)s", giver=customer.name, receiver=target.name)
        new = self.browse()
        for lot, take in lots._spend(amount, "transfer", customer=customer):
            lines = self.env["account.move.line"].sudo()
            for line, part in lot._advance_parts(take):
                lines |= branch._move_advance(line, target.sudo().partner_id, part, memo)
            new |= self.sudo().create({"name": memo, "customer_id": target.id, "kind": "paid", "reason": "transfer",
                                       "date": branch._today(), "amount": take, "advance_ids": [(6, 0, lines.ids)]})
        for who in (customer, target):
            who.message_post(body="%s: %s" % (memo, branch._money(amount)))
        return new


class LaundryCreditUse(models.Model):
    _name = "laundry.credit.use"
    _description = "Use of Credit"
    _order = "id desc"

    credit_id = fields.Many2one("laundry.credit", required=True, readonly=True, ondelete="cascade", index=True)
    customer_id = fields.Many2one(related="credit_id.customer_id", store=True, index=True)
    company_id = fields.Many2one(related="credit_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="credit_id.currency_id")
    kind = fields.Selection(related="credit_id.kind")
    amount = fields.Monetary(required=True, readonly=True)
    why = fields.Selection([("bill", "Order"), ("refund", "Given Back"), ("transfer", "Given to Someone Else"),
                            ("removed", "Removed")], required=True, readonly=True)
    order_id = fields.Many2one("laundry.order", readonly=True, index="btree_not_null", ondelete="restrict")
    used_by_id = fields.Many2one("laundry.customer", string="Used By", readonly=True)
