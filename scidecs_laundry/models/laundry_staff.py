# -*- coding: utf-8 -*-
from odoo import fields, models

from . import compat

ROLES = [("counter", "Counter"), ("washer", "Washer"), ("ironer", "Ironer"), ("spotter", "Spotter"), ("packer", "Packer"), ("driver", "Driver"), ("other", "Other")]
MANAGER = "scidecs_laundry.group_laundry_manager"


class LaundryStaff(models.Model):
    """Someone who works at the counter, in the plant or on the road."""
    _name = "laundry.staff"
    _description = "Staff"
    _inherit = ["mail.thread", "mail.activity.mixin", "image.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_ids = fields.Many2many("laundry.branch", string="Works At", required=True, check_company=True, default=lambda self: self.env["laundry.branch"]._get())
    role = fields.Selection(ROLES, required=True, default="ironer")
    user_id = fields.Many2one("res.users", string="Odoo User", index=True, copy=False, help="Lets this person see their own stops and earnings.")
    phone = fields.Char()
    email = fields.Char()

    # Pay, for managers only
    plan_id = fields.Many2one("laundry.pay.plan", string="Pay Plan", groups=MANAGER, check_company=True, tracking=True)
    salary = fields.Monetary(string="Monthly Salary", groups=MANAGER, tracking=True)
    partner_id = fields.Many2one("res.partner", string="Paid To", groups=MANAGER, ondelete="restrict",
                                 help="Contact used in accounting for pay and advances. Created when first needed.")
    date_joined = fields.Date(groups=MANAGER)
    date_left = fields.Date(groups=MANAGER)

    compat.sql_constraints(locals(), ("user_uniq", "unique(user_id, company_id)", "This Odoo user already belongs to another team member."))

    def _pay_partner(self):
        self.ensure_one()
        staff = self.sudo()
        if not staff.partner_id:
            staff.partner_id = self.env["res.partner"].sudo().create({
                "name": staff.name, "phone": staff.phone, "email": staff.email, "company_id": staff.company_id.id})
        return staff.partner_id

    def _me(self):
        return self.env["laundry.staff"].sudo().search([("user_id", "=", self.env.uid), ("company_id", "=", self.env.company.id)], limit=1).with_env(self.env)
