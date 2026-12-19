/** @odoo-module **/

// Dashboard inicial: resumenes de los ultimos 7 dias y accesos a cada area.

import { Component, onMounted, onWillUnmount, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { useService } from "@web/core/utils/hooks";

const REFRESH_MS = 5 * 60 * 1000;
const ACTION = "lqa_admin_panel.action_lqa_";

const TILES = [
    {
        code: "premium",
        area: "comercial",
        label: "Actualizaciones de premium",
        icon: "fa fa-refresh",
        action: ACTION + "updater_audit",
        hero: true,
    },
    {
        code: "orders",
        area: "comercial",
        label: "Órdenes de Frávega",
        icon: "fa fa-shopping-cart",
        action: ACTION + "retailers_orders",
    },
    {
        code: "publications",
        area: "comercial",
        label: "Publicaciones nuevas en Frávega",
        icon: "fa fa-cloud-upload",
        action: ACTION + "retailers_publisher_tracking",
    },
    {
        code: "invoices",
        area: "administracion",
        label: "Facturas emitidas",
        icon: "fa fa-file-text-o",
        action: ACTION + "administracion_arca_billing",
        wide: true,
    },
    {
        code: "licuadas",
        area: "administracion",
        label: "Licuadas emitidas",
        icon: "fa fa-bolt",
        action: ACTION + "administracion_xubio_facturacion",
        context: { lqa_tab: "licuadoras" },
    },
];

// Al volver al inicio se ven los ultimos numeros mientras llegan los nuevos.
let lastSummary = null;

const number = new Intl.NumberFormat("es-AR");
const capitalize = (text) => text.charAt(0).toUpperCase() + text.slice(1);
// Mediodia: el dia no se corre por el huso horario de la computadora.
const asDate = (day) => new Date(day + "T12:00:00");

export class LqaHome extends Component {
    static template = "lqa_admin_panel.Home";
    static props = {
        areas: Array,
        modules: Array,
        favorites: Array,
        favoriteIcon: Function,
        openArea: Function,
        openModule: Function,
        openSection: Function,
        openFavorite: Function,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            summary: lastSummary,
            loading: false,
            error: "",
            hover: { code: "", index: -1 },
        });
        onMounted(() => {
            this.load();
            this.timer = browser.setInterval(() => {
                if (!document.hidden) {
                    this.load();
                }
            }, REFRESH_MS);
        });
        onWillUnmount(() => browser.clearInterval(this.timer));
    }

    async load(force = false) {
        if (this.state.loading) {
            return;
        }
        this.state.loading = true;
        this.state.error = "";
        try {
            lastSummary = await this.orm.silent.call(
                "lqa.home.summary.service",
                "get_summary",
                [force]
            );
            this.state.summary = lastSummary;
        } catch (error) {
            this.state.error = error?.data?.message || "No se pudieron cargar los resúmenes.";
        } finally {
            this.state.loading = false;
        }
    }

    // ------------------------------------------------------------ encabezado

    get greeting() {
        const hour = new Date().getHours();
        if (hour < 6 || hour >= 20) {
            return "Buenas noches";
        }
        return hour < 13 ? "Buen día" : "Buenas tardes";
    }

    get today() {
        return capitalize(
            new Date().toLocaleDateString("es-AR", {
                weekday: "long",
                day: "numeric",
                month: "long",
            })
        );
    }

    get updatedAt() {
        const at = this.state.summary?.generated_at;
        return at
            ? "Actualizado " +
                  new Date(at).toLocaleTimeString("es-AR", {
                      hour: "2-digit",
                      minute: "2-digit",
                      hour12: false,
                  })
            : "";
    }

    // ------------------------------------------------------------ areas

    get workAreas() {
        return this.props.areas.filter((area) => area.module_count);
    }

    get settingsArea() {
        return this.props.areas.find((area) => !area.module_count);
    }

    // Con un solo modulo, los accesos utiles son sus secciones.
    shortcuts(area) {
        const modules = this.props.modules.filter((module) =>
            area.module_codes.includes(module.code)
        );
        if (modules.length === 1) {
            return modules[0].sections.map((section) => ({
                key: section.code,
                name: section.name,
                open: () => this.props.openSection(section),
            }));
        }
        return modules.map((module) => ({
            key: module.code,
            name: module.name,
            open: () => this.props.openModule(module),
        }));
    }

    // ------------------------------------------------------------ tarjetas

    tiles(area) {
        return TILES.filter((tile) => tile.area === area.code).map((tile) => this.tile(tile));
    }

    tile(tile) {
        const metric = this.state.summary?.metrics[tile.code];
        const error = metric?.error || (!metric && this.state.error) || "";
        const values = metric?.values || [];
        const last = values.length - 1;
        const hovered = this.state.hover.code === tile.code ? this.state.hover.index : -1;
        const index = hovered in values ? hovered : last;
        const top = Math.max(...values, 1);
        const days = this.state.summary?.days || [];
        return {
            ...tile,
            error,
            ready: values.length > 0,
            value: values.length ? number.format(values[index]) : "",
            when: index === last ? "hoy" : this.dayName(days[index], "long"),
            total: number.format(values.reduce((sum, value) => sum + value, 0)),
            note: metric && !error ? this.note(tile.code, metric) : "",
            bars: values.map((value, position) => ({
                key: position,
                size: "--size: " + value / top,
                day: this.dayName(days[position], "short"),
                today: position === last,
                active: position === index,
            })),
            description: values
                .map((value, position) => this.dayName(days[position], "long") + ": " + number.format(value))
                .join(", "),
        };
    }

    dayName(day, style) {
        if (!day) {
            return "";
        }
        const name = asDate(day).toLocaleDateString("es-AR", { weekday: style });
        return style === "long" ? name + " " + asDate(day).getDate() : name.slice(0, 2);
    }

    note(code, metric) {
        if (code === "premium" && metric.simulated) {
            return "Son simuladas: todavía no se envían a Mercado Libre";
        }
        if (code === "orders" && metric.cancelled) {
            return metric.cancelled === 1 ? "1 cancelada" : metric.cancelled + " canceladas";
        }
        if (code === "publications" && metric.last_run) {
            const { success, failed } = metric.last_run;
            return "Última tanda: " + number.format(success) + " publicadas, " + number.format(failed) + " con error";
        }
        if (code === "invoices") {
            return "Según la fecha del comprobante en Xubio";
        }
        return code === "licuadas" ? "Ya están incluidas en las facturas" : "";
    }

    // El numero grande muestra el dia que se esta señalando en el grafico.
    onBarsMove(ev, code) {
        const box = ev.currentTarget.getBoundingClientRect();
        const count = this.state.summary?.days.length || 1;
        const index = Math.floor(((ev.clientX - box.left) / box.width) * count);
        this.state.hover = { code, index: Math.min(Math.max(index, 0), count - 1) };
    }

    onBarsLeave(ev) {
        // Con el dedo, el dia elegido queda a la vista al soltar.
        if (ev.pointerType === "touch") {
            return;
        }
        this.state.hover = { code: "", index: -1 };
    }

    openTile(tile) {
        this.action.doAction(tile.action, {
            clearBreadcrumbs: true,
            additionalContext: tile.context || {},
        });
    }
}
