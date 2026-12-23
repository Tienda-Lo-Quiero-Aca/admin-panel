/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const RANGES = [
    { code: "1h", label: "1 hora" },
    { code: "24h", label: "24 horas" },
    { code: "7d", label: "7 días" },
];

const OUTCOMES = [
    { code: "all", label: "Todo" },
    { code: "queued", label: "Enviados", badge: "Enviado", tone: "is-ok", icon: "fa fa-check" },
    { code: "dry-run", label: "Simulados", badge: "Simulado", tone: "is-info", icon: "fa fa-flask" },
    { code: "skipped", label: "Sin cambios", badge: "Sin cambios", tone: "is-idle", icon: "fa fa-minus" },
    { code: "failed", label: "Con error", badge: "Error", tone: "is-danger", icon: "fa fa-exclamation" },
];

// Motivos de "Sin cambios" (campo reason de update-catalog-meli). Los que ya
// no se generan quedan porque siguen en los registros viejos.
const REASONS = {
    "premium-not-found": "No tiene premium",
    "classic-prices-differ": "Clásicas con precios distintos",
    "premium-under-review": "Premium en revisión",
    "premium-inactive": "Premium inactiva",
    "premium-closed": "Premium cerrada",
    "premium-not-syncable": "Premium en otro estado",
    "covered-by-other-classic": "Se procesó con otra clásica del SKU",
    unchanged: "La premium ya estaba igual",
    "classic-not-found": "Catalog Sync no encontró la clásica",
    "not-a-classic": "El aviso no era de una clásica",
    "classic-status-unknown": "No se sabe el estado de la clásica",
    "ambiguous-sku": "El SKU tiene más de una clásica o premium",
    "classic-in-promotion": "La clásica está en promoción",
};

// Hasta el deploy del 23/12/2026 14:47 (hora de Argentina), premium-not-found
// también juntaba las premium en revisión, inactivas o cerradas.
const NOT_FOUND_CHANGED_AT = Date.parse("2026-12-23T17:47:00Z");

export function reasonLabel(code, date) {
    if (code === "premium-not-found" && date && Date.parse(date) < NOT_FOUND_CHANGED_AT) {
        return "No tiene premium activa ni pausada";
    }
    return REASONS[code] || code;
}

const round = (value) => Math.round(value * 100) / 100;

const STATUSES = {
    active: "Activa",
    paused: "Pausada",
    closed: "Cerrada",
    inactive: "Inactiva",
    under_review: "En revisión",
    payment_required: "Pago pendiente",
};

export class LqaUpdaterAudit extends Component {
    static template = "lqa_admin_panel.UpdaterAudit";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ranges = RANGES;
        this.requestId = 0;
        // La alerta de fallas abre la pantalla ya filtrada.
        const context = this.props.action?.context || {};
        const search = context.lqa_search || "";
        this.state = useState({
            range: "24h",
            outcome: context.lqa_outcome || "all",
            reason: "",
            text: search,
            search,
            configured: true,
            canConfigure: false,
            summary: null,
            rows: [],
            cursor: false,
            window: false,
            datadogUrl: "",
            loaded: false,
            loading: false,
            error: "",
        });
        // Sin await: la vista se dibuja al instante y los datos llegan despues.
        onWillStart(() => {
            this.load();
        });
    }

    // Datadog limita las busquedas por hora: no hay refresco automatico.
    async load({ more = false } = {}) {
        const request = ++this.requestId;
        const { range, outcome, reason, search, cursor, window } = this.state;
        this.state.loading = true;
        this.state.error = "";
        try {
            const result = await this.orm.call("lqa.updater.service", "get_audit", [
                { range, outcome, reason, search },
                more ? cursor : false,
                more ? window : false,
            ]);
            if (request !== this.requestId) {
                return; // Cambiaron los filtros mientras tanto.
            }
            this.state.configured = result.configured;
            this.state.canConfigure = Boolean(result.can_configure);
            if (result.configured) {
                this.state.rows = more ? [...this.state.rows, ...result.rows] : result.rows;
                this.state.cursor = result.cursor;
                this.state.window = result.window;
                this.state.datadogUrl = result.datadog_url;
                this.state.summary = result.summary || this.state.summary;
            }
            this.state.loaded = true;
        } catch (error) {
            if (request === this.requestId) {
                this.state.error = error?.data?.message || "No se pudieron leer los logs.";
                if (!more) {
                    // Lo que quedo en pantalla es de otro filtro.
                    this.state.rows = [];
                    this.state.summary = null;
                    this.state.cursor = false;
                }
            }
        } finally {
            if (request === this.requestId) {
                this.state.loading = false;
            }
        }
    }

    setRange(code) {
        this.state.range = code;
        this.load();
    }

    setOutcome(code, reason = "") {
        this.state.outcome = code;
        this.state.reason = reason;
        this.load();
    }

    submitSearch() {
        this.state.search = this.state.text.trim();
        this.load();
    }

    clearSearch() {
        this.state.text = "";
        this.submitSearch();
    }

    get outcomes() {
        const summary = this.state.summary;
        return OUTCOMES.map((outcome) => {
            const count = outcome.code === "all" ? summary?.total : summary?.counts[outcome.code];
            return { ...outcome, count: summary ? this.num(count || 0) : "—" };
        });
    }

    // Que parte del total es cada resultado.
    get shares() {
        const counts = this.state.summary?.counts || {};
        return OUTCOMES.filter((outcome) => counts[outcome.code]).map((outcome) => ({
            code: outcome.code,
            tone: outcome.tone,
            style: "--size: " + counts[outcome.code],
        }));
    }

    get reasons() {
        return (this.state.summary?.reasons || []).map((reason) => ({
            code: reason.code,
            label: this.reasonLabel(reason.code),
            count: this.num(reason.count),
        }));
    }

    get isSimulating() {
        const counts = this.state.summary?.counts;
        return Boolean(counts && counts["dry-run"] && !counts.queued);
    }

    // -------------------------------------------------------------- filas

    badge(row) {
        return OUTCOMES.find((outcome) => outcome.code === row.outcome) || {
            badge: row.outcome,
            tone: "is-idle",
            icon: "fa fa-minus",
        };
    }

    reasonLabel(code, date) {
        return reasonLabel(code, date);
    }

    detail(row) {
        if (row.outcome === "failed") {
            const last = row.attempt >= row.max_attempts;
            const attempt = "Intento " + row.attempt + " de " + row.max_attempts;
            return attempt + (last ? ", no se reintenta más. " : ", se reintenta. ") + row.error;
        }
        if (!row.reason) {
            return "";
        }
        const label = this.reasonLabel(row.reason, row.date);
        if (row.reason === "classic-prices-differ") {
            const prices = (row.classic_list_prices || []).map((price) => this.money(price));
            return (
                label +
                (prices.length ? ": " + prices.join(" · ") : "") +
                ". No se tocó nada: hay que igualarlos a mano."
            );
        }
        if (row.reason === "premium-not-syncable" && row.premium_statuses?.length) {
            return label + " (" + row.premium_statuses.map((code) => STATUSES[code] || code).join(", ") + ")";
        }
        return label;
    }

    // Precio de lista de la clásica, solo si no es el mismo que se muestra.
    listPrice(row) {
        const list = row.classic_list_price;
        if (typeof list !== "number" || round(list) === round(row.classic_price || 0)) {
            return "";
        }
        return "Lista " + this.money(list);
    }

    // Solo lo que cambia: [antes, despues] ya con formato.
    changes(row) {
        if (row.outcome === "failed" || row.outcome === "skipped") {
            return [];
        }
        const formats = {
            price: ["Precio", (value) => this.money(value)],
            stock: ["Stock", (value) => this.num(value)],
            status: ["Estado", (value) => STATUSES[value] || value],
        };
        return row.changed
            .filter((field) => formats[field])
            .map((field) => {
                const [label, format] = formats[field];
                const [before, after] = row[field].map((value) =>
                    value === null || value === undefined ? "—" : format(value)
                );
                return {
                    field,
                    label,
                    before,
                    after,
                    diff: field === "price" ? this.diff(row.price) : "",
                };
            });
    }

    diff([before, after]) {
        if (!before || !after) {
            return "";
        }
        const percent = (after / before - 1) * 100;
        const text = new Intl.NumberFormat("es-AR", {
            maximumFractionDigits: 1,
            signDisplay: "exceptZero",
        }).format(percent);
        return text + " %";
    }

    meliUrl(id) {
        return "https://articulo.mercadolibre.com.ar/" + id.replace("MLA", "MLA-");
    }

    num(value) {
        return new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 }).format(value);
    }

    // Sin centavos si es redondo; si no, siempre con los dos.
    money(value) {
        const decimals = Number.isInteger(round(value)) ? 0 : 2;
        return "$ " + new Intl.NumberFormat("es-AR", {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
        }).format(value);
    }

    time(value) {
        return new Intl.DateTimeFormat("es-AR", {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false,
        }).format(new Date(value));
    }

    day(value) {
        return new Intl.DateTimeFormat("es-AR", { day: "numeric", month: "short" }).format(
            new Date(value)
        );
    }

    openSettings() {
        this.action.doAction("lqa_admin_panel.action_lqa_settings");
    }
}

registry.category("actions").add("lqa_admin_panel.updater_audit", LqaUpdaterAudit);
