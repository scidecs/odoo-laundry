# -*- coding: utf-8 -*-
from urllib.parse import quote

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import compat

MANAGER = "scidecs_laundry.group_laundry_manager"
BOSS_FIELDS = {"pay_later_limit", "price_list_id", "monthly"}


class LaundryCustomer(models.Model):
    _name = "laundry.customer"
    _description = "Customer"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name"
    _rec_names_search = ["name", "phone", "email"]
    _check_company_auto = True

    name = fields.Char(required=True, index="trigram", tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", string="Contact", readonly=True, copy=False, ondelete="restrict", index=True)
    kind = fields.Selection([("person", "Person"), ("business", "Business")], string="Type", required=True, default="person")
    phone = fields.Char(index=True)
    email = fields.Char()
    branch_id = fields.Many2one("laundry.branch", string="Usual Shop", check_company=True, domain="[('kind', '!=', 'plant'), ('company_id', '=', company_id)]")
    extra_ids = fields.Many2many("laundry.extra", string="Always Wants", check_company=True, help="Added to every new line, for example Medium Starch or On Hanger.")
    note = fields.Text(string="Care Notes", help="Shown at the counter when an order is taken.")
    marketing_ok = fields.Boolean(string="Agreed to Messages")

    # Pickup and delivery
    street = fields.Char(string="Address")
    street2 = fields.Char(string="Area or Building")
    door_note = fields.Char(string="Note for the Driver")
    route_id = fields.Many2one("laundry.route", string="Route", check_company=True)

    # Money
    pay_later_limit = fields.Monetary(string="May Owe Up To", tracking=True, help="Clothes can be handed over with this much unpaid. 0: everything is paid first.")
    price_list_id = fields.Many2one("laundry.price.list", string="Price Agreement", check_company=True, tracking=True, ondelete="restrict")
    monthly = fields.Boolean(string="One Invoice per Month", tracking=True, help="Orders are handed over without payment and go on one monthly invoice.")

    order_ids = fields.One2many("laundry.order", "customer_id", string="Orders", groups="scidecs_laundry.group_laundry_counter")
    package_ids = fields.One2many("laundry.customer.package", "customer_id", string="Packages")
    membership_ids = fields.One2many("laundry.membership", "customer_id", string="Member Plans")
    credit_ids = fields.One2many("laundry.credit", "customer_id", string="Credit Entries")
    linen_ids = fields.One2many("laundry.linen", "customer_id", string="Linen")

    order_count = fields.Integer(string="Order Count", compute="_compute_orders")
    open_count = fields.Integer(string="Orders Here", compute="_compute_orders")
    last_order = fields.Datetime(compute="_compute_orders")
    spent = fields.Monetary(compute="_compute_orders")
    owes = fields.Monetary(compute="_compute_orders")
    credit_paid = fields.Monetary(string="Paid Credit", compute="_compute_credit")
    credit_bonus = fields.Monetary(string="Extra Credit", compute="_compute_credit")
    credit_total = fields.Monetary(string="Credit", compute="_compute_credit")
    duplicate_count = fields.Integer(compute="_compute_duplicate_count")
    membership_id = fields.Many2one("laundry.membership", string="Member Plan", compute="_compute_membership_id")
    is_manager = fields.Boolean(compute="_compute_is_manager")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_manager_fields(vals)
        customers = super().create(vals_list)
        for customer in customers.sudo().filtered(lambda c: not c.partner_id):
            customer.partner_id = self.env["res.partner"].sudo().create({
                "name": customer.name, "phone": customer.phone, "email": customer.email, "street": customer.street, "street2": customer.street2,
                "is_company": customer.kind == "business", "company_id": customer.company_id.id})
        return customers

    @api.model
    def _check_manager_fields(self, vals):
        if any(vals.get(k) for k in BOSS_FIELDS) and not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only laundry managers can set a price agreement, monthly invoices or how much a customer may owe."))

    def write(self, vals):
        if not self.env.su and not self.env.user.has_group(MANAGER) and BOSS_FIELDS & set(vals):
            raise AccessError(self.env._("Only laundry managers can set a price agreement, monthly invoices or how much a customer may owe."))
        res = super().write(vals)
        same = {k: vals[k] for k in ("name", "phone", "email", "street", "street2") if k in vals}
        if same:
            self.sudo().partner_id.write(same)
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        for customer in self.sudo():
            if customer.order_ids or customer.credit_ids:
                raise UserError(self.env._("%s has orders or credit. Archive the customer instead.", customer.name))

    @api.constrains("pay_later_limit")
    def _check_limit(self):
        if any(c.pay_later_limit < 0 for c in self):
            raise ValidationError(self.env._("The amount a customer may owe can't be negative."))

    # ------------------------------------------------------------------ numbers
    def _day(self):
        return (self.branch_id or self.env["laundry.branch"].sudo()._get(self.company_id))._today()

    def _compute_orders(self):
        orders = self.env["laundry.order"].sudo().search([("customer_id", "in", self.ids), ("state", "not in", ("draft", "cancelled"))])
        months = self.env["laundry.monthly"].sudo().search([("customer_id", "in", self.ids), ("state", "=", "done")])
        for customer in self:
            mine = orders.filtered(lambda o: o.customer_id == customer)
            customer.order_count = len(mine)
            customer.open_count = len(mine.filtered(lambda o: o.state in ("work", "ready", "part")))
            customer.last_order = max(mine.mapped("received_at"), default=False)
            customer.spent = sum(mine.filtered(lambda o: o.bill_state == "done").mapped("amount_total"))
            # What is not invoiced yet counts only once something was handed over.
            customer.owes = sum(mine.filtered(lambda o: o.bill_state == "done").mapped("balance")) + sum(
                max(o._due_for(o.piece_ids.browse()), 0) for o in mine if o.bill_state == "open" and o.state == "part") + sum(
                    months.filtered(lambda m: m.customer_id == customer).mapped("balance"))

    def _compute_credit(self):
        for customer in self:
            lots = customer.sudo()._open_lots()
            customer.credit_paid = sum(lots.filtered(lambda l: l.kind == "paid").mapped("left"))
            customer.credit_bonus = sum(lots.filtered(lambda l: l.kind == "bonus").mapped("left"))
            customer.credit_total = customer.credit_paid + customer.credit_bonus

    @api.model
    def _digits(self, phone):
        return "".join(c for c in phone or "" if c.isdigit())[-10:]

    @api.depends("phone")
    def _compute_duplicate_count(self):
        for customer in self:
            customer.duplicate_count = self.search_count([
                ("phone", "=", customer.phone), ("company_id", "=", customer.company_id.id), ("id", "!=", customer._origin.id or 0)]) if len(self._digits(customer.phone)) >= 6 else 0

    @api.depends_context("uid")
    def _compute_is_manager(self):
        self.is_manager = self.env.user.has_group(MANAGER)

    def _compute_membership_id(self):
        for customer in self:
            customer.membership_id = customer._membership()

    def _open_lots(self):
        self.ensure_one()
        today = self._day()
        return self.credit_ids.filtered(lambda l: l.left > 0 and (not l.expiry or l.expiry >= today)).sorted(
            lambda l: (l.expiry or fields.Date.to_date("9999-12-31"), l.id))

    def _membership(self, day=None):
        self.ensure_one()
        day = day or self._day()
        return self.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.date_from <= day <= m.date_to).sorted(
            lambda m: -m.plan_id.discount)[:1].with_env(self.env)

    def _package_for(self, garment, service, day=None):
        """The open package that fits, the one that ends first in front."""
        self.ensure_one()
        day = day or self._day()
        fits = self.package_ids.filtered(lambda p: p.left > 0 and p._usable(day) and p._covers(garment, service))
        return fits.sorted(lambda p: (p.expiry or fields.Date.to_date("9999-12-31"), p.id))[:1]

    # ------------------------------------------------------------------ buttons
    def _open(self, name, model, domain, **context):
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "list,form", "domain": domain, "context": context}

    def action_view_orders(self):
        return self._open(self.env._("Orders"), "laundry.order", [("customer_id", "=", self.id)], default_customer_id=self.id)

    def action_view_credit(self):
        return self._open(self.env._("Credit"), "laundry.credit", [("customer_id", "=", self.id)], create=False)

    def action_view_linen(self):
        return self._open(self.env._("Linen"), "laundry.linen", [("customer_id", "=", self.id)], default_customer_id=self.id)

    def action_view_duplicates(self):
        return self._open(self.env._("Same Phone Number"), "laundry.customer", [("phone", "=", self.phone)])

    def action_new_order(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "scidecs_laundry.counter", "name": self.env._("Counter"), "params": {"customer_id": self.id}}

    def action_topup(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Add Credit"), "res_model": "laundry.topup", "view_mode": "form", "target": "new",
                "context": {"default_customer_id": self.id}}

    def action_pickup(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Pickup"), "res_model": "laundry.stop", "view_mode": "form", "target": "new",
                "context": {"default_kind": "pickup", "default_customer_id": self.id}}

    def action_whatsapp(self):
        """Open WhatsApp with this number. Nothing is sent by Odoo."""
        self.ensure_one()
        return self._whatsapp(self.env._("Hello %s,", self.name))

    def _whatsapp(self, text):
        digits = "".join(c for c in self.phone or "" if c.isdigit())
        if len(digits) < 8:
            raise UserError(self.env._("Enter the phone number of %s with its country code first.", self.name))
        if not (self.phone or "").strip().startswith(("+", "00")) and len(digits) == 10:
            digits = str(self.company_id.country_id.phone_code or "") + digits
        return {"type": "ir.actions.act_url", "target": "new",
                "url": "https://wa.me/%s?text=%s" % (digits[2:] if digits.startswith("00") else digits, quote(text))}
