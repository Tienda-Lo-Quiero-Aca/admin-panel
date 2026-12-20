/** @odoo-module **/

// Lo que comparten el inicio y los tableros de area: los resumenes de
// lqa.home.summary.service, los logos y el formato de los numeros.

import { onMounted, onWillUnmount, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { useService } from "@web/core/utils/hooks";

export const BRANDS_URL = "/lqa_admin_panel/static/src/img/brands/";
// Como se llama cada marca en el menu -> su archivo. "-mark" es solo el simbolo.
const BRANDS = { MercadoLibre: "mercadolibre", Automeli: "automeli", Xubio: "xubio" };
// Claude solo tiene simbolo.
const MARKS = { ...BRANDS, Claude: "claude" };
const REFRESH_MS = 5 * 60 * 1000;

// Al volver a una pantalla se ven los ultimos numeros mientras llegan los nuevos.
let lastSummary = null;

const number = new Intl.NumberFormat("es-AR");

export const formatNumber = (value) => number.format(value);
export const formatTime = (at) =>
    new Date(at).toLocaleTimeString("es-AR", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
    });

export function brandLogo(name) {
    return BRANDS[name] ? BRANDS_URL + BRANDS[name] + ".png" : "";
}

export function brandMark(name) {
    return MARKS[name] ? BRANDS_URL + MARKS[name] + "-mark.png" : "";
}

// Si una fuente falla, sus numeros siguen siendo los ultimos de hoy.
function keepLastValues(summary) {
    if (lastSummary?.days.join() === summary.days.join()) {
        for (const [code, metric] of Object.entries(summary.metrics)) {
            const last = lastSummary.metrics[code];
            if (metric.error && last?.values) {
                summary.metrics[code] = {
                    ...last,
                    stale_at: last.stale_at || lastSummary.generated_at,
                    stale_error: metric.error,
                };
            }
        }
    }
    return summary;
}

export function useSummary() {
    const orm = useService("orm");
    const state = useState({
        data: lastSummary,
        loading: false,
        // Cuantas veces se pidio. Para pedir otra cosa al mismo tiempo mira
        // esto y no `loading`, que puede ir y volver entre dos dibujos.
        requests: 0,
        error: "",
        get updatedAt() {
            return this.data ? "Actualizado " + formatTime(this.data.generated_at) : "";
        },
        load,
    });

    async function load(force = false) {
        if (state.loading) {
            return;
        }
        state.loading = true;
        state.requests++;
        state.error = "";
        try {
            lastSummary = keepLastValues(
                await orm.silent.call("lqa.home.summary.service", "get_summary", [force])
            );
            state.data = lastSummary;
        } catch (error) {
            state.error = error?.data?.message || "No se pudieron cargar los resúmenes.";
        } finally {
            state.loading = false;
        }
    }

    let timer;
    onMounted(() => {
        load();
        timer = browser.setInterval(() => document.hidden || load(), REFRESH_MS);
    });
    onWillUnmount(() => browser.clearInterval(timer));
    return state;
}
