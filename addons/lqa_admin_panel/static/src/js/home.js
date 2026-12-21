/** @odoo-module **/

// Dashboard inicial: resumenes de los ultimos 7 dias, las fallas del
// Actualizador de las ultimas 24 horas y accesos a cada area.

import { Component, useState } from "@odoo/owl";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

import { LqaClaudeHome } from "./claude_connections";
import { BRANDS_URL, brandLogo, brandMark, formatNumber, formatTime, useSummary } from "./home_summary";

const ACTION = "lqa_admin_panel.action_lqa_";

const TILES = [
    {
        code: "premium",
        area: "comercial",
        label: "Actualizaciones de premium",
        logo: BRANDS_URL + "mercadolibre-mark.png",
        action: ACTION + "updater_audit",
        hero: true,
    },
    {
        code: "orders",
        area: "comercial",
        label: "Órdenes de Frávega",
        logo: BRANDS_URL + "fravega-mark.png",
        action: ACTION + "retailers_orders",
    },
    {
        code: "publications",
        area: "comercial",
        label: "Publicaciones nuevas en Frávega",
        logo: BRANDS_URL + "fravega-mark.png",
        action: ACTION + "retailers_publisher_tracking",
    },
    {
        code: "failures",
        area: "comercial",
        label: "Fallas al actualizar en Mercado Libre",
        logo: BRANDS_URL + "mercadolibre-mark.png",
        action: ACTION + "updater_audit",
        context: { lqa_outcome: "failed" },
        full: true,
    },
    {
        code: "invoices",
        area: "administracion",
        label: "Facturas emitidas",
        logo: BRANDS_URL + "xubio-mark.png",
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

const capitalize = (text) => text.charAt(0).toUpperCase() + text.slice(1);
// Mediodia: el dia no se corre por el huso horario de la computadora.
const asDate = (day) => new Date(day + "T12:00:00");

export class LqaHome extends Component {
    static template = "lqa_admin_panel.Home";
    static components = { LqaClaudeHome };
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
        this.action = useService("action");
        this.summary = useSummary();
        this.hover = useState({ code: "", index: -1 });
    }

    // ------------------------------------------------------------ encabezado

    get myInitial() {
        return (user.name || user.login || "?").trim().charAt(0).toUpperCase();
    }

    openAccount() {
        this.action.doAction(ACTION + "account", { clearBreadcrumbs: true });
    }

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

    // ------------------------------------------------------------ areas

    get workAreas() {
        return this.props.areas.filter((area) => area.module_count);
    }

    get settingsArea() {
        return this.props.areas.find((area) => !area.module_count);
    }

    get showClaude() {
        return this.workAreas.some((area) => area.code === "administracion");
    }

    favoriteMark(favorite) {
        return favorite.full_path.split(" / ").map(brandMark).find(Boolean) || "";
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
                logo: brandLogo(section.name),
                open: () => this.props.openSection(section),
            }));
        }
        return modules.map((module) => ({
            key: module.code,
            name: module.name,
            logo: brandLogo(module.name),
            open: () => this.props.openModule(module),
        }));
    }

    // ------------------------------------------------------------ tarjetas

    tiles(area) {
        return TILES.filter((tile) => tile.area === area.code).map((tile) => this.tile(tile));
    }

    tile(tile) {
        const metric = this.summary.data?.metrics[tile.code];
        if (metric?.hours) {
            return this.hourlyTile(tile, metric);
        }
        const error = metric?.error || (!metric && this.summary.error) || "";
        const values = metric?.values || [];
        const last = values.length - 1;
        const hovered = this.hover.code === tile.code ? this.hover.index : -1;
        const index = hovered in values ? hovered : last;
        const top = Math.max(...values, 1);
        const days = this.summary.data?.days || [];
        return {
            ...tile,
            error,
            ready: values.length > 0,
            value: values.length ? formatNumber(values[index]) : "",
            when: index === last ? "hoy" : this.dayName(days[index], "long"),
            total: formatNumber(values.reduce((sum, value) => sum + value, 0)),
            totalLabel: "en 7 días",
            staleError: metric?.stale_error || "",
            note: metric && !error ? this.note(tile.code, metric) : "",
            bars: values.map((value, position) => ({
                key: position,
                size: "--size: " + value / top,
                day: this.dayName(days[position], "short"),
                today: position === last,
                active: position === index,
            })),
            description: values
                .map((value, position) => this.dayName(days[position], "long") + ": " + formatNumber(value))
                .join(", "),
        };
    }

    // Las fallas: el numero grande es el de las 24 horas y cada barra, una hora.
    hourlyTile(tile, metric) {
        const values = metric.values;
        const last = values.length - 1;
        const hovered = this.hover.code === tile.code ? this.hover.index : -1;
        const top = Math.max(...values, 1);
        const pending = metric.pending;
        return {
            ...tile,
            error: "",
            ready: true,
            alert: pending > 0,
            value: formatNumber(hovered in values ? values[hovered] : metric.total),
            when: hovered in values ? this.hourRange(metric.hours[hovered], hovered === last) : "en 24 horas",
            total: formatNumber(pending),
            totalLabel: pending === 1 ? "sigue sin actualizarse" : "siguen sin actualizarse",
            staleError: metric.stale_error || "",
            note: this.failuresNote(metric),
            items: metric.items || [],
            bars: values.map((value, position) => ({
                key: position,
                size: "--size: " + value / top,
                // Una etiqueta cada 6 horas, y la ultima.
                day: position === last ? "ahora" : position % 6 ? "" : this.hourName(metric.hours[position]),
                today: false,
                active: hovered === position,
            })),
            description: values
                .map((value, position) => this.hourName(metric.hours[position]) + ": " + formatNumber(value))
                .join(", "),
        };
    }

    hourName(hour) {
        return new Date(hour).getHours() + " h";
    }

    hourRange(hour, current) {
        const start = new Date(hour).getHours();
        return current ? "desde las " + start + " h" : "de " + start + " a " + ((start + 1) % 24) + " h";
    }

    failuresNote(metric) {
        if (metric.stale_at) {
            return "Dato de las " + formatTime(metric.stale_at) + ": no se pudo actualizar";
        }
        const parts = [];
        if (metric.recovered) {
            parts.push(formatNumber(metric.recovered) + (metric.recovered === 1 ? " se actualizó" : " se actualizaron") + " al reintentar");
        }
        if (metric.retrying) {
            parts.push(formatNumber(metric.retrying) + " reintentando");
        }
        if (!metric.total) {
            parts.push("Ninguna falló");
        } else if (!metric.pending && !metric.retrying && !metric.partial) {
            parts[0] = metric.total === 1
                ? "Se actualizó al reintentar"
                : "Las " + formatNumber(metric.total) + " se actualizaron al reintentar";
        }
        if (metric.partial) {
            parts.push("hubo más de las que se pudieron revisar");
        }
        return parts.join(" · ");
    }

    // Aviso arriba de todo mientras haya publicaciones sin actualizar.
    get failureAlert() {
        const metric = this.summary.data?.metrics.failures;
        if (!metric?.pending) {
            return null;
        }
        const count = metric.pending;
        return {
            title: count === 1
                ? "1 publicación no se pudo actualizar en Mercado Libre"
                : formatNumber(count) + " publicaciones no se pudieron actualizar en Mercado Libre",
            detail: metric.items.map((item) => item.item).join(", ") + (count > metric.items.length ? " y más" : ""),
        };
    }

    openFailures(search = "") {
        this.action.doAction(ACTION + "updater_audit", {
            clearBreadcrumbs: true,
            additionalContext: { lqa_outcome: "failed", lqa_search: search },
        });
    }

    shortError(error) {
        return /timeout/i.test(error || "") ? "Mercado Libre tardó demasiado" : error || "Sin detalle";
    }

    dayName(day, style) {
        if (!day) {
            return "";
        }
        const name = asDate(day).toLocaleDateString("es-AR", { weekday: style });
        return style === "long" ? name + " " + asDate(day).getDate() : name.slice(0, 2);
    }

    note(code, metric) {
        if (metric.stale_at) {
            return "Dato de las " + formatTime(metric.stale_at) + ": no se pudo actualizar";
        }
        if (code === "premium" && metric.simulated) {
            return "Son simuladas: todavía no se envían a Mercado Libre";
        }
        if (code === "orders" && metric.cancelled) {
            return metric.cancelled === 1 ? "1 cancelada" : metric.cancelled + " canceladas";
        }
        if (code === "publications" && metric.last_run) {
            const { success, failed } = metric.last_run;
            return "Última tanda: " + formatNumber(success) + " publicadas, " + formatNumber(failed) + " con error";
        }
        if (code === "invoices") {
            return "Según la fecha del comprobante en Xubio";
        }
        return code === "licuadas" ? "Ya están incluidas en las facturas" : "";
    }

    // El numero grande muestra el dia que se esta señalando en el grafico.
    onBarsMove(ev, code) {
        const box = ev.currentTarget.getBoundingClientRect();
        const count = ev.currentTarget.children.length || 1;
        const index = Math.floor(((ev.clientX - box.left) / box.width) * count);
        Object.assign(this.hover, { code, index: Math.min(Math.max(index, 0), count - 1) });
    }

    onBarsLeave(ev) {
        // Con el dedo, el dia elegido queda a la vista al soltar.
        if (ev.pointerType === "touch") {
            return;
        }
        this.hover.code = "";
    }

    openTile(tile) {
        this.action.doAction(tile.action, {
            clearBreadcrumbs: true,
            additionalContext: tile.context || {},
        });
    }
}
