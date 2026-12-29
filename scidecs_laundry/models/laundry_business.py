# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.misc import format_date

from . import compat
from .account import NOT_PAID, SEES

MANAGER = "scidecs_laundry.group_laundry_manager"


class LaundryLinen(models.Model):
    """Counted items of a business customer: how many are with us, with them, or lost."""
    _name = "laundry.linen"
    _description = "Linen Movement"
    _order = "date desc, id desc"
    _check_company_auto = True

    customer_id = fields.Many2one("laundry.customer", required=True, index=True, ondelete="cascade", check_company=True, domain="[('kind', '=', 'business')]")
    company_id = fields.Many2one(related="customer_id.company_id", store=True, index=True)
    garment_id = fields.Many2one("laundry.garment", string="Item", required=True, check_company=True, ondelete="restrict", domain="[('linen', '=', True)]", index=True)
    date = fields.Date(required=True, default=lambda self: compat.today(self))
    kind = fields.Selection([("start", "First Count or Newly Bought"), ("taken", "Collected"), ("given", "Given Back"), ("count", "Difference at a Count"), ("lost", "Lost at the Laundry")],
                            string="What", required=True, default="start")
    quantity = fields.Integer(required=True, default=0)
    with_us = fields.Integer(string="With Us", compute="_compute_effect", store=True)
    with_them = fields.Integer(string="With the Customer", compute="_compute_effect", store=True)
    order_id = fields.Many2one("laundry.order", readonly=True, index="btree_not_null", ondelete="set null")
    note = fields.Char()

    @api.depends("kind", "quantity")
    def _compute_effect(self):
        effect = {"start": (0, 1), "taken": (1, -1), "given": (-1, 1), "count": (0, 1), "lost": (-1, 0)}
        for rec in self:
            us, them = effect.get(rec.kind, (0, 0))
            rec.with_us, rec.with_them = us * rec.quantity, them * rec.quantity

    @api.model
    def _note(self, customer, garment, kind, quantity, order=None):
        if customer.kind == "business" and garment.linen and quantity:
            self.sudo().create({"customer_id": customer.id, "garment_id": garment.id, "kind": kind, "quantity": quantity, "order_id": order.id if order else False})

    @api.model
    def _balance(self, customer):
        """{item: (with us, with the customer)}"""
        out = {}
        for rec in self.search([("customer_id", "=", customer.id)]):
            us, them = out.get(rec.garment_id, (0, 0))
            out[rec.garment_id] = (us + rec.with_us, them + rec.with_them)
        return out


class LaundryMonthly(models.Model):
    """All orders of a business customer for a month on one invoice."""
    _name = "laundry.monthly"
    _description = "Monthly Invoice"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_to desc, id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    customer_id = fields.Many2one("laundry.customer", required=True, check_company=True, index=True, ondelete="restrict", domain="[('monthly', '=', True)]")
    company_id = fields.Many2one(related="customer_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one("laundry.branch", string="Shop", compute="_compute_branch_id", store=True, readonly=False, check_company=True)
    date_from = fields.Date(string="From", required=True, default=lambda self: compat.today(self) + relativedelta(months=-1, day=1))
    date_to = fields.Date(string="To", required=True, default=lambda self: compat.today(self) + relativedelta(months=-1, day=31))
    order_ids = fields.One2many("laundry.order", "monthly_id", string="Orders", readonly=True)
    order_count = fields.Integer(string="Order Count", compute="_compute_amount", store=True)
    amount = fields.Monetary(string="Total", compute="_compute_amount", store=True)
    state = fields.Selection([("draft", "Draft"), ("done", "Invoiced")], string="Status", default="draft", required=True, readonly=True, copy=False, tracking=True)
    invoice_id = fields.Many2one("account.move", string="Invoice", readonly=True, copy=False)
    payment_ids = fields.One2many("account.payment", "laundry_monthly_id", string="Payments", readonly=True)
    balance = fields.Monetary(string="To Pay", compute="_compute_balance", store=True)

    @api.depends("customer_id", "date_from", "date_to")
    def _compute_name(self):
        for rec in self:
            start, end = rec.date_from, rec.date_to
            period = ""
            if start and end:
                period = format_date(self.env, start, date_format="MMMM yyyy") if start.day == 1 and end == start + relativedelta(day=31) else "%s - %s" % (
                    format_date(self.env, start), format_date(self.env, end))
            rec.name = ", ".join(filter(None, [rec.customer_id.name, period]))

    @api.depends("customer_id")
    def _compute_branch_id(self):
        for rec in self:
            rec.branch_id = rec.customer_id.branch_id or self.env["laundry.branch"].sudo()._get(rec.company_id or self.env.company)

    @api.depends("order_ids.amount_total", "invoice_id.amount_total", "invoice_id.state")
    def _compute_amount(self):
        for rec in self:
            rec.order_count = len(rec.order_ids)
            rec.amount = rec.invoice_id.amount_total if rec.invoice_id.state == "posted" else sum(rec.order_ids.mapped("amount_total"))

    @api.depends("invoice_id.amount_residual", "invoice_id.state", "payment_ids.state", "payment_ids.move_id.line_ids.amount_residual")
    def _compute_balance(self):
        for rec in self:
            lines = rec.sudo().payment_ids.filtered(lambda p: p.state not in NOT_PAID)._laundry_party_line()
            rec.balance = rec.invoice_id.amount_residual + sum(lines.mapped("amount_residual")) if rec.invoice_id.state == "posted" else 0.0

    @api.constrains("date_from", "date_to")
    def _check_period(self):
        if any(rec.date_from > rec.date_to for rec in self):
            raise ValidationError(self.env._("The period ends before it starts."))

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only laundry managers can make monthly invoices."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        if any(rec.state != "draft" for rec in self):
            raise UserError(self.env._("An invoiced month can't be deleted."))

    def action_collect(self):
        """Every order handed over up to the end of the period that is on no invoice yet."""
        self._check_manager()
        for rec in self:
            if rec.state != "draft":
                raise UserError(self.env._("%s is already invoiced.", rec.name))
            rec.order_ids.sudo().write({"monthly_id": False})
            end = rec.branch_id._at(rec.date_to + relativedelta(days=1), 0)
            orders = self.env["laundry.order"].search([("customer_id", "=", rec.customer_id.id), ("monthly", "=", True), ("bill_state", "=", "open"), ("monthly_id", "=", False),
                                                       ("state", "=", "delivered"), ("delivered_at", "<", end)], order="delivered_at, id")
            # Fees without clothes, such as a counted loss, have no hand-over and come along too.
            orders |= self.env["laundry.order"].search([("customer_id", "=", rec.customer_id.id), ("monthly", "=", True), ("bill_state", "=", "open"), ("monthly_id", "=", False),
                                                        ("state", "=", "work"), ("piece_ids", "=", False), ("received_at", "<", end)])
            if not orders:
                raise UserError(self.env._("%s has nothing to invoice for this period.", rec.customer_id.name))
            orders.sudo().write({"monthly_id": rec.id})

    def action_invoice(self):
        self._check_manager()
        for rec in self:
            if rec.state != "draft" or not rec.order_ids:
                raise UserError(self.env._("Collect the orders first."))
            orders = rec.sudo().order_ids
            if any(o.state == "part" or o.state == "work" and o.piece_ids for o in orders):
                raise UserError(self.env._("Some orders came back to the laundry. Collect the orders again."))
            lines, index = [], {}
            for order in orders.sorted("id"):
                for vals in order._invoice_lines():
                    key = (vals["product_id"], vals["name"], vals["price_unit"], tuple(vals["tax_ids"][0][2]))
                    if key in index:
                        index[key]["quantity"] += vals["quantity"]
                    else:
                        index[key] = vals
                        lines.append(vals)
            move = self.env["account.move"].sudo().with_company(rec.company_id).create(dict(
                orders[:1]._invoice_vals(partner=rec.customer_id.sudo().partner_id, lines=lines, origin=rec.name), laundry_monthly_id=rec.id))
            move.action_post()
            rec.sudo().write({"invoice_id": move.id, "state": "done"})
            orders.write({"bill_state": "done", "invoice_id": move.id})
            orders._after_invoice()

    def action_reopen(self):
        self._check_manager()
        for rec in self.sudo():
            if rec.state != "done":
                raise UserError(self.env._("%s is not invoiced.", rec.name))
            if rec.invoice_id.state != "cancel" and rec.invoice_id.payment_state != "reversed":
                raise UserError(self.env._("Cancel invoice %s or credit it in full first.", rec.invoice_id.name))
            rec.order_ids._undo_invoice()
            rec.order_ids.write({"bill_state": "open", "invoice_id": False})
            rec.write({"state": "draft", "invoice_id": False})

    def action_pay(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Payment"), "res_model": "laundry.payment", "view_mode": "form", "target": "new", "context": {"default_monthly_id": self.id}}

    def _register_payment(self, amount, journal, inbound=True, reference=""):
        self.ensure_one()
        compat.check_access(self, "read")
        if not self.env.su and not self.env.user.has_group("scidecs_laundry.group_laundry_counter"):
            raise AccessError(self.env._("Only counter staff and managers can take payments."))
        if self.state != "done" or not inbound or self.currency_id.compare_amounts(amount, self.balance) > 0:
            raise UserError(self.env._("Only %(amount)s is open on %(order)s.", amount=self.branch_id._money(max(self.balance, 0)), order=self.name))
        invoice = self.sudo().invoice_id
        payment = self.branch_id._pay(invoice.partner_id, amount, journal, " ".join(filter(None, [invoice.name, reference])), laundry_monthly_id=self.id)
        lines = payment._laundry_party_line() | invoice.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
        for account in lines.account_id:
            todo = lines.filtered(lambda l: l.account_id == account and not l.reconciled)
            if len(todo) > 1:
                todo.reconcile()
        return payment

    def action_view_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Invoice"), "res_model": "account.move", "view_mode": "form", "res_id": self.invoice_id.id}

    def action_print(self):
        return self.env.ref("scidecs_laundry.report_monthly").report_action(self)


class AccountMove(models.Model):
    _inherit = "account.move"

    laundry_monthly_id = fields.Many2one("laundry.monthly", string="Laundry Monthly Invoice", readonly=True, copy=False, index="btree_not_null", groups=SEES)


class AccountPayment(models.Model):
    _inherit = "account.payment"

    laundry_monthly_id = fields.Many2one("laundry.monthly", string="Laundry Monthly Invoice", readonly=True, copy=False, index="btree_not_null", groups=SEES)
