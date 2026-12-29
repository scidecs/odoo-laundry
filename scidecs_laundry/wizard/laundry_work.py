# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.laundry_branch import READY
from .laundry_money import MONEY

CLOSE = {"type": "ir.actions.act_window_close"}


class LaundryHandover(models.TransientModel):
    """Give all or some pieces to the customer, and take the money that is due for them."""
    _name = "laundry.handover"
    _description = "Hand Over"
    _inherit = ["laundry.journal.mixin"]

    order_id = fields.Many2one("laundry.order", required=True, readonly=True)
    company_id = fields.Many2one(related="order_id.company_id")
    currency_id = fields.Many2one(related="order_id.currency_id")
    customer_id = fields.Many2one(related="order_id.customer_id")
    piece_ids = fields.Many2many("laundry.piece", string="Tags to Hand Over", domain="[('order_id', '=', order_id), ('gone', '=', False), ('stage_kind', 'in', ('pack', 'rack')), ('transfer_id', '=', False)]")
    waiting = fields.Char(string="Not Ready Yet", compute="_compute_waiting")
    due = fields.Monetary(string="To Pay Now", compute="_compute_due")
    storage_due = fields.Monetary(related="order_id.storage_due", string="Storage Fee Not Charged Yet")
    amount = fields.Monetary(string="Payment", compute="_compute_amount", store=True, readonly=False)
    journal_id = fields.Many2one("account.journal", string="Paid By", domain=MONEY)
    receiver = fields.Char(string="Collected By", help="Only when someone else collects.")

    @api.model
    def default_get(self, names):
        res = super().default_get(names)
        order = self.env["laundry.order"].browse(res.get("order_id"))
        if order:
            res["piece_ids"] = [(6, 0, order.piece_ids.filtered(lambda p: not p.gone and p.stage_kind in READY and not p.transfer_id and p.branch_id == order.branch_id).ids)]
            res["journal_id"] = self._first_journal(order.company_id).id
        return res

    @api.depends("order_id")
    def _compute_waiting(self):
        for rec in self:
            rec.waiting = ", ".join("%s (%s)" % (m["what"], m["where"]) for m in rec.order_id._missing_now())

    @api.depends("piece_ids", "order_id")
    def _compute_due(self):
        for rec in self:
            rec.due = max(rec.order_id._due_for(rec.piece_ids._origin), 0.0) if rec.piece_ids else 0.0

    @api.depends("due")
    def _compute_amount(self):
        for rec in self:
            rec.amount = rec.due

    def action_storage(self):
        self.ensure_one()
        action = self.order_id.action_storage_fee()
        return action or self.order_id.action_deliver()

    def action_done(self):
        self.ensure_one()
        if self.amount:
            if not self.journal_id:
                raise UserError(self.env._("Choose how it is paid."))
            self.order_id._register_payment(self.amount, self.journal_id)
        self.order_id._deliver(self.piece_ids, self.receiver or "")
        return CLOSE


class LaundryRewash(models.TransientModel):
    _name = "laundry.rewash"
    _description = "Do It Again"

    piece_ids = fields.Many2many("laundry.piece", string="Tags", required=True)
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    stage_id = fields.Many2one("laundry.stage", string="Back To", domain="[('kind', 'in', ('start', 'work')), ('company_id', '=', company_id)]", help="Empty: the first work stage of its service.")
    reason = fields.Char(required=True)

    def action_apply(self):
        self.piece_ids._rewash(self.reason, stage=self.stage_id)
        return CLOSE


class LaundrySplit(models.TransientModel):
    _name = "laundry.split"
    _description = "Split the Tag"

    piece_id = fields.Many2one("laundry.piece", required=True, readonly=True)
    count = fields.Integer(related="piece_id.count", string="Pieces on This Tag")
    number = fields.Integer(string="Pieces for a New Tag", required=True, default=1)

    def action_apply(self):
        self.ensure_one()
        new = self.piece_id._split(self.number)
        return {"type": "ir.actions.act_window", "name": new.name, "res_model": "laundry.piece", "view_mode": "form", "res_id": new.id}


class LaundryTransferCount(models.TransientModel):
    """Everything came in one bag: count it instead of scanning."""
    _name = "laundry.transfer.count"
    _description = "Receive by Counting"

    transfer_id = fields.Many2one("laundry.transfer", required=True, readonly=True)
    number = fields.Integer(string="Pieces Counted", required=True)

    def action_apply(self):
        self.ensure_one()
        self.transfer_id._receive_count(self.number)
        return CLOSE


class LaundryStopDone(models.TransientModel):
    """What the driver fills in at the door."""
    _name = "laundry.stop.done"
    _description = "Stop Done"

    stop_id = fields.Many2one("laundry.stop", required=True, readonly=True)
    company_id = fields.Many2one("res.company", related="stop_id.company_id")
    currency_id = fields.Many2one("res.currency", related="stop_id.currency_id")
    kind = fields.Selection(related="stop_id.kind")
    address = fields.Char(related="stop_id.address")
    bags = fields.Integer(default=1)
    pieces = fields.Integer(string="Pieces Counted")
    note = fields.Char()
    to_collect = fields.Monetary(related="stop_id.to_collect")
    amount = fields.Monetary(string="Money Received")
    way = fields.Selection(lambda self: self._ways(), string="Paid By", default=lambda self: (self._ways() or [("", "")])[0][0])
    receiver = fields.Char(string="Handed To")
    piece_ids = fields.Many2many("laundry.piece", string="Only These Tags", help="Empty: the whole order.")
    allowed_ids = fields.Many2many("laundry.piece", compute="_compute_allowed_ids")

    @api.model
    def _ways(self):
        # Drivers have no accounting rights, so they choose from a plain list.
        return [(str(j.id), j.name) for j in self.env["account.journal"].sudo().search([("type", "in", ("cash", "bank", "credit")), ("company_id", "=", self.env.company.id)], order="type desc, sequence, id")]

    @api.model
    def default_get(self, names):
        res = super().default_get(names)
        stop = self.env["laundry.stop"].browse(res.get("stop_id"))
        if stop:
            res["amount"] = stop.to_collect
        return res

    @api.depends("stop_id")
    def _compute_allowed_ids(self):
        for rec in self:
            rec.allowed_ids = rec.stop_id.sudo().order_id.piece_ids.filtered(lambda p: not p.gone and p.stage_id.kind in READY).ids

    def action_done(self):
        self.ensure_one()
        if self.kind == "pickup":
            self.stop_id._picked_up(self.bags, self.pieces, self.note or "")
        else:
            journal = self.env["account.journal"].sudo().browse(int(self.way or 0)).exists()
            if self.piece_ids - self.allowed_ids:
                raise UserError(self.env._("These tags are not on this delivery."))
            self.stop_id._delivered(self.receiver or "", self.amount, journal, self.piece_ids)
        return CLOSE


class LaundryStopFailed(models.TransientModel):
    _name = "laundry.stop.failed"
    _description = "Stop Not Possible"

    stop_id = fields.Many2one("laundry.stop", required=True, readonly=True)
    company_id = fields.Many2one("res.company", related="stop_id.company_id")
    why = fields.Selection([("home", "Nobody Home"), ("address", "Wrong Address"), ("money", "Could Not Pay"), ("later", "Customer Wants Another Day"), ("other", "Other")], string="Reason",
                           required=True, default="home")
    text = fields.Char(string="Remark")
    date = fields.Date(string="Try Again On", help="Empty: do not try again.")
    slot_id = fields.Many2one("laundry.slot", string="Slot", domain="[('company_id', '=', company_id)]")

    def action_apply(self):
        self.ensure_one()
        label = dict(self._fields["why"]._description_selection(self.env))[self.why]
        self.stop_id._failed(": ".join(filter(None, [label, self.text])), self.date, self.slot_id)
        return CLOSE


class LaundryClaimSettle(models.TransientModel):
    _name = "laundry.claim.settle"
    _description = "Settle a Claim With Money"
    _inherit = ["laundry.journal.mixin"]

    claim_id = fields.Many2one("laundry.claim", required=True, readonly=True)
    company_id = fields.Many2one(related="claim_id.company_id")
    currency_id = fields.Many2one(related="claim_id.currency_id")
    amount = fields.Monetary(related="claim_id.amount")
    journal_id = fields.Many2one("account.journal", string="Paid From", domain=MONEY, default=lambda self: self._first_journal(self.env.company),
                                 help="Used for the part that is not taken off an unpaid invoice.")

    def action_apply(self):
        self.ensure_one()
        self.claim_id._settle(self.journal_id)
        return CLOSE


class LaundryLinenCount(models.TransientModel):
    """Count the linen at the customer and write down what is not there."""
    _name = "laundry.linen.count"
    _description = "Linen Count"

    customer_id = fields.Many2one("laundry.customer", required=True, domain="[('kind', '=', 'business')]")
    company_id = fields.Many2one(related="customer_id.company_id")
    line_ids = fields.One2many("laundry.linen.count.line", "wizard_id", string="Items")
    charge = fields.Boolean(string="Charge What Is Missing", help="Makes an order with the replacement price of each missing item.")

    @api.onchange("customer_id")
    def _onchange_customer_id(self):
        self.line_ids = [(5, 0, 0)] + [(0, 0, {"garment_id": item.id, "expected": them, "counted": them, "price": item.replace_price})
                                       for item, (_us, them) in self.env["laundry.linen"]._balance(self.customer_id).items()]

    def action_apply(self):
        self.ensure_one()
        Linen, lost = self.env["laundry.linen"], []
        balance = Linen._balance(self.customer_id)
        for line in self.line_ids:
            diff = line.counted - balance.get(line.garment_id, (0, 0))[1]
            if diff:
                Linen.create({"customer_id": self.customer_id.id, "garment_id": line.garment_id.id, "kind": "count", "quantity": diff})
            if diff < 0 and self.charge and line.price > 0:
                lost.append((line, -diff))
        if not lost:
            return {"type": "ir.actions.act_window", "name": self.env._("Linen"), "res_model": "laundry.linen", "view_mode": "list,form", "domain": [("customer_id", "=", self.customer_id.id)]}
        branch = self.customer_id.branch_id or self.env["laundry.branch"]._get(self.company_id)
        order = self.env["laundry.order"].create({"customer_id": self.customer_id.id, "branch_id": branch.id, "line_ids": [(0, 0, {
            "kind": "fee", "name": self.env._("Missing: %s", line.garment_id.name), "quantity": number, "price_unit": line.price, "tax_ids": [(6, 0, branch.fee_tax_ids.ids)]}) for line, number in lost]})
        order.action_receive()
        return order._open_form()


class LaundryLinenCountLine(models.TransientModel):
    _name = "laundry.linen.count.line"
    _description = "Linen Count Line"

    wizard_id = fields.Many2one("laundry.linen.count", required=True, ondelete="cascade")
    garment_id = fields.Many2one("laundry.garment", string="Item", required=True, domain="[('linen', '=', True)]")
    expected = fields.Integer(string="Should Be There", readonly=True)
    counted = fields.Integer()
    price = fields.Float(string="Replacement Price")
