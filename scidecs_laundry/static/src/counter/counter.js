/** @odoo-module **/
// Written for OWL 2 (Odoo 17 to 19) and OWL 3 (Odoo 20): plain hooks, no static props on OWL 3, "this." in templates.
import * as owl from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const reactive = owl.proxy || owl.useState;
const AREA = ["sqm", "sqft"];

export class LaundryCounter extends owl.Component {
    static template = "scidecs_laundry.Counter";

    setup() {
        if (owl.useProps) {
            this.props = owl.useProps(); // Owl 3 (Odoo 20)
        }
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.state = reactive({
            page: "home", data: null, text: "", found: null, name: "", phone: "", adding: false, customer: null, catalog: null, category: 0, service: 0, items: [], open: -1,
            express: false, promised: "", touched: false, note: "", quote: null, busy: false, order: null, tag: 0, stop: false,
        });
        const params = (this.props.action || {}).params || {};
        owl.onWillStart(async () => {
            await this.load();
            if (params.customer_id) {
                this.state.stop = params.stop_id || false;
                await this.take(await this.call("customer", [params.customer_id]));
            }
        });
        owl.onMounted(() => {
            this.focus();
            this.timer = setInterval(() => {
                if (this.state.page === "home" && !document.hidden && !document.querySelector(".modal")) {
                    this.load();
                }
            }, 60000);
        });
        owl.onWillUnmount(() => {
            clearInterval(this.timer);
            clearTimeout(this.wait);
            clearTimeout(this.pricing);
        });
    }

    call(method, args) {
        return this.orm.call("laundry.counter", method, args || []);
    }

    focus() {
        const box = document.querySelector(".o_laundry_counter input[type=search]");
        if (box) {
            box.focus();
        }
    }

    top() {
        const box = document.querySelector(".o_laundry_counter");
        if (box) {
            box.scrollTop = 0;
        }
    }

    // ---------------------------------------------------------------- first page
    async load(branch) {
        this.state.data = await this.call("get_data", [branch || (this.state.data || {}).branch_id || false]);
    }

    pickBranch(ev) {
        return this.load(parseInt(ev.target.value));
    }

    type(ev) {
        this.state.text = ev.target.value;
        clearTimeout(this.wait);
        this.wait = setTimeout(() => this.find(false), 300);
    }

    key(ev) {
        if (ev.key === "Enter") {
            clearTimeout(this.wait);
            this.state.text = ev.target.value;
            this.find(true);
        }
    }

    async find(enter) {
        const text = this.state.text.trim();
        this.state.adding = false;
        if (text.length < 2) {
            this.state.found = null;
            return;
        }
        const found = await this.call("find", [text, this.state.data.branch_id]);
        if (text !== this.state.text.trim()) {
            return;
        }
        this.state.found = found;
        // A scanned receipt or tag opens its order at once.
        if (enter && found.orders.length === 1 && !found.customers.length) {
            await this.show(found.orders[0].id);
        }
    }

    clear() {
        Object.assign(this.state, { text: "", found: null, adding: false });
        this.focus();
    }

    addCustomer() {
        const text = this.state.text.trim();
        const number = /^[+\d\s()-]+$/.test(text);
        Object.assign(this.state, { adding: true, found: null, name: number ? "" : text, phone: number ? text : "" });
    }

    pick(field, value) {
        this.state[field] = value;
    }

    set(field, ev) {
        this.state[field] = ev.target.value;
    }

    async saveCustomer() {
        if (!this.state.name.trim()) {
            this.notification.add(_t("Type the name of the customer."), { type: "warning" });
            return;
        }
        await this.take(await this.call("add_customer", [this.state.name, this.state.phone, this.state.data.branch_id]));
    }

    async home() {
        Object.assign(this.state, { page: "home", customer: null, order: null, stop: false });
        this.clear();
        await this.load();
        this.top();
    }

    async openList(key) {
        return this.actionService.doAction(await this.call("open_list", [key, this.state.data.branch_id]));
    }

    openForm(model, id) {
        return this.actionService.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id, views: [[false, "form"]], target: "current" });
    }

    async starter() {
        await this.call("load_starter");
        this.notification.add(_t("Added. Check the prices next."), { type: "success" });
        return this.actionService.doAction("scidecs_laundry.action_laundry_price");
    }

    // ---------------------------------------------------------------- taking an order
    async take(customer) {
        if (!customer) {
            return;
        }
        const catalog = await this.call("catalog", [customer.id, this.state.data.branch_id]);
        Object.assign(this.state, {
            page: "take", customer, catalog, category: catalog.categories.length ? catalog.categories[0].id : 0, service: catalog.services.length ? catalog.services[0].id : 0,
            items: [], open: -1, express: false, promised: "", touched: false, note: "", quote: null, found: null, text: "", adding: false,
        });
        this.top();
    }

    async takeAgain() {
        await this.take(await this.call("customer", [this.state.order.customer_id]));
    }

    extraNames(item) {
        return this.state.catalog.extras.filter((e) => item.extra_ids.includes(e.id)).map((e) => e.name).join(", ");
    }

    garments() {
        return this.state.catalog.garments.filter((g) => g.category_id === this.state.category);
    }

    garment(id) {
        return this.state.catalog.garments.find((g) => g.id === id);
    }

    serviceName(id) {
        const service = this.state.catalog.services.find((s) => s.id === id);
        return service ? service.name : "";
    }

    money(value) {
        const cat = this.state.catalog;
        const text = value.toLocaleString(undefined, { minimumFractionDigits: cat.digits, maximumFractionDigits: cat.digits });
        return cat.after ? `${text} ${cat.symbol}` : `${cat.symbol} ${text}`;
    }

    // The service that a tap on this garment will use.
    serviceFor(garment) {
        const priced = Object.keys(garment.prices).map(Number);
        return priced.includes(this.state.service) || !priced.length ? this.state.service : this.state.catalog.services.map((s) => s.id).find((id) => priced.includes(id));
    }

    priceText(garment) {
        const price = garment.prices[this.serviceFor(garment)];
        const unit = garment.unit === "piece" ? "" : ` / ${{ kg: "kg", sqm: "m2", sqft: "sq ft" }[garment.unit]}`;
        return price === undefined ? _t("No price") : this.money(price) + unit;
    }

    isArea(item) {
        return AREA.includes(this.garment(item.garment_id).unit);
    }

    isKg(item) {
        return this.garment(item.garment_id).unit === "kg";
    }

    add(garment) {
        const service_id = this.serviceFor(garment);
        const wishes = [...this.state.customer.extra_ids].sort().join();
        const same = this.state.items.findIndex((i) => garment.unit === "piece" && i.garment_id === garment.id && i.service_id === service_id && [...i.extra_ids].sort().join() === wishes);
        if (same >= 0) {
            this.state.items[same].pieces += 1;
            this.state.open = garment.one_tag ? same : this.state.open;
        } else {
            this.state.items.push({ garment_id: garment.id, service_id, pieces: 1, weight: "", width: "", length: "", extra_ids: [...this.state.customer.extra_ids] });
            this.state.open = garment.unit !== "piece" || garment.one_tag ? this.state.items.length - 1 : -1;
        }
        this.price();
    }

    remove(index) {
        this.state.items.splice(index, 1);
        this.state.open = -1;
        this.price();
    }

    more(item, step) {
        item.pieces = Math.max(1, item.pieces + step);
        this.price();
    }

    setItem(item, field, ev) {
        const value = parseFloat(String(ev.target.value).replace(",", "."));
        item[field] = field === "pieces" ? Math.max(1, Math.round(value) || 1) : value > 0 ? value : "";
        this.price();
    }

    setService(item, ev) {
        item.service_id = parseInt(ev.target.value);
        this.price();
    }

    toggle(list, id) {
        const at = list.indexOf(id);
        if (at >= 0) {
            list.splice(at, 1);
        } else {
            list.push(id);
        }
        this.price();
    }

    openItem(index) {
        this.state.open = this.state.open === index ? -1 : index;
    }

    setExpress(ev) {
        this.state.express = ev.target.checked;
        this.state.touched = false;
        this.price();
    }

    setPromised(ev) {
        this.state.promised = ev.target.value;
        this.state.touched = Boolean(ev.target.value);
    }

    countText(number) {
        return number === 1 ? _t("1 piece") : _t("%s pieces", number);
    }

    pieces() {
        return this.state.items.reduce((sum, i) => sum + i.pieces, 0);
    }

    // What still has to be typed before the order has a price.
    todo() {
        for (const item of this.state.items) {
            const garment = this.garment(item.garment_id);
            if (garment.unit === "kg" && !item.weight) {
                return _t("Type the weight of %s.", garment.name);
            }
            if (AREA.includes(garment.unit) && !(item.width && item.length)) {
                return _t("Type the size of %s.", garment.name);
            }
        }
        return "";
    }

    values() {
        return {
            customer_id: this.state.customer.id, branch_id: this.state.data.branch_id, express: this.state.express, note: this.state.note, stop_id: this.state.stop,
            promised: this.state.touched ? this.state.promised : false, items: this.state.items.map((i) => ({ ...i, extra_ids: [...i.extra_ids] })),
        };
    }

    price() {
        clearTimeout(this.pricing);
        this.pricing = setTimeout(async () => {
            if (!this.state.items.length || this.todo()) {
                this.state.quote = null;
                return;
            }
            const values = this.values();
            const asked = JSON.stringify(values);
            const quote = await this.call("quote", [values]);
            if (this.state.page === "take" && asked === JSON.stringify(this.values())) {
                this.state.quote = quote;
                if (!this.state.touched && quote.promised) {
                    this.state.promised = quote.promised;
                }
            }
        }, 250);
    }

    async receive() {
        const todo = this.todo();
        if (todo || this.state.busy) {
            if (todo) {
                this.notification.add(todo, { type: "warning" });
            }
            return;
        }
        this.state.busy = true;
        try {
            this.state.order = await this.call("receive", [this.values()]);
            Object.assign(this.state, { page: "order", tag: 0, stop: false });
            this.notification.add(_t("Order %s received.", this.state.order.name), { type: "success" });
            this.top();
        } finally {
            this.state.busy = false;
        }
    }

    // ---------------------------------------------------------------- the order, its tags and its money
    async show(id) {
        this.state.order = await this.call("order", [id]);
        Object.assign(this.state, { page: "order", tag: 0, found: null, text: "" });
        this.top();
    }

    async run(method, ids) {
        const model = method === "action_print_tags" || method.startsWith("action") ? "laundry.order" : "laundry.counter";
        const action = await this.orm.call(model, method, [ids || [this.state.order.id]]);
        const again = () => this.show(this.state.order.id);
        if (action && action.type) {
            await this.actionService.doAction(action, { onClose: again });
            if (action.target !== "new" || action.type !== "ir.actions.act_window") {
                await again();
            }
            return;
        }
        return again();
    }

    async useCredit() {
        this.state.order = await this.call("use_credit", [this.state.order.id]);
    }

    openTag(tag) {
        this.state.tag = this.state.tag === tag.id ? 0 : tag.id;
    }

    async saveTag(tag, vals) {
        await this.orm.write("laundry.piece", [tag.id], vals);
    }

    async setTag(tag, field, ev) {
        tag[field] = ev.target.value;
        await this.saveTag(tag, { [field]: ev.target.value });
    }

    async setDefect(tag, id) {
        const at = tag.defect_ids.indexOf(id);
        if (at >= 0) {
            tag.defect_ids.splice(at, 1);
        } else {
            tag.defect_ids.push(id);
        }
        await this.saveTag(tag, { defect_ids: [[6, 0, [...tag.defect_ids]]] });
    }

    defectNames(tag) {
        return this.state.order.defects.filter((d) => tag.defect_ids.includes(d.id)).map((d) => d.name).join(", ");
    }

    // Phones make large pictures: send a smaller copy.
    async addPhoto(tag, ev) {
        const file = ev.target.files[0];
        ev.target.value = "";
        if (!file) {
            return;
        }
        const url = URL.createObjectURL(file);
        try {
            const image = await new Promise((resolve, reject) => {
                const img = new Image();
                img.onload = () => resolve(img);
                img.onerror = reject;
                img.src = url;
            });
            const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
            const canvas = document.createElement("canvas");
            canvas.width = Math.round(image.width * scale);
            canvas.height = Math.round(image.height * scale);
            canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
            tag.photos.push(await this.call("add_photo", [tag.id, canvas.toDataURL("image/jpeg", 0.85).split(",")[1]]));
        } catch {
            this.notification.add(_t("This file is not a picture."), { type: "warning" });
        } finally {
            URL.revokeObjectURL(url);
        }
    }
}

if (!owl.useProps) {
    LaundryCounter.props = ["*"];
}

registry.category("actions").add("scidecs_laundry.counter", LaundryCounter);
