/** @odoo-module **/

// Tablero de un area (Comercial) o de un solo modulo (MercadoLibre, Automeli).

import { Component } from "@odoo/owl";

import { brandMark, formatNumber, useSummary } from "./home_summary";

const ICONS = {
    actualizador: "refresh",
    retailers: "building-o",
    "mercadolibre.catalog": "th-large",
    "mercadolibre.selections": "check-square-o",
    "mercadolibre.pricing": "usd",
    "mercadolibre.promotions": "bullhorn",
    "mercadolibre.deleter": "trash-o",
    "mercadolibre.monitor": "heartbeat",
    "actualizador.variables": "sliders",
    "actualizador.runs": "play-circle",
    "actualizador.audit": "list-alt",
    "automeli.catalog": "th-large",
    "automeli.selections": "check-square-o",
    "retailers.marketplaces": "shopping-cart",
    "retailers.catalog": "th-large",
    "retailers.orders": "shopping-bag",
    "retailers.publisher": "folder-open-o",
    "retailers.publish": "cloud-upload",
    "retailers.tracking": "line-chart",
};

// Seccion -> contador del inicio y como se lee al lado del numero.
const METRICS = {
    "actualizador.audit": {
        code: "premium",
        label: (metric) => (metric.simulated ? "simuladas hoy" : "enviadas hoy"),
    },
    "retailers.orders": { code: "orders", label: () => "hoy en Frávega" },
    "retailers.tracking": { code: "publications", label: () => "publicadas hoy" },
};

export class LqaArea extends Component {
    static template = "lqa_admin_panel.Area";
    static props = {
        title: String,
        description: String,
        backLabel: String,
        goBack: Function,
        modules: Array,
        openSection: Function,
    };

    setup() {
        this.summary = useSummary();
    }

    get single() {
        return this.props.modules.length === 1 ? this.props.modules[0] : null;
    }

    get hasMetrics() {
        return this.props.modules.some((module) =>
            module.sections.some((section) => METRICS[module.code + "." + section.code])
        );
    }

    mark(module) {
        return brandMark(module.name);
    }

    icon(code) {
        return "fa fa-" + (ICONS[code] || "circle-o");
    }

    sectionMetric(module, section) {
        const source = METRICS[module.code + "." + section.code];
        const metric = source && this.summary.data?.metrics[source.code];
        if (!metric?.values) {
            return null;
        }
        const top = Math.max(...metric.values, 1);
        const total = metric.values.reduce((sum, value) => sum + value, 0);
        return {
            value: formatNumber(metric.values[metric.values.length - 1]),
            label: source.label(metric),
            detail: formatNumber(total) + " en 7 días",
            bars: metric.values.map((value) => "--size: " + value / top),
        };
    }
}
