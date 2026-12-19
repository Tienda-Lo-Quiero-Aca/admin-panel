/** @odoo-module **/

// Alerta global: avisa, en cualquier pantalla, que el Actualizador no pudo
// actualizar una publicacion.
//
// El estado vive en localStorage para que todas las pestañas muestren lo mismo
// y una sola consulte: la primera que ve que pasaron 5 minutos.

import { Component, onMounted, onWillUnmount, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";

const CHECK_MS = 5 * 60 * 1000;
const TICK_MS = 30 * 1000;
const FIRST_CHECK_MS = 6000;
const VISIBLE_CARDS = 3;
const LEAVE_MS = 320;
// Desde aca el gesto es un arrastre y no un toque.
const DRAG_START = 8;
const DISMISS_AT = 130;

export class LqaUpdaterAlerts extends Component {
    static template = "lqa_admin_panel.UpdaterAlerts";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.storageKey = "lqa.updater.alerts." + user.userId;
        this.drag = null;
        this.state = useState({
            failures: [],
            leaving: [],
            expanded: false,
            now: Date.now(),
        });
        this.onStorage = (ev) => {
            if (ev.key === this.storageKey) {
                this.sync();
            }
        };
        onMounted(() => {
            this.sync();
            browser.addEventListener("storage", this.onStorage);
            this.first = browser.setTimeout(() => this.tick(), FIRST_CHECK_MS);
            this.timer = browser.setInterval(() => this.tick(), TICK_MS);
        });
        onWillUnmount(() => {
            browser.removeEventListener("storage", this.onStorage);
            browser.clearTimeout(this.first);
            browser.clearInterval(this.timer);
        });
    }

    // ------------------------------------------------------------- datos

    read() {
        const empty = { checkedAt: 0, failures: [], dismissed: [] };
        try {
            return { ...empty, ...JSON.parse(browser.localStorage.getItem(this.storageKey)) };
        } catch {
            return empty;
        }
    }

    write(changes) {
        try {
            browser.localStorage.setItem(
                this.storageKey,
                JSON.stringify({ ...this.read(), ...changes })
            );
        } catch {
            // Sin almacenamiento la alerta igual funciona en esta pestaña.
        }
    }

    sync() {
        const { failures, dismissed } = this.read();
        this.state.failures = failures.filter((failure) => !dismissed.includes(failure.id));
        if (this.state.failures.length < 2) {
            this.state.expanded = false;
        }
    }

    async tick() {
        this.state.now = Date.now();
        if (Date.now() - this.read().checkedAt < CHECK_MS) {
            return;
        }
        // Se anota antes de pedir: otra pestaña no repite la consulta.
        this.write({ checkedAt: Date.now() });
        try {
            const failures = await this.orm.silent.call("lqa.updater.service", "get_failures", []);
            const ids = failures.map((failure) => failure.id);
            this.write({
                failures,
                dismissed: this.read().dismissed.filter((id) => ids.includes(id)),
            });
            this.sync();
        } catch {
            // Sin permiso o sin Datadog no hay nada para avisar.
        }
    }

    // ------------------------------------------------------------ acciones

    dismiss(ids) {
        this.state.leaving = [...this.state.leaving, ...ids];
        browser.setTimeout(() => {
            this.write({ dismissed: [...this.read().dismissed, ...ids] });
            this.state.leaving = this.state.leaving.filter((id) => !ids.includes(id));
            this.sync();
        }, LEAVE_MS);
    }

    dismissAll() {
        this.dismiss(this.state.failures.map((failure) => failure.id));
    }

    openAudit(search = "") {
        this.state.expanded = false;
        this.action.doAction("lqa_admin_panel.action_lqa_updater_audit", {
            additionalContext: { lqa_outcome: "failed", lqa_search: search },
        });
    }

    // Apiladas, el primer toque las despliega.
    onCardClick(failure) {
        if (this.dragged) {
            return;
        }
        if (this.isStack && !this.state.expanded) {
            this.state.expanded = true;
            return;
        }
        this.openAudit(failure.item);
        this.dismiss([failure.id]);
    }

    onPointerEnter(ev) {
        if (ev.pointerType === "mouse" && this.isStack) {
            this.state.expanded = true;
        }
    }

    onPointerLeave(ev) {
        if (ev.pointerType === "mouse" && !this.drag) {
            this.state.expanded = false;
        }
    }

    onFocusIn(ev) {
        if (this.isStack && ev.target.matches(":focus-visible")) {
            this.state.expanded = true;
        }
    }

    onKeydown(ev) {
        if (ev.key === "Escape") {
            this.state.expanded = false;
        }
    }

    // ------------------------------------------------------------ arrastre
    // La tarjeta sigue al dedo; al soltar decide segun hacia donde iba.

    onPointerDown(ev) {
        this.dragged = false;
        if (ev.button || ev.target.closest(".o_lqa_alert__close")) {
            return;
        }
        this.drag = { x: ev.clientX, dx: 0, active: false, samples: [[ev.timeStamp, ev.clientX]] };
    }

    onPointerMove(ev) {
        const drag = this.drag;
        if (!drag) {
            return;
        }
        const card = ev.currentTarget;
        const moved = ev.clientX - drag.x;
        if (!drag.active) {
            if (Math.abs(moved) < DRAG_START) {
                return;
            }
            drag.active = true;
            drag.x += Math.sign(moved) * DRAG_START;
            card.setPointerCapture(ev.pointerId);
            card.classList.add("is-dragging");
        }
        drag.dx = ev.clientX - drag.x;
        drag.samples = [...drag.samples.slice(-4), [ev.timeStamp, ev.clientX]];
        // Hacia la izquierda no hay nada: ofrece resistencia.
        const shown = drag.dx > 0 ? drag.dx : (drag.dx * 60) / (60 - drag.dx);
        card.style.setProperty("--drag", shown + "px");
    }

    onPointerUp(ev, failure) {
        const drag = this.drag;
        this.drag = null;
        if (!drag?.active) {
            return;
        }
        this.dragged = true;
        const card = ev.currentTarget;
        card.classList.remove("is-dragging");
        card.style.removeProperty("--drag");
        const [time, x] = drag.samples[0];
        const speed = (ev.clientX - x) / Math.max(ev.timeStamp - time, 1);
        const landing = drag.dx + speed * 99;
        if (ev.type === "pointerup" && speed > -0.1 && landing > DISMISS_AT) {
            this.dismiss([failure.id]);
        }
    }

    // ------------------------------------------------------------- dibujo

    get isStack() {
        return this.state.failures.length > 1;
    }

    get cards() {
        return this.state.failures.slice(0, VISIBLE_CARDS);
    }

    get hidden() {
        return this.state.failures.length - 1;
    }

    get style() {
        return "--count: " + this.cards.length;
    }

    title(failure) {
        return "No se actualizó " + (failure.sku || failure.item);
    }

    detail(failure) {
        const tries = "Falló " + failure.attempts + (failure.attempts === 1 ? " vez: " : " veces: ");
        if (/timeout/i.test(failure.error)) {
            return tries + "el servicio no respondió a tiempo.";
        }
        const status = /status code (\d{3})/i.exec(failure.error);
        return tries + (status ? "el servicio devolvió un error " + status[1] + "." : failure.error);
    }

    ago(failure) {
        const minutes = Math.floor((this.state.now - new Date(failure.date)) / 60000);
        if (minutes < 1) {
            return "ahora";
        }
        return minutes < 60 ? "hace " + minutes + " min" : "hace " + Math.floor(minutes / 60) + " h";
    }
}

registry
    .category("main_components")
    .add("lqa_updater_alerts", { Component: LqaUpdaterAlerts, props: {} });
