# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

MANAGER = "scidecs_laundry.group_laundry_manager"


class LaundryClaim(models.Model):
    """Something went wrong: what happened, what the customer asks, and what the shop gives."""
    _name = "laundry.claim"
    _description = "Claim"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Claim No.", readonly=True, copy=False, default="New")
    order_id = fields.Many2one("laundry.order", required=True, check_company=True, index=True, ondelete="restrict", domain="[('state', 'not in', ('draft', 'cancelled'))]")
    customer_id = fields.Many2one(related="order_id.customer_id", store=True, index=True)
    branch_id = fields.Many2one(related="order_id.branch_id", store=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    piece_id = fields.Many2one("laundry.piece", string="Tag", domain="[('order_id', '=', order_id)]", ondelete="restrict", index=True)
    count = fields.Integer(string="Pieces", default=1, required=True)
    kind = fields.Selection([("lost", "Lost"), ("damaged", "Damaged"), ("swapped", "Swapped With Another Customer"), ("late", "Too Late"), ("other", "Other")], string="What Happened",
                            required=True, default="damaged", tracking=True)
    description = fields.Text()
    photo_ids = fields.One2many("laundry.photo", "claim_id", string="Photos")
    stage_id = fields.Many2one("laundry.stage", string="Happened In", check_company=True)
    staff_id = fields.Many2one("laundry.staff", string="Who Was Working", check_company=True, groups=MANAGER)
    date = fields.Date(required=True, default=fields.Date.context_today)
    asked = fields.Monetary(string="Customer Asks", tracking=True)
    limit = fields.Monetary(string="Limit by Your Terms", compute="_compute_limit")
    amount = fields.Monetary(string="Agreed Amount", tracking=True)
    settle = fields.Selection([("credit", "Credit for Next Orders"), ("money", "Credit Note and Money Back"), ("none", "Nothing to Pay")], string="Settled With", default="credit", required=True, tracking=True)
    state = fields.Selection([("new", "New"), ("approved", "Approved"), ("settled", "Settled"), ("rejected", "Rejected")], string="Status", default="new", required=True, readonly=True, copy=False,
                             tracking=True, index=True)
    credit_id = fields.Many2one("laundry.credit", readonly=True, copy=False)
    invoice_id = fields.Many2one("account.move", string="Credit Note", readonly=True, copy=False)
    payment_id = fields.Many2one("account.payment", string="Money Back", readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals["name"] = self.env["ir.sequence"].next_by_code("laundry.claim") or "New"
            if not self.env.su:
                for key in ("state", "credit_id", "invoice_id", "payment_id"):
                    vals.pop(key, None)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if {"state", "credit_id", "invoice_id", "payment_id"} & set(vals):
                raise AccessError(self.env._("Use the buttons on the claim."))
            if {"order_id", "piece_id", "count", "kind", "amount", "settle"} & set(vals) and any(c.state != "new" for c in self):
                raise UserError(self.env._("The claim was already decided."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_new(self):
        if any(c.state != "new" for c in self):
            raise UserError(self.env._("A claim that was decided can't be deleted."))

    @api.depends("piece_id", "order_id", "count")
    def _compute_limit(self):
        for claim in self:
            line = claim.piece_id.sudo().line_id
            claim.limit = claim.branch_id.claim_times * (line.price_unit * line.quantity / (line.pieces or 1) * claim.count if line else claim.order_id.sudo().amount_total)

    @api.onchange("piece_id")
    def _onchange_piece_id(self):
        if self.piece_id and not self.asked:
            self.asked = self.piece_id.garment_id.replace_price

    @api.constrains("order_id", "piece_id", "count", "asked", "amount")
    def _check_claim(self):
        for claim in self:
            if claim.piece_id and claim.piece_id.order_id != claim.order_id:
                raise ValidationError(self.env._("The tag belongs to another order."))
            if min(claim.asked, claim.amount) < 0 or claim.count < 1 or (claim.piece_id and claim.count > claim.piece_id.count):
                raise ValidationError(self.env._("Check the number of pieces and the amounts."))

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only laundry managers can decide about claims."))

    def action_approve(self):
        """The manager agrees. A lost piece no longer holds up its order."""
        self._check_manager()
        for claim in self:
            if claim.state != "new":
                raise UserError(self.env._("The claim was already decided."))
            if claim.kind == "lost" and not claim.piece_id:
                raise UserError(self.env._("Choose the tag that was lost."))
            if claim.settle != "none" and claim.currency_id.compare_amounts(claim.amount, 0) <= 0:
                raise UserError(self.env._("Enter the agreed amount, or choose Nothing to Pay."))
            if claim.currency_id.compare_amounts(claim.amount, claim.limit) > 0:
                claim.message_post(body=self.env._("Agreed above the limit of %s.", claim.branch_id._money(claim.limit)))
            piece = claim.piece_id.sudo()
            if claim.kind == "lost" and piece.stage_id.kind != "done":
                if piece.count > claim.count:
                    piece = piece._split(claim.count).sudo()
                    claim.sudo().piece_id = piece
                piece.write({"gone": "lost", "missing": False, "rack_id": False, "transfer_id": False})
                self.env["laundry.linen"]._note(claim.customer_id, piece.garment_id, "lost", claim.count, claim.order_id)
                piece.order_id._refresh()
            claim.sudo().state = "approved"

    def action_reject(self):
        self._check_manager()
        for claim in self:
            if claim.state != "new":
                raise UserError(self.env._("The claim was already decided."))
            claim.sudo().state = "rejected"

    def action_settle(self):
        self._check_manager()
        self.ensure_one()
        if self.settle == "money":
            return {"type": "ir.actions.act_window", "name": self.env._("Money Back"), "res_model": "laundry.claim.settle", "view_mode": "form", "target": "new", "context": {"default_claim_id": self.id}}
        self._settle()

    def _bill(self):
        order = self.order_id.sudo()
        return order.monthly_id.invoice_id if order.monthly else order.invoice_id

    def _settle(self, journal=None):
        self._check_manager()
        self.ensure_one()
        if self.state != "approved":
            raise UserError(self.env._("Approve the claim first."))
        claim, branch = self.sudo(), self.branch_id
        if self.settle == "credit":
            claim.credit_id = self.env["laundry.credit"]._give_bonus(self.customer_id, self.amount, "claim", self.env._("Claim %s", self.name))
        elif self.settle == "money":
            invoice = self._bill()
            if invoice.state != "posted":
                raise UserError(self.env._("Invoice %s first, or lower its price instead.", self.order_id.name))
            if self.currency_id.compare_amounts(self.amount, invoice.amount_total) > 0 and not journal:
                raise UserError(self.env._("Choose how the money is given back."))
            # A compensation, not a price reduction: no tax is taken back.
            note = self.env["account.move"].sudo().with_company(self.company_id).create({
                "move_type": "out_refund", "partner_id": invoice.partner_id.id, "company_id": self.company_id.id, "currency_id": self.currency_id.id, "invoice_date": branch._today(),
                "invoice_origin": self.order_id.name, "ref": self.name, "fiscal_position_id": False, "invoice_line_ids": [(0, 0, {
                    "product_id": self.env.ref("scidecs_laundry.product_claim").id, "name": self.env._("Compensation, claim %(claim)s, order %(order)s", claim=self.name, order=self.order_id.name),
                    "quantity": 1, "price_unit": self.amount, "tax_ids": [(6, 0, [])]})]})
            note.action_post()
            claim.invoice_id = note
            ours = note.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
            theirs = invoice.line_ids.filtered(lambda l: l.account_id == ours.account_id and not l.reconciled)
            if theirs:
                (ours | theirs).reconcile()
            left = note.amount_residual
            if self.currency_id.compare_amounts(left, 0) > 0:
                if not journal:
                    raise UserError(self.env._("Choose how the money is given back."))
                payment = branch._pay(invoice.partner_id, left, journal, self.env._("Claim %s", self.name), inbound=False)
                claim.payment_id = payment
                (ours.filtered(lambda l: not l.reconciled) | payment._laundry_party_line()).reconcile()
        claim.state = "settled"
        self.message_post(body=self.env._("Settled: %s", branch._money(self.amount) if self.settle != "none" else self.env._("nothing to pay")))
