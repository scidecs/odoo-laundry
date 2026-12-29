# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

MONEY = "[('type', 'in', ('cash', 'bank', 'credit')), ('company_id', '=', company_id)]"


class LaundryJournalMixin(models.AbstractModel):
    _name = "laundry.journal.mixin"
    _description = "Choose How It Was Paid"

    @api.model
    def _first_journal(self, company):
        return self.env["account.journal"].search([("type", "in", ("cash", "bank", "credit")), ("company_id", "=", company.id)],
                                                  order="type desc, sequence, id", limit=1)


class LaundryPayment(models.TransientModel):
    """Take one or several payments for an order or a monthly invoice, or give money back."""
    _name = "laundry.payment"
    _description = "Order Payment"
    _inherit = ["laundry.journal.mixin"]

    order_id = fields.Many2one("laundry.order", readonly=True)
    monthly_id = fields.Many2one("laundry.monthly", string="Monthly Invoice", readonly=True)
    company_id = fields.Many2one("res.company", compute="_compute_bill")
    currency_id = fields.Many2one(related="company_id.currency_id")
    balance = fields.Monetary(string="To Pay", compute="_compute_bill")
    refund = fields.Boolean(compute="_compute_bill")
    line_ids = fields.One2many("laundry.payment.line", "wizard_id", string="Payments")
    left = fields.Monetary(string="Left to Pay", compute="_compute_left")

    def _bill(self):
        return self.order_id or self.monthly_id

    @api.model
    def default_get(self, names):
        res = super().default_get(names)
        bill = self.env["laundry.order"].browse(res.get("order_id")) or self.env["laundry.monthly"].browse(res.get("monthly_id"))
        if bill and "line_ids" in names and not bill.currency_id.is_zero(bill.balance):
            res["line_ids"] = [(0, 0, {"journal_id": self._first_journal(bill.company_id).id, "amount": abs(bill.balance)})]
        return res

    @api.depends("order_id", "monthly_id")
    def _compute_bill(self):
        for rec in self:
            bill = rec._bill()
            rec.company_id = bill.company_id or self.env.company
            rec.balance = bill.balance if bill else 0.0
            rec.refund = rec.balance < 0

    @api.depends("line_ids.amount", "balance")
    def _compute_left(self):
        for rec in self:
            rec.left = abs(rec.balance) - sum(rec.line_ids.mapped("amount"))

    def action_pay(self):
        self.ensure_one()
        inbound = not self.refund
        for line in self.line_ids.filtered("amount"):
            self._bill()._register_payment(line.amount, line.journal_id, inbound=inbound, reference=line.reference or "")
        return {"type": "ir.actions.act_window_close"}


class LaundryPaymentLine(models.TransientModel):
    _name = "laundry.payment.line"
    _description = "Payment"
    _inherit = ["laundry.journal.mixin"]

    wizard_id = fields.Many2one("laundry.payment", required=True, ondelete="cascade")
    company_id = fields.Many2one("res.company", related="wizard_id.company_id")
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    journal_id = fields.Many2one("account.journal", string="Paid By", required=True, domain=MONEY)
    amount = fields.Monetary(required=True)
    reference = fields.Char(help="For example the number of the card slip.")


class LaundryTopup(models.TransientModel):
    _name = "laundry.topup"
    _description = "Add Credit"
    _inherit = ["laundry.journal.mixin"]

    customer_id = fields.Many2one("laundry.customer", required=True)
    company_id = fields.Many2one(related="customer_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    plan_id = fields.Many2one("laundry.topup.plan", string="Top-up Plan", domain="[('company_id', '=', company_id)]")
    amount = fields.Monetary(string="Customer Pays", compute="_compute_amount", store=True, readonly=False)
    bonus = fields.Monetary(related="plan_id.bonus")
    journal_id = fields.Many2one("account.journal", string="Paid By", required=True, domain=MONEY,
                                 compute="_compute_journal_id", store=True, readonly=False, precompute=True)
    staff_id = fields.Many2one("laundry.staff", string="Sold By", domain="[('company_id', '=', company_id)]")
    reference = fields.Char()

    @api.depends("plan_id")
    def _compute_amount(self):
        for rec in self:
            rec.amount = rec.plan_id.pay or rec.amount

    @api.depends("customer_id")
    def _compute_journal_id(self):
        for rec in self:
            rec.journal_id = rec.journal_id or self._first_journal(rec.company_id or self.env.company)

    def action_topup(self):
        self.ensure_one()
        if self.plan_id and self.currency_id.compare_amounts(self.amount, self.plan_id.pay):
            raise UserError(self.env._("%s costs a fixed amount. Remove the plan to take another amount.", self.plan_id.name))
        self.env["laundry.credit"]._topup(self.customer_id, self.amount, self.journal_id, plan=self.plan_id, reference=self.reference or "", staff_id=self.staff_id.id)
        return {"type": "ir.actions.act_window_close"}


class LaundryCreditChange(models.TransientModel):
    """Give credit back, hand it to someone else, or give and remove extra credit."""
    _name = "laundry.credit.change"
    _description = "Change Credit"
    _inherit = ["laundry.journal.mixin"]

    customer_id = fields.Many2one("laundry.customer", required=True)
    company_id = fields.Many2one(related="customer_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    credit_paid = fields.Monetary(related="customer_id.credit_paid")
    credit_bonus = fields.Monetary(related="customer_id.credit_bonus")
    what = fields.Selection([("transfer", "Give paid credit to someone else"), ("refund", "Give paid credit back as money"),
                             ("bonus", "Give extra credit"), ("remove", "Remove extra credit")], string="Do This", required=True, default="transfer")
    amount = fields.Monetary(required=True)
    target_id = fields.Many2one("laundry.customer", string="To", domain="[('company_id', '=', company_id), ('id', '!=', customer_id)]")
    journal_id = fields.Many2one("account.journal", string="Paid From", domain=MONEY)
    days = fields.Integer(string="Valid For (days)", default=90)
    reason = fields.Char()

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group("scidecs_laundry.group_laundry_manager"):
            raise AccessError(self.env._("Only laundry managers can change credit."))
        if self.currency_id.compare_amounts(self.amount, 0) <= 0:
            raise UserError(self.env._("Enter an amount above zero."))
        Credit, customer = self.env["laundry.credit"], self.customer_id
        if self.what == "transfer":
            if not self.target_id:
                raise UserError(self.env._("Choose who receives the credit."))
            Credit._transfer(customer, self.target_id, self.amount)
        elif self.what == "refund":
            if not self.journal_id:
                raise UserError(self.env._("Choose how the money is given back."))
            Credit._refund(customer, self.amount, self.journal_id)
        elif self.what == "bonus":
            Credit._give_bonus(customer, self.amount, "goodwill", self.reason or self.env._("Given by %s", self.env.user.name), self.days)
        else:
            customer.sudo()._open_lots().filtered(lambda l: l.kind == "bonus")._spend(self.amount, "removed", customer=customer)
        return {"type": "ir.actions.act_window_close"}


class LaundryCode(models.TransientModel):
    _name = "laundry.code"
    _description = "Offer Code"

    order_id = fields.Many2one("laundry.order", required=True)
    code = fields.Char(required=True)

    def action_use(self):
        self.ensure_one()
        self.order_id._use_code(self.code)
        return {"type": "ir.actions.act_window_close"}


class LaundryStaffPayment(models.TransientModel):
    """Pay a statement, or give an advance."""
    _name = "laundry.staff.payment"
    _description = "Pay Staff"
    _inherit = ["laundry.journal.mixin"]

    statement_id = fields.Many2one("laundry.pay.statement")
    staff_id = fields.Many2one("laundry.staff", string="Person")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    to_pay = fields.Monetary(related="statement_id.to_pay")
    amount = fields.Monetary()
    note = fields.Char()
    journal_id = fields.Many2one("account.journal", string="Paid From", required=True, domain=MONEY,
                                 default=lambda self: self._first_journal(self.env.company))

    def action_pay(self):
        self.ensure_one()
        if self.statement_id:
            self.statement_id._pay(self.journal_id)
            return {"type": "ir.actions.act_window_close"}
        if not self.staff_id:
            raise UserError(self.env._("Choose who gets the advance."))
        if not self.env.user.has_group("scidecs_laundry.group_laundry_manager"):
            raise AccessError(self.env._("Only laundry managers can pay staff."))
        branch = self.staff_id.branch_ids[:1]
        payment = branch._pay(self.staff_id._pay_partner(), self.amount, self.journal_id, self.env._("Advance, %s", self.staff_id.name), inbound=False, supplier=True)
        self.env["laundry.advance"].sudo().create({"staff_id": self.staff_id.id, "date": branch._today(), "amount": self.amount, "note": self.note, "payment_id": payment.id})
        return {"type": "ir.actions.act_window", "name": self.env._("Advances"), "res_model": "laundry.advance", "view_mode": "list"}
