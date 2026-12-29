# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, models

from . import compat


class LaundryDemo(models.AbstractModel):
    """Example data, loaded only into databases created with demo data. Every name is invented."""
    _inherit = "laundry.counter"

    @api.model
    def _load_demo(self):
        env, company = self.env, self.env.company
        if not self.load_starter():
            return
        shop = env["laundry.branch"]._get(company)
        shop.write({"name": "Lake Road", "phone": "+91 90000 10000", "express_percent": 50, "express_days": 1, "delivery_fee": 3, "free_delivery_from": 30, "storage_free_days": 30, "storage_fee": 0.5,
                    "terms": "Please collect within 30 days. Claims within 7 days, with this receipt."})
        second = env["laundry.branch"].create({"name": "Market Street", "kind": "shop", "plant_id": shop.id, "company_id": company.id})
        garments = {g.name: g for g in env["laundry.garment"].search([("company_id", "=", company.id)])}
        services = {s.name: s for s in env["laundry.service"].search([("company_id", "=", company.id)])}
        extras = {e.name: e for e in env["laundry.extra"].search([("company_id", "=", company.id)])}
        extras["Heavy Starch"].price = 0.5
        defects = {d.name: d for d in env["laundry.defect"].search([("company_id", "=", company.id)])}
        stages = {s.name: s for s in env["laundry.stage"]._get(company)}
        racks = [env["laundry.rack"].create({"name": "%s-%02d" % (row, n), "branch_id": shop.id, "company_id": company.id}) for row in "AB" for n in range(1, 7)]
        for name, item in garments.items():
            if item.linen:
                item.replace_price = 12

        # Machines, programs and chemicals
        soap, softener, solvent = env["product.product"].create([dict(compat.storable_values(env), name=n, standard_price=c, list_price=c * 1.5) for n, c in (
            ("Liquid Detergent", 4.0), ("Softener", 3.0), ("Cleaning Solvent", 9.0))])
        for product, quantity in ((soap, 60), (softener, 40), (solvent, 25)):
            env["stock.quant"].sudo()._update_available_quantity(product, shop._stock_location(), quantity)
        machines = {n: env["laundry.machine"].create({"name": n, "kind": k, "capacity": c, "branch_id": shop.id, "company_id": company.id}) for n, k, c in (
            ("Washer 1", "washer", 12), ("Washer 2", "washer", 25), ("Dry Cleaner", "dryclean", 15), ("Dryer 1", "dryer", 20))}
        programs = {}
        for name, stage, minutes, use in (("White, 60 Degrees", "Washing", 55, ((soap, 0.1, 0.02), (softener, 0.05, 0.01))), ("Colour, 40 Degrees", "Washing", 45, ((soap, 0.1, 0.015),)),
                                          ("Solvent, Normal", "Dry Cleaning", 40, ((solvent, 0.2, 0.03),)), ("Tumble, Medium", "Drying", 35, ())):
            programs[name] = env["laundry.program"].create({"name": name, "stage_id": stages[stage].id, "minutes": minutes, "company_id": company.id,
                                                             "chemical_ids": [(0, 0, {"product_id": p.id, "per_load": load, "per_kg": kg}) for p, load, kg in use]})

        # People and how they are paid
        Pay = env["laundry.pay.plan"]

        def work(names, value, pay="each"):
            return (0, 0, {"applies": "work", "stage_ids": [(6, 0, [stages[n].id for n in names])], "pay": pay, "value": value})
        per_piece = Pay.create({"name": "Paid by Piece", "terms": "work", "rule_ids": [work(("Ironing",), 0.4), work(("Quality Check", "Packed"), 0.1)]})
        per_kg = Pay.create({"name": "Salary and Work by kg", "terms": "both", "rule_ids": [work(("Washing", "Dry Cleaning", "Drying"), 0.15, "kg")]})
        driver_pay = Pay.create({"name": "Salary and Deliveries", "terms": "both", "rule_ids": [(0, 0, {"applies": "delivery", "pay": "each", "value": 1})]})
        front = Pay.create({"name": "Salary and Sales", "terms": "both", "rule_ids": [(0, 0, {"applies": "service", "pay": "percent", "value": 2}), (0, 0, {"applies": "package", "pay": "percent", "value": 5})]})
        people = {}
        for name, role, plan, salary in (("Aarti Nair", "counter", front, 900), ("Rohan Das", "washer", per_kg, 700), ("Meera Iyer", "ironer", per_piece, 0), ("Kabir Sen", "ironer", per_piece, 0),
                                         ("Farhan Ali", "driver", driver_pay, 600)):
            people[name] = env["laundry.staff"].create({"name": name, "role": role, "plan_id": plan.id, "salary": salary, "branch_ids": [(6, 0, (shop | second).ids)], "company_id": company.id})
        routes = {n: env["laundry.route"].create({"name": n, "staff_id": people["Farhan Ali"].id, "company_id": company.id}) for n in ("North", "Lake Side")}
        slots = [env["laundry.slot"].create({"hour_from": a, "hour_to": b, "max_stops": 8, "company_id": company.id}) for a, b in ((9, 11), (11, 13), (16, 19))]

        # Plans, packages and offers
        env["laundry.topup.plan"].create([{"name": "Pay 100, Spend 110", "pay": 100, "bonus": 10}, {"name": "Pay 250, Spend 290", "pay": 250, "bonus": 40}])
        env["laundry.package"].create([
            {"name": "60 Pieces a Month", "unit": "piece", "quantity": 60, "price": 140, "valid_days": 30, "service_ids": [(6, 0, (services["Wash and Iron"] | services["Iron Only"]).ids)]},
            {"name": "30 kg Wash and Fold", "unit": "kg", "quantity": 30, "price": 75, "valid_days": 60, "service_ids": [(6, 0, services["Wash and Fold"].ids)]}])
        env["laundry.plan"].create({"name": "Gold", "months": 12, "price": 60, "discount": 10, "free_express": True, "free_delivery": True})
        env["laundry.offer"].create([{"name": "5 Shirts for 4", "kind": "buy_get", "buy_qty": 4, "get_qty": 1, "garment_ids": [(6, 0, garments["Shirt"].ids)]},
                                     {"name": "Welcome", "kind": "percent", "value": 20, "who": "first", "code": "WELCOME"}])

        # Customers
        agreement = env["laundry.price.list"].create({"name": "Hotel Prices", "discount": 15, "line_ids": [
            (0, 0, {"garment_id": garments[n].id, "service_id": services[s].id, "price": p}) for n, s, p in (
                ("Sheet, Counted", "Wash and Iron", 1.1), ("Towel, Counted", "Wash and Fold", 0.55), ("Pillowcase, Counted", "Wash and Iron", 0.45))]})
        customers = {}
        for i, (name, vals) in enumerate((
                ("Ananya Rao", {"street": "12 Lake Road", "route_id": routes["Lake Side"].id, "door_note": "Second floor, ring twice", "extra_ids": [(6, 0, extras["On Hanger"].ids)], "note": "No strong perfume."}),
                ("Vivek Menon", {"street": "4 Hill View", "route_id": routes["North"].id}), ("Sara Thomas", {}), ("Priya Kulkarni", {"street": "88 Garden Lane", "route_id": routes["North"].id}),
                ("Arjun Bose", {}), ("Nisha Verma", {"street": "7 Station Street", "route_id": routes["Lake Side"].id}), ("Dev Malhotra", {}), ("Leela Joseph", {}),
                ("Blue Lake Hotel", {"kind": "business", "monthly": True, "price_list_id": agreement.id, "street": "1 Shore Drive", "route_id": routes["Lake Side"].id}))):
            customers[name] = env["laundry.customer"].create(dict(vals, name=name, phone="+91 90000 2%04d" % (i * 37 + 11), branch_id=shop.id, marketing_ok=True, company_id=company.id))
        for name, number in (("Sheet, Counted", 300), ("Towel, Counted", 500), ("Pillowcase, Counted", 400)):
            env["laundry.linen"].create({"customer_id": customers["Blue Lake Hotel"].id, "garment_id": garments[name].id, "kind": "start", "quantity": number})

        # Orders: (customer, days since received, days until promised, express, lines, how far the pieces are)
        now = shop._now()
        wash, fold, dry, iron = ("Wash and Iron", "Wash and Fold", "Dry Clean", "Iron Only")
        orders = []
        for name, ago, promise, express, lines, reached in (
                ("Ananya Rao", 3, -1, False, ((wash, "Shirt", 3), (dry, "Suit", 1)), ("Packed", "Packed", "Ironing", "Dry Cleaning", "Spotting")),
                ("Vivek Menon", 1, 0, True, ((wash, "Shirt", 5), (wash, "Trousers", 2)), ("Ironing", "Ironing", "Quality Check", "Drying", "Drying", "Washing", "Washing")),
                ("Sara Thomas", 1, 1, False, ((dry, "Evening Dress", 1), (dry, "Coat", 1)), ("Spotting", "Sorting")),
                ("Priya Kulkarni", 2, 0, False, ((fold, "Mixed Washing", 14),), ("On Rack",)),
                ("Arjun Bose", 4, -1, False, ((wash, "Shirt", 4), (iron, "Trousers", 2)), ("On Rack",) * 6),
                ("Nisha Verma", 3, 0, False, ((dry, "Dress", 2), (wash, "Bed Sheet", 2)), ("On Rack",) * 4),
                ("Dev Malhotra", 45, -42, False, ((dry, "Jacket", 1),), ("On Rack",)),
                ("Blue Lake Hotel", 1, 1, False, ((wash, "Sheet, Counted", 30), (fold, "Towel, Counted", 90), (wash, "Pillowcase, Counted", 80)), ("Washing", "Drying", "Sorting")),
                ("Leela Joseph", 0, 2, False, ((wash, "Curtain", 2), (dry, "Sweater", 3)), ())):
            order = env["laundry.order"].create({"customer_id": customers[name].id, "branch_id": shop.id, "staff_id": people["Aarti Nair"].id, "express": express, "line_ids": [
                (0, 0, dict({"garment_id": garments[g].id, "service_id": services[s].id, "pieces": n, "extra_ids": [(6, 0, customers[name].extra_ids.ids if s != fold else [])]},
                            **({"weight": 7.4} if g == "Mixed Washing" else {"width": 1.5, "length": 2.4} if g == "Curtain" else {}))) for s, g, n in lines]})
            order.action_receive()
            moment = now - timedelta(days=ago, hours=2)
            order.sudo().write({"received_at": moment, "promised_at": shop._at(shop._today() + timedelta(days=promise), 18)})
            for piece, target in zip(order.piece_ids, reached):
                way = piece.service_id._way().filtered(lambda s: s.kind != "start" and s.sequence <= stages[target].sequence)
                for step, stage in enumerate(way | stages[target]):
                    who = {"Ironing": "Meera Iyer" if piece.id % 2 else "Kabir Sen", "Quality Check": "Kabir Sen", "Packed": "Kabir Sen"}.get(stage.name, "Rohan Das")
                    rack = racks[len(orders)] if stage.kind == "rack" else None
                    piece._put(stage, staff=people[who], rack=rack)
                    piece.sudo().move_ids.sorted("id")[-1:].date = min(moment + timedelta(hours=3 * (step + 1)), now)
            if order.ready_at:
                order.sudo().write({"ready_at": min(moment + timedelta(days=min(ago, 2), hours=1), now), "hours": min(ago, 2) * 24 + 1})
            orders.append(order)
        first = orders[0].piece_ids
        first[0].write({"color": "White", "brand": "Northline"})
        first[1].write({"color": "Light blue"})
        first[2].write({"color": "White", "defect_ids": [(6, 0, defects["Missing Button"].ids)], "note": "Second button from the top"})
        first[3].write({"color": "Dark grey", "defect_ids": [(6, 0, defects["Stain"].ids)], "note": "Wine, left sleeve"})
        first[4].color = "Dark grey"
        orders[1].piece_ids[0]._rewash("Collar still dirty", staff=people["Kabir Sen"])
        orders[2].piece_ids[1].action_missing()

        # A finished load and one that runs
        for name, program, pieces, end in (("Washer 2", "White, 60 Degrees", orders[7].piece_ids[:1], False), ("Dry Cleaner", "Solvent, Normal", orders[2].piece_ids[:1], True)):
            load = env["laundry.batch"].create({"machine_id": machines[name].id, "program_id": programs[program].id, "branch_id": shop.id, "staff_id": people["Rohan Das"].id, "piece_ids": [(6, 0, pieces.ids)]})
            load.action_start()
            if end:
                load.action_finish()

        # Clothes taken in at the second shop, on their way to the plant
        far = env["laundry.order"].create({"customer_id": customers["Dev Malhotra"].id, "branch_id": second.id, "staff_id": people["Aarti Nair"].id,
                                            "line_ids": [(0, 0, {"garment_id": garments["Shirt"].id, "service_id": services[wash].id, "pieces": 6})]})
        far.action_receive()
        sheet = env["laundry.transfer"].create({"from_branch_id": second.id, "to_branch_id": shop.id, "bags": 1, "carrier": "Farhan Ali"})
        sheet.action_fill()
        sheet.action_send()

        # The driver's day
        today, driver = shop._today(), people["Farhan Ali"]
        Stop = env["laundry.stop"]
        Stop.create({"kind": "delivery", "customer_id": customers["Nisha Verma"].id, "order_id": orders[5].id, "branch_id": shop.id, "date": today, "slot_id": slots[0].id, "staff_id": driver.id})
        Stop.create({"kind": "delivery", "customer_id": customers["Priya Kulkarni"].id, "order_id": orders[3].id, "branch_id": shop.id, "date": today, "slot_id": slots[1].id, "staff_id": driver.id})
        Stop.create({"kind": "pickup", "customer_id": customers["Ananya Rao"].id, "branch_id": shop.id, "date": today, "slot_id": slots[2].id, "staff_id": driver.id})
        Stop.create({"kind": "pickup", "customer_id": customers["Blue Lake Hotel"].id, "branch_id": shop.id, "date": today + timedelta(days=1), "slot_id": slots[0].id, "staff_id": driver.id})
        self._demo_money(shop, customers, people, garments, services, stages)

    def _demo_money(self, shop, customers, people, garments, services, stages):
        """Paid orders, a claim, a monthly invoice and a pay statement. They need a chart of accounts, which a new company may not have yet."""
        env, today = self.env, shop._today()
        journal = env["account.journal"].search([("type", "in", ("cash", "bank")), ("company_id", "=", shop.company_id.id)], limit=1)
        if not journal or not customers["Ananya Rao"].partner_id.property_account_receivable_id:
            return
        env["laundry.credit"]._topup(customers["Ananya Rao"], 100, journal, plan=env["laundry.topup.plan"].search([("name", "=", "Pay 100, Spend 110")], limit=1))
        rack = stages["On Rack"]
        for name, ago, lines in (("Sara Thomas", 24, (("Dry Clean", "Coat", 2),)), ("Vivek Menon", 20, (("Wash and Iron", "Shirt", 6), ("Dry Clean", "Suit", 1))), ("Priya Kulkarni", 15, (("Wash and Fold", "Mixed Washing", 11),)),
                                  ("Ananya Rao", 13, (("Wash and Iron", "Dress", 3), ("Dry Clean", "Suit", 1))), ("Leela Joseph", 9, (("Dry Clean", "Jacket", 2), ("Wash and Iron", "Trousers", 3))),
                                  ("Arjun Bose", 6, (("Wash and Iron", "Shirt", 7),)), ("Blue Lake Hotel", 8, (("Wash and Iron", "Sheet, Counted", 40), ("Wash and Fold", "Towel, Counted", 60)))):
            order = env["laundry.order"].create({"customer_id": customers[name].id, "branch_id": shop.id, "staff_id": people["Aarti Nair"].id, "line_ids": [
                (0, 0, dict({"garment_id": garments[g].id, "service_id": services[s].id, "pieces": n}, **({"weight": 5.6} if g == "Mixed Washing" else {}))) for s, g, n in lines]})
            order.action_receive()
            for piece in order.piece_ids:
                for stage in piece.service_id._way().filtered(lambda s: s.kind == "work"):
                    piece._put(stage, staff=people["Kabir Sen" if stage.name == "Ironing" else "Rohan Das"])
                piece._put(rack)
            if not order.monthly:
                order._register_payment(order.balance, journal)
            order._deliver(order.piece_ids)
            begin = shop._at(today - timedelta(days=ago), 10)
            days = 1 + ago % 3
            order.sudo().write({"received_at": begin, "promised_at": begin + timedelta(days=3, hours=8), "ready_at": begin + timedelta(days=days), "hours": days * 24, "delivered_at": begin + timedelta(days=days, hours=6)})
        claimed = customers["Leela Joseph"].order_ids.sorted("id")[-1:]
        env["laundry.claim"].create({"order_id": claimed.id, "piece_id": claimed.piece_ids[0].id, "kind": "damaged", "asked": 40, "amount": 25, "description": "A button broke in the machine."})
        month = env["laundry.monthly"].create({"customer_id": customers["Blue Lake Hotel"].id, "date_from": today - timedelta(days=30), "date_to": today})
        month.action_collect()
        month.action_invoice()
        statement = env["laundry.pay.statement"].create({"staff_id": people["Rohan Das"].id, "date_from": today.replace(day=1), "date_to": today})
        statement.action_calculate()
