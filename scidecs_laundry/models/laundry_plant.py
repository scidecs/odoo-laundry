# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import compat
from .laundry_branch import READY

MANAGER = "scidecs_laundry.group_laundry_manager"


class LaundryMachine(models.Model):
    _name = "laundry.machine"
    _description = "Machine"
    _order = "branch_id, sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    branch_id = fields.Many2one("laundry.branch", required=True, check_company=True, index=True, default=lambda self: self.env["laundry.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    kind = fields.Selection([("washer", "Washer"), ("dryclean", "Dry Cleaning"), ("dryer", "Dryer"), ("other", "Other")], string="Type", required=True, default="washer")
    capacity = fields.Float(string="Holds (kg)")
    batch_ids = fields.One2many("laundry.batch", "machine_id", string="Loads")
    running_id = fields.Many2one("laundry.batch", string="Running Now", compute="_compute_running_id")

    def _compute_running_id(self):
        for rec in self:
            rec.running_id = self.env["laundry.batch"].search([("machine_id", "=", rec._origin.id), ("state", "=", "running")], limit=1)


class LaundryProgram(models.Model):
    """A washing or cleaning program with the chemicals it needs."""
    _name = "laundry.program"
    _description = "Program"
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    minutes = fields.Integer(default=45)
    stage_id = fields.Many2one("laundry.stage", string="For Stage", check_company=True, domain="[('has_loads', '=', True), ('company_id', '=', company_id)]")
    chemical_ids = fields.One2many("laundry.program.chemical", "program_id", string="Chemicals", copy=True)


class LaundryProgramChemical(models.Model):
    _name = "laundry.program.chemical"
    _description = "Chemical of a Program"

    program_id = fields.Many2one("laundry.program", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="program_id.company_id", store=True, index=True)
    product_id = fields.Many2one("product.product", string="Chemical", required=True, domain="[('type', '!=', 'service')]", ondelete="restrict")
    per_load = fields.Float(string="For Each Load", digits=compat.QTY_DIGITS)
    per_kg = fields.Float(string="For Each kg", digits=(16, 4))
    unit_name = fields.Char(related="product_id.uom_id.name", string="Unit")

    compat.sql_constraints(locals(), ("numbers", "CHECK(per_load >= 0 AND per_kg >= 0)", "Quantities can't be negative."))


class LaundryBatch(models.Model):
    """What goes into a machine together."""
    _name = "laundry.batch"
    _description = "Machine Load"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Load No.", readonly=True, copy=False, default="New")
    branch_id = fields.Many2one("laundry.branch", string="Place", required=True, check_company=True, default=lambda self: self.env["laundry.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    machine_id = fields.Many2one("laundry.machine", required=True, check_company=True, domain="[('branch_id', '=', branch_id)]", ondelete="restrict")
    program_id = fields.Many2one("laundry.program", required=True, check_company=True, domain="[('company_id', '=', company_id)]", ondelete="restrict")
    stage_id = fields.Many2one("laundry.stage", string="Stage", compute="_compute_stage_id", store=True, readonly=False, required=True, precompute=True, check_company=True,
                               domain="[('has_loads', '=', True), ('company_id', '=', company_id)]")
    staff_id = fields.Many2one("laundry.staff", string="Done By", check_company=True, default=lambda self: self.env["laundry.staff"]._me())
    piece_ids = fields.Many2many("laundry.piece", string="Tags", check_company=True, domain="[('branch_id', '=', branch_id), ('gone', '=', False), ('transfer_id', '=', False), ('stage_kind', 'in', ('start', 'work', 'check'))]")
    piece_count = fields.Integer(string="Pieces", compute="_compute_weight", store=True)
    tag_weight = fields.Float(string="Weight From Tags (kg)", compute="_compute_weight", store=True, digits=(16, 3))
    weight = fields.Float(string="Weight (kg)", compute="_compute_load_weight", store=True, readonly=False, digits=(16, 3))
    capacity = fields.Float(related="machine_id.capacity")
    too_heavy = fields.Boolean(compute="_compute_too_heavy")
    state = fields.Selection([("draft", "New"), ("running", "Running"), ("done", "Finished"), ("cancelled", "Cancelled")], string="Status", default="draft", required=True, readonly=True,
                             copy=False, tracking=True, index=True)
    started_at = fields.Datetime(string="Started", readonly=True, copy=False)
    ends_at = fields.Datetime(string="Ends About", readonly=True, copy=False)
    finished_at = fields.Datetime(string="Finished", readonly=True, copy=False)
    chemical_ids = fields.One2many("laundry.batch.chemical", "batch_id", string="Chemicals Used", copy=False)
    note = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(name=self.env["ir.sequence"].next_by_code("laundry.batch") or "New")
            if not self.env.su:
                vals.pop("state", None)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and {"state", "name", "started_at", "finished_at"} & set(vals):
            raise AccessError(self.env._("Use the buttons on the load."))
        if {"piece_ids", "machine_id", "program_id", "stage_id", "branch_id"} & set(vals) and any(b.state != "draft" for b in self):
            raise UserError(self.env._("The load was already started."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_new(self):
        if any(b.state != "draft" for b in self):
            raise UserError(self.env._("A load that was started can't be deleted."))

    @api.depends("program_id")
    def _compute_stage_id(self):
        for rec in self:
            rec.stage_id = rec.program_id.stage_id or rec.stage_id or self.env["laundry.stage"]._get(rec.company_id or self.env.company).filtered("has_loads")[:1]

    @api.depends("piece_ids", "piece_ids.count", "piece_ids.weight")
    def _compute_weight(self):
        for rec in self:
            rec.piece_count = sum(rec.piece_ids.mapped("count"))
            rec.tag_weight = sum(rec.piece_ids.mapped("weight"))

    @api.depends("tag_weight")
    def _compute_load_weight(self):
        for rec in self:
            rec.weight = rec.tag_weight or rec.weight

    @api.depends("weight", "machine_id")
    def _compute_too_heavy(self):
        for rec in self:
            rec.too_heavy = bool(rec.machine_id.capacity and rec.weight > rec.machine_id.capacity)

    def action_start(self):
        for rec in self:
            if rec.state != "draft":
                raise UserError(self.env._("%s was already started.", rec.name))
            if not rec.piece_ids:
                raise UserError(self.env._("Add the tags first."))
            # Two people can't start the same machine at the same time.
            self.env.cr.execute("UPDATE laundry_machine SET write_date = write_date WHERE id = %s", [rec.machine_id.id])
            busy = self.search([("machine_id", "=", rec.machine_id.id), ("state", "=", "running")], limit=1)
            if busy:
                raise UserError(self.env._("%(machine)s is still running load %(load)s.", machine=rec.machine_id.name, load=busy.name))
            wrong = rec.piece_ids.sudo().filtered(lambda p: p.branch_id != rec.branch_id)
            if wrong:
                raise UserError(self.env._("Not here: %s.", ", ".join(wrong.mapped("name"))))
            rec.piece_ids._put(rec.stage_id, staff=rec.staff_id)
            now = fields.Datetime.now()
            rec.sudo().write({"state": "running", "started_at": now, "ends_at": now + timedelta(minutes=rec.program_id.minutes)})
            rec.sudo().chemical_ids.unlink()
            self.env["laundry.batch.chemical"].sudo().create([{
                "batch_id": rec.id, "product_id": c.product_id.id, "quantity": c.per_load + c.per_kg * rec.weight} for c in rec.program_id.chemical_ids if c.per_load + c.per_kg * rec.weight > 0])

    def action_finish(self):
        for rec in self:
            if rec.state != "running":
                raise UserError(self.env._("Start the load first."))
            chemicals = rec.sudo().chemical_ids
            rec.branch_id._stock_out([(c.product_id, c.quantity) for c in chemicals], rec.name, usage="production")
            for chemical in chemicals:
                chemical.cost = chemical.quantity * chemical.product_id.with_company(rec.company_id).standard_price
            rec.sudo().write({"state": "done", "finished_at": fields.Datetime.now()})

    def action_cancel(self):
        for rec in self:
            if rec.state not in ("draft", "running"):
                raise UserError(self.env._("%s is already finished.", rec.name))
            rec.sudo().write({"state": "cancelled"})

    def action_scan(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "scidecs_laundry.scan", "name": self.env._("Scan"), "params": {"batch_id": self.id}}

    def scan(self, code):
        """Add a tag to the load."""
        self.ensure_one()
        Piece = self.env["laundry.piece"]
        try:
            with self.env.cr.savepoint():
                piece = Piece._by_code(Piece._clean(code))
                piece._check_work()
                if piece.branch_id != self.branch_id:
                    raise UserError(self.env._("%(tag)s is at %(shop)s.", tag=piece.name, shop=piece.branch_id.name))
                if piece in self.piece_ids:
                    return piece._scan_card(done=self.env._("Already in this load"), same=True, total=self.piece_count)
                self.piece_ids = [(4, piece.id)]
                return piece._scan_card(done=self.env._("Added to %s", self.name), total=self.piece_count, weight=round(self.weight, 2), too_heavy=self.too_heavy)
        except (UserError, ValidationError) as error:
            return {"error": str(error.args[0]), "code": code}


class LaundryBatchChemical(models.Model):
    _name = "laundry.batch.chemical"
    _description = "Chemical Used"
    _order = "id desc"

    batch_id = fields.Many2one("laundry.batch", string="Load", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="batch_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Datetime(related="batch_id.finished_at", store=True)
    state = fields.Selection(related="batch_id.state", store=True)
    machine_id = fields.Many2one(related="batch_id.machine_id", store=True)
    product_id = fields.Many2one("product.product", string="Chemical", required=True, domain="[('type', '!=', 'service')]", ondelete="restrict")
    quantity = fields.Float(required=True, digits=compat.QTY_DIGITS)
    unit_name = fields.Char(related="product_id.uom_id.name", string="Unit")
    cost = fields.Monetary(readonly=True, groups=MANAGER)

    compat.sql_constraints(locals(), ("positive", "CHECK(quantity >= 0)", "Quantities can't be negative."))

    def write(self, vals):
        if not self.env.su and any(c.batch_id.state == "done" for c in self):
            raise UserError(self.env._("The load is finished and the stock was already taken."))
        return super().write(vals)


class LaundryTransfer(models.Model):
    """A sheet for bags that travel: shop to plant, plant to shop, or to another cleaner and back."""
    _name = "laundry.transfer"
    _description = "Transfer Sheet"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Sheet No.", readonly=True, copy=False, default="New")
    kind = fields.Selection([("branch", "To Another Shop or Plant"), ("outside", "To Another Cleaner and Back")], string="Type", required=True, default="branch")
    from_branch_id = fields.Many2one("laundry.branch", string="From", required=True, check_company=True, default=lambda self: self.env["laundry.branch"]._get())
    to_branch_id = fields.Many2one("laundry.branch", string="To", check_company=True, compute="_compute_to_branch_id", store=True, readonly=False, precompute=True, domain="[('id', '!=', from_branch_id), ('company_id', '=', company_id)]")
    partner_id = fields.Many2one("res.partner", string="Other Cleaner", check_company=True)
    company_id = fields.Many2one(related="from_branch_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    line_ids = fields.One2many("laundry.transfer.line", "transfer_id", string="Tags", copy=False)
    state = fields.Selection([("draft", "New"), ("sent", "Sent"), ("done", "Received"), ("cancelled", "Cancelled")], string="Status", default="draft", required=True, readonly=True, copy=False,
                             tracking=True, index=True)
    sent_at = fields.Datetime(string="Sent On", readonly=True, copy=False)
    received_at = fields.Datetime(string="Received On", readonly=True, copy=False)
    back_date = fields.Date(string="Expected Back")
    bags = fields.Integer()
    carrier = fields.Char(string="Taken By")
    sent_count = fields.Integer(string="Pieces Sent", compute="_compute_counts", store=True)
    received_count = fields.Integer(string="Pieces Received", compute="_compute_counts", store=True)
    missing_count = fields.Integer(string="Missing", compute="_compute_counts", store=True)
    cost = fields.Monetary(string="Cost", compute="_compute_cost", store=True)
    invoice_id = fields.Many2one("account.move", string="Vendor Bill", readonly=True, copy=False)
    note = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(name=self.env["ir.sequence"].next_by_code("laundry.transfer") or "New")
            if not self.env.su:
                vals.pop("state", None)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if {"state", "name", "sent_at", "received_at", "invoice_id"} & set(vals):
                raise AccessError(self.env._("Use the buttons on the sheet."))
            if {"kind", "from_branch_id", "to_branch_id"} & set(vals) and any(t.state != "draft" for t in self):
                raise UserError(self.env._("The sheet was already sent."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_new(self):
        if any(t.state != "draft" for t in self):
            raise UserError(self.env._("A sheet that was sent can't be deleted."))

    @api.depends("from_branch_id", "kind")
    def _compute_to_branch_id(self):
        for rec in self:
            rec.to_branch_id = False if rec.kind == "outside" else rec.to_branch_id or rec.from_branch_id.plant_id

    @api.depends("line_ids.count", "line_ids.received", "line_ids.missing", "state")
    def _compute_counts(self):
        for rec in self:
            rec.sent_count = sum(rec.line_ids.mapped("count"))
            rec.received_count = sum(rec.line_ids.filtered("received").mapped("count"))
            rec.missing_count = sum(rec.line_ids.filtered("missing").mapped("count"))

    @api.depends("line_ids.cost", "line_ids.count", "line_ids.missing")
    def _compute_cost(self):
        for rec in self:
            rec.cost = sum(l.cost * l.count for l in rec.line_ids if not l.missing)

    @api.constrains("kind", "from_branch_id", "to_branch_id")
    def _check_ways(self):
        for rec in self:
            if rec.kind == "branch" and rec.to_branch_id == rec.from_branch_id:
                raise ValidationError(self.env._("Choose two different places."))

    def _waiting(self):
        """What should travel: new clothes on the way out, packed ones on the way home."""
        self.ensure_one()
        pieces = self.env["laundry.piece"].search([("branch_id", "=", self.from_branch_id.id), ("gone", "=", False), ("missing", "=", False), ("transfer_id", "=", False),
                                                   ("order_state", "in", ("work", "ready", "part")), ("stage_kind", "in", ("start",) + READY)])
        taken = self.env["laundry.transfer.line"].search([("transfer_id.state", "=", "draft"), ("piece_id", "in", pieces.ids)]).piece_id
        return (pieces - taken).filtered(lambda p: p.stage_kind in READY if p.shop_id == self.to_branch_id else p.stage_kind == "start" and p.shop_id == self.from_branch_id)

    def action_fill(self):
        """Put everything that waits for this way on the sheet."""
        self.ensure_one()
        if self.state != "draft" or self.kind != "branch" or not self.to_branch_id:
            raise UserError(self.env._("Choose where the clothes go first."))
        pieces = self._waiting()
        if not pieces:
            raise UserError(self.env._("Nothing is waiting for this way."))
        self.env["laundry.transfer.line"].create([{"transfer_id": self.id, "piece_id": p.id} for p in pieces])

    def action_send(self):
        for rec in self:
            if rec.state != "draft" or not rec.line_ids:
                raise UserError(self.env._("Add the tags first."))
            if rec.kind == "branch" and not rec.to_branch_id or rec.kind == "outside" and not rec.partner_id:
                raise UserError(self.env._("Choose where the clothes go first."))
            pieces = rec.line_ids.piece_id
            pieces._check_work()
            wrong = pieces.filtered(lambda p: p.branch_id != rec.from_branch_id)
            if wrong:
                raise UserError(self.env._("Not at %(shop)s: %(tags)s.", shop=rec.from_branch_id.name, tags=", ".join(wrong.mapped("name"))))
            for line in rec.sudo().line_ids:
                line.count = line.piece_id.count
            pieces.sudo().write({"transfer_id": rec.id, "rack_id": False, "missing": False})
            rec.sudo().write({"state": "sent", "sent_at": fields.Datetime.now()})
            pieces.sudo().order_id._refresh()

    def _receive(self, lines):
        """These tags arrived."""
        self.ensure_one()
        pieces = lines.piece_id.sudo()
        lines.sudo().write({"received": True})
        pieces.write({"transfer_id": False, "branch_id": (self.to_branch_id or self.from_branch_id).id, "missing": False})
        if self.kind == "outside":
            check = self.env["laundry.stage"]._kind("check", self.company_id) or self.env["laundry.stage"]._kind("start", self.company_id)
            for piece in pieces.filtered(lambda p: p.stage_id.kind not in READY):
                piece._move(check, reason=self.env._("Back from %s", self.partner_id.sudo().name))
        pieces.order_id._refresh()
        if not self.line_ids.filtered(lambda l: not l.received and not l.missing):
            self.sudo().write({"state": "done", "received_at": fields.Datetime.now()})

    def _receive_count(self, number):
        """Everything arrived, and the number that was counted is right."""
        self.ensure_one()
        if self.state != "sent":
            raise UserError(self.env._("%s is not on the way.", self.name))
        open_lines = self.line_ids.filtered(lambda l: not l.received and not l.missing)
        expected = sum(open_lines.mapped("count"))
        if number != expected:
            raise UserError(self.env._("You counted %(counted)s but %(expected)s are on the way. Scan the tags to see which one is missing.", counted=number, expected=expected))
        self._receive(open_lines)

    def action_receive(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Receive"), "res_model": "laundry.transfer.count", "view_mode": "form", "target": "new", "context": {"default_transfer_id": self.id}}

    def action_close_short(self):
        """Close the sheet although tags are missing. They stay on the list of missing pieces."""
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only laundry managers can close a sheet with pieces missing."))
        for rec in self:
            lines = rec.line_ids.filtered(lambda l: not l.received)
            if rec.state != "sent" or not lines:
                raise UserError(self.env._("Nothing is missing on %s.", rec.name))
            lines.sudo().write({"missing": True})
            lines.piece_id.sudo().write({"transfer_id": False, "missing": True})
            rec.sudo().write({"state": "done", "received_at": fields.Datetime.now()})
            rec.message_post(body=self.env._("Closed with pieces missing: %s", ", ".join(lines.piece_id.mapped("name"))))
            lines.piece_id.sudo().order_id._refresh()

    def action_cancel(self):
        for rec in self:
            if rec.state == "sent":
                if rec.line_ids.filtered("received"):
                    raise UserError(self.env._("Part of %s was already received.", rec.name))
                rec.line_ids.piece_id.sudo().write({"transfer_id": False})
                rec.line_ids.piece_id.sudo().order_id._refresh()
            elif rec.state != "draft":
                raise UserError(self.env._("%s is already closed.", rec.name))
            rec.sudo().state = "cancelled"

    def action_vendor_bill(self):
        """A draft bill of the other cleaner, to compare with the paper one."""
        self.ensure_one()
        if not self.env.user.has_group(MANAGER) and not self.env.su:
            raise AccessError(self.env._("Only laundry managers can make vendor bills."))
        if self.kind != "outside" or self.state != "done" or self.invoice_id or not self.cost:
            raise UserError(self.env._("Receive the clothes and enter the cost of each piece first."))
        product = self.env.ref("scidecs_laundry.product_outside")
        self.sudo().invoice_id = self.env["account.move"].sudo().with_company(self.company_id).create({
            "move_type": "in_invoice", "partner_id": self.partner_id.id, "company_id": self.company_id.id, "currency_id": self.currency_id.id, "invoice_date": self.from_branch_id._today(),
            "invoice_origin": self.name, "ref": self.name, "invoice_line_ids": [(0, 0, {
                "product_id": product.id, "name": "%s, %s" % (l.piece_id.name, l.piece_id._what()), "quantity": l.count, "price_unit": l.cost, "tax_ids": [(6, 0, [])]})
                for l in self.line_ids if not l.missing and l.cost]})
        return self.action_view_bill()

    def action_view_bill(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Vendor Bill"), "res_model": "account.move", "view_mode": "form", "res_id": self.invoice_id.id}

    def action_print(self):
        return self.env.ref("scidecs_laundry.report_transfer").report_action(self)

    def action_scan(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "scidecs_laundry.scan", "name": self.env._("Scan"), "params": {"transfer_id": self.id}}

    def scan(self, code):
        """Before sending: add the tag. On the way: it arrived."""
        self.ensure_one()
        Piece = self.env["laundry.piece"]
        try:
            with self.env.cr.savepoint():
                piece = Piece._by_code(Piece._clean(code))
                line = self.line_ids.filtered(lambda l: l.piece_id == piece)
                if self.state == "draft":
                    piece._check_work()
                    if line:
                        return piece._scan_card(done=self.env._("Already on this sheet"), same=True, total=self.sent_count)
                    if piece.branch_id != self.from_branch_id:
                        raise UserError(self.env._("%(tag)s is at %(shop)s.", tag=piece.name, shop=piece.branch_id.name))
                    self.env["laundry.transfer.line"].create({"transfer_id": self.id, "piece_id": piece.id})
                    return piece._scan_card(done=self.env._("Added to %s", self.name), total=self.sent_count)
                if self.state != "sent":
                    raise UserError(self.env._("%s is already closed.", self.name))
                if not line:
                    raise UserError(self.env._("%(tag)s is not on sheet %(sheet)s.", tag=piece.name, sheet=self.name))
                if line.received:
                    return piece._scan_card(done=self.env._("Already received"), same=True, total=self.received_count, of=self.sent_count)
                self._receive(line)
                return piece._scan_card(done=self.env._("Received"), total=self.received_count, of=self.sent_count, complete=self.state == "done")
        except (UserError, ValidationError) as error:
            return {"error": str(error.args[0]), "code": code}


class LaundryTransferLine(models.Model):
    _name = "laundry.transfer.line"
    _description = "Tag on a Transfer Sheet"
    _order = "transfer_id, id"

    transfer_id = fields.Many2one("laundry.transfer", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="transfer_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(related="transfer_id.state")
    from_branch_id = fields.Many2one(related="transfer_id.from_branch_id")
    piece_id = fields.Many2one("laundry.piece", string="Tag", required=True, ondelete="restrict", index=True,
                               domain="[('branch_id', '=', from_branch_id), ('transfer_id', '=', False), ('gone', '=', False), ('stage_kind', '!=', 'done')]")
    order_id = fields.Many2one(related="piece_id.order_id")
    garment_id = fields.Many2one(related="piece_id.garment_id")
    service_id = fields.Many2one(related="piece_id.service_id")
    what = fields.Char(string="Piece", compute="_compute_what")
    count = fields.Integer(string="Pieces", compute="_compute_count", store=True, readonly=False, precompute=True)
    received = fields.Boolean(readonly=True)
    missing = fields.Boolean(readonly=True)
    cost = fields.Monetary(string="Cost of One")

    compat.sql_constraints(locals(), ("once", "unique(transfer_id, piece_id)", "This tag is already on the sheet."), ("cost_ok", "CHECK(cost >= 0)", "The cost can't be negative."))

    @api.depends("piece_id")
    def _compute_count(self):
        for line in self:
            line.count = line.piece_id.count

    @api.depends("piece_id")
    def _compute_what(self):
        for line in self:
            line.what = line.piece_id._what() if line.piece_id else ""

    @api.constrains("piece_id")
    def _check_company(self):
        for line in self:
            if line.piece_id.company_id != line.company_id:
                raise ValidationError(self.env._("%s belongs to another company.", line.piece_id.name))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if any(l.transfer_id.state != "draft" for l in lines):
            raise UserError(self.env._("The sheet was already sent."))
        return lines

    def write(self, vals):
        if not self.env.su and {"received", "missing", "transfer_id", "piece_id", "count"} & set(vals):
            raise AccessError(self.env._("Use the buttons on the sheet."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_new(self):
        if any(l.transfer_id.state != "draft" for l in self):
            raise UserError(self.env._("The sheet was already sent."))
