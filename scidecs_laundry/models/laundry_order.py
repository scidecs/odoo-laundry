# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_round

from . import code128, compat
from .account import NOT_PAID
from .laundry_branch import READY

KINDS = [("service", "Garment"), ("product", "Product"), ("package", "Package"), ("plan", "Member Plan"), ("fee", "Fee")]
MANAGER = "scidecs_laundry.group_laundry_manager"
DISCOUNTED = ("service", "product", "package", "plan")


class LaundryOrder(models.Model):
    """What a customer brings and pays. It becomes one Odoo invoice with exactly the same total."""
    _name = "laundry.order"
    _description = "Laundry Order"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Order No.", required=True, readonly=True, copy=False, default="New", index=True)
    customer_id = fields.Many2one("laundry.customer", required=True, check_company=True, tracking=True, index=True, ondelete="restrict")
    phone = fields.Char(related="customer_id.phone")
    care_note = fields.Text(related="customer_id.note", string="Care Notes")
    partner_id = fields.Many2one("res.partner", string="Bill To", compute="_compute_partner_id", store=True, readonly=False, required=True, precompute=True, ondelete="restrict")
    branch_id = fields.Many2one("laundry.branch", string="Shop", required=True, check_company=True, index=True, domain="[('kind', '!=', 'plant'), ('company_id', '=', company_id)]",
                                default=lambda self: self.env["laundry.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True, precompute=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    staff_id = fields.Many2one("laundry.staff", string="Taken By", check_company=True, default=lambda self: self.env["laundry.staff"]._me())
    state = fields.Selection([("draft", "New"), ("work", "In Work"), ("ready", "Ready"), ("part", "Partly Handed Over"), ("delivered", "Handed Over"), ("cancelled", "Cancelled")],
                             string="Status", default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)
    received_at = fields.Datetime(string="Received", readonly=True, copy=False, index=True)
    express = fields.Boolean()
    promised_at = fields.Datetime(string="Promised For", compute="_compute_promised_at", store=True, readonly=False, tracking=True, index=True)
    ready_at = fields.Datetime(string="Ready Since", readonly=True, copy=False)
    all_ready = fields.Boolean(string="Everything Ready", readonly=True, copy=False)
    delivered_at = fields.Datetime(string="Handed Over On", readonly=True, copy=False)
    receiver = fields.Char(string="Collected By", readonly=True, copy=False)
    hours = fields.Float(string="Hours Until Ready", readonly=True, copy=False, **compat.aggregator("avg"))
    is_late = fields.Boolean(string="Late", compute="_compute_is_late")
    note = fields.Text(string="Instructions")
    line_ids = fields.One2many("laundry.order.line", "order_id", string="Lines", copy=True)
    piece_ids = fields.One2many("laundry.piece", "order_id", string="Tags")
    piece_count = fields.Integer(string="Pieces", compute="_compute_piece_count", store=True)
    tag_no = fields.Integer(readonly=True, copy=False)
    stop_ids = fields.One2many("laundry.stop", "order_id", string="Pickup and Delivery")
    claim_ids = fields.One2many("laundry.claim", "order_id", string="Claims")
    claim_count = fields.Integer(compute="_compute_counts")
    stop_count = fields.Integer(compute="_compute_counts")
    progress = fields.Char(compute="_compute_progress")
    ready_told = fields.Datetime(string="Customer Told", readonly=True, copy=False)
    reminded_at = fields.Datetime(string="Last Reminder", readonly=True, copy=False)
    remind_count = fields.Integer(string="Reminders", readonly=True, copy=False)
    storage_days = fields.Integer(string="Storage Days to Charge", compute="_compute_storage")
    storage_due = fields.Monetary(string="Storage Fee", compute="_compute_storage")
    storage_charged = fields.Integer(readonly=True, copy=False)
    parent_id = fields.Many2one("laundry.order", string="Belongs To", readonly=True, copy=False, index="btree_not_null", ondelete="set null")

    # The bill
    bill_state = fields.Selection([("open", "Not Invoiced"), ("done", "Invoiced")], string="Bill", default="open", required=True, readonly=True, copy=False, tracking=True, index=True)
    monthly = fields.Boolean(string="On the Monthly Invoice", readonly=True, copy=False)
    monthly_id = fields.Many2one("laundry.monthly", string="Monthly Invoice", readonly=True, copy=False, index="btree_not_null", ondelete="restrict")
    tax_mode = fields.Char(readonly=True, copy=False)
    code_offer_id = fields.Many2one("laundry.offer", string="Offer From Code", readonly=True, copy=False, check_company=True)
    no_offer = fields.Boolean(string="No Automatic Offer", copy=False)
    offer_id = fields.Many2one("laundry.offer", string="Offer", compute="_compute_offer_id", store=True, copy=False)
    discount_note = fields.Char(string="Discount Used", compute="_compute_offer_id", store=True)
    bonus_use = fields.Monetary(string="Use Extra Credit", copy=False)
    paid_use = fields.Monetary(string="Use Paid Credit", copy=False)
    credit_paid = fields.Monetary(related="customer_id.credit_paid", string="Paid Credit Left")
    credit_bonus = fields.Monetary(related="customer_id.credit_bonus", string="Extra Credit Left")
    credit_use_ids = fields.One2many("laundry.credit.use", "order_id", readonly=True)
    amount_before = fields.Monetary(string="Before Discounts", compute="_compute_amounts", store=True)
    amount_off = fields.Monetary(string="Discounts", compute="_compute_amounts", store=True)
    bonus_applied = fields.Monetary(string="Extra Credit Used", compute="_compute_amounts", store=True)
    amount_untaxed = fields.Monetary(string="Before Tax", compute="_compute_amounts", store=True)
    amount_tax = fields.Monetary(string="Tax", compute="_compute_amounts", store=True)
    amount_total = fields.Monetary(string="Total", compute="_compute_amounts", store=True, tracking=True)
    payment_ids = fields.One2many("account.payment", "laundry_order_id", string="Payments", readonly=True)
    amount_paid = fields.Monetary(string="Paid", compute="_compute_balance", store=True)
    balance = fields.Monetary(string="To Pay", compute="_compute_balance", store=True)
    invoice_id = fields.Many2one("account.move", string="Invoice", readonly=True, copy=False, index=True)
    commission_ids = fields.One2many("laundry.commission", "order_id", groups=MANAGER)

    @api.depends("customer_id")
    def _compute_partner_id(self):
        for order in self:
            order.partner_id = order.customer_id.sudo().partner_id

    @api.depends("line_ids.service_id", "line_ids.kind", "express", "branch_id")
    def _compute_promised_at(self):
        for order in self:
            if order.state != "draft" and order.promised_at:
                order.promised_at = order.promised_at
                continue
            days = [line.service_id.days for line in order.line_ids if line.kind == "service" and line.service_id]
            branch = order.branch_id
            longest = max(days, default=0)
            order.promised_at = branch._promise(min(longest, branch.express_days) if order.express else longest, order.received_at) if days and branch else False

    @api.depends("promised_at", "state", "all_ready")
    def _compute_is_late(self):
        now = self.env["laundry.branch"]._now()
        for order in self:
            order.is_late = bool(order.promised_at and order.promised_at < now and order.state in ("work", "part") and not order.all_ready)

    @api.depends("line_ids.pieces", "line_ids.kind")
    def _compute_piece_count(self):
        for order in self:
            order.piece_count = sum(line.pieces for line in order.line_ids if line.kind == "service")

    def _compute_counts(self):
        for order in self:
            order.claim_count, order.stop_count = len(order.claim_ids), len(order.stop_ids)

    @api.depends("piece_ids.stage_id", "piece_ids.gone")
    def _compute_progress(self):
        for order in self:
            here = order.piece_ids.filtered(lambda p: not p.gone and p.stage_id.kind != "done")
            parts = ["%s %s" % (sum(p.count for p in here if p.stage_id == stage), stage.name) for stage in here.stage_id.sorted("sequence")]
            order.progress = ", ".join(parts)

    @api.depends("ready_at", "all_ready", "storage_charged", "state")
    def _compute_storage(self):
        for order in self:
            branch = order.branch_id
            days = 0
            if order.ready_at and order.all_ready and order.state in ("ready", "part") and branch.storage_fee:
                days = max((branch._today() - branch._local(order.ready_at).date()).days - branch.storage_free_days - order.storage_charged, 0)
            order.storage_days, order.storage_due = days, days * branch.storage_fee

    # ------------------------------------------------------------------ rights
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            branch = self.env["laundry.branch"].browse(vals.get("branch_id")) or self.env["laundry.branch"]._get()
            if not self.env.su and not self.env.context.get("laundry_quote"):
                vals.pop("name", None)
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].with_company(branch.company_id).next_by_code("laundry.order") or "New"
            if not self.env.su:
                for key in self.OWN - {"name"}:
                    vals.pop(key, None)
            vals["tax_mode"] = compat.document_tax_mode(branch.company_id.sudo())
            vals["monthly"] = self.env["laundry.customer"].sudo().browse(vals.get("customer_id")).monthly
        return super().create(vals_list)

    # Set by the app only; everything else is fixed once an order is invoiced.
    OWN = {"state", "bill_state", "monthly", "monthly_id", "invoice_id", "tax_mode", "name", "code_offer_id", "offer_id", "discount_note", "amount_total", "amount_untaxed",
           "amount_tax", "amount_before", "amount_off", "bonus_applied", "amount_paid", "balance", "company_id", "received_at", "ready_at", "all_ready", "delivered_at",
           "receiver", "tag_no", "storage_charged", "ready_told", "reminded_at", "remind_count", "parent_id", "hours", "piece_count"}
    FIXED = {"customer_id", "partner_id", "branch_id", "line_ids", "no_offer", "bonus_use", "paid_use", "express"}

    def write(self, vals):
        if not self.env.su:
            if self.OWN & set(vals):
                raise AccessError(self.env._("Use the buttons on the order."))
            if self.FIXED & set(vals):
                self._check_open()
            if {"customer_id", "partner_id", "branch_id"} & set(vals) and any(o.state != "draft" or o._live_payments() for o in self):
                raise UserError(self.env._("The customer and the shop can't change after the order was received or paid."))
        res = super().write(vals)
        if "customer_id" in vals:
            for order in self.sudo():
                order.monthly = order.customer_id.monthly
        if "line_ids" in vals:
            self._sync_pieces()
        return res

    @api.constrains("bonus_use", "paid_use")
    def _check_credit(self):
        if any(o.bonus_use < 0 or o.paid_use < 0 for o in self):
            raise ValidationError(self.env._("Credit used can't be negative."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_new(self):
        for order in self:
            if order.state != "draft" or order.sudo().payment_ids:
                raise UserError(self.env._("%s was already received and can't be deleted. Cancel it instead.", order.name))

    def _check_open(self):
        for order in self:
            if order.bill_state != "open" or order.state == "cancelled":
                raise UserError(self.env._("%s is already invoiced or cancelled.", order.name))

    # ------------------------------------------------------------------ receive, tags and progress
    def action_receive(self):
        """The customer hands the clothes over: every piece gets a tag."""
        compat.check_access(self, "write")
        for order in self:
            if order.state != "draft":
                raise UserError(self.env._("%s was already received.", order.name))
            if not order.line_ids:
                raise UserError(self.env._("Add at least one garment or product."))
            order.line_ids._check_prices()
            promised = order.promised_at
            order.sudo().write({"state": "work", "received_at": self.env["laundry.branch"]._now()})
            if promised:
                order.sudo().promised_at = promised
            if order.stop_ids:
                order._delivery_fee()
            order._sync_pieces()
            for line in order.line_ids.filtered(lambda l: l.kind == "service"):
                self.env["laundry.linen"]._note(order.customer_id, line.garment_id, "taken", line.pieces, order)
        return True

    def _sync_pieces(self):
        for order in self.filtered(lambda o: o.state in ("work", "ready", "part")):
            order.sudo().line_ids._make_pieces()
            order._refresh()

    def _next_tag(self):
        self.ensure_one()
        self.sudo().tag_no += 1
        return "%s-%02d" % (self.name, self.tag_no)

    def _refresh(self):
        """Work out the status again from where the pieces are."""
        now = self.env["laundry.branch"]._now()
        for order in self.sudo():
            if order.state in ("draft", "cancelled"):
                continue
            live = order.piece_ids.filtered(lambda p: not p.gone)
            here = live.filtered(lambda p: p.stage_id.kind != "done")
            ready = bool(here) and all(p.stage_id.kind in READY and p.branch_id == order.branch_id and not p.transfer_id for p in here)
            if not here and (order.piece_ids or order.bill_state == "done"):
                state = "delivered"
            elif here and here != live:
                state = "part"
            else:
                state = "ready" if ready else "work"
            vals = {"state": state, "all_ready": ready}
            if ready and not order.all_ready:
                vals["ready_at"] = now
                if not order.delivered_at and order.received_at:  # clothes that come back later don't change it
                    vals["hours"] = (now - order.received_at).total_seconds() / 3600.0
            elif not ready and here and not order.delivered_at:
                vals.update(ready_at=False, hours=0.0)
            if state == "delivered" and not order.delivered_at:
                vals["delivered_at"] = now
            order.write({k: v for k, v in vals.items() if order[k] != v})

    def _missing_now(self):
        """What is not packed yet, in words, for the person who packs."""
        self.ensure_one()
        return [{"code": p.name, "what": p._what(), "where": p.where} for p in self.sudo().piece_ids
                if not p.gone and (p.missing or p.transfer_id or p.stage_id.kind not in READY + ("done",))]

    # ------------------------------------------------------------------ hand over
    def _due_for(self, pieces):
        """What must be paid before these pieces leave, together with what left before."""
        self.ensure_one()
        order = self.sudo()
        if order.monthly:
            return 0.0
        if order.bill_state == "done":
            return order.balance
        live = order.piece_ids.filtered(lambda p: not p.gone)
        out = live.filtered(lambda p: p.stage_id.kind == "done") | pieces.sudo()
        if live and live <= out:
            return order.balance
        value = sum(line.price_total for line in order.line_ids if line.kind != "service")
        for line in order.line_ids.filtered(lambda l: l.kind == "service"):
            total = sum(line.piece_ids.mapped("count"))
            value += line.price_total * sum(p.count for p in out if p.line_id == line) / total if total else 0.0
        return order.currency_id.round(value - order.amount_paid - order.paid_use)

    def _deliver(self, pieces, receiver=""):
        """Hand pieces to the customer. The bill is finished with the last piece."""
        self.ensure_one()
        order = self.sudo()
        self.env.cr.execute("UPDATE laundry_order SET write_date = write_date WHERE id = %s", [self.id])
        pieces = pieces.sudo().filtered(lambda p: not p.gone and p.stage_id.kind != "done")
        if not pieces or pieces.order_id != order:
            raise UserError(self.env._("Choose the pieces to hand over."))
        wrong = pieces.filtered(lambda p: p.stage_id.kind not in READY or p.branch_id != order.branch_id or p.transfer_id)
        if wrong:
            raise UserError(self.env._("Not ready yet: %s.", ", ".join("%s (%s)" % (p.name, p.where) for p in wrong[:10])))
        due = self._due_for(pieces)
        manager = not self.env.context.get("laundry_driver") and (self.env.su or self.env.user.has_group(MANAGER))
        if order.currency_id.compare_amounts(due, 0) > 0 and not manager:
            others = max(order.customer_id.owes - max(order._due_for(pieces.browse()), 0) if order.state == "part" or order.bill_state == "done" else order.customer_id.owes, 0)
            if order.currency_id.compare_amounts(others + due, order.customer_id.pay_later_limit) > 0:
                raise UserError(self.env._("%(amount)s must be paid first. %(customer)s may owe up to %(limit)s.", amount=order.branch_id._money(others + due),
                                           customer=order.customer_id.name, limit=order.branch_id._money(order.customer_id.pay_later_limit)))
        for piece in pieces:
            self.env["laundry.linen"]._note(order.customer_id, piece.garment_id, "given", piece.count, order)
        pieces._move(self.env["laundry.stage"]._kind("done", order.company_id))
        if receiver:
            order.receiver = receiver
        self.message_post(body=self.env._("Handed over: %(tags)s%(who)s", tags=", ".join(pieces.mapped("name")), who=" (%s)" % receiver if receiver else ""))
        if order.state == "delivered" and not order.monthly and order.bill_state == "open":
            self.with_context(laundry_handed=True)._finish_bill()
        return True

    def action_deliver(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Hand Over"), "res_model": "laundry.handover", "view_mode": "form", "target": "new",
                "context": {"default_order_id": self.id}}

    def action_plan_delivery(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Delivery"), "res_model": "laundry.stop", "view_mode": "form", "target": "new",
                "context": {"default_kind": "delivery", "default_customer_id": self.customer_id.id, "default_order_id": self.id, "default_branch_id": self.branch_id.id}}

    def _barcode(self):
        return code128.picture(self.name)

    def action_cancel(self):
        """Clothes go back untouched, or the order was a mistake."""
        for order in self:
            order._check_open()
            if order.piece_ids.filtered(lambda p: p.stage_id.kind == "done" and not p.gone):
                raise UserError(self.env._("Part of %s was already handed over.", order.name))
            if order.piece_ids.transfer_id:
                raise UserError(self.env._("Pieces of %s are on the way to another place. Receive them first.", order.name))
            if order.state != "draft":
                for line in order.line_ids.filtered(lambda l: l.kind == "service"):
                    self.env["laundry.linen"]._note(order.customer_id, line.garment_id, "taken", -line.pieces, order)
            order.piece_ids.sudo().write({"gone": "cancelled", "rack_id": False})
            order.stop_ids.sudo().filtered(lambda s: s.state == "planned").write({"state": "cancelled"})
            order.sudo().write({"state": "cancelled", "bonus_use": 0, "paid_use": 0, "all_ready": False})

    def action_back_to_new(self):
        for order in self:
            if order.state != "cancelled":
                raise UserError(self.env._("%s is not cancelled.", order.name))
            order.sudo().piece_ids.unlink()
            order.sudo().write({"state": "draft", "received_at": False, "ready_at": False})

    # ------------------------------------------------------------------ messages, waiting and storage
    def _fill(self, text):
        self.ensure_one()
        branch = self.branch_id
        for key, value in {"customer": self.customer_id.name, "order": self.name, "shop": branch.name, "amount": branch._money(max(self.balance + self.storage_due, 0)),
                           "date": branch._local(self.ready_at).strftime("%d %b") if self.ready_at else ""}.items():
            text = text.replace("{%s}" % key, value or "")
        return text

    def action_whatsapp_ready(self):
        self.ensure_one()
        action = self.customer_id._whatsapp(self._fill(self.branch_id.ready_text or ""))
        self.sudo().ready_told = fields.Datetime.now()
        return action

    def action_whatsapp_remind(self):
        self.ensure_one()
        action = self.customer_id._whatsapp(self._fill(self.branch_id.remind_text or ""))
        self.sudo().write({"reminded_at": fields.Datetime.now(), "remind_count": self.remind_count + 1})
        return action

    def action_storage_fee(self):
        """Charge the days after the free ones. An invoiced order gets a small order of its own for it."""
        self.ensure_one()
        compat.check_access(self, "write")
        days = self.storage_days
        if not days:
            raise UserError(self.env._("No storage fee is due for %s.", self.name))
        order = self
        if self.bill_state == "done" or self.monthly:
            order = self.sudo().create({"customer_id": self.customer_id.id, "branch_id": self.branch_id.id, "parent_id": self.id}).with_env(self.env)
        self.env["laundry.order.line"].create({"order_id": order.id, "kind": "fee", "name": self.env._("Storage of %s", self.name), "quantity": days, "price_unit": self.branch_id.storage_fee,
                                               "tax_ids": [(6, 0, self.branch_id.fee_tax_ids.ids)]})
        self.sudo().storage_charged += days
        if order != self:
            order.action_receive()
            return order._open_form()

    def _delivery_fee(self):
        """Add the fee for bringing or fetching, unless the customer does not pay one."""
        self.ensure_one()
        branch, plan = self.branch_id, self.customer_id._membership().sudo().plan_id
        fee, name = branch.delivery_fee, self.env._("Pickup and Delivery")
        if not fee or self.monthly or plan.free_delivery or (branch.free_delivery_from and self.amount_total >= branch.free_delivery_from) or self.line_ids.filtered(
                lambda l: l.kind == "fee" and l.name == name):
            return
        self.env["laundry.order.line"].create({"order_id": self.id, "kind": "fee", "name": name, "price_unit": fee, "tax_ids": [(6, 0, branch.fee_tax_ids.ids)]})

    # ------------------------------------------------------------------ price: offer, member plan, manual discount, extra credit
    def _priced_lines(self):
        """Lines that offers, member plans and extra credit can lower."""
        return self.line_ids.filtered(lambda l: l.kind in DISCOUNTED and l._open_qty() > 0)

    def _member_off(self, rest):
        customer = self.customer_id.sudo()._origin
        if not customer:
            return {}, ""
        plan = customer._membership(self._day()).sudo().plan_id
        return {line: rest[line] * plan.discount / 100.0 for line in rest if line.kind == "service"} if plan.discount else {}, plan.name or ""

    def _day(self):
        """The day that counts for offers and member plans."""
        branch = self.branch_id or self.env["laundry.branch"]._get()
        return branch._local(self.received_at or branch._now()).date()

    def _offer_off(self, offer, rest, member):
        """What an offer takes off each line, together with, or instead of, the member discount."""
        alone = offer._amounts(list(rest), rest)
        if not offer.with_member:
            return alone
        left = {line: rest[line] - member.get(line, 0.0) for line in rest}
        extra = offer._amounts(list(rest), left)
        return {line: member.get(line, 0.0) + extra.get(line, 0.0) for line in rest} if extra else {}

    @api.depends("customer_id", "branch_id", "received_at", "no_offer", "code_offer_id", "line_ids.kind", "line_ids.service_id", "line_ids.garment_id", "line_ids.product_id",
                 "line_ids.quantity", "line_ids.pieces", "line_ids.price_unit", "line_ids.package_qty")
    def _compute_offer_id(self):
        for order in self:
            rest = {line: line._open_qty() * line.price_unit for line in order._priced_lines()}
            member, note = order._member_off(rest)
            best, best_off, best_note = self.env["laundry.offer"], sum(member.values()), note if member else ""
            offers = order.code_offer_id
            if not offers and not order.no_offer and rest and order.company_id:
                offers = self.env["laundry.offer"].search([("company_id", "=", order.company_id.id), ("code", "in", (False, ""))])
            for offer in offers:
                if not rest or offer._why_not(order):
                    continue
                off = sum(order._offer_off(offer, rest, member).values())
                if off > best_off + 0.0001:
                    best, best_off = offer, off
                    best_note = "%s + %s" % (note, offer.name) if offer.with_member and member else offer.name
            order.offer_id, order.discount_note = best, best_note

    def _units(self):
        """Per line: (unit price after discounts, unit price after extra credit too), for the part no package covers.

        Unit prices are rounded to the price precision, so the invoice line needs no discount and comes out the same.
        """
        self.ensure_one()
        digits = self.env["decimal.precision"].precision_get("Product Price")
        rest = {line: line._open_qty() * line.price_unit for line in self._priced_lines()}
        member, _note = self._member_off(rest)
        off = self._offer_off(self.offer_id, rest, member) if self.offer_id else member
        before = {}
        for line in self.line_ids:
            if line in rest:
                unit = max(rest[line] - off.get(line, 0.0), 0.0) / line._open_qty() * (1 - line.discount / 100.0)
            else:
                unit = line.price_unit * (1 - line.discount / 100.0)
            before[line] = float_round(unit, precision_digits=digits)
        after = dict(before)
        if self.bonus_use > 0 and rest:
            lines = self.line_ids.filtered(lambda l: l in rest)
            total = self._totals(lines, before)[2]
            covered = self._totals(lines, {l: 0.0 for l in lines})[2]
            if total - covered > 0:
                keep = max(total - covered - self.bonus_use, 0.0) / (total - covered)
                for line in lines:
                    # Rounded up: the bill never drops by more than the extra credit given.
                    after[line] = min(float_round(before[line] * keep, precision_digits=digits, rounding_method="UP"), before[line])
        return before, after

    def _totals(self, lines, units):
        """Odoo's own invoice tax engine, so the invoice gives the same figures."""
        lines = lines.sorted(lambda l: (l.sequence, l.id or l._origin.id or 0))
        if not lines:
            return 0.0, 0.0, 0.0
        return compat.tax_totals([(l, l._bill_product(), l.tax_ids, unit, quantity) for l in lines for quantity, unit in l._parts(units[l])],
                                 self.partner_id, self.currency_id, self.company_id, self.tax_mode)

    @api.depends("line_ids.net_unit", "line_ids.before_unit", "line_ids.quantity", "line_ids.package_qty", "line_ids.extra_unit", "line_ids.price_unit", "line_ids.tax_ids", "line_ids.sequence")
    def _compute_amounts(self):
        for order in self:
            lines = order.line_ids
            order.amount_untaxed, order.amount_tax, order.amount_total = order._totals(lines, {l: l.net_unit for l in lines})
            middle = order._totals(lines, {l: l.before_unit for l in lines})[2]
            order.bonus_applied = max(middle - order.amount_total, 0.0)
            order.amount_before = order._totals(lines, {l: l.price_unit for l in lines})[2]
            order.amount_off = order.amount_before - middle

    def _money_lines(self):
        """Receivable lines of the payments on this order."""
        return self._live_payments()._laundry_party_line()

    def _live_payments(self):
        return self.sudo().payment_ids.filtered(lambda p: p.state not in NOT_PAID)

    @api.depends("amount_total", "paid_use", "state", "bill_state", "monthly", "payment_ids.state", "payment_ids.amount", "payment_ids.move_id.line_ids.amount_residual",
                 "invoice_id.amount_residual", "invoice_id.state")
    def _compute_balance(self):
        for order in self:
            payments = order._live_payments()
            order.amount_paid = sum(p.amount if p.payment_type == "inbound" else -p.amount for p in payments)
            invoice = order.sudo().invoice_id
            if order.state == "cancelled":
                order.balance = -order.amount_paid
            elif order.monthly:
                order.balance = 0.0
            elif invoice.state == "posted":
                # Also sees what an accountant registers on the invoice itself.
                order.balance = invoice.amount_residual + sum(order._money_lines().mapped("amount_residual"))
            else:
                order.balance = order.amount_total - order.paid_use - order.amount_paid

    # ------------------------------------------------------------------ buttons of the bill
    def _open_form(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "laundry.order", "view_mode": "form", "res_id": self.id}

    def action_use_packages(self):
        """Cover what a package of the customer can cover, the one that ends first in front."""
        for order in self:
            order._check_open()
            for line in order.line_ids.filtered(lambda l: l.kind == "service" and not l.package_id):
                package = order.customer_id._package_for(line.garment_id, line.service_id, order._day())
                if package:
                    line.sudo().write({"package_id": package.id, "package_qty": min(package.left, line.quantity)})

    def action_no_packages(self):
        self._check_open()
        self.line_ids.sudo().filtered("package_id").write({"package_id": False, "package_qty": 0})

    def action_use_credit(self):
        """Extra credit first, because it can expire, then paid credit."""
        for order in self:
            order._check_open()
            if order.monthly:
                raise UserError(self.env._("This customer gets a monthly invoice."))
            order.write({"bonus_use": 0, "paid_use": 0})
            priced = order._priced_lines()
            room = order._totals(priced, {l: l.before_unit for l in priced})[2] - order._totals(priced, {l: 0.0 for l in priced})[2]
            order.bonus_use = min(order.credit_bonus, max(room, 0))
            order.paid_use = min(order.credit_paid, max(order.amount_total - order.amount_paid, 0))

    def action_no_credit(self):
        self.write({"bonus_use": 0, "paid_use": 0})

    def action_enter_code(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Offer Code"), "res_model": "laundry.code", "view_mode": "form",
                "target": "new", "context": {"default_order_id": self.id}}

    def _use_code(self, code):
        self._check_open()
        offer = self.env["laundry.offer"]._find_code(code, self.company_id)
        why = offer._why_not(self)
        if why:
            raise UserError(self.env._("%(offer)s can't be used here: %(why)s.", offer=offer.name, why=why))
        self.sudo().code_offer_id = offer
        if self.offer_id != offer:
            self.sudo().code_offer_id = False
            raise UserError(self.env._("%s takes nothing off this order, or the customer already has a better discount.", offer.name))

    def action_remove_code(self):
        self._check_open()
        self.sudo().code_offer_id = False

    def action_pay(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Payment"), "res_model": "laundry.payment", "view_mode": "form",
                "target": "new", "context": {"default_order_id": self.id}}

    def action_view_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Invoice"), "res_model": "account.move", "view_mode": "form", "res_id": self.invoice_id.id}

    def action_view_pieces(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Tags of %s", self.name), "res_model": "laundry.piece", "view_mode": "list,form", "domain": [("order_id", "=", self.id)]}

    def action_view_claims(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Claims"), "res_model": "laundry.claim", "view_mode": "list,form", "domain": [("order_id", "=", self.id)],
                "context": {"default_order_id": self.id}}

    def action_view_stops(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Pickup and Delivery"), "res_model": "laundry.stop", "view_mode": "list,form", "domain": [("order_id", "=", self.id)]}

    def action_new_claim(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Claim"), "res_model": "laundry.claim", "view_mode": "form", "context": {"default_order_id": self.id}}

    def action_print_receipt(self):
        return self.env.ref("scidecs_laundry.report_receipt").report_action(self)

    def action_print_tags(self):
        return self.env.ref("scidecs_laundry.report_tag").report_action(self.piece_ids.filtered(lambda p: not p.gone))

    def action_print_bill(self):
        return self.env.ref("scidecs_laundry.report_bill").report_action(self)

    # ------------------------------------------------------------------ payments and invoice
    def _register_payment(self, amount, journal, inbound=True, reference=""):
        self.ensure_one()
        compat.check_access(self, "write")
        if self.monthly and inbound:
            raise UserError(self.env._("%s is paid with the monthly invoice.", self.name))
        limit = self.balance if inbound else -self.balance
        if self.currency_id.compare_amounts(amount, limit) > 0:
            raise UserError(self.env._("Only %(amount)s is open on %(order)s. Use Add Credit to take more.", amount=self.branch_id._money(max(limit, 0)), order=self.name)
                            if inbound else self.env._("Only %s can be given back.", self.branch_id._money(max(limit, 0))))
        payment = self.branch_id._pay(self.sudo().partner_id, amount, journal, " ".join(filter(None, [self.name, reference])), inbound=inbound, laundry_order_id=self.id)
        self.message_post(body=(self.env._("Payment of %(amount)s recorded (%(journal)s).", amount=self.branch_id._money(amount), journal=journal.sudo().name)
                                if inbound else self.env._("%s given back.", self.branch_id._money(amount))))
        self._reconcile()
        return payment

    def _reconcile(self):
        for order in self.sudo():
            lines = order._money_lines().filtered(lambda l: l.partner_id == order.partner_id)
            if order.invoice_id.state == "posted" and not order.monthly:
                lines |= order.invoice_id.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
            lines = lines.filtered(lambda l: not l.reconciled and l.parent_state == "posted")
            for account in lines.account_id:
                todo = lines.filtered(lambda l: l.account_id == account)
                if any(l.balance > 0 for l in todo) and any(l.balance < 0 for l in todo):
                    todo.reconcile()

    def _invoice_vals(self, partner=None, lines=None, origin=None):
        """Values of the invoice. A monthly invoice gives its own lines and origin."""
        order = self[:1]
        vals = {
            "move_type": "out_invoice", "partner_id": (partner or order.partner_id).id, "company_id": order.company_id.id, "currency_id": order.currency_id.id,
            "invoice_origin": origin or order.name, "invoice_date": order.branch_id._today(),
            # The taxes on the order are the ones on the invoice.
            "fiscal_position_id": False, "invoice_line_ids": [(0, 0, dict(line, sequence=i)) for i, line in enumerate(lines if lines is not None else order._invoice_lines(), 1)]}
        if lines is None:
            vals.update(laundry_order_id=order.id, invoice_payment_term_id=False)
        if "invoice_cash_rounding_id" in self.env["account.move"]._fields:
            vals["invoice_cash_rounding_id"] = False
        if order.tax_mode:
            vals["document_tax_mode"] = order.tax_mode
        if "l10n_in_state_id" in self.env["account.move"]._fields and order.company_id.country_id.code == "IN" and order.company_id.state_id:
            vals["l10n_in_state_id"] = order.company_id.state_id.id  # the service is given at the shop
        return vals

    def _invoice_lines(self):
        self.ensure_one()
        out = []
        for line in self.line_ids.sorted(lambda l: (l.sequence, l.id)):
            for i, (quantity, unit) in enumerate(line._parts(line.net_unit)):
                covered = line.package_qty and (i or line._open_qty() <= 0)
                out.append({"product_id": line._bill_product().id, "name": line._invoice_text(covered), "quantity": quantity, "price_unit": unit, "discount": 0.0,
                            "tax_ids": [(6, 0, line.tax_ids.ids)]})
        return out

    def action_finish(self):
        """Invoice the order now, use the credit, take products from stock and open packages."""
        compat.check_access(self, "write")
        for order in self:
            if order.state == "draft":
                raise UserError(self.env._("Receive the order first."))
            if order.monthly:
                raise UserError(self.env._("%s goes on the monthly invoice.", order.name))
            self.env.cr.execute("UPDATE laundry_order SET write_date = write_date WHERE id = %s", [order.id])
            order._finish_bill()
        return True

    def _finish_bill(self):
        self.ensure_one()
        self._check_open()
        self._check_ready()
        self.sudo()._finish()

    def _check_ready(self):
        self.ensure_one()
        money = self.branch_id._money
        # Read again after the lock: another order may just have used the credit.
        self.customer_id.invalidate_recordset(["credit_paid", "credit_bonus", "credit_total", "owes", "spent"])
        self.invalidate_recordset(["credit_paid", "credit_bonus"])
        if not self.line_ids:
            raise UserError(self.env._("%s has no lines.", self.name))
        if self.currency_id.compare_amounts(self.bonus_applied, self.credit_bonus) > 0:
            raise UserError(self.env._("%(customer)s has only %(amount)s of extra credit.", customer=self.customer_id.name, amount=money(self.credit_bonus)))
        if self.currency_id.compare_amounts(self.paid_use, self.credit_paid) > 0:
            raise UserError(self.env._("%(customer)s has only %(amount)s of paid credit.", customer=self.customer_id.name, amount=money(self.credit_paid)))
        if self.currency_id.compare_amounts(self.balance, 0) < 0:
            raise UserError(self.env._("More was paid than the order comes to. Lower the credit used or give money back."))
        # Nothing is owed yet while the clothes are still here, unless goods or packages are sold on the order.
        sold = self.line_ids.filtered(lambda l: l.kind in ("product", "package", "plan"))
        if not self.env.context.get("laundry_handed") and sold and self.currency_id.compare_amounts(self.balance, 0) > 0 and not self.env.su and not self.env.user.has_group(MANAGER):
            limit, owed = self.customer_id.pay_later_limit, self.customer_id.owes + self.balance
            if self.currency_id.compare_amounts(owed, limit) > 0:
                raise UserError(self.env._("%(amount)s is still to pay. %(customer)s may owe up to %(limit)s.", amount=money(owed), customer=self.customer_id.name, limit=money(limit)))
        offer = self.offer_id
        if offer.limit_total:
            # Hold the offer while its uses are counted, so the last one is not given twice.
            self.env.cr.execute("UPDATE laundry_offer SET write_date = write_date WHERE id = %s", [offer.id])
        why = offer._why_not(self) if offer else False
        if why:
            raise UserError(self.env._("%(offer)s no longer fits this order: %(why)s.", offer=offer.name, why=why))

    def _finish(self):
        self.ensure_one()
        if any(line.price_total for line in self.line_ids):
            move = self.env["account.move"].with_company(self.company_id).create(self._invoice_vals())
            for ours, theirs in ((self.amount_untaxed, move.amount_untaxed), (self.amount_total, move.amount_total)):
                if self.currency_id.compare_amounts(ours, theirs):
                    raise UserError(self.env._("The invoice comes to %(invoice)s but the order to %(order)s, so nothing was saved. Check the taxes.",
                                               invoice=self.branch_id._money(theirs), order=self.branch_id._money(ours)))
            move.action_post()
            self.invoice_id = move
        self.bill_state = "done"
        self._reconcile()
        lots = self.customer_id._open_lots()
        if self.bonus_applied > 0:
            lots.filtered(lambda l: l.kind == "bonus")._spend(self.bonus_applied, "bill", bill=self, customer=self.customer_id)
        if self.paid_use > 0:
            for lot, take in lots.filtered(lambda l: l.kind == "paid")._spend(self.paid_use, "bill", bill=self, customer=self.customer_id):
                lot._settle(self.invoice_id, take, self.branch_id)
        self._after_invoice()

    def _after_invoice(self):
        """Everything that follows an invoice, also a monthly one."""
        for order in self:
            order.branch_id._stock_out(order._goods(), order.name, usage="customer")
            for line in order.line_ids:
                if line.kind in ("package", "plan"):
                    (line.package_sold_id if line.kind == "package" else line.plan_id)._sell(line)
            self.env["laundry.commission"]._from_order(order)
            branch = order.branch_id
            if branch.cashback_percent and not order.monthly:
                base = sum(l.price_total for l in order._priced_lines())
                self.env["laundry.credit"]._give_bonus(order.customer_id, base * branch.cashback_percent / 100.0, "cashback", self.env._("Credit back from %s", order.name),
                                                       branch.cashback_days, order_id=order.id)
            order._refresh()

    def _goods(self):
        return [(l.product_id, l.quantity) for l in self.line_ids if l.kind == "product"]

    def action_reopen(self):
        """Correct an order after its invoice was cancelled or credited: everything the bill did is undone."""
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only laundry managers can open a bill again."))
        for order in self.sudo():
            if order.monthly:
                raise UserError(self.env._("Open the monthly invoice again instead."))
            if order.bill_state != "done":
                raise UserError(self.env._("%s is not invoiced.", order.name))
            invoice = order.invoice_id
            if invoice and invoice.state != "cancel" and invoice.payment_state != "reversed":
                raise UserError(self.env._("Cancel invoice %s or credit it in full first.", invoice.name))
            order._undo_invoice()
            order.write({"bill_state": "open", "invoice_id": False})
            order._refresh()
            order.message_post(body=self.env._("The bill is open again. Credit, packages, commission and products were put back."))

    def _undo_invoice(self):
        for order in self:
            packages = self.env["laundry.customer.package"].sudo().search([("order_line_id", "in", order.line_ids.ids), ("cancelled", "=", False)])
            if any(p.use_ids for p in packages):
                raise UserError(self.env._("A package sold on %s was already used.", order.name))
            given = self.env["laundry.credit"].sudo().search([("order_id", "=", order.id)])
            if given.use_ids:
                raise UserError(self.env._("Credit given with %s was already used.", order.name))
            packages.write({"cancelled": True})
            self.env["laundry.membership"].sudo().search([("order_line_id", "in", order.line_ids.ids)]).write({"cancelled": True})
            given.unlink()
            order.credit_use_ids.unlink()
            order.commission_ids.filtered(lambda c: c.kind not in ("work", "delivery"))._take_back()
            order.branch_id._stock_out(order._goods(), self.env._("%s, back", order.name), usage="customer", back=True)


class LaundryOrderLine(models.Model):
    _name = "laundry.order.line"
    _description = "Order Line"
    _order = "order_id, sequence, id"
    _check_company_auto = True

    order_id = fields.Many2one("laundry.order", required=True, ondelete="cascade", index=True, check_company=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True, precompute=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one(related="order_id.branch_id", store=True)
    customer_id = fields.Many2one(related="order_id.customer_id", store=True, index=True)
    order_state = fields.Selection(related="order_id.state", store=True, string="Status")
    bill_state = fields.Selection(related="order_id.bill_state", store=True, string="Bill")
    date = fields.Datetime(related="order_id.received_at", store=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, string="Type", required=True, default="service")
    garment_id = fields.Many2one("laundry.garment", check_company=True, ondelete="restrict", index=True)
    category_id = fields.Many2one(related="garment_id.category_id", store=True)
    unit = fields.Selection(related="garment_id.unit")
    service_id = fields.Many2one("laundry.service", check_company=True, ondelete="restrict", index=True)
    product_id = fields.Many2one("product.product", check_company=True, ondelete="restrict", domain="[('sale_ok', '=', True), ('type', '!=', 'service')]")
    package_sold_id = fields.Many2one("laundry.package", string="Package", check_company=True, ondelete="restrict")
    plan_id = fields.Many2one("laundry.plan", string="Member Plan", check_company=True, ondelete="restrict")
    name = fields.Char(string="Description", compute="_compute_name", store=True, readonly=False, required=True, precompute=True)
    pieces = fields.Integer(default=1)
    weight = fields.Float(string="Weight (kg)", digits=(16, 3))
    width = fields.Float(digits=(16, 2))
    length = fields.Float(digits=(16, 2))
    quantity = fields.Float(string="Qty", compute="_compute_quantity", store=True, readonly=False, precompute=True, required=True, digits=compat.QTY_DIGITS)
    extra_ids = fields.Many2many("laundry.extra", string="Extras", check_company=True)
    extra_unit = fields.Float(string="Extras and Express", compute="_compute_extra_unit", store=True, digits=(16, 6), help="Part of the price, still paid when a package covers the piece.")
    price_unit = fields.Monetary(string="Price", compute="_compute_price_unit", store=True, readonly=False, precompute=True)
    tax_ids = fields.Many2many("account.tax", string="Taxes", compute="_compute_tax_ids", store=True, readonly=False, precompute=True,
                               check_company=True, domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]")
    discount = fields.Float(string="Disc. %", digits="Discount")
    package_id = fields.Many2one("laundry.customer.package", string="From Package", check_company=True, index=True, ondelete="restrict", readonly=True, copy=False)
    package_qty = fields.Float(string="Covered", digits=compat.QTY_DIGITS, readonly=True, copy=False)
    before_unit = fields.Float(compute="_compute_units", store=True, digits=(16, 6))
    net_unit = fields.Float(string="Net Price", compute="_compute_units", store=True, digits=(16, 6))
    price_subtotal = fields.Monetary(string="Sales Before Tax", compute="_compute_subtotal", store=True)
    price_total = fields.Monetary(string="Amount", compute="_compute_subtotal", store=True)
    piece_ids = fields.One2many("laundry.piece", "line_id", string="Tags")

    compat.sql_constraints(locals(), (
        "numbers", "CHECK(quantity > 0 AND discount >= 0 AND discount <= 100 AND pieces > 0 AND package_qty >= 0)",
        "Quantities must be above zero, and the discount between 0 and 100."))

    def _bill_product(self):
        self.ensure_one()
        source = {"service": self.service_id, "package": self.package_sold_id, "plan": self.plan_id}.get(self.kind)
        if source is not None:
            return source.sudo().product_id
        return self.env.ref("scidecs_laundry.product_fee") if self.kind == "fee" else self.product_id

    def _open_qty(self):
        """The part of the quantity that no package covers."""
        return max(round(self.quantity - self.package_qty, 3), 0.0)

    def _parts(self, unit):
        """[(quantity, unit price)]: the normal part, and the part from a package that only pays extras and express."""
        self.ensure_one()
        rest = self._open_qty()
        return ([(rest, unit)] if rest > 0 or not self.package_qty else []) + ([(self.package_qty, min(self.extra_unit, self.price_unit))] if self.package_qty else [])

    def _base_price(self):
        self.ensure_one()
        return self.env["laundry.price"]._find(self.garment_id, self.service_id, self.order_id.customer_id.sudo().price_list_id)

    def _extra(self, base):
        self.ensure_one()
        order = self.order_id
        percent = order.branch_id.express_percent if order.express and not order.customer_id.sudo()._origin._membership_free_express(order) else 0.0
        return sum(self.extra_ids.mapped("price")) + base * percent / 100.0

    def _list_price(self):
        """The price without any favour, to see how much discount someone gives."""
        self.ensure_one()
        if self.kind == "service":
            base = self._base_price() or 0.0
            return self.currency_id.round(base + self._extra(base)) if self.currency_id else base + self._extra(base)
        if self.kind == "product":
            return self.product_id.sudo().with_company(self.company_id).lst_price
        return {"package": self.package_sold_id, "plan": self.plan_id}[self.kind].price if self.kind in ("package", "plan") else 0.0

    def _item(self):
        self.ensure_one()
        if self.kind == "service":
            return self.service_id if self.garment_id else self.service_id.browse()
        field = {"product": "product_id", "package": "package_sold_id", "plan": "plan_id"}.get(self.kind)
        return self[field] if field else None

    # One method per field: from Odoo 20, giving a value for one field leaves the others of the same method empty.
    @api.depends("kind", "garment_id", "service_id", "product_id", "package_sold_id", "plan_id")
    def _compute_name(self):
        for line in self:
            item = line._item()
            if line.kind == "service" and item:
                line.name = "%s, %s" % (line.garment_id.name, line.service_id.name)
            else:
                line.name = item.display_name if item else line.name or (self.env._("Fee") if line.kind == "fee" else "")

    @api.depends("kind", "garment_id", "pieces", "weight", "width", "length")
    def _compute_quantity(self):
        for line in self:
            garment = line.garment_id
            if line.kind != "service" or not garment:
                line.quantity = line.quantity or 1.0
            else:
                size = {"kg": line.weight, "sqm": line.pieces * line.width * line.length, "sqft": line.pieces * line.width * line.length}.get(garment.unit, line.pieces)
                line.quantity = max(round(size, 2), garment.min_qty) or 1.0

    @api.depends("kind", "garment_id", "service_id", "extra_ids", "order_id.express", "order_id.customer_id", "order_id.branch_id")
    def _compute_extra_unit(self):
        for line in self:
            line.extra_unit = line._extra(line._base_price() or 0.0) if line.kind == "service" and line.garment_id else 0.0

    @api.depends("kind", "garment_id", "service_id", "product_id", "package_sold_id", "plan_id", "extra_ids", "order_id.express", "order_id.customer_id", "order_id.branch_id")
    def _compute_price_unit(self):
        for line in self:
            line.price_unit = line._list_price() if line._item() else line.price_unit or 0.0

    @api.depends("kind", "garment_id", "service_id", "product_id", "package_sold_id", "plan_id")
    def _compute_tax_ids(self):
        for line in self:
            item, company = line._item(), line.company_id or line.order_id.company_id or self.env.company
            if item:
                taxes = item.sudo().taxes_id if line.kind == "product" else item.tax_ids
                line.tax_ids = taxes.filtered(lambda t: t.company_id == company)
            elif line.kind == "fee" and not line.tax_ids:
                line.tax_ids = line.order_id.branch_id.fee_tax_ids
            else:
                line.tax_ids = line.tax_ids

    @api.onchange("kind")
    def _onchange_kind(self):
        keep = {"service": ("garment_id", "service_id"), "product": ("product_id",), "package": ("package_sold_id",), "plan": ("plan_id",)}.get(self.kind, ())
        for name in ("garment_id", "service_id", "product_id", "package_sold_id", "plan_id"):
            if name not in keep:
                self[name] = False

    @api.depends("quantity", "price_unit", "extra_unit", "discount", "package_qty", "kind", "order_id.offer_id", "order_id.bonus_use", "order_id.customer_id", "order_id.received_at",
                 "order_id.line_ids.quantity", "order_id.line_ids.price_unit", "order_id.line_ids.discount", "order_id.line_ids.kind", "order_id.line_ids.package_qty",
                 "order_id.line_ids.tax_ids", "order_id.line_ids.service_id", "order_id.line_ids.garment_id", "order_id.line_ids.product_id")
    def _compute_units(self):
        for order in self.order_id:
            before, after = order._units()
            for line in order.line_ids:
                line.before_unit, line.net_unit = before[line], after[line]
        for line in self.filtered(lambda l: not l.order_id):
            line.before_unit = line.net_unit = line.price_unit

    @api.depends("quantity", "net_unit", "package_qty", "extra_unit", "price_unit", "tax_ids", "order_id.tax_mode")
    def _compute_subtotal(self):
        for line in self:
            subtotal = total = 0.0
            for quantity, unit in line._parts(line.net_unit):
                res = compat.compute_taxes(line.tax_ids, unit, line.currency_id or line.env.company.currency_id, quantity, line._bill_product(), line.order_id.partner_id, line.order_id.tax_mode)
                subtotal += res["total_excluded"]
                total += res["total_included"]
            line.price_subtotal, line.price_total = subtotal, total

    def _invoice_text(self, covered=False):
        self.ensure_one()
        text = self.name
        if self.kind == "service" and self.unit != "piece":
            text += " (%s)" % self.env._("%s pieces", self.pieces)
        if self.extra_ids:
            text += "\n" + ", ".join(self.extra_ids.mapped("name"))
        if self.kind == "service" and self.order_id.express:
            text += "\n" + self.env._("Express")
        if covered:
            return text + "\n" + self.env._("From package %s", self.package_id.package_id.name)
        if self.currency_id.compare_amounts(self.price_unit, self.net_unit) > 0:
            why = [self.order_id.discount_note] if self.kind in DISCOUNTED and self.order_id.discount_note else []
            why += [self.env._("discount")] if self.discount else []
            why += [self.env._("extra credit")] if self.order_id.bonus_applied and self.kind in DISCOUNTED else []
            text += "\n" + self.env._("Normal price %(price)s, less %(why)s", price=self.order_id.branch_id._money(self.price_unit), why=", ".join(why) or self.env._("discount"))
        return text

    # ------------------------------------------------------------------ rules
    @api.constrains("kind", "garment_id", "service_id", "product_id", "package_sold_id", "plan_id", "quantity", "price_unit", "weight", "width", "length")
    def _check_line(self):
        for line in self:
            if line.kind == "service" and not (line.garment_id and line.service_id) or not line._bill_product():
                raise ValidationError(self.env._("Choose the garment and the service, or what is sold, on every line."))
            if line.price_unit < 0:
                raise ValidationError(self.env._("Prices can't be negative. Use the discount."))
            if line.kind in ("package", "plan") and line.quantity != int(line.quantity):
                raise ValidationError(self.env._("Sell whole packages and plans."))
            if line.kind == "plan" and line.quantity != 1:
                raise ValidationError(self.env._("Sell one member plan at a time."))
            if line.kind == "product" and line.product_id.type == "service":
                raise ValidationError(self.env._("%s is a service, not a product.", line.product_id.display_name))
            if line.kind == "service" and line.garment_id.unit == "kg" and line.weight <= 0:
                raise ValidationError(self.env._("Enter the weight of %s.", line.garment_id.name))
            if line.kind == "service" and line.garment_id.unit in ("sqm", "sqft") and min(line.width, line.length) <= 0:
                raise ValidationError(self.env._("Enter the width and length of %s.", line.garment_id.name))

    def _check_prices(self):
        for line in self.filtered(lambda l: l.kind == "service" and not l.price_unit and l._base_price() is None):
            raise UserError(self.env._("There is no price for %s. Type one on the line, or add it under Settings, Prices.", line.name))

    def _guard(self):
        """The counter gives discounts up to the limit of the shop; more needs a manager."""
        if self.env.su or self.env.user.has_group(MANAGER):
            return
        for line in self.filtered(lambda l: l.kind != "fee"):
            normal = line._list_price()
            if normal > 0 and (1 - line.price_unit / normal * (1 - line.discount / 100.0)) * 100 > line.branch_id.discount_limit + 0.005:
                raise AccessError(self.env._("You may give up to %(limit)s%% off. Ask a manager for more on %(item)s.", limit="%g" % line.branch_id.discount_limit, item=line.name))

    OWN = {"before_unit", "net_unit", "price_subtotal", "price_total", "package_id", "package_qty", "extra_unit"}

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                for key in self.OWN:
                    vals.pop(key, None)
        lines = super().create(vals_list)
        lines.order_id._check_open()
        lines._guard()
        lines.order_id._sync_pieces()
        return lines

    def write(self, vals):
        if not self.env.su:
            if self.OWN & set(vals) or "order_id" in vals:
                raise AccessError(self.env._("Use the buttons on the order."))
            self.order_id._check_open()
        res = super().write(vals)
        if {"price_unit", "discount", "garment_id", "service_id", "product_id", "package_sold_id", "plan_id", "kind", "extra_ids", "quantity"} & set(vals):
            self._guard()
        if {"pieces", "weight", "width", "length", "quantity", "garment_id", "service_id", "kind"} & set(vals):
            for line in self.sudo().filtered("package_id"):
                if line.kind != "service" or not line.package_id._covers(line.garment_id, line.service_id):
                    line.write({"package_id": False, "package_qty": 0})
                elif line.package_qty > line.quantity:
                    line.package_qty = line.quantity
            self.order_id._sync_pieces()
        return res

    def unlink(self):
        self.order_id._check_open()
        orders = self.order_id
        if self.piece_ids.filtered(lambda p: p._touched()):
            raise UserError(self.env._("Pieces of this line are already in work. Set the price to 0 instead, or note a claim."))
        self.sudo().piece_ids.unlink()
        res = super().unlink()
        orders._sync_pieces()
        return res

    # ------------------------------------------------------------------ tags
    def _make_pieces(self):
        """One tag for each piece and part, or one for a counted bag. Tags already made stay as they are."""
        Piece = self.env["laundry.piece"].sudo()
        for line in self.filtered(lambda l: l.kind == "service"):
            order, garment, live = line.order_id, line.garment_id, line.piece_ids.filtered(lambda p: p.gone != "cancelled")
            stage = self.env["laundry.stage"]._kind("start", order.company_id)
            vals = {"order_id": order.id, "line_id": line.id, "stage_id": stage.id, "branch_id": order.branch_id.id}
            changed = live.filtered(lambda p: p.garment_id != garment)
            if changed:
                if changed.filtered(lambda p: p._touched()):
                    raise UserError(self.env._("%s is already in work, so the garment can't change.", line.name))
                changed.unlink()
                live = live.exists()
            if garment.one_tag:
                diff = line.pieces - sum(live.mapped("count"))
                loose = live.filtered(lambda p: not p._touched())[:1]
                if diff > 0 and loose:
                    loose.write({"count": loose.count + diff, "weight": loose.weight + garment.weight * diff})
                elif diff > 0:
                    Piece.create(dict(vals, name=order._next_tag(), part=garment.name, count=diff, unit_no=1, weight=garment.weight * diff))
                elif diff < 0:
                    if not loose or loose.count + diff < 1:
                        raise UserError(self.env._("%s is already in work, so the number can't go down.", line.name))
                    loose.write({"count": loose.count + diff, "weight": max(loose.weight + garment.weight * diff, 0)})
                if garment.unit == "kg":
                    live = line.piece_ids.filtered(lambda p: p.gone != "cancelled")
                    for piece in live:
                        piece.weight = line.weight * piece.count / (sum(live.mapped("count")) or 1)
                continue
            parts = garment._part_names()
            extra = live.filtered(lambda p: p.unit_no > line.pieces)
            if extra.filtered(lambda p: p._touched()):
                raise UserError(self.env._("%s is already in work, so the number can't go down.", line.name))
            extra.unlink()
            have = {(p.unit_no, p.part) for p in line.piece_ids}
            for number in range(1, line.pieces + 1):
                for part in parts:
                    if (number, part) not in have:
                        Piece.create(dict(vals, name=order._next_tag(), part=part, unit_no=number, weight=garment.weight / len(parts) if garment.unit != "kg" else line.weight / line.pieces / len(parts)))


class LaundryCustomerExpress(models.Model):
    _inherit = "laundry.customer"

    def _membership_free_express(self, order):
        return bool(self and self._membership(order._day()).sudo().plan_id.free_express)
