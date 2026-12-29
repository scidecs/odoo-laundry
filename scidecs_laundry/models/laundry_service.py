# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import compat

UNITS = [("piece", "Piece"), ("kg", "Kilogram"), ("sqm", "Square Metre"), ("sqft", "Square Foot")]


class LaundryProductMixin(models.AbstractModel):
    """Services, packages and member plans are billed through a product that the app keeps in step."""
    _name = "laundry.product.mixin"
    _description = "Billed Through a Product"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    price = fields.Monetary()
    tax_ids = fields.Many2many("account.tax", string="Taxes", check_company=True, default=lambda self: self.env.company.sudo().account_sale_tax_id,
                               domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]")
    product_id = fields.Many2one("product.product", string="Product", readonly=True, copy=False, ondelete="restrict",
                                 help="Set the income account and the HSN or SAC code here.")

    @api.constrains("price")
    def _check_price(self):
        for rec in self:
            if rec.price < 0:
                raise ValidationError(self.env._("The price of %s can't be negative.", rec.name))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_product()
        return records

    def write(self, vals):
        res = super().write(vals)
        if {"name", "price", "tax_ids", "active", "company_id"} & set(vals):
            self._sync_product()
        return res

    def _sync_product(self):
        # Laundry managers need no product rights: the product mirrors a record they may change.
        for rec in self.sudo():
            vals = {"name": rec.name, "list_price": rec.price, "taxes_id": [(6, 0, rec.tax_ids.ids)], "active": rec.active}
            if rec.product_id:
                rec.product_id.with_company(rec.company_id).write(vals)
            else:
                rec.product_id = self.env["product.product"].sudo().with_company(rec.company_id).create(dict(
                    vals, type="service", sale_ok=True, purchase_ok=False, company_id=rec.company_id.id))


class LaundryService(models.Model):
    """What is done: wash and iron, iron only, dry clean. Its price depends on the garment."""
    _name = "laundry.service"
    _description = "Service"
    _inherit = ["laundry.product.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    days = fields.Integer(string="Ready After (days)", default=2, required=True)
    stage_ids = fields.Many2many("laundry.stage", string="Work Stages", check_company=True, domain="[('kind', 'in', ('work', 'check')), ('company_id', '=', company_id)]",
                                 help="The way of a piece with this service. Empty: every stage.")
    price_ids = fields.One2many("laundry.price", "service_id", string="Prices", groups="scidecs_laundry.group_laundry_counter", domain=[("list_id", "=", False)])

    @api.constrains("days")
    def _check_days(self):
        for rec in self:
            if not 0 <= rec.days <= 365:
                raise ValidationError(self.env._("%s must be ready within a year.", rec.name))

    def _way(self):
        """All stages of a piece with this service, in order."""
        self.ensure_one()
        return self.env["laundry.stage"]._get(self.company_id).filtered(
            lambda s: s.kind not in ("work", "check") or not self.stage_ids or s in self.stage_ids)


class LaundryGarmentCategory(models.Model):
    _name = "laundry.garment.category"
    _description = "Garment Category"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class LaundryGarment(models.Model):
    """A shirt, a suit, a carpet, or mixed washing by the kilogram."""
    _name = "laundry.garment"
    _description = "Garment or Item"
    _order = "category_id, sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    category_id = fields.Many2one("laundry.garment.category", required=True, check_company=True, ondelete="restrict", index=True)
    unit = fields.Selection(UNITS, string="Priced By", required=True, default="piece")
    min_qty = fields.Float(string="Charged at Least", help="For example 3 for a minimum of 3 kg.")
    parts = fields.Char(string="Parts With Their Own Tag", help="For a suit: Jacket, Trousers. Every part gets a tag. Empty: one tag for each piece.")
    one_tag = fields.Boolean(string="One Tag for All Pieces", help="For mixed washing in a bag or counted hotel linen. The number of pieces is kept on the tag.")
    weight = fields.Float(string="Usual Weight (kg)", help="Used for machine loads and pay by the kilogram.")
    linen = fields.Boolean(string="Counted Linen", help="For business customers the app keeps a balance: how many are with you, with the customer, or lost.")
    replace_price = fields.Float(string="Replacement Price", help="Suggested when a loss is charged or a claim is made.")
    image_128 = fields.Image(string="Picture", max_width=256, max_height=256)
    price_ids = fields.One2many("laundry.price", "garment_id", string="Prices", groups="scidecs_laundry.group_laundry_counter", domain=[("list_id", "=", False)], copy=True)

    @api.constrains("min_qty", "weight", "replace_price")
    def _check_numbers(self):
        for rec in self:
            if min(rec.min_qty, rec.weight, rec.replace_price) < 0:
                raise ValidationError(self.env._("Weights and prices of %s can't be negative.", rec.name))

    def _part_names(self):
        self.ensure_one()
        return [part.strip() for part in (self.parts or "").split(",") if part.strip()] or [self.name]


class LaundryPriceList(models.Model):
    """Agreed prices of one or several business customers. What is not on it costs the normal price."""
    _name = "laundry.price.list"
    _description = "Price Agreement"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    discount = fields.Float(string="Off Normal Prices (%)", help="For everything without a price of its own here.")
    line_ids = fields.One2many("laundry.price", "list_id", string="Prices", copy=True)
    customer_ids = fields.One2many("laundry.customer", "price_list_id", string="Customers")

    @api.constrains("discount")
    def _check_discount(self):
        if any(not 0 <= rec.discount <= 100 for rec in self):
            raise ValidationError(self.env._("Percentages go from 0 to 100."))


class LaundryPrice(models.Model):
    _name = "laundry.price"
    _description = "Price"
    _order = "garment_id, service_id"
    _check_company_auto = True

    garment_id = fields.Many2one("laundry.garment", required=True, ondelete="cascade", index=True, check_company=True)
    service_id = fields.Many2one("laundry.service", required=True, ondelete="cascade", index=True, check_company=True)
    list_id = fields.Many2one("laundry.price.list", string="Agreement", ondelete="cascade", index=True, check_company=True)
    company_id = fields.Many2one(related="garment_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    unit = fields.Selection(related="garment_id.unit")
    price = fields.Monetary(required=True)

    compat.sql_constraints(locals(), ("positive", "CHECK(price >= 0)", "Prices can't be negative."))

    @api.constrains("garment_id", "service_id", "list_id")
    def _check_once(self):
        for rec in self:
            if self.search_count([("garment_id", "=", rec.garment_id.id), ("service_id", "=", rec.service_id.id), ("list_id", "=", rec.list_id.id), ("id", "!=", rec.id)]):
                raise ValidationError(self.env._("%(garment)s already has a price for %(service)s.", garment=rec.garment_id.name, service=rec.service_id.name))

    @api.model
    def _find(self, garment, service, agreement=None):
        """The price of a garment with a service, or ``None`` when there is none."""
        if not garment or not service:
            return None
        base = [("garment_id", "=", garment._origin.id or garment.id), ("service_id", "=", service._origin.id or service.id)]
        agreement = agreement.sudo() if agreement else agreement
        if agreement and agreement.active:
            own = self.sudo().search(base + [("list_id", "=", agreement.id)], limit=1)
            if own:
                return own.price
        normal = self.sudo().search(base + [("list_id", "=", False)], limit=1)
        if not normal:
            return None
        return normal.currency_id.round(normal.price * (1 - agreement.discount / 100.0)) if agreement and agreement.active and agreement.discount else normal.price


class LaundryExtra(models.Model):
    """Starch, hanger, fold, soft wash: a wish of the customer, with or without a price."""
    _name = "laundry.extra"
    _description = "Extra"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    price = fields.Monetary(help="Added to the price of each piece, kilogram or square metre. 0: free.")

    compat.sql_constraints(locals(), ("positive", "CHECK(price >= 0)", "Prices can't be negative."))


class LaundryDefect(models.Model):
    """What is seen at the counter: stain, tear, missing button."""
    _name = "laundry.defect"
    _description = "Condition"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
