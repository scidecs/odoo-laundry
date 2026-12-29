# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from . import compat

COUNTER = "scidecs_laundry.group_laundry_counter"
MANAGER = "scidecs_laundry.group_laundry_manager"
HERE = ("work", "ready", "part")


class _Undo(Exception):
    """Used to work out a price without keeping anything."""


class LaundryCounter(models.AbstractModel):
    """Data for the counter, the first screen of the app."""
    _name = "laundry.counter"
    _description = "Counter"

    @api.model
    def _branch(self, branch_id=False):
        shops = self.env["laundry.branch"].search([("company_id", "=", self.env.company.id), ("kind", "!=", "plant")])
        mine = self.env["laundry.staff"]._me().sudo().branch_ids & shops
        return shops.filtered(lambda b: b.id == branch_id) or mine[:1] or shops[:1] or self.env["laundry.branch"]._get(), shops

    @api.model
    def _domains(self, branch):
        today = branch._today()
        start, end = branch._at(today, 0), branch._at(today + timedelta(days=1), 0)
        orders = [("branch_id", "=", branch.id)]
        now = fields.Datetime.now()
        return {
            "today": ("laundry.order", orders + [("state", "in", ("work", "part")), ("promised_at", ">=", start), ("promised_at", "<", end)]),
            "late": ("laundry.order", orders + [("state", "in", ("work", "part")), ("all_ready", "=", False), ("promised_at", "<", now)]),
            "ready": ("laundry.order", orders + [("all_ready", "=", True), ("state", "in", HERE)]),
            "tell": ("laundry.order", orders + [("all_ready", "=", True), ("state", "=", "ready"), ("ready_told", "=", False)]),
            "waiting": ("laundry.order", orders + [("all_ready", "=", True), ("state", "in", HERE), ("ready_at", "<", branch._now() - timedelta(days=branch.wait_days))]),
            "stops": ("laundry.stop", [("branch_id", "=", branch.id), ("state", "=", "planned"), ("date", "<=", today)]),
            "missing": ("laundry.piece", [("shop_id", "=", branch.id), ("missing", "=", True), ("gone", "=", False)]),
        }

    @api.model
    def _labels(self):
        return {"today": self.env._("Due today"), "late": self.env._("Late"), "ready": self.env._("Ready"), "tell": self.env._("Ready, not told"), "waiting": self.env._("Waiting long"),
                "stops": self.env._("Pickups and deliveries"), "missing": self.env._("Missing pieces")}

    @api.model
    def get_data(self, branch_id=False):
        compat.check_access(self.env["laundry.order"], "read")
        branch, shops = self._branch(branch_id)
        labels = self._labels()
        stats = [{"key": key, "label": labels[key], "count": self.env[model].search_count(domain)} for key, (model, domain) in self._domains(branch).items()]
        Order = self.env["laundry.order"]
        soon = Order.search([("branch_id", "=", branch.id), ("state", "in", ("work", "part")), ("all_ready", "=", False)], order="promised_at, id", limit=8)
        ready = Order.search([("branch_id", "=", branch.id), ("all_ready", "=", True), ("state", "in", HERE)], order="ready_at desc, id desc", limit=8)
        return {"branch_id": branch.id, "branches": [{"id": b.id, "name": b.name} for b in shops], "manager": self.env.user.has_group(MANAGER), "stats": stats,
                "has_prices": bool(self.env["laundry.price"].search_count([("company_id", "=", self.env.company.id)], limit=1)),
                "soon": [self._line(o) for o in soon], "ready": [self._line(o) for o in ready]}

    @api.model
    def _line(self, order):
        branch = order.branch_id
        return {"id": order.id, "name": order.name, "customer": order.customer_id.name, "phone": order.customer_id.phone or "", "pieces": order.piece_count, "state": order.state,
                "status": dict(order._fields["state"]._description_selection(self.env))[order.state], "late": order.is_late, "express": order.express,
                "promised": branch._local(order.promised_at).strftime("%a %d %b, %H:%M") if order.promised_at else "", "progress": order.progress or "",
                "racks": ", ".join(sorted(set(order.piece_ids.filtered(lambda p: not p.gone).rack_id.mapped("name")))), "balance": branch._money(order.balance), "open": order.balance > 0}

    @api.model
    def open_list(self, key, branch_id):
        branch, _shops = self._branch(branch_id)
        model, domain = self._domains(branch)[key]
        views = [[False, "list"], [False, "form"]] if model != "laundry.stop" else [[False, "kanban"], [False, "list"], [False, "form"]]
        return {"type": "ir.actions.act_window", "name": self._labels()[key], "res_model": model, "views": views, "domain": domain}

    @api.model
    def find(self, text, branch_id=False):
        """Customers by name or phone, orders by number or tag."""
        text = (text or "").strip()
        if len(text) < 2:
            return {"customers": [], "orders": []}
        company = [("company_id", "=", self.env.company.id)]
        orders = self.env["laundry.order"].search(company + [("name", "=ilike", text)], limit=5)
        tag = self.env["laundry.piece"].search(company + [("name", "=ilike", text)], limit=1)
        orders |= tag.order_id
        Customer = self.env["laundry.customer"]
        customers = Customer.browse()
        if not orders:
            customers = Customer.search(company + ["|", ("name", "ilike", text), ("phone", "ilike", text)], limit=8)
            digits = Customer._digits(text)
            if not customers and len(digits) >= 4 and len(digits) >= len(text.replace(" ", "")) - 4:
                # The number may be written with spaces or without the country code.
                self.env.cr.execute("SELECT id FROM laundry_customer WHERE company_id = %s AND active AND regexp_replace(phone, '[^0-9]', '', 'g') LIKE %s LIMIT 8", [self.env.company.id, "%" + digits + "%"])
                customers = Customer.search([("id", "in", [row[0] for row in self.env.cr.fetchall()])])
        return {"customers": [self._customer(c) for c in customers], "orders": [self._line(o) for o in orders]}

    @api.model
    def _customer(self, customer):
        branch = customer.branch_id or self._branch()[0]
        here = self.env["laundry.order"].search([("customer_id", "=", customer.id), ("state", "in", HERE)], order="id desc", limit=6)
        packages = customer.package_ids.filtered(lambda p: p.left > 0 and p._usable(branch._today()))
        return {"id": customer.id, "name": customer.name, "phone": customer.phone or "", "note": customer.note or "", "business": customer.kind == "business", "monthly": customer.monthly,
                "credit": branch._money(customer.credit_total) if customer.credit_total else "", "owes": branch._money(customer.owes) if customer.owes > 0 else "",
                "plan": customer.membership_id.sudo().name or "", "packages": packages.mapped("display_name"), "extra_ids": customer.extra_ids.ids, "orders": [self._line(o) for o in here]}

    @api.model
    def customer(self, customer_id):
        customer = self.env["laundry.customer"].browse(customer_id).exists()
        return self._customer(customer) if customer else False

    @api.model
    def add_customer(self, name, phone, branch_id=False):
        if not (name or "").strip():
            raise UserError(self.env._("Type the name of the customer."))
        return self._customer(self.env["laundry.customer"].create({"name": name.strip(), "phone": (phone or "").strip(), "branch_id": branch_id or False}))

    # ------------------------------------------------------------------ taking an order
    @api.model
    def catalog(self, customer_id, branch_id):
        """Everything the counter can tap, with the prices of this customer."""
        company = [("company_id", "=", self.env.company.id)]
        branch, _shops = self._branch(branch_id)
        agreement = self.env["laundry.customer"].browse(customer_id).sudo().price_list_id
        garments = self.env["laundry.garment"].search(company)
        services = self.env["laundry.service"].search(company)
        Price = self.env["laundry.price"]
        prices = {}
        for row in Price.search(company + [("list_id", "=", False)]):
            prices.setdefault(row.garment_id.id, {})[row.service_id.id] = Price._find(row.garment_id, row.service_id, agreement) if agreement else row.price
        if agreement:
            for row in agreement.line_ids:
                prices.setdefault(row.garment_id.id, {})[row.service_id.id] = row.price
        units = dict(self.env["laundry.garment"]._fields["unit"]._description_selection(self.env))
        return {
            "categories": [{"id": c.id, "name": c.name} for c in garments.category_id.sorted("sequence")],
            "garments": [{"id": g.id, "name": g.name, "category_id": g.category_id.id, "unit": g.unit, "unit_name": units[g.unit], "min_qty": g.min_qty, "one_tag": g.one_tag, "image": bool(g.image_128),
                          "prices": prices.get(g.id, {})} for g in garments],
            "services": [{"id": s.id, "name": s.name} for s in services],
            "extras": [{"id": e.id, "name": e.name, "price": branch._money(e.price) if e.price else ""} for e in self.env["laundry.extra"].search(company)],
            "express": branch.express_percent, "symbol": branch.currency_id.symbol, "after": branch.currency_id.position == "after", "digits": branch.currency_id.decimal_places}

    @api.model
    def _order_vals(self, vals):
        lines = []
        for i, item in enumerate(vals.get("items") or []):
            line = {"sequence": (i + 1) * 10, "kind": "service", "garment_id": int(item["garment_id"]), "service_id": int(item["service_id"]), "pieces": int(item.get("pieces") or 1),
                    "weight": float(item.get("weight") or 0), "width": float(item.get("width") or 0), "length": float(item.get("length") or 0), "extra_ids": [(6, 0, [int(e) for e in item.get("extra_ids") or []])]}
            if item.get("price") not in (None, "", False):
                line["price_unit"] = float(item["price"])
            lines.append((0, 0, line))
        if not lines:
            raise UserError(self.env._("Add at least one garment or product."))
        out = {"customer_id": int(vals["customer_id"]), "branch_id": int(vals["branch_id"]), "express": bool(vals.get("express")), "note": vals.get("note") or False, "line_ids": lines}
        if vals.get("promised"):
            branch = self.env["laundry.branch"].browse(out["branch_id"])
            out["promised_at"] = branch._utc(fields.Datetime.to_datetime(vals["promised"].replace("T", " ")[:16] + ":00"))
        return out

    @api.model
    def quote(self, vals):
        """What the order would come to, with taxes, offers and packages. Nothing is kept."""
        result = {}
        try:
            with self.env.cr.savepoint():
                order = self.env["laundry.order"].with_context(laundry_quote=True, tracking_disable=True).create(dict(self._order_vals(vals), name="QUOTE"))
                order.line_ids._check_prices()
                order.action_use_packages()
                branch = order.branch_id
                result = {"total": branch._money(order.amount_total), "tax": branch._money(order.amount_tax) if order.amount_tax else "", "before": branch._money(order.amount_before),
                          "off": branch._money(order.amount_off) if order.amount_off > 0 else "", "why": order.discount_note or "",
                          "covered": any(order.line_ids.mapped("package_qty")),
                          "promised": branch._local(order.promised_at).strftime("%Y-%m-%dT%H:%M") if order.promised_at else "",
                          "lines": [branch._money(l.price_total) for l in order.line_ids]}
                raise _Undo()
        except _Undo:
            pass
        except UserError as error:
            return {"error": str(error.args[0])}
        return result

    @api.model
    def receive(self, vals):
        """Take the clothes in: order, tags, promised date."""
        order = self.env["laundry.order"].create(self._order_vals(vals))
        stop = self.env["laundry.stop"].browse(vals.get("stop_id") or False).exists()
        if stop:
            if stop.customer_id != order.customer_id or stop.kind != "pickup" or stop.order_id:
                raise UserError(self.env._("This pickup already has an order or belongs to someone else."))
            stop.order_id = order
        order.action_use_packages()
        order.action_receive()
        return self.order(order.id)

    @api.model
    def order(self, order_id):
        """The order as the counter shows it after taking it in."""
        order = self.env["laundry.order"].browse(order_id)
        branch, money = order.branch_id, order.branch_id._money
        company = [("company_id", "=", order.company_id.id)]
        return dict(self._line(order), customer_id=order.customer_id.id, total=money(order.amount_total), paid=money(order.amount_paid) if order.amount_paid else "", off=order.discount_note or "",
                    monthly=order.monthly, all_ready=order.all_ready, can_pay=order.balance > 0 and not order.monthly and order.state != "cancelled", note=order.note or "",
                    can_deliver=any(p.stage_id.kind in ("pack", "rack") and not p.gone and p.branch_id == branch and not p.transfer_id for p in order.piece_ids),
                    has_credit=bool(order.customer_id.credit_total) and order.bill_state == "open" and not order.monthly and not (order.bonus_use or order.paid_use),
                    defects=[{"id": d.id, "name": d.name} for d in self.env["laundry.defect"].search(company)],
                    lines=[{"id": l.id, "name": l.name, "pieces": l.pieces, "quantity": "%g" % l.quantity, "unit": l.unit or "", "extras": ", ".join(l.extra_ids.mapped("name")), "total": money(l.price_total)}
                           for l in order.line_ids],
                    tags=[{"id": p.id, "code": p.name, "what": p._what(), "service": p.service_id.name, "where": p.where, "gone": bool(p.gone), "color": p.color or "", "brand": p.brand or "", "note": p.note or "",
                           "defect_ids": p.defect_ids.ids, "photos": p.photo_ids.ids} for p in order.piece_ids])

    @api.model
    def add_photo(self, piece_id, data):
        piece = self.env["laundry.piece"].browse(piece_id)
        compat.check_access(piece, "write")
        photo = self.env["laundry.photo"].create({"piece_id": piece.id, "company_id": piece.company_id.id, "image": data})
        return photo.id

    @api.model
    def use_credit(self, order_id):
        self.env["laundry.order"].browse(order_id).action_use_credit()
        return self.order(order_id)

    # ------------------------------------------------------------------ first steps
    @api.model
    def load_starter(self):
        """Common garments, services and extras, so a new laundry has something to start with. Prices are examples to change."""
        compat.check_access(self.env["laundry.service"], "create")
        env, company = self.env, self.env.company
        if env["laundry.garment"].with_context(active_test=False).search_count([("company_id", "=", company.id)], limit=1):
            return False
        stages = {s.name: s for s in env["laundry.stage"]._get(company)}

        def way(*names):
            return [(6, 0, [stages[n].id for n in names if n in stages])]
        wash = env["laundry.service"].create({"name": env._("Wash and Iron"), "sequence": 10, "days": 2, "stage_ids": way("Sorting", "Washing", "Spotting", "Drying", "Ironing", "Quality Check")})
        fold = env["laundry.service"].create({"name": env._("Wash and Fold"), "sequence": 20, "days": 1, "stage_ids": way("Sorting", "Washing", "Drying", "Quality Check")})
        dry = env["laundry.service"].create({"name": env._("Dry Clean"), "sequence": 30, "days": 3, "stage_ids": way("Sorting", "Spotting", "Dry Cleaning", "Ironing", "Quality Check")})
        iron = env["laundry.service"].create({"name": env._("Iron Only"), "sequence": 40, "days": 1, "stage_ids": way("Sorting", "Ironing", "Quality Check")})
        for i, (label, items) in enumerate((
                (env._("Everyday"), ((env._("Shirt"), {"weight": 0.25}, {wash: 3, dry: 5, iron: 1.5}), (env._("T-Shirt"), {"weight": 0.2}, {wash: 2.5, dry: 4, iron: 1.5}),
                                     (env._("Trousers"), {"weight": 0.5}, {wash: 4, dry: 6, iron: 2}), (env._("Dress"), {"weight": 0.5}, {wash: 7, dry: 10, iron: 4}),
                                     (env._("Skirt"), {"weight": 0.35}, {wash: 4, dry: 6, iron: 2.5}), (env._("Sweater"), {"weight": 0.5}, {wash: 5, dry: 7}))),
                (env._("Formal"), ((env._("Suit"), {"weight": 1.4, "parts": env._("Jacket, Trousers")}, {dry: 15, iron: 7}), (env._("Jacket"), {"weight": 0.9}, {dry: 9, iron: 4}),
                                   (env._("Coat"), {"weight": 1.6}, {dry: 14}), (env._("Tie"), {"weight": 0.1}, {dry: 3}), (env._("Evening Dress"), {"weight": 1.2}, {dry: 22}))),
                (env._("Home"), ((env._("Bed Sheet"), {"weight": 0.7}, {wash: 4, iron: 2}), (env._("Duvet"), {"weight": 2.5}, {wash: 15, dry: 18}), (env._("Curtain"), {"unit": "sqm", "weight": 0.5}, {wash: 4, dry: 6}),
                                 (env._("Carpet"), {"unit": "sqm", "weight": 3, "min_qty": 1}, {wash: 8}))),
                (env._("By Weight"), ((env._("Mixed Washing"), {"unit": "kg", "min_qty": 3, "one_tag": True}, {wash: 5, fold: 3}),)),
                (env._("Hotel and Business"), ((env._("Sheet, Counted"), {"one_tag": True, "linen": True, "weight": 0.7}, {wash: 1.5}), (env._("Towel, Counted"), {"one_tag": True, "linen": True, "weight": 0.5}, {fold: 0.8}),
                                               (env._("Pillowcase, Counted"), {"one_tag": True, "linen": True, "weight": 0.15}, {wash: 0.6}), (env._("Uniform"), {"weight": 0.8}, {wash: 4, dry: 7}))))):
            category = env["laundry.garment.category"].create({"name": label, "sequence": (i + 1) * 10})
            for j, (name, vals, prices) in enumerate(items):
                env["laundry.garment"].create(dict(vals, name=name, category_id=category.id, sequence=(j + 1) * 10, price_ids=[(0, 0, {"service_id": s.id, "price": p}) for s, p in prices.items()]))
        env["laundry.extra"].create([{"name": n, "sequence": i * 10} for i, n in enumerate((env._("No Starch"), env._("Light Starch"), env._("Medium Starch"), env._("Heavy Starch"), env._("On Hanger"), env._("Folded")))])
        env["laundry.defect"].create([{"name": n, "sequence": i * 10, "color": i + 1} for i, n in enumerate((
            env._("Stain"), env._("Tear"), env._("Missing Button"), env._("Faded"), env._("Broken Zip"), env._("Worn Collar"), env._("Pulled Thread")))])
        return True
