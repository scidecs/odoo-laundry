# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import code128, compat
from .laundry_branch import READY

COUNTER = "scidecs_laundry.group_laundry_counter"
MANAGER = "scidecs_laundry.group_laundry_manager"


class LaundryPiece(models.Model):
    """One tag. It stands for one garment, one part of it, or one counted bag."""
    _name = "laundry.piece"
    _description = "Tagged Piece"
    _order = "id"
    _check_company_auto = True

    name = fields.Char(string="Tag", required=True, readonly=True, index=True)
    order_id = fields.Many2one("laundry.order", required=True, readonly=True, ondelete="cascade", index=True, check_company=True)
    line_id = fields.Many2one("laundry.order.line", required=True, readonly=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True)
    customer_id = fields.Many2one(related="order_id.customer_id", store=True, index=True)
    shop_id = fields.Many2one(related="order_id.branch_id", string="Shop", store=True)
    order_state = fields.Selection(related="order_id.state", store=True, string="Order Status")
    promised_at = fields.Datetime(related="order_id.promised_at", store=True)
    express = fields.Boolean(related="order_id.express", store=True)
    garment_id = fields.Many2one(related="line_id.garment_id", store=True)
    category_id = fields.Many2one(related="garment_id.category_id", store=True)
    service_id = fields.Many2one(related="line_id.service_id", store=True)
    extra_ids = fields.Many2many(related="line_id.extra_ids", string="Extras")
    part = fields.Char(readonly=True)
    unit_no = fields.Integer(readonly=True)
    count = fields.Integer(string="Pieces", default=1, readonly=True)
    weight = fields.Float(string="Weight (kg)", digits=(16, 3))
    color = fields.Char(string="Colour")
    brand = fields.Char()
    defect_ids = fields.Many2many("laundry.defect", string="Condition")
    note = fields.Char(string="Remark")
    photo_ids = fields.One2many("laundry.photo", "piece_id", string="Photos")
    stage_id = fields.Many2one("laundry.stage", readonly=True, required=True, index=True, ondelete="restrict", check_company=True, group_expand="_read_group_stage")
    stage_kind = fields.Selection(related="stage_id.kind", store=True, string="Stage Type")
    stage_since = fields.Datetime(string="There Since", readonly=True, default=fields.Datetime.now)
    branch_id = fields.Many2one("laundry.branch", string="Is At", readonly=True, required=True, index=True, check_company=True)
    rack_id = fields.Many2one("laundry.rack", readonly=True, index="btree_not_null", ondelete="set null", check_company=True)
    transfer_id = fields.Many2one("laundry.transfer", string="On Transfer", readonly=True, index="btree_not_null", ondelete="set null")
    batch_ids = fields.Many2many("laundry.batch", string="Loads", readonly=True)
    rewash_count = fields.Integer(string="Times Done Again", readonly=True)
    rewash_rate = fields.Float(string="Tags Done Again (%)", compute="_compute_rewash_rate", store=True, **compat.aggregator("avg"))
    gone = fields.Selection([("cancelled", "Cancelled"), ("lost", "Lost")], string="Gone", readonly=True)
    missing = fields.Boolean(readonly=True)
    where = fields.Char(string="Where", compute="_compute_where")
    is_late = fields.Boolean(string="Late", compute="_compute_is_late", search="_search_is_late")
    move_ids = fields.One2many("laundry.move", "piece_id", string="History", readonly=True)
    claim_ids = fields.One2many("laundry.claim", "piece_id", string="Claims", groups=COUNTER)

    compat.sql_constraints(locals(), ("name_uniq", "unique(name, company_id)", "Every tag needs its own number."), ("count_ok", "CHECK(count > 0)", "A tag stands for at least one piece."))

    @api.model
    def _read_group_stage(self, stages, domain, order=None):
        return self.env["laundry.stage"].search([("company_id", "in", self.env.companies.ids), ("kind", "!=", "done")]) | stages

    @api.depends("rewash_count")
    def _compute_rewash_rate(self):
        for piece in self:
            piece.rewash_rate = 100.0 if piece.rewash_count else 0.0

    @api.depends("stage_id", "branch_id", "rack_id", "transfer_id", "gone", "missing")
    def _compute_where(self):
        labels = dict(self._fields["gone"]._description_selection(self.env))
        for piece in self:
            transfer = piece.transfer_id
            if piece.gone:
                piece.where = labels[piece.gone]
            elif piece.missing:
                piece.where = self.env._("Missing, last at %s", piece.branch_id.name)
            elif transfer:
                piece.where = self.env._("At %s", transfer.partner_id.sudo().name) if transfer.kind == "outside" else self.env._("On the way to %s", transfer.to_branch_id.name)
            else:
                piece.where = ", ".join(filter(None, [piece.stage_id.name, piece.rack_id.name, piece.branch_id.name if piece.stage_kind != "done" else ""]))

    def _compute_is_late(self):
        now = fields.Datetime.now()
        for piece in self:
            piece.is_late = bool(piece.promised_at and piece.promised_at < now and not piece.gone and piece.stage_kind not in READY + ("done",))

    @api.model
    def _search_is_late(self, operator, value):
        late = (operator in ("=", "in")) == bool(value if not isinstance(value, (list, tuple, set)) and not hasattr(value, "__iter__") else True in set(value))
        domain = ["&", "&", ("promised_at", "<", fields.Datetime.now()), ("gone", "=", False), ("stage_kind", "in", ("start", "work", "check"))]
        return domain if late else ["!"] + domain

    # Everything else on a tag is changed by moving it.
    FREE = {"weight", "color", "brand", "defect_ids", "note", "photo_ids"}

    def write(self, vals):
        if not self.env.su and set(vals) - self.FREE:
            raise AccessError(self.env._("Use the buttons or the scan screen to move a piece."))
        return super().write(vals)

    @api.constrains("weight")
    def _check_weight(self):
        if any(p.weight < 0 for p in self):
            raise ValidationError(self.env._("The weight can't be negative."))

    def _what(self):
        self.ensure_one()
        piece = self.sudo()
        text = piece.part or piece.garment_id.name
        if piece.part and piece.part != piece.garment_id.name:
            text = "%s, %s" % (piece.garment_id.name, piece.part)
        text = "%s x %s" % (piece.count, text) if piece.count > 1 else text
        return " ".join(filter(None, [text, "(%s)" % ", ".join(filter(None, [piece.color, piece.brand])) if piece.color or piece.brand else ""]))

    def _touched(self):
        """Something already happened to this piece, so it can't simply disappear."""
        self.ensure_one()
        return self.stage_id.kind != "start" or bool(self.transfer_id) or bool(self.rewash_count) or bool(self.claim_ids) or self.gone == "lost"

    # ------------------------------------------------------------------ moving
    def _check_here(self):
        for piece in self.sudo():
            if piece.gone:
                raise UserError(self.env._("%(tag)s is noted as %(what)s.", tag=piece.name, what=piece.where))
            if piece.transfer_id:
                raise UserError(self.env._("%(tag)s is on transfer %(sheet)s. Receive it there first.", tag=piece.name, sheet=piece.transfer_id.name))

    def _check_work(self):
        self._check_here()
        for piece in self.sudo():
            if piece.stage_id.kind == "done":
                raise UserError(self.env._("%s was already handed over.", piece.name))
            if piece.order_id.state in ("draft", "cancelled"):
                raise UserError(self.env._("%s is not in work.", piece.order_id.name))

    def _move(self, stage, staff=None, rack=None, reason="", rework=False):
        """Put pieces into a stage, note who did it and what it earns."""
        staff = staff or self.env["laundry.staff"]._me()
        now = fields.Datetime.now()
        Move, Pay = self.env["laundry.move"].sudo(), self.env["laundry.commission"]
        for piece in self.sudo():
            Move.create({"piece_id": piece.id, "date": now, "from_id": piece.stage_id.id, "stage_id": stage.id, "branch_id": piece.branch_id.id, "rack_id": rack.id if rack else False,
                         "staff_id": staff.id if staff else False, "count": piece.count, "weight": piece.weight, "reason": reason, "rework": rework})
            changed = piece.stage_id != stage
            vals = {"stage_id": stage.id, "rack_id": rack.id if rack else False, "missing": False}
            if changed:
                vals["stage_since"] = now
            if rework:
                vals["rewash_count"] = piece.rewash_count + 1
            piece.write(vals)
            if changed and staff and stage.kind in ("work", "check", "pack"):
                Pay._from_work(piece, stage, staff)
        self.sudo().order_id._refresh()

    def _next_stage(self):
        self.ensure_one()
        piece = self.sudo()
        way = piece.service_id._way().filtered(lambda s: s.kind != "done")
        after = way.filtered(lambda s: (s.sequence, s.id) > (piece.stage_id.sequence, piece.stage_id.id))
        return after[:1]

    def _put(self, stage, staff=None, rack=None):
        """Move by hand or by scan."""
        self._check_work()
        if stage.kind == "done":
            raise UserError(self.env._("Hand pieces over with the Hand Over button on the order."))
        if rack and any(rack.branch_id != p.branch_id for p in self.sudo()):
            raise UserError(self.env._("Rack %(rack)s is at %(shop)s, but the piece is not.", rack=rack.name, shop=rack.branch_id.name))
        self._move(stage, staff=staff, rack=rack)

    def action_next(self):
        for piece in self:
            stage = piece._next_stage()
            if not stage:
                raise UserError(self.env._("%s has nothing left to do here.", piece.name))
            piece._put(stage)

    def _rewash(self, reason, stage=None, staff=None):
        """Not good enough: back to an earlier stage. Also for clothes a customer brings back."""
        self._check_here()
        for piece in self:
            data = piece.sudo()
            if data.stage_id.kind == "done" and not self.env.su and not self.env.user.has_group(COUNTER):
                raise AccessError(self.env._("Only the counter can take clothes back."))
            back = stage or data.service_id._way().filtered(lambda s: s.kind == "work")[:1] or self.env["laundry.stage"]._kind("start", data.company_id)
            if data.stage_id.kind == "done":
                data.branch_id = data.order_id.branch_id
                self.env["laundry.linen"]._note(data.customer_id, data.garment_id, "taken", data.count, data.order_id)
            piece._move(back, staff=staff, reason=reason or self.env._("Done again"), rework=True)

    def action_rewash(self):
        return {"type": "ir.actions.act_window", "name": self.env._("Do It Again"), "res_model": "laundry.rewash", "view_mode": "form", "target": "new",
                "context": {"default_piece_ids": [(6, 0, self.ids)]}}

    def action_missing(self):
        self._check_work()
        self.sudo().write({"missing": True, "rack_id": False})

    def action_found(self):
        self._check_here()
        self.sudo().write({"missing": False})

    def action_claim(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Claim"), "res_model": "laundry.claim", "view_mode": "form",
                "context": {"default_order_id": self.order_id.id, "default_piece_id": self.id}}

    def _split(self, number):
        """Give part of a counted bag its own tag. Returns the new tag, with ``number`` pieces."""
        self.ensure_one()
        self._check_work()
        if not 0 < number < self.count:
            raise UserError(self.env._("Enter a number between 1 and %s.", self.count - 1))
        piece = self.sudo()
        weight = round(piece.weight * number / piece.count, 3)
        new = piece.copy({"name": piece.order_id._next_tag(), "count": number, "weight": weight, "defect_ids": [(6, 0, piece.defect_ids.ids)], "rack_id": piece.rack_id.id,
                          "stage_id": piece.stage_id.id, "batch_ids": [(6, 0, piece.batch_ids.ids)]})
        piece.write({"count": piece.count - number, "weight": piece.weight - weight})
        # The work already paid for the bag stays with it.
        self.env["laundry.move"].sudo().create({"piece_id": new.id, "date": fields.Datetime.now(), "stage_id": new.stage_id.id, "branch_id": new.branch_id.id, "count": number,
                                                "weight": weight, "reason": self.env._("Split from %s", piece.name)})
        self.env["laundry.commission"]._copy_work(piece, new)
        return new.with_env(self.env)

    def action_split(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Split the Tag"), "res_model": "laundry.split", "view_mode": "form", "target": "new", "context": {"default_piece_id": self.id}}

    def _barcode(self):
        return code128.picture(self.name)

    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "laundry.piece", "view_mode": "form", "res_id": self.id}

    def action_print(self):
        return self.env.ref("scidecs_laundry.report_tag").report_action(self)

    # ------------------------------------------------------------------ scan screen
    def _scan_card(self, **extra):
        self.ensure_one()
        piece = self.sudo()
        order = piece.order_id
        return dict({"id": piece.id, "code": piece.name, "order": order.name, "order_id": order.id, "customer": order.customer_id.name, "what": piece._what(), "where": piece.where,
                     "service": piece.service_id.name, "extras": ", ".join(piece.extra_ids.mapped("name")), "condition": ", ".join(piece.defect_ids.mapped("name")),
                     "note": " ".join(filter(None, [piece.note, order.note])), "promised": order.branch_id._local(order.promised_at).strftime("%a %d %b, %H:%M") if order.promised_at else "",
                     "late": piece.is_late, "express": order.express}, **extra)

    @api.model
    def scan_setup(self, branch_id=False):
        """What the scan screen needs to start."""
        branches = self.env["laundry.branch"].search([("company_id", "=", self.env.company.id)])
        me = self.env["laundry.staff"]._me()
        branch = branches.filtered(lambda b: b.id == branch_id) or (me.sudo().branch_ids & branches)[:1] or branches[:1] or self.env["laundry.branch"]._get()
        stages = self.env["laundry.stage"]._get(self.env.company).filtered(lambda s: s.kind != "done")
        staff = self.env["laundry.staff"].search([("company_id", "=", self.env.company.id), ("branch_ids", "in", branch.ids)])
        return {"branch_id": branch.id, "branches": [{"id": b.id, "name": b.name} for b in branches or branch], "me": me.id or False,
                "stages": [{"id": s.id, "name": s.name, "kind": s.kind} for s in stages], "staff": [{"id": s.id, "name": s.name} for s in staff]}

    @api.model
    def _clean(self, code):
        return (code or "").strip().upper()

    @api.model
    def scan(self, code, mode="find", branch_id=False, staff_id=False, stage_id=False, rack_id=False, reason=""):
        """One scan. Returns a card, or a text in ``error`` that the screen shows in red."""
        compat.check_access(self.browse(), "read")
        code = self._clean(code)
        try:
            with self.env.cr.savepoint():
                return self._scan(code, mode, self.env["laundry.branch"].browse(branch_id), self.env["laundry.staff"].browse(staff_id or False),
                                  self.env["laundry.stage"].browse(stage_id or False), self.env["laundry.rack"].browse(rack_id or False), reason)
        except (UserError, ValidationError) as error:
            return {"error": str(error.args[0]), "code": code}

    @api.model
    def _by_code(self, code):
        piece = self.search([("name", "=", code), ("company_id", "=", self.env.company.id)], limit=1)
        if not piece:
            raise UserError(self.env._("No tag has the number %s.", code or "-"))
        return piece

    def _scan(self, code, mode, branch, staff, stage, rack, reason):
        if code.startswith("RACK-"):
            rack = self.env["laundry.rack"].browse(int(code[5:]) if code[5:].isdigit() else 0).exists()
            if not rack or rack.company_id != self.env.company:
                raise UserError(self.env._("This rack does not exist."))
            if branch and rack.branch_id != branch:
                raise UserError(self.env._("Rack %(rack)s is at %(shop)s.", rack=rack.name, shop=rack.branch_id.name))
            return {"rack": {"id": rack.id, "name": rack.name}, "code": code}
        piece = self._by_code(code)
        if mode == "find":
            return piece._scan_card(done="")
        if branch and piece.branch_id != branch and not piece.transfer_id:
            raise UserError(self.env._("%(tag)s should be at %(shop)s, not here. Use a transfer sheet to bring it here.", tag=piece.name, shop=piece.branch_id.name))
        if mode == "rewash":
            piece._rewash(reason, stage=stage, staff=staff)
            return piece._scan_card(done=self.env._("Back to %s", piece.stage_id.name))
        if rack and mode == "rack":
            stage = self.env["laundry.stage"]._kind("rack", self.env.company) or self.env["laundry.stage"]._kind("pack", self.env.company)
        elif mode == "next":
            stage = piece._next_stage()
        if not stage:
            raise UserError(self.env._("%s has nothing left to do here.", piece.name) if mode == "next" else self.env._("Scan the rack first."))
        if piece.stage_id == stage and piece.rack_id == rack and not piece.missing:
            return piece._scan_card(done=self.env._("Already here"), same=True)
        skipped = self.env["laundry.stage"]
        if stage.kind in READY and piece.stage_id.kind not in READY:
            way = piece.sudo().service_id._way().filtered(lambda s: s.kind in ("work", "check"))
            skipped = way - piece.sudo().move_ids.stage_id
        piece._put(stage, staff=staff, rack=rack if mode == "rack" else None)
        card = piece._scan_card(done=self.env._("Now: %s", piece.where))
        if skipped:
            card["skipped"] = ", ".join(skipped.mapped("name"))
        if stage.kind in READY:
            order = piece.sudo().order_id
            card["missing"] = order._missing_now()
            card["complete"] = not card["missing"]
        return card


class LaundryPhoto(models.Model):
    _name = "laundry.photo"
    _description = "Photo"
    _order = "id"

    piece_id = fields.Many2one("laundry.piece", ondelete="cascade", index=True)
    claim_id = fields.Many2one("laundry.claim", ondelete="cascade", index=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    name = fields.Char(string="Shows")
    image = fields.Image(required=True, max_width=1600, max_height=1600)

    @api.constrains("piece_id", "claim_id")
    def _check_company(self):
        for photo in self:
            if (photo.piece_id or photo.claim_id) and (photo.piece_id.company_id or photo.claim_id.company_id) != photo.company_id:
                raise ValidationError(self.env._("The photo belongs to another company."))


class LaundryMove(models.Model):
    """Every step of every piece: when, where, and who."""
    _name = "laundry.move"
    _description = "Work Done"
    _order = "id desc"

    piece_id = fields.Many2one("laundry.piece", string="Tag", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="piece_id.company_id", store=True, index=True)
    order_id = fields.Many2one(related="piece_id.order_id", store=True)
    garment_id = fields.Many2one(related="piece_id.garment_id", store=True)
    service_id = fields.Many2one(related="piece_id.service_id", store=True)
    date = fields.Datetime(required=True, index=True)
    from_id = fields.Many2one("laundry.stage", string="From", ondelete="restrict")
    stage_id = fields.Many2one("laundry.stage", string="To", required=True, ondelete="restrict", index=True)
    branch_id = fields.Many2one("laundry.branch", string="At")
    rack_id = fields.Many2one("laundry.rack", ondelete="set null")
    staff_id = fields.Many2one("laundry.staff", string="Done By", ondelete="restrict", index=True)
    count = fields.Integer(string="Pieces")
    weight = fields.Float(string="Weight (kg)", digits=(16, 3))
    rework = fields.Boolean(string="Done Again")
    reason = fields.Char()
