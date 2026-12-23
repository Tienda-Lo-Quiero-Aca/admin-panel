/** @odoo-module **/

// Actualizador > Ejecuciones manuales: procesos que se lanzan a mano.
//
// Cada ejecucion es una tarjeta propia. Para sumar otra, se agrega su
// componente al template y, si necesita datos, se cargan en load(). Lanzar y
// cancelar lo controla el servidor (solo administradores del panel).

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { LqaUpdaterRecalculation, useRecalculation } from "@lqa_admin_panel/js/updater_recalculation";
import { reasonLabel } from "@lqa_admin_panel/js/updater_audit";

const FIELDS = {
    price: "Precio",
    stock: "Stock",
    available_quantity: "Stock",
    status: "Estado",
};
const STATUS = { active: "Activa", paused: "Pausada", closed: "Cerrada", under_review: "En revisión" };
const OUTCOMES = { queued: "enviadas", "dry-run": "simuladas", skipped: "sin cambios" };

// Registro de una corrida, leido de Datadog a pedido (no con el refresco).
export class LqaRecalculationLog extends Component {
    static template = "lqa_admin_panel.UpdaterRecalculationLog";
    static props = ["runId", "running"];

    setup() {
        this.orm = useService("orm");
        this.state = useState({
            open: false,
            kind: "events",
            rows: [],
            cursor: false,
            loading: false,
            loaded: false,
            error: "",
            configured: true,
            canConfigure: false,
            datadogUrl: "",
            pages: 0,
        });
    }

    toggle() {
        this.state.open = !this.state.open;
        if (this.state.open && !this.state.loaded) {
            this.load(this.state.kind);
        }
    }

    show(kind) {
        if (kind !== this.state.kind || !this.state.loaded) {
            this.load(kind);
        }
    }

    async load(kind, more = false) {
        const state = this.state;
        state.kind = kind;
        state.loading = true;
        state.error = "";
        if (!more) {
            state.rows = [];
            state.cursor = false;
            state.pages = 0;
        }
        try {
            const result = await this.orm.silent.call(
                "lqa.updater.service",
                "get_recalculation_log",
                [this.props.runId, kind, more ? state.cursor : false]
            );
            if (!result.configured) {
                state.configured = false;
                state.canConfigure = Boolean(result.can_configure);
            } else {
                state.configured = true;
                state.rows = more ? [...state.rows, ...result.rows] : result.rows;
                state.cursor = result.cursor;
                state.pages += result.pages || 0;
                state.datadogUrl = result.datadog_url;
            }
            state.loaded = true;
        } catch (error) {
            state.error = error?.data?.message || "No se pudo leer el registro en Datadog.";
        } finally {
            state.loading = false;
        }
    }

    fieldLabel(name) {
        return FIELDS[name] || name;
    }

    fieldValue(name, value) {
        if (value === null || value === undefined || value === "") {
            return "—";
        }
        if (name === "price") {
            return "$ " + new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 }).format(value);
        }
        if (name === "status") {
            return STATUS[value] || value;
        }
        if (typeof value === "number") {
            return new Intl.NumberFormat("es-AR").format(value);
        }
        return String(value);
    }

    outcomesText(row) {
        const parts = Object.entries(row.outcomes || {})
            .filter(([, count]) => count)
            .map(([key, count]) => `${new Intl.NumberFormat("es-AR").format(count)} ${OUTCOMES[key] || key}`);
        return parts.join(" · ");
    }

    skipText(row) {
        return Object.entries(row.skip_reasons || {})
            .filter(([, count]) => count)
            .map(([key, count]) => `${reasonLabel(key)}: ${new Intl.NumberFormat("es-AR").format(count)}`)
            .join(" · ");
    }

    dateTime(value) {
        if (!value) {
            return "";
        }
        return new Intl.DateTimeFormat("es-AR", {
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false,
        }).format(new Date(value));
    }
}

export class LqaUpdaterRuns extends Component {
    static template = "lqa_admin_panel.UpdaterRuns";
    static components = { LqaUpdaterRecalculation, LqaRecalculationLog };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.recalculation = useRecalculation();
        this.state = useState({ variables: null, error: "" });
        onWillStart(() => {
            this.load();
        });
    }

    async load() {
        this.state.error = "";
        try {
            this.state.variables = await this.orm.silent.call(
                "lqa.updater.service",
                "get_variables",
                []
            );
        } catch (error) {
            this.state.error = error?.data?.message || "No se pudieron traer las variables.";
        }
    }

    // Recargo guardado: la suma de las variables o el fijo si no hay ninguna.
    get percentage() {
        const data = this.state.variables;
        if (!data?.configured) {
            return null;
        }
        const values = (data.variables || []).map((variable) => Number(variable.value) || 0);
        if (!values.length) {
            return data.default_percentage;
        }
        return Math.round(values.reduce((sum, value) => sum + value, 0) * 10000) / 10000;
    }

    get ready() {
        return this.percentage !== null;
    }

    reload() {
        this.load();
        this.recalculation.load();
    }

    openVariables() {
        this.action.doAction("lqa_admin_panel.action_lqa_updater_variables");
    }

    openSettings() {
        this.action.doAction("lqa_admin_panel.action_lqa_settings");
    }
}

registry.category("actions").add("lqa_admin_panel.updater_runs", LqaUpdaterRuns);
