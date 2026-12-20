/** @odoo-module **/

// La pantalla de Claude y su resumen en el inicio.

import { Component, onWillStart, useEffect, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";

const { DateTime } = luxon;
const CONNECTORS_URL = "https://claude.ai/customize/connectors";

const OPERATION_STATES = {
    simulating: ["Simulando", "is-soft"],
    ready: ["Simulada, sin emitir", "is-soft"],
    expired: ["Simulada, sin emitir", "is-soft"],
    nothing: ["Nada para emitir", "is-soft"],
    emitting: ["Emitiendo", "is-soft"],
    done: ["Terminada", "is-ok"],
    unknown: ["Revisar en Xubio", "is-danger"],
};
const RESULTS = {
    lista: ["Lista", "is-soft"],
    emitida: ["Emitida", "is-ok"],
    frenada: ["Frenada", "is-warn"],
    sin_cambios: ["Sin cambios", "is-soft"],
    pendiente: ["Pendiente", "is-soft"],
    desconocido: ["Revisar en Xubio", "is-danger"],
};
const CONNECTION_STATES = { active: "Activa", expired: "Vencida", revoked: "Cortada" };

const money = new Intl.NumberFormat("es-AR", { style: "currency", currency: "ARS" });

// Odoo manda las fechas en UTC y sin zona.
function parse(value) {
    return value ? DateTime.fromSQL(value, { zone: "utc" }).toLocal().setLocale("es") : null;
}

function lastUsed(row) {
    const date = parse(row.lastUsedAt);
    if (!date) {
        return "sin uso";
    }
    // El ultimo uso se guarda cada 5 minutos: mas detalle seria inventado.
    return DateTime.now().diff(date, "minutes").minutes < 6 ? "recién" : date.toRelative();
}

// Las conexiones que esta persona puede ver, y como cortarlas.
function useSessions() {
    const orm = useService("orm");
    const dialog = useService("dialog");
    const notification = useService("notification");
    const sessions = useState({
        rows: [],
        isAdmin: false,
        url: "",
        loaded: false,
        error: "",
        get active() {
            return this.rows.filter((row) => row.state === "active");
        },
        load,
        askRevoke(row) {
            dialog.add(ConfirmationDialog, {
                title: "Cortar la conexión",
                body: `${row.client} de ${row.userName} pierde el acceso en el acto. Para volver a usarlo hay que conectarlo de nuevo.`,
                confirmLabel: "Cortar",
                cancelLabel: "Cancelar",
                confirm: () => revoke(row),
                cancel: () => {},
            });
        },
    });

    async function load() {
        try {
            const data = await orm.silent.call("lqa.mcp.grant", "get_sessions", []);
            Object.assign(sessions, { rows: data.items, isAdmin: data.isAdmin, url: data.url, loaded: true, error: "" });
        } catch (error) {
            sessions.error = error?.data?.message || "No se pudieron cargar las sesiones.";
        }
    }

    async function revoke(row) {
        try {
            await orm.call("lqa.mcp.grant", "action_revoke", [[row.id]]);
            notification.add("Conexión cortada.", { type: "success" });
        } catch (error) {
            notification.add(error?.data?.message || "No se pudo cortar la conexión.", { type: "danger" });
        }
        await load();
    }

    return sessions;
}

// En el inicio: quien tiene Claude conectado.
export class LqaClaudeHome extends Component {
    static template = "lqa_admin_panel.ClaudeHome";
    // El inicio pide sus datos al abrir, cada 5 minutos y con el boton: las
    // sesiones se piden junto con ellos.
    static props = { requests: Number };

    LIMIT = 6;

    setup() {
        this.action = useService("action");
        this.sessions = useSessions();
        this.lastUsed = lastUsed;
        useEffect(
            () => {
                if (this.props.requests) {
                    this.sessions.load();
                }
            },
            () => [this.props.requests]
        );
    }

    get rows() {
        // Primero las que se usaron hace menos.
        return [...this.sessions.active]
            .sort((one, other) => other.lastUsedAt.localeCompare(one.lastUsedAt))
            .slice(0, this.LIMIT);
    }

    get summary() {
        const count = this.sessions.active.length;
        if (!this.sessions.loaded) {
            return "Consultá y facturá desde el chat";
        }
        if (!count) {
            return "Todavía no hay sesiones abiertas";
        }
        return count === 1 ? "1 sesión abierta" : `${count} sesiones abiertas`;
    }

    initial(row) {
        return (row.userName || "?").trim().charAt(0).toUpperCase();
    }

    open() {
        this.action.doAction("lqa_admin_panel.action_lqa_administracion_claude", { clearBreadcrumbs: true });
    }
}

export class LqaClaudeConnections extends Component {
    static template = "lqa_admin_panel.ClaudeConnections";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.connectorsUrl = CONNECTORS_URL;
        this.sessions = useSessions();
        this.lastUsed = lastUsed;
        this.state = useState({
            loading: true,
            error: "",
            operations: [],
            open: false,
            showClosed: false,
        });
        onWillStart(() => {
            this.load();
        });
    }

    async load() {
        this.state.loading = true;
        this.state.error = "";
        try {
            [, this.state.operations] = await Promise.all([
                this.sessions.load(),
                this.orm.call("lqa.mcp.operation", "get_operations", []),
            ]);
        } catch (error) {
            this.state.error = error?.data?.message || "No se pudo cargar. Probá de nuevo.";
        } finally {
            this.state.loading = false;
        }
    }

    get closed() {
        return this.sessions.rows.filter((row) => row.state !== "active");
    }

    get visibleConnections() {
        return this.state.showClosed ? this.sessions.rows : this.sessions.active;
    }

    // -- formato ---------------------------------------------------------
    connectionState(row) {
        return CONNECTION_STATES[row.state];
    }

    operationState(row) {
        return OPERATION_STATES[row.state] || ["", "is-soft"];
    }

    resultLabel(line) {
        return RESULTS[line.resultado] || [line.resultado, "is-soft"];
    }

    count(row) {
        return row.total === 1 ? row.lines[0].tlqv : `${row.total} ventas`;
    }

    money(value) {
        return money.format(value);
    }

    amount(line) {
        if (line.importe_total) {
            return money.format(line.importe_total);
        }
        return line.importe_neto_sin_iva ? `${money.format(line.importe_neto_sin_iva)} + IVA` : "";
    }

    day(value) {
        const date = parse(value);
        return date ? date.toFormat("d LLL, HH:mm") : "—";
    }

    // -- acciones --------------------------------------------------------
    toggle(row) {
        this.state.open = this.state.open === row.id ? false : row.id;
    }

    toggleClosed() {
        this.state.showClosed = !this.state.showClosed;
    }

    async copyUrl() {
        try {
            await navigator.clipboard.writeText(this.sessions.url);
            this.notification.add("Dirección copiada.", { type: "success" });
        } catch {
            this.notification.add("No se pudo copiar. Seleccioná la dirección a mano.", { type: "warning" });
        }
    }
}

registry.category("actions").add("lqa_admin_panel.claude_connections", LqaClaudeConnections);
