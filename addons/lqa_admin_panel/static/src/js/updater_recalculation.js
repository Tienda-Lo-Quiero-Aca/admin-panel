/** @odoo-module **/

import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { useService } from "@web/core/utils/hooks";

const REFRESH_MS = 10000;

const STATES = {
    running: { label: "En curso", tone: "is-info", icon: "fa fa-refresh fa-spin" },
    finished: { label: "Terminado", tone: "is-ok", icon: "fa fa-check" },
    cancelled: { label: "Cancelado", tone: "is-idle", icon: "fa fa-ban" },
    failed: { label: "Se cortó", tone: "is-danger", icon: "fa fa-exclamation" },
    expired: { label: "Se venció", tone: "is-danger", icon: "fa fa-clock-o" },
};

const percent = (value) =>
    new Intl.NumberFormat("es-AR", { maximumFractionDigits: 4 }).format(value) + " %";

// Que se va a hacer, dicho antes de hacerlo.
export class LqaRecalculationDialog extends ConfirmationDialog {
    static template = "lqa_admin_panel.UpdaterRecalculationDialog";
    static components = { Dialog };
    static props = {
        ...ConfirmationDialog.props,
        percentage: Number,
        saves: Boolean,
        running: Boolean,
        simulation: { type: [Boolean, { value: null }], optional: true },
    };

    get tone() {
        return this.props.simulation === true ? "is-info" : "is-danger";
    }

    get percentage() {
        return percent(this.props.percentage);
    }
}

// Lo comparten la tarjeta y el guardado de las variables.
export function useRecalculation() {
    const orm = useService("orm");
    const dialog = useService("dialog");
    const notification = useService("notification");
    let timer = null;
    let alive = true;

    const recalculation = useState({
        data: null,
        error: "",
        busy: false,
        load,
        ask,
        askStart(percentage) {
            ask({
                title: "Recalcular todas las premium",
                confirmLabel: "Recalcular ahora",
                percentage,
                confirm: start,
            });
        },
        askCancel() {
            dialog.add(ConfirmationDialog, {
                title: "Cancelar el recálculo",
                body: "Lo que ya se procesó queda como está y el resto no se toca. Si lo volvés a lanzar, empieza desde el principio.",
                confirmLabel: "Cancelar el recálculo",
                cancelLabel: "Volver",
                confirm: cancel,
                cancel: () => {},
            });
        },
    });

    function ask(props) {
        const data = recalculation.data;
        dialog.add(LqaRecalculationDialog, {
            saves: false,
            cancelLabel: "Volver",
            cancel: () => {},
            running: Boolean(data?.running),
            simulation: data?.simulation ?? null,
            ...props,
        });
    }

    async function load() {
        clearTimeout(timer);
        try {
            const data = await orm.silent.call("lqa.updater.service", "get_recalculation", []);
            Object.assign(recalculation, { data, error: "" });
        } catch (error) {
            recalculation.error = error?.data?.message || "No se pudo consultar el recálculo.";
        }
        // Un load() que se cruzo con otro no deja dos relojes andando.
        clearTimeout(timer);
        if (alive && recalculation.data?.running) {
            timer = setTimeout(load, REFRESH_MS);
        }
    }

    async function run(method, done, failed) {
        recalculation.busy = true;
        try {
            const result = await orm.call("lqa.updater.service", method, []);
            notification.add(...done(result));
        } catch (error) {
            notification.add(error?.data?.message || failed, { type: "danger" });
        }
        await load();
        recalculation.busy = false;
    }

    const start = () =>
        run(
            "start_recalculation",
            () => ["Arrancó el recálculo. Podés cerrar esta pantalla: sigue solo.", { type: "success" }],
            "No se pudo lanzar el recálculo."
        );

    const cancel = () =>
        run(
            "cancel_recalculation",
            (cancelled) =>
                cancelled
                    ? ["Recálculo cancelado.", { type: "success" }]
                    : ["Ya no había ningún recálculo en curso.", { type: "info" }],
            "No se pudo cancelar el recálculo."
        );

    onWillStart(() => {
        load();
    });
    onWillUnmount(() => {
        alive = false;
        clearTimeout(timer);
    });
    return recalculation;
}

export class LqaUpdaterRecalculation extends Component {
    static template = "lqa_admin_panel.UpdaterRecalculation";
    // `percentage` es el recargo guardado; `blocked`, si hay cambios sin guardar.
    static props = ["recalculation", "percentage", "blocked", "openSettings"];

    get data() {
        return this.props.recalculation.data;
    }

    get run() {
        return this.data?.run || null;
    }

    get badge() {
        return STATES[this.run.state] || { label: this.run.state, tone: "is-idle", icon: "fa fa-minus" };
    }

    get when() {
        const { state, started_at, finished_at } = this.run;
        if (state === "running" || !finished_at) {
            return started_at ? "Empezó el " + this.dateTime(started_at) : "";
        }
        return this.dateTime(finished_at);
    }

    get figures() {
        const run = this.run;
        return [
            { label: "Clásicas revisadas", value: this.num(run.reviewed) },
            { label: run.simulation ? "Premium que cambiarían" : "Cambios enviados", value: this.num(run.changed) },
            { label: "Sin cambios", value: this.num(run.unchanged) },
            { label: "Recargo usado", value: run.percentage === undefined || run.percentage === null ? "—" : percent(run.percentage) },
        ];
    }

    num(value) {
        return new Intl.NumberFormat("es-AR").format(value);
    }

    dateTime(value) {
        return new Intl.DateTimeFormat("es-AR", {
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
            hour12: false,
        }).format(new Date(value));
    }
}
