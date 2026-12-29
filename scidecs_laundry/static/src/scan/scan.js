/** @odoo-module **/
// Written for OWL 2 (Odoo 17 to 19) and OWL 3 (Odoo 20): plain hooks, no static props on OWL 3, "this." in templates.
import * as owl from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const reactive = owl.proxy || owl.useState;

export class LaundryScan extends owl.Component {
    static template = "scidecs_laundry.Scan";

    setup() {
        if (owl.useProps) {
            this.props = owl.useProps(); // Owl 3 (Odoo 20)
        }
        this.orm = useService("orm");
        this.actionService = useService("action");
        const params = (this.props.action || {}).params || {};
        this.sheet = params.transfer_id ? { model: "laundry.transfer", id: params.transfer_id } : params.batch_id ? { model: "laundry.batch", id: params.batch_id } : null;
        this.state = reactive({ setup: null, title: "", mode: "next", staff: 0, reason: "", rack: null, text: "", cards: [], busy: false });
        this.queue = Promise.resolve();
        owl.onWillStart(async () => {
            await this.load(false);
            if (this.sheet) {
                const [record] = await this.orm.read(this.sheet.model, [this.sheet.id], ["name", "state"]);
                this.state.title = record.name;
                this.state.receiving = record.state === "sent";
            }
        });
        owl.onMounted(() => this.focus());
    }

    async load(branch) {
        this.state.setup = await this.orm.call("laundry.piece", "scan_setup", [branch]);
        this.state.staff = this.state.setup.me || 0;
    }

    // A barcode scanner types into the field that has the focus.
    focus() {
        const box = document.querySelector(".o_laundry_scan input[type=search]");
        if (box) {
            box.focus();
        }
    }

    pickBranch(ev) {
        this.state.rack = null;
        return this.load(parseInt(ev.target.value));
    }

    pickStaff(ev) {
        this.state.staff = parseInt(ev.target.value) || 0;
        this.focus();
    }

    pickMode(mode) {
        this.state.mode = mode;
        if (mode !== "rack") {
            this.state.rack = null;
        }
        this.focus();
    }

    // Each stage has a button; the mode is then the number of the stage.
    modeOf(stage) {
        return `${stage.id}`;
    }

    setReason(ev) {
        this.state.reason = ev.target.value;
    }

    type(ev) {
        this.state.text = ev.target.value;
    }

    key(ev) {
        if (ev.key === "Enter") {
            this.go(ev.target.value);
        }
    }

    // Scans come faster than answers: they are worked off one after the other.
    go(text) {
        const code = (text || "").trim();
        this.state.text = "";
        const box = document.querySelector(".o_laundry_scan input[type=search]");
        if (box) {
            box.value = "";
        }
        this.focus();
        if (code) {
            this.queue = this.queue.then(() => this.send(code)).catch((error) => {
                this.push({ error: _t("No answer from the server. Scan %s again.", code), code });
                console.error(error);
            });
        }
        return this.queue;
    }

    async send(code) {
        let card;
        if (this.sheet) {
            card = await this.orm.call(this.sheet.model, "scan", [[this.sheet.id], code]);
        } else {
            const stage = /^\d+$/.test(this.state.mode) ? parseInt(this.state.mode) : false;
            card = await this.orm.call("laundry.piece", "scan", [code, stage ? "stage" : this.state.mode, this.state.setup.branch_id, this.state.staff || false, stage,
                this.state.rack ? this.state.rack.id : false, this.state.reason]);
        }
        if (card.rack) {
            this.state.rack = card.rack;
            this.state.mode = "rack";
            return;
        }
        this.push(card);
    }

    push(card) {
        this.state.cards.unshift({ ...card, key: `${Date.now()}-${Math.random()}` });
        this.state.cards.splice(30);
    }

    openPiece(card) {
        return this.actionService.doAction({ type: "ir.actions.act_window", res_model: "laundry.piece", res_id: card.id, views: [[false, "form"]], target: "current" });
    }

    back() {
        return this.actionService.doAction({ type: "ir.actions.act_window", res_model: this.sheet.model, res_id: this.sheet.id, views: [[false, "form"]], target: "current" }, { clearBreadcrumbs: true });
    }
}

if (!owl.useProps) {
    LaundryScan.props = ["*"];
}

registry.category("actions").add("scidecs_laundry.scan", LaundryScan);
