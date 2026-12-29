# -*- coding: utf-8 -*-
import calendar
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

from . import compat

EARNED = [("work", "Work on Pieces"), ("delivery", "Pickups and Deliveries"), ("service", "Orders Taken"), ("product", "Products"), ("package", "Packages"), ("plan", "Member Plans"),
          ("topup", "Top-ups")]


class LaundryPayPlan(models.Model):
    """How someone is paid. One plan can serve many people; the salary is set per person."""
    _name = "laundry.pay.plan"
    _description = "Pay Plan"
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    terms = fields.Selection([("salary", "Fixed Salary"), ("both", "Salary and Work Done"), ("work", "Work Done Only")], required=True, default="both")
    minimum = fields.Monetary(string="At Least per Month", help="If salary and work together are lower, the difference is added.")
    rule_ids = fields.One2many("laundry.pay.rule", "plan_id", string="Rates", copy=True, help="For work on pieces, a line with a garment category counts before one without.")
    staff_ids = fields.One2many("laundry.staff", "plan_id", string="People")

    compat.sql_constraints(locals(), ("minimum_ok", "CHECK(minimum >= 0)", "Amounts can't be negative."))

    def _rate(self, kind, stage=None, category=None):
        """The rate that fits best, or an empty one."""
        self.ensure_one()
        rules = self.rule_ids.filtered(lambda r: r.applies == kind) if self.terms != "salary" else self.rule_ids.browse()
        if kind == "work":
            rules = rules.filtered(lambda r: stage in r.stage_ids and (not r.category_ids or category in r.category_ids)).sorted(lambda r: (not r.category_ids, r.sequence, r.id))
        return rules[:1]


class LaundryPayRule(models.Model):
    _name = "laundry.pay.rule"
    _description = "Rate"
    _order = "sequence, id"

    plan_id = fields.Many2one("laundry.pay.plan", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    sequence = fields.Integer(default=10)
    applies = fields.Selection(EARNED, string="For", required=True, default="work")
    stage_ids = fields.Many2many("laundry.stage", string="Stages", domain="[('kind', 'in', ('work', 'check', 'pack')), ('company_id', '=', company_id)]")
    category_ids = fields.Many2many("laundry.garment.category", string="Only These Categories", domain="[('company_id', '=', company_id)]")
    pay = fields.Selection([("each", "Amount for Each"), ("kg", "Amount for Each kg"), ("percent", "Percent of the Price")], string="Paid As", required=True, default="each")
    value = fields.Float(string="Rate", required=True, digits=(16, 4))

    @api.constrains("applies", "stage_ids", "pay", "value")
    def _check_rule(self):
        for rule in self:
            if rule.value < 0 or (rule.pay == "percent" and rule.value > 100):
                raise ValidationError(self.env._("Check the rates."))
            if rule.applies == "work" and not rule.stage_ids:
                raise ValidationError(self.env._("Choose the stages the rate is for."))
            if rule.pay == "kg" and rule.applies != "work" or rule.pay == "percent" and rule.applies == "delivery":
                raise ValidationError(self.env._("Pay work by piece, kilogram or percent, stops by amount, and sales by amount or percent."))


class LaundryCommission(models.Model):
    """One earning of one person: a piece ironed, a delivery made, something sold."""
    _name = "laundry.commission"
    _description = "Earning"
    _order = "date desc, id desc"
    _check_company_auto = True

    staff_id = fields.Many2one("laundry.staff", required=True, readonly=True, index=True, ondelete="restrict", check_company=True)
    user_id = fields.Many2one(related="staff_id.user_id", store=True, index=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one("laundry.branch", string="Place", readonly=True)
    date = fields.Date(required=True, readonly=True, index=True)
    kind = fields.Selection(EARNED, string="Type", required=True, readonly=True)
    name = fields.Char(string="For", readonly=True)
    order_id = fields.Many2one("laundry.order", readonly=True, index=True, ondelete="restrict")
    piece_id = fields.Many2one("laundry.piece", string="Tag", readonly=True, index=True, ondelete="set null")
    stage_id = fields.Many2one("laundry.stage", readonly=True, ondelete="restrict")
    stop_id = fields.Many2one("laundry.stop", readonly=True, ondelete="set null")
    credit_id = fields.Many2one("laundry.credit", readonly=True, ondelete="cascade")
    quantity = fields.Float(readonly=True, digits=(16, 3))
    base = fields.Monetary(string="Sales Before Tax", readonly=True)
    rate = fields.Char(readonly=True)
    amount = fields.Float(string="Earned", readonly=True, digits=(16, 4), help="Kept exact. Only the lines of the pay statement are rounded.")
    statement_id = fields.Many2one("laundry.pay.statement", readonly=True, index=True, ondelete="set null")

    def _put(self, staff, kind, rule, branch, quantity=1.0, base=0.0, **vals):
        if not rule:
            return self.browse()
        amount = base * rule.value / 100.0 if rule.pay == "percent" else quantity * rule.value
        if not amount:
            return self.browse()
        rate = "%g%%" % rule.value if rule.pay == "percent" else "%s %g%s" % (staff.currency_id.symbol, rule.value, " / kg" if rule.pay == "kg" else "")
        return self.sudo().create(dict(vals, staff_id=staff.id, kind=kind, branch_id=branch.id, date=branch._today(), quantity=quantity, base=base, rate=rate, amount=amount))

    @api.model
    def _from_work(self, piece, stage, staff):
        """Paid once per piece and stage, also when it has to be done again, unless the shop pays rework."""
        plan = staff.sudo().plan_id
        rule = plan._rate("work", stage, piece.garment_id.category_id) if plan else False
        if not rule or (not piece.branch_id.pay_rework and self.sudo().search_count([("piece_id", "=", piece.id), ("stage_id", "=", stage.id)])):
            return
        line = piece.line_id
        self._put(staff, "work", rule, piece.branch_id, quantity=piece.weight if rule.pay == "kg" else piece.count, base=line.price_unit * line.quantity * piece.count / (sum(line.piece_ids.mapped("count")) or 1)
                  if rule.pay == "percent" else 0.0, name="%s, %s" % (stage.name, piece._what()), piece_id=piece.id, stage_id=stage.id, order_id=piece.order_id.id)

    @api.model
    def _copy_work(self, piece, new):
        """A tag was split: note that the work on the new one was already paid."""
        for rec in self.sudo().search([("piece_id", "=", piece.id)]):
            rec.copy({"piece_id": new.id, "amount": 0, "quantity": 0, "base": 0, "rate": "", "statement_id": False, "name": self.env._("%(what)s, paid with %(tag)s", what=rec.name, tag=piece.name)})

    @api.model
    def _from_stop(self, stop):
        staff = stop.sudo().staff_id
        rule = staff.plan_id._rate("delivery") if staff.plan_id else False
        self._put(staff, "delivery", rule, stop.branch_id, name=stop.name, stop_id=stop.id, order_id=stop.sudo().order_id.id)

    @api.model
    def _from_order(self, order):
        """What the person who took the order earns, once it is invoiced."""
        staff = order.staff_id.sudo()
        if not staff.plan_id:
            return
        for line in order.line_ids.filtered(lambda l: l.kind != "fee"):
            self._put(staff, line.kind, staff.plan_id._rate(line.kind), order.branch_id, quantity=line.pieces if line.kind == "service" else line.quantity, base=line.price_subtotal,
                      name=line.name, order_id=order.id)

    @api.model
    def _from_topup(self, credit, branch):
        staff = credit.staff_id.sudo()
        if staff.plan_id:
            self._put(staff, "topup", staff.plan_id._rate("topup"), branch, base=credit.amount, name=credit.name, credit_id=credit.id)

    def _take_back(self):
        """Undo earnings of a bill that was opened again. What was already paid out is taken off the next statement."""
        for rec in self.sudo():
            if rec.statement_id.state in ("confirmed", "paid"):
                rec.copy({"base": -rec.base, "amount": -rec.amount, "statement_id": False, "order_id": False, "date": rec.branch_id._today(), "name": self.env._("Taken back: %s", rec.name)})
                rec.order_id = False
            else:
                rec.unlink()


class LaundryStatement(models.Model):
    """What someone earned in a period: salary, work done and sales, less advances."""
    _name = "laundry.pay.statement"
    _description = "Pay Statement"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, staff_id"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    staff_id = fields.Many2one("laundry.staff", string="Person", required=True, check_company=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one("laundry.branch", string="Shop", compute="_compute_branch_id", store=True, readonly=False, check_company=True)
    date_from = fields.Date(string="From", required=True, default=lambda self: compat.today(self) + relativedelta(months=-1, day=1))
    date_to = fields.Date(string="To", required=True, default=lambda self: compat.today(self) + relativedelta(months=-1, day=31))
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed"), ("paid", "Paid")], string="Status", default="draft", required=True, readonly=True, copy=False, tracking=True)
    line_ids = fields.One2many("laundry.pay.statement.line", "statement_id", string="Earnings", copy=False)
    commission_ids = fields.One2many("laundry.commission", "statement_id", string="Work and Sales", readonly=True)
    advance_ids = fields.One2many("laundry.advance", "statement_id", string="Advances", readonly=True)
    earned = fields.Monetary(compute="_compute_totals", store=True, tracking=True)
    advances = fields.Monetary(string="Already Paid as Advance", compute="_compute_totals", store=True)
    to_pay = fields.Monetary(compute="_compute_totals", store=True)
    move_id = fields.Many2one("account.move", string="Journal Entry", readonly=True, copy=False)
    payment_id = fields.Many2one("account.payment", readonly=True, copy=False)

    @api.depends("staff_id", "date_from", "date_to")
    def _compute_name(self):
        for rec in self:
            start, end = rec.date_from, rec.date_to
            if not start or not end:
                period = ""
            elif start.day == 1 and end == start + relativedelta(day=31):
                period = format_date(self.env, start, date_format="MMMM yyyy")
            else:
                period = "%s - %s" % (format_date(self.env, start), format_date(self.env, end))
            rec.name = ", ".join(filter(None, [rec.staff_id.name, period]))

    @api.depends("staff_id")
    def _compute_branch_id(self):
        for rec in self:
            rec.branch_id = rec.staff_id.branch_ids[:1]

    @api.depends("line_ids.amount", "advance_ids.amount")
    def _compute_totals(self):
        for rec in self:
            rec.earned = sum(rec.line_ids.mapped("amount"))
            rec.advances = sum(rec.advance_ids.mapped("amount"))
            rec.to_pay = rec.earned - rec.advances

    @api.constrains("staff_id", "date_from", "date_to")
    def _check_period(self):
        for rec in self:
            if rec.date_from > rec.date_to:
                raise ValidationError(self.env._("The period ends before it starts."))
            if self.search_count([("id", "!=", rec.id), ("staff_id", "=", rec.staff_id.id), ("date_from", "<=", rec.date_to), ("date_to", ">=", rec.date_from)]):
                raise ValidationError(self.env._("%s already has a statement for part of this period.", rec.staff_id.name))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        if any(rec.state != "draft" for rec in self):
            raise UserError(self.env._("Set the statement back to draft first."))

    def write(self, vals):
        if {"staff_id", "date_from", "date_to", "branch_id"} & set(vals) and any(rec.state != "draft" for rec in self):
            raise UserError(self.env._("Set the statement back to draft first."))
        return super().write(vals)

    def _months(self):
        """Months worked in the period, part months by days, from joining to leaving."""
        start = max(self.date_from, self.staff_id.date_joined or self.date_from)
        end = min(self.date_to, self.staff_id.date_left or self.date_to)
        months = 0.0
        while start <= end:
            days = calendar.monthrange(start.year, start.month)[1]
            stop = min(end, start.replace(day=days))
            months += ((stop - start).days + 1) / days
            start = stop + timedelta(days=1)
        return months

    def _detail(self):
        """The earnings for the printed statement, the same work of one day on one line."""
        self.ensure_one()
        rows = {}
        for rec in self.sudo().commission_ids.filtered("amount").sorted(lambda c: (c.date, c.id)):
            what = "%s, %s" % (rec.stage_id.name, rec.piece_id.garment_id.name) if rec.stage_id and rec.piece_id and rec.amount > 0 else rec.name
            row = rows.setdefault((rec.date, what, rec.rate), {"date": rec.date, "what": what, "rate": rec.rate, "quantity": 0.0, "amount": 0.0})
            row["quantity"] += rec.quantity
            row["amount"] += rec.amount
        return [dict(row, quantity="%g" % round(row["quantity"], 3)) for row in rows.values()]

    def action_calculate(self):
        """Work out every automatic line again. Lines added by hand stay."""
        for rec in self:
            if rec.state != "draft":
                raise UserError(self.env._("Set the statement back to draft first."))
            staff, plan = rec.staff_id, rec.staff_id.plan_id
            if not plan:
                raise UserError(self.env._("Give %s a pay plan first.", staff.name))
            rec.line_ids.filtered(lambda l: not l.by_hand).unlink()
            rec.commission_ids.sudo().write({"statement_id": False})
            rec.advance_ids.sudo().write({"statement_id": False})
            # Older earnings that no statement took yet come along, for example what was taken back after a refund.
            entries = self.env["laundry.commission"].search([("staff_id", "=", staff.id), ("statement_id", "=", False), ("date", "<=", rec.date_to)])
            entries.sudo().write({"statement_id": rec.id})
            self.env["laundry.advance"].search([("staff_id", "=", staff.id), ("statement_id", "=", False), ("date", "<=", rec.date_to)]).sudo().write({"statement_id": rec.id})
            months, lines = rec._months(), []

            def add(kind, name, amount):
                amount = rec.currency_id.round(amount)
                if amount:
                    lines.append({"statement_id": rec.id, "kind": kind, "name": name, "amount": amount, "sequence": len(lines) + 1})
                return amount

            regular = 0.0
            if plan.terms in ("salary", "both"):
                regular += add("salary", self.env._("Salary") if months == 1 else self.env._("Salary for %s months", "%g" % round(months, 2)), staff.salary * months)
            for kind, label in self.env["laundry.commission"]._fields["kind"]._description_selection(self.env):
                regular += add("work", label, sum(entries.filtered(lambda e: e.kind == kind).mapped("amount")))
            if plan.minimum:
                add("minimum", self.env._("Up to the guaranteed minimum"), max(plan.minimum * months - regular, 0.0))
            self.env["laundry.pay.statement.line"].create(lines)

    def action_confirm(self):
        """Book the earnings as an amount owed to the person."""
        for rec in self:
            if rec.state != "draft" or not rec.line_ids:
                raise UserError(self.env._("Calculate the statement first."))
            branch = rec.branch_id
            if not rec.currency_id.is_zero(rec.earned):
                account = branch.sudo().pay_account_id
                if not account:
                    raise UserError(self.env._("Choose the staff cost account of %s in Settings, Shops and Plants.", branch.name))
                partner = staff_partner = rec.staff_id._pay_partner()
                payable = staff_partner.with_company(rec.company_id).property_account_payable_id
                cost, owed = (rec.earned, 0.0) if rec.earned > 0 else (0.0, -rec.earned)
                move = self.env["account.move"].sudo().with_company(rec.company_id).create({
                    "move_type": "entry", "journal_id": branch._general_journal().id, "date": rec.date_to, "ref": rec.name, "line_ids": [
                        (0, 0, {"name": rec.name, "account_id": account.id, "partner_id": partner.id, "debit": cost, "credit": owed}),
                        (0, 0, {"name": rec.name, "account_id": payable.id, "partner_id": partner.id, "debit": owed, "credit": cost})]})
                move.action_post()
                rec.move_id = move
                rec._match(rec.advance_ids.sudo().payment_id)
            rec.state = "confirmed"

    def _match(self, payments):
        lines = (self.sudo().move_id.line_ids | payments._laundry_party_line()).filtered(
            lambda l: l.account_id.account_type == "liability_payable" and not l.reconciled)
        for account in lines.account_id:
            todo = lines.filtered(lambda l: l.account_id == account)
            if any(l.balance > 0 for l in todo) and any(l.balance < 0 for l in todo):
                todo.reconcile()

    def action_pay(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Pay"), "res_model": "laundry.staff.payment", "view_mode": "form", "target": "new",
                "context": {"default_statement_id": self.id}}

    def _pay(self, journal):
        self.ensure_one()
        if self.state != "confirmed":
            raise UserError(self.env._("Confirm the statement first."))
        if self.currency_id.compare_amounts(self.to_pay, 0) > 0:
            payment = self.branch_id._pay(self.staff_id._pay_partner(), self.to_pay, journal, self.name, inbound=False, supplier=True)
            self.payment_id = payment
            self._match(payment | self.advance_ids.sudo().payment_id)
        self.state = "paid"

    def action_draft(self):
        for rec in self:
            if rec.state != "confirmed":
                raise UserError(self.env._("Only a confirmed statement that is not paid can go back to draft."))
            if rec.move_id:
                move = rec.sudo().move_id
                move.line_ids.remove_move_reconcile()
                move.button_draft()
                move.button_cancel()
                rec.move_id = False
            rec.state = "draft"

    def action_print(self):
        return self.env.ref("scidecs_laundry.report_statement").report_action(self)


class LaundryStatementLine(models.Model):
    _name = "laundry.pay.statement.line"
    _description = "Pay Statement Line"
    _order = "statement_id, sequence, id"

    statement_id = fields.Many2one("laundry.pay.statement", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="statement_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    sequence = fields.Integer(default=100)
    kind = fields.Selection([("salary", "Salary"), ("work", "Work and Sales"), ("minimum", "Minimum"), ("other", "Other")], default="other", required=True, readonly=True)
    name = fields.Char(required=True)
    amount = fields.Monetary(required=True, help="Below zero for a deduction.")
    by_hand = fields.Boolean(compute="_compute_by_hand")

    @api.depends("kind")
    def _compute_by_hand(self):
        for line in self:
            line.by_hand = line.kind == "other"

    @api.constrains("amount", "name")
    def _check_draft(self):
        if any(line.statement_id.state != "draft" for line in self):
            raise UserError(self.env._("Set the statement back to draft first."))


class LaundryAdvance(models.Model):
    _name = "laundry.advance"
    _description = "Salary Advance"
    _order = "date desc, id desc"
    _check_company_auto = True

    staff_id = fields.Many2one("laundry.staff", string="Person", required=True, readonly=True, check_company=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, readonly=True)
    amount = fields.Monetary(required=True, readonly=True)
    note = fields.Char()
    payment_id = fields.Many2one("account.payment", readonly=True, ondelete="restrict")
    statement_id = fields.Many2one("laundry.pay.statement", readonly=True, ondelete="set null")

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(self.env._("The money was already paid. Correct it in accounting."))
