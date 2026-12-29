# -*- coding: utf-8 -*-
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import compat


class LaundryPackage(models.Model):
    """So many pieces or kilograms, paid in advance, for example 60 shirts a month."""
    _name = "laundry.package"
    _description = "Package"
    _inherit = ["laundry.product.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    unit = fields.Selection([("piece", "Pieces"), ("kg", "Kilograms")], string="Counted In", required=True, default="piece")
    quantity = fields.Float(required=True, default=30, digits=compat.QTY_DIGITS)
    valid_days = fields.Integer(string="Valid For (days)", default=30, help="0: no end date.")
    service_ids = fields.Many2many("laundry.service", string="Only For Services", check_company=True)
    category_ids = fields.Many2many("laundry.garment.category", string="Only For Categories", check_company=True)
    description = fields.Text()
    each = fields.Monetary(string="Price for One", compute="_compute_each")

    compat.sql_constraints(locals(), ("numbers", "CHECK(quantity > 0 AND valid_days >= 0)", "A package needs a quantity above zero."))

    @api.depends("price", "quantity")
    def _compute_each(self):
        for rec in self:
            rec.each = rec.price / rec.quantity if rec.quantity else 0.0

    def _sell(self, line):
        today = line.order_id.branch_id._today()
        return self.env["laundry.customer.package"].sudo().create([{
            "package_id": self.id, "customer_id": line.order_id.customer_id.id, "order_line_id": line.id, "date": today, "quantity": self.quantity,
            "value": line.price_subtotal / (line.quantity or 1) / self.quantity, "expiry": today + timedelta(days=self.valid_days) if self.valid_days else False}
            for _i in range(int(line.quantity))])


class LaundryCustomerPackage(models.Model):
    _name = "laundry.customer.package"
    _description = "Package Sold"
    _order = "expiry, id"
    _check_company_auto = True

    package_id = fields.Many2one("laundry.package", required=True, readonly=True, ondelete="restrict", check_company=True)
    customer_id = fields.Many2one("laundry.customer", required=True, readonly=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one(related="package_id.company_id", store=True, index=True)
    unit = fields.Selection(related="package_id.unit")
    order_line_id = fields.Many2one("laundry.order.line", readonly=True, ondelete="set null", index=True)
    order_id = fields.Many2one(related="order_line_id.order_id", string="Sold On", store=True)
    date = fields.Date(string="Bought On", required=True, readonly=True)
    expiry = fields.Date(string="Valid Until")
    cancelled = fields.Boolean(readonly=True)
    quantity = fields.Float(required=True, readonly=True, digits=compat.QTY_DIGITS)
    value = fields.Float(string="Value of One", digits=(16, 6), readonly=True, groups="scidecs_laundry.group_laundry_manager")
    use_ids = fields.One2many("laundry.order.line", "package_id", string="Used On", readonly=True)
    left = fields.Float(compute="_compute_left", store=True, digits=compat.QTY_DIGITS)
    state = fields.Selection([("active", "Active"), ("used", "Used Up"), ("expired", "Expired"), ("cancelled", "Cancelled")], string="Status", compute="_compute_state")

    compat.sql_constraints(locals(), ("left_ok", "CHECK(\"left\" >= -0.001)", "There is not enough left in this package."))

    @api.depends("quantity", "use_ids.package_qty", "use_ids.package_id", "use_ids.order_state")
    def _compute_left(self):
        for rec in self:
            rec.left = round(rec.quantity - sum(u.package_qty for u in rec.use_ids if u.order_state != "cancelled"), 3)

    @api.depends("left", "expiry", "cancelled")
    def _compute_state(self):
        today = compat.today(self)
        for rec in self:
            rec.state = "cancelled" if rec.cancelled else "used" if rec.left <= 0 else "expired" if rec.expiry and rec.expiry < today else "active"

    @api.depends("package_id", "left", "quantity")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = _("%(package)s: %(left)s of %(all)s left", package=rec.package_id.name, left="%g" % rec.left, all="%g" % rec.quantity)

    def _usable(self, day):
        self.ensure_one()
        return not self.cancelled and (not self.expiry or self.expiry >= day)

    def _covers(self, garment, service):
        self.ensure_one()
        package = self.package_id
        return garment.unit == package.unit and (not package.service_ids or service in package.service_ids) \
            and (not package.category_ids or garment.category_id in package.category_ids)


class LaundryPlan(models.Model):
    """A member plan: for some months the customer pays less, and express or delivery can be free."""
    _name = "laundry.plan"
    _description = "Member Plan"
    _inherit = ["laundry.product.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    months = fields.Integer(string="Runs For (months)", default=12, required=True)
    discount = fields.Float(string="Off All Services (%)")
    free_express = fields.Boolean(string="Express Without Surcharge")
    free_delivery = fields.Boolean(string="Free Pickup and Delivery")
    description = fields.Text()

    compat.sql_constraints(locals(), ("numbers", "CHECK(months > 0 AND discount >= 0 AND discount <= 100)", "Check the months and the percentage."))

    def _sell(self, line):
        customer, today = line.order_id.customer_id, line.order_id.branch_id._today()
        running = customer.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.date_to >= today and m.plan_id == self)
        start = max(running.mapped("date_to")) + timedelta(days=1) if running else today
        return self.env["laundry.membership"].sudo().create({
            "plan_id": self.id, "customer_id": customer.id, "order_line_id": line.id, "date_from": start,
            "date_to": start + relativedelta(months=self.months, days=-1)})


class LaundryMembership(models.Model):
    _name = "laundry.membership"
    _description = "Member Plan Sold"
    _order = "date_to desc, id desc"
    _check_company_auto = True

    plan_id = fields.Many2one("laundry.plan", required=True, readonly=True, ondelete="restrict", check_company=True)
    name = fields.Char(related="plan_id.name")
    customer_id = fields.Many2one("laundry.customer", required=True, readonly=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    order_line_id = fields.Many2one("laundry.order.line", readonly=True, ondelete="set null", index=True)
    date_from = fields.Date(string="From", required=True)
    date_to = fields.Date(string="Until", required=True)
    cancelled = fields.Boolean()

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for rec in self:
            if rec.date_from > rec.date_to:
                raise ValidationError(_("The plan ends before it starts."))
