# -*- coding: utf-8 -*-
from urllib.parse import quote

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import compat

COUNTER = "scidecs_laundry.group_laundry_counter"


class LaundryRoute(models.Model):
    _name = "laundry.route"
    _description = "Route"
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True, help="For example an area of the city.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    staff_id = fields.Many2one("laundry.staff", string="Usual Driver", check_company=True)


class LaundrySlot(models.Model):
    _name = "laundry.slot"
    _description = "Time Slot"
    _order = "hour_from, id"

    name = fields.Char(compute="_compute_name", store=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    hour_from = fields.Float(string="From", required=True, default=9.0)
    hour_to = fields.Float(string="To", required=True, default=12.0)
    max_stops = fields.Integer(string="Stops per Day at Most", help="0: no limit.")

    @api.depends("hour_from", "hour_to")
    def _compute_name(self):
        def clock(hour):
            minutes = int(round(hour * 60))
            return "%02d:%02d" % (minutes // 60, minutes % 60)
        for slot in self:
            slot.name = "%s - %s" % (clock(slot.hour_from), clock(slot.hour_to))

    @api.constrains("hour_from", "hour_to", "max_stops")
    def _check_hours(self):
        for slot in self:
            if not 0 <= slot.hour_from < slot.hour_to <= 24 or slot.max_stops < 0:
                raise ValidationError(self.env._("A slot must end after it starts."))


class LaundryStop(models.Model):
    """One address on a driver's list: bags to fetch or an order to bring."""
    _name = "laundry.stop"
    _description = "Pickup or Delivery"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date, slot_from, sequence, id"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    kind = fields.Selection([("pickup", "Pickup"), ("delivery", "Delivery")], string="Type", required=True, default="pickup")
    customer_id = fields.Many2one("laundry.customer", required=True, check_company=True, index=True, ondelete="restrict")
    order_id = fields.Many2one("laundry.order", check_company=True, index="btree_not_null", ondelete="cascade", domain="[('customer_id', '=', customer_id), ('state', 'in', ('work', 'ready', 'part'))]")
    branch_id = fields.Many2one("laundry.branch", string="Shop", required=True, check_company=True, domain="[('kind', '!=', 'plant')]", default=lambda self: self.env["laundry.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    phone = fields.Char(compute="_compute_customer", store=True, readonly=False)
    address = fields.Char(compute="_compute_address", store=True, readonly=False)
    door_note = fields.Char(string="Note for the Driver", compute="_compute_door_note", store=True, readonly=False)
    route_id = fields.Many2one("laundry.route", string="Route", check_company=True, compute="_compute_route_id", store=True, readonly=False)
    staff_id = fields.Many2one("laundry.staff", string="Driver", check_company=True, compute="_compute_staff_id", store=True, readonly=False, index=True, tracking=True)
    user_id = fields.Many2one(related="staff_id.user_id", store=True, index=True)
    date = fields.Date(required=True, default=lambda self: compat.today(self), index=True, tracking=True)
    slot_id = fields.Many2one("laundry.slot", string="Slot", check_company=True, tracking=True)
    slot_from = fields.Float(related="slot_id.hour_from", store=True)
    sequence = fields.Integer(default=10)
    state = fields.Selection([("planned", "Planned"), ("done", "Done"), ("failed", "Failed"), ("cancelled", "Cancelled")], string="Status", default="planned", required=True, readonly=True,
                             copy=False, tracking=True, index=True)
    attempts = fields.Integer(string="Times Tried", readonly=True, copy=False)
    reason = fields.Char(string="Last Reason", readonly=True, copy=False)
    done_at = fields.Datetime(string="Done On", readonly=True, copy=False)
    bags = fields.Integer(readonly=True, copy=False)
    pieces = fields.Integer(string="Pieces Counted", readonly=True, copy=False)
    receiver = fields.Char(string="Handed To", readonly=True, copy=False)
    to_collect = fields.Monetary(string="To Collect", compute="_compute_to_collect")
    is_ready = fields.Boolean(string="Ready to Load", compute="_compute_to_collect")
    order_text = fields.Char(string="Order No.", compute="_compute_to_collect")
    collected = fields.Monetary(readonly=True, copy=False)
    journal_id = fields.Many2one("account.journal", string="Collected By", readonly=True, copy=False)
    note = fields.Text()

    @api.depends("kind", "customer_id")
    def _compute_name(self):
        labels = dict(self._fields["kind"]._description_selection(self.env))
        for stop in self:
            stop.name = "%s, %s" % (labels.get(stop.kind, ""), stop.customer_id.sudo().name or "")

    @api.depends("customer_id")
    def _compute_customer(self):
        for stop in self:
            stop.phone = stop.customer_id.sudo().phone

    @api.depends("customer_id")
    def _compute_address(self):
        for stop in self:
            customer = stop.customer_id.sudo()
            stop.address = ", ".join(filter(None, [customer.street, customer.street2]))

    @api.depends("customer_id")
    def _compute_door_note(self):
        for stop in self:
            stop.door_note = stop.customer_id.sudo().door_note

    @api.depends("customer_id")
    def _compute_route_id(self):
        for stop in self:
            stop.route_id = stop.customer_id.sudo().route_id

    @api.depends("route_id")
    def _compute_staff_id(self):
        for stop in self:
            stop.staff_id = stop.route_id.staff_id or stop.staff_id

    def _compute_to_collect(self):
        for stop in self:
            order = stop.sudo().order_id
            stop.to_collect = max(order.balance, 0.0) if order and stop.kind == "delivery" and stop.state == "planned" else 0.0
            stop.is_ready = stop.kind == "pickup" or order.all_ready
            stop.order_text = order.name or ""

    # ------------------------------------------------------------------ rules
    OWN = {"state", "attempts", "reason", "done_at", "bags", "pieces", "receiver", "collected", "journal_id"}

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                for key in self.OWN:
                    vals.pop(key, None)
        stops = super().create(vals_list)
        for stop in stops:
            if stop.kind == "delivery":
                if not stop.order_id:
                    raise UserError(self.env._("Choose the order to deliver."))
                if stop.order_id.state not in ("work", "ready", "part"):
                    raise UserError(self.env._("%s has nothing to deliver.", stop.order_id.name))
                if stop.order_id.bill_state == "open":
                    stop.order_id._delivery_fee()
        return stops

    def write(self, vals):
        if not self.env.su:
            if self.OWN & set(vals):
                raise AccessError(self.env._("Use the buttons on the stop."))
            if not self.env.user.has_group(COUNTER) and set(vals) - {"sequence", "note"}:
                raise AccessError(self.env._("Ask the counter to change a stop."))
        return super().write(vals)

    @api.constrains("slot_id", "date", "state")
    def _check_slot(self):
        for stop in self.filtered(lambda s: s.slot_id.max_stops and s.state == "planned"):
            # Two people can't take the last place at the same time.
            self.env.cr.execute("UPDATE laundry_slot SET write_date = write_date WHERE id = %s", [stop.slot_id.id])
            if self.sudo().search_count([("slot_id", "=", stop.slot_id.id), ("date", "=", stop.date), ("state", "=", "planned")]) > stop.slot_id.max_stops:
                raise ValidationError(self.env._("%(slot)s is full on %(date)s. Choose another slot.", slot=stop.slot_id.name, date=stop.date))

    @api.constrains("customer_id", "order_id")
    def _check_order(self):
        for stop in self:
            if stop.order_id and stop.order_id.sudo().customer_id != stop.customer_id:
                raise ValidationError(self.env._("The order belongs to another customer."))

    def _check_mine(self):
        """Drivers handle their own stops only."""
        for stop in self:
            if not self.env.su and not self.env.user.has_group(COUNTER) and stop.user_id != self.env.user:
                raise AccessError(self.env._("This stop belongs to another driver."))
            if stop.state != "planned":
                raise UserError(self.env._("This stop is already closed."))

    # ------------------------------------------------------------------ at the door
    def action_done(self):
        self.ensure_one()
        self._check_mine()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "laundry.stop.done", "view_mode": "form", "target": "new", "context": {"default_stop_id": self.id}}

    def action_failed(self):
        self.ensure_one()
        self._check_mine()
        return {"type": "ir.actions.act_window", "name": self.env._("Not Possible Today"), "res_model": "laundry.stop.failed", "view_mode": "form", "target": "new",
                "context": {"default_stop_id": self.id}}

    def _picked_up(self, bags, pieces, note=""):
        self._check_mine()
        self.ensure_one()
        if self.kind != "pickup" or bags < 0 or pieces < 0 or not bags + pieces:
            raise UserError(self.env._("Count the bags or the pieces."))
        self.sudo().write({"state": "done", "done_at": fields.Datetime.now(), "bags": bags, "pieces": pieces, "note": "\n".join(filter(None, [self.note, note]))})
        self.env["laundry.commission"]._from_stop(self)

    def _delivered(self, receiver="", amount=0.0, journal=None, pieces=None):
        """Hand the order over at the door, with the money if there is any."""
        self._check_mine()
        self.ensure_one()
        if self.kind != "delivery":
            raise UserError(self.env._("This is a pickup."))
        order = self.sudo().order_id
        if amount:
            order._register_payment(amount, journal, reference=self.sudo().staff_id.name or "")
        todo = pieces.sudo() if pieces else order.piece_ids.filtered(lambda p: not p.gone and p.stage_id.kind != "done")
        # The money rules of the counter count at the door as well; a manager who delivers may decide otherwise.
        manager = self.env.user.has_group("scidecs_laundry.group_laundry_manager")
        order.with_context(laundry_driver=not manager)._deliver(todo, receiver)
        self.sudo().write({"state": "done", "done_at": fields.Datetime.now(), "receiver": receiver, "pieces": sum(todo.mapped("count")), "collected": amount,
                           "journal_id": journal.id if amount and journal else False})
        self.env["laundry.commission"]._from_stop(self)

    def _failed(self, reason, date=None, slot=None):
        """Nobody home: try again on another day, or give up."""
        self._check_mine()
        self.ensure_one()
        vals = {"attempts": self.attempts + 1, "reason": reason}
        if date:
            if date < self.branch_id._today():
                raise UserError(self.env._("The next date is in the past."))
            vals.update(date=date, slot_id=slot.id if slot else False)
        else:
            vals["state"] = "failed"
        self.sudo().write(vals)
        self.sudo().message_post(body=self.env._("Not possible: %s", reason))

    def action_cancel(self):
        for stop in self:
            if stop.state != "planned":
                raise UserError(self.env._("This stop is already closed."))
            stop.sudo().state = "cancelled"

    def action_make_order(self):
        """Take the bags of a pickup in at the counter."""
        self.ensure_one()
        if self.kind != "pickup" or self.state != "done":
            raise UserError(self.env._("The bags were not picked up yet."))
        if self.order_id:
            return self.order_id._open_form()
        return {"type": "ir.actions.client", "tag": "scidecs_laundry.counter", "name": self.env._("Counter"), "params": {"customer_id": self.customer_id.id, "stop_id": self.id}}

    def action_map(self):
        self.ensure_one()
        if not self.address:
            raise UserError(self.env._("There is no address."))
        return {"type": "ir.actions.act_url", "target": "new", "url": "https://www.google.com/maps/search/?api=1&query=%s" % quote(self.address)}

    def action_call(self):
        self.ensure_one()
        if not self.phone:
            raise UserError(self.env._("There is no phone number."))
        return {"type": "ir.actions.act_url", "target": "self", "url": "tel:%s" % "".join(c for c in self.phone if c.isdigit() or c == "+")}
