/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// Catalog Sync cachea la respuesta 10 s: preguntar mas seguido no trae nada nuevo.
const POLL_MS = 15000;
const TIME_ZONE = "America/Argentina/Buenos_Aires";
const EMPTY = "—";

const KINDS = [
    ["scan", "Recorrido del catálogo"],
    ["details", "Detalle de publicaciones"],
    ["visits", "Visitas"],
    ["orders", "Órdenes"],
    ["other", "Otros"],
];

// Los unicos avisos que Catalog Sync encola hoy; otro se muestra tal cual.
const TOPICS = {
    items: "Cambio en una publicación",
    items_prices: "Cambio de precio",
    public_offers: "Cambio en una oferta",
};

const RUN_STATUS = {
    scanning: { label: "Recorriendo el catálogo", tone: "is-busy", icon: "fa-search" },
    syncing: { label: "Sincronizando", tone: "is-busy", icon: "fa-refresh" },
    finished: { label: "Terminada", tone: "is-ok", icon: "fa-check" },
    scan_failed: { label: "Falló el recorrido", tone: "is-danger", icon: "fa-exclamation-triangle" },
};

const numberFormat = new Intl.NumberFormat("es-AR");
const hourFormat = new Intl.DateTimeFormat("es-AR", {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: TIME_ZONE,
});
const dayFormat = new Intl.DateTimeFormat("es-AR", {
    day: "2-digit",
    month: "2-digit",
    timeZone: TIME_ZONE,
});

const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

export class LqaMercadolibreMonitor extends Component {
    static template = "lqa_admin_panel.MercadolibreMonitor";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.state = useState({
            status: null,
            error: "",
            loading: false,
            receivedAt: 0,
            now: Date.now(),
        });
        this.lastAttemptAt = 0;
        this.destroyed = false;

        this.onVisibilityChange = () => this.tick();

        // Sin await: la vista se dibuja al instante y los datos llegan despues.
        onWillStart(() => {
            this.load();
        });
        onMounted(() => {
            this.timer = setInterval(() => this.tick(), 1000);
            document.addEventListener("visibilitychange", this.onVisibilityChange);
        });
        onWillUnmount(() => {
            this.destroyed = true;
            clearInterval(this.timer);
            document.removeEventListener("visibilitychange", this.onVisibilityChange);
        });
    }

    // Un solo reloj de 1 s: mueve el "hace N s" y decide cuando preguntar. Con
    // la pestaña oculta no pregunta; al volver, actualiza en el momento.
    tick() {
        if (document.visibilityState !== "visible") {
            return;
        }
        this.state.now = Date.now();
        if (Date.now() - this.lastAttemptAt >= POLL_MS) {
            this.load();
        }
    }

    async load() {
        if (this.state.loading) {
            return;
        }
        this.state.loading = true;
        this.lastAttemptAt = Date.now();
        try {
            // silent: sin el indicador global de carga cada 15 segundos.
            const status = await this.orm.silent.call(
                "lqa.mercadolibre.monitor.service",
                "get_live_status",
                []
            );
            if (this.destroyed) {
                return;
            }
            this.state.status = status;
            this.state.receivedAt = Date.now();
            this.state.now = Date.now();
            this.state.error = "";
        } catch (error) {
            // Se deja a la vista el ultimo dato bueno, con el aviso arriba.
            if (!this.destroyed) {
                this.state.error =
                    error?.data?.message || "No se pudo conectar con el panel.";
            }
        } finally {
            this.state.loading = false;
            this.lastAttemptAt = Date.now();
        }
    }

    // ------------------------------------------------------------ formato

    // Null es "no hay dato", distinto de 0.
    num(value) {
        return isNumber(value) ? numberFormat.format(value) : EMPTY;
    }

    time(iso) {
        const date = iso ? new Date(iso) : null;
        if (!date || Number.isNaN(date.getTime())) {
            return EMPTY;
        }
        const today = dayFormat.format(this.serverNow);
        const day = dayFormat.format(date);
        return day === today
            ? hourFormat.format(date)
            : `${day} ${hourFormat.format(date)}`;
    }

    duration(minutes) {
        if (!isNumber(minutes)) {
            return EMPTY;
        }
        const total = Math.max(0, Math.round(minutes));
        if (total < 1) {
            return "menos de 1 min";
        }
        if (total < 60) {
            return `${total} min`;
        }
        const hours = Math.floor(total / 60);
        if (hours < 48) {
            const rest = total % 60;
            return rest ? `${hours} h ${rest} min` : `${hours} h`;
        }
        const days = Math.floor(hours / 24);
        return hours % 24 ? `${days} días ${hours % 24} h` : `${days} días`;
    }

    since(iso) {
        const at = iso ? Date.parse(iso) : NaN;
        return Number.isNaN(at) ? EMPTY : this.duration((this.serverNow - at) / 60000);
    }

    // Las edades se miden contra el reloj de Catalog Sync, no el de la PC.
    get serverNow() {
        const at = Date.parse(this.state.status?.generated_at || "");
        return Number.isNaN(at) ? Date.now() : at;
    }

    // ------------------------------------------------------------ getters

    get updatedLabel() {
        if (!this.state.receivedAt) {
            return "";
        }
        const seconds = Math.max(
            0,
            Math.round((this.state.now - this.state.receivedAt) / 1000)
        );
        return seconds < 60
            ? `Actualizado hace ${seconds} s`
            : `Actualizado hace ${this.duration(seconds / 60)}`;
    }

    get webhooks() {
        return this.state.status.webhooks;
    }

    get backfill() {
        return this.state.status.backfill;
    }

    get run() {
        return this.backfill.run || null;
    }

    queueBadge(queue) {
        if (queue.paused) {
            return { label: "Pausada", tone: "is-paused", icon: "fa-pause" };
        }
        if (!queue.waiting && !queue.active) {
            return { label: "Sin pendientes", tone: "is-ok", icon: "fa-check" };
        }
        if (queue.waiting && !queue.active && queue.processed_per_minute === 0) {
            return { label: "Sin avance", tone: "is-warn", icon: "fa-exclamation-triangle" };
        }
        return { label: "Procesando", tone: "is-busy", icon: "fa-refresh" };
    }

    get webhookStats() {
        const queue = this.webhooks;
        const entering = queue.incoming_per_minute;
        const leaving = queue.processed_per_minute;
        let catchUp = "";
        if (queue.paused) {
            catchUp = "La cola está pausada";
        } else if (
            !isNumber(queue.minutes_to_catch_up) &&
            isNumber(entering) &&
            isNumber(leaving) &&
            entering >= leaving
        ) {
            catchUp = "Entra igual o más de lo que sale";
        }
        const rateHint = (rate) => (isNumber(rate) ? "Promedio de 5 min" : "Todavía sin medición");
        return [
            { key: "in", label: "Entran por minuto", value: this.num(entering), hint: rateHint(entering) },
            { key: "out", label: "Se procesan por minuto", value: this.num(leaving), hint: rateHint(leaving) },
            {
                key: "oldest",
                label: "La más vieja espera hace",
                value: this.since(queue.oldest_waiting_at),
                hint: queue.oldest_waiting_at ? `Llegó ${this.time(queue.oldest_waiting_at)}` : "",
            },
            {
                key: "catchup",
                label: "Se pone al día en",
                value:
                    queue.minutes_to_catch_up === 0
                        ? "Al día"
                        : this.duration(queue.minutes_to_catch_up),
                hint: catchUp,
            },
        ];
    }

    get runBadge() {
        return (
            RUN_STATUS[this.run.status] || {
                label: this.run.status || EMPTY,
                tone: "is-paused",
                icon: "fa-question",
            }
        );
    }

    get runPercent() {
        const percent = this.run.details?.percent;
        return isNumber(percent) ? Math.min(100, Math.max(0, percent)) : 0;
    }

    get runStats() {
        const run = this.run;
        const details = run.details || {};
        let finishHint = "";
        if (!run.estimated_finish_at) {
            if (run.status === "scanning") {
                finishHint = "Se calcula al terminar el recorrido";
            } else if (run.status === "syncing") {
                finishHint = this.backfill.paused ? "La cola está pausada" : "Todavía sin ritmo medido";
            }
        }
        return [
            { key: "done", label: "Tandas hechas", value: this.num(details.chunks_done) },
            { key: "pending", label: "Pendientes", value: this.num(details.chunks_pending) },
            {
                key: "failed",
                label: "Fallidas",
                value: this.num(details.chunks_failed),
                tone: details.chunks_failed > 0 ? "is-danger" : "",
            },
            {
                key: "finish",
                label: "Termina (estimado)",
                value: this.time(run.estimated_finish_at),
                hint: finishHint,
            },
        ];
    }

    get emptyRunText() {
        return this.backfill.waiting_by_kind
            ? "No hay ninguna carga registrada."
            : "Con más de 200.000 trabajos en espera, Catalog Sync no calcula el avance ni el detalle por tipo.";
    }

    get kinds() {
        const counts = this.backfill.waiting_by_kind;
        return KINDS.map(([key, label]) => ({
            key,
            label,
            value: this.num(counts?.[key]),
            isEmpty: !counts?.[key],
        })).filter((kind) => kind.key !== "other" || !kind.isEmpty);
    }

    get redis() {
        const redis = this.state.status.redis || {};
        const percent = isNumber(redis.used_percent) ? redis.used_percent : null;
        const gigabytes = (bytes) =>
            `${(bytes / 1024 ** 3).toLocaleString("es-AR", {
                minimumFractionDigits: 1,
                maximumFractionDigits: 2,
            })} GB`;
        const used = isNumber(redis.used_bytes) ? gigabytes(redis.used_bytes) : EMPTY;
        return {
            percent: percent === null ? EMPTY : `${percent}%`,
            width: percent === null ? 0 : Math.min(100, percent),
            tone: percent >= 90 ? "is-danger" : percent >= 80 ? "is-warn" : "",
            detail: redis.max_bytes ? `${used} de ${gigabytes(redis.max_bytes)}` : `${used}, sin límite configurado`,
            alert: percent >= 80 ? "Queda poca memoria" : "",
        };
    }

    // Una barra por hora; la ultima es la hora en curso y todavia suma.
    chart(queue) {
        const hours = Array.isArray(queue.completed_by_hour) ? queue.completed_by_hour : [];
        const max = hours.reduce((top, hour) => Math.max(top, hour.completed || 0), 0);
        const total = hours.reduce((sum, hour) => sum + (hour.completed || 0), 0);
        return {
            isEmpty: !total,
            max: this.num(max),
            total: this.num(total),
            bars: hours.map((hour, index) => {
                const label = hourFormat.format(new Date(hour.hour));
                const isCurrent = index === hours.length - 1;
                return {
                    key: hour.hour,
                    height: max && hour.completed ? Math.max(2, (hour.completed * 100) / max) : 0,
                    isCurrent,
                    side: index < 4 ? "is-start" : index > hours.length - 5 ? "is-end" : "",
                    axis: isCurrent ? "ahora" : index % 6 === 0 ? label : "",
                    when: isCurrent ? `Desde las ${label}` : `${label} a ${label.slice(0, 2)}:59`,
                    value: this.num(hour.completed),
                };
            }),
        };
    }

    get emptyChartText() {
        return "Sin trabajos terminados en las últimas 24 horas.";
    }

    // "catalog-backfill-1797273273251-details-MLA1-20" -> "Detalle de publicaciones".
    jobLabel(job, source) {
        const id = job.id || "";
        if (source === "webhooks") {
            const match = id.match(/^meli-webhook-([a-z_]+)-(.+)$/i);
            return match ? TOPICS[match[1]] || `Notificación de ${match[1]}` : "Notificación";
        }
        const kind = [
            [/-scan$/, "Recorrido del catálogo"],
            [/-details-/, "Detalle de publicaciones"],
            [/-visits-/, "Visitas"],
            [/-orders-/, "Órdenes"],
        ].find(([pattern]) => pattern.test(id));
        return kind ? kind[1] : job.name || "Trabajo";
    }

    mergeJobs(field, dateField, direction) {
        return [
            ["webhooks", "Notificaciones"],
            ["backfill", "Carga"],
        ]
            .flatMap(([source, queue]) =>
                (this.state.status[source][field] || []).map((job, index) => ({
                    ...job,
                    key: `${source}-${job.id || index}`,
                    queue,
                    label: this.jobLabel(job, source),
                    at: Date.parse(job[dateField] || "") || 0,
                }))
            )
            .sort((a, b) => (a.at - b.at) * direction);
    }

    get activeJobs() {
        return this.mergeJobs("active_jobs", "started_at", 1);
    }

    get failures() {
        return this.mergeJobs("recent_failures", "failed_at", -1);
    }

    get failedTotal() {
        return (this.webhooks.failed || 0) + (this.backfill.failed || 0);
    }

    get activeTotal() {
        return (this.webhooks.active || 0) + (this.backfill.active || 0);
    }
}

registry.category("actions").add("lqa_admin_panel.mercadolibre_monitor", LqaMercadolibreMonitor);
