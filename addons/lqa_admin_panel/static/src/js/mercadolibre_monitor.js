/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// Catalog Sync cachea la respuesta 10 s: preguntar mas seguido no trae nada nuevo.
const POLL_MS = 15000;
const TIME_ZONE = "America/Argentina/Buenos_Aires";
const EMPTY = "—";

const KINDS = [
    ["details", "Detalle de publicaciones"],
    ["visits", "Visitas"],
    ["orders", "Órdenes"],
    ["scan", "Recorrido del catálogo"],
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

const reducedMotion = () =>
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

export class LqaMercadolibreMonitor extends Component {
    static template = "lqa_admin_panel.MercadolibreMonitor";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            status: null,
            missingKey: false,
            canConfigure: false,
            error: "",
            loading: false,
            receivedAt: 0,
            attemptAt: 0,
            now: Date.now(),
            // Lo que se ve mientras los contadores van hacia el valor nuevo.
            shown: { waiting: 0, percent: 0 },
        });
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
            cancelAnimationFrame(this.frame);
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
        if (Date.now() - this.state.attemptAt >= POLL_MS) {
            this.load();
        }
    }

    async load() {
        if (this.state.loading) {
            return;
        }
        this.state.loading = true;
        this.state.attemptAt = Date.now();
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
            this.state.error = "";
            this.state.missingKey = status.configured === false;
            if (this.state.missingKey) {
                this.state.canConfigure = Boolean(status.can_configure);
                this.state.status = null;
                this.state.receivedAt = 0;
                return;
            }
            this.state.status = status;
            this.state.receivedAt = Date.now();
            this.state.now = Date.now();
            this.animateNumbers();
        } catch (error) {
            // Se deja a la vista el ultimo dato bueno, con el aviso arriba.
            if (!this.destroyed) {
                this.state.error =
                    error?.data?.message || "No se pudo conectar con el panel.";
            }
        } finally {
            this.state.loading = false;
            this.state.attemptAt = Date.now();
        }
    }

    openSettings() {
        this.action.doAction("lqa_admin_panel.action_lqa_settings");
    }

    // Los dos numeros grandes corren hasta el valor nuevo en vez de saltar.
    animateNumbers() {
        const target = { waiting: this.webhooks.waiting || 0, percent: this.runPercent };
        const from = { ...this.state.shown };
        cancelAnimationFrame(this.frame);
        if (reducedMotion() || document.visibilityState !== "visible") {
            this.state.shown = target;
            return;
        }
        const startedAt = performance.now();
        const step = (at) => {
            const progress = Math.min(1, Math.max(0, (at - startedAt) / 700));
            const eased = 1 - (1 - progress) ** 3;
            for (const key of Object.keys(target)) {
                this.state.shown[key] = Math.round(
                    from[key] + (target[key] - from[key]) * eased
                );
            }
            if (progress < 1) {
                this.frame = requestAnimationFrame(step);
            }
        };
        this.frame = requestAnimationFrame(step);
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

    // Las edades se miden contra el reloj de Catalog Sync, no el de la PC, y
    // siguen corriendo entre una consulta y la otra.
    get serverNow() {
        const at = Date.parse(this.state.status?.generated_at || "");
        return Number.isNaN(at)
            ? this.state.now
            : at + Math.max(0, this.state.now - this.state.receivedAt);
    }

    elapsed(iso) {
        const at = iso ? Date.parse(iso) : NaN;
        if (Number.isNaN(at)) {
            return EMPTY;
        }
        const seconds = Math.max(0, Math.round((this.serverNow - at) / 1000));
        return seconds < 60 ? `${seconds} s` : this.duration(seconds / 60);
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

    // Cuanto falta para la proxima consulta, de 0 a 100, en el anillo del boton.
    get countdown() {
        const elapsed = this.state.now - this.state.attemptAt;
        return this.state.loading ? 100 : Math.min(100, Math.max(0, (elapsed * 100) / POLL_MS));
    }

    // Una frase para el titulo: lo mas importante que esta pasando ahora.
    get health() {
        const { webhooks, backfill, run } = this;
        const memory = this.state.status.redis?.used_percent;
        if (memory >= 90) {
            return {
                tone: "is-danger",
                title: "Redis se está quedando sin memoria",
                detail: `Está usando el ${memory}% y las dos colas viven ahí.`,
            };
        }
        if (run?.status === "scan_failed") {
            return {
                tone: "is-danger",
                title: "Falló el recorrido del catálogo",
                detail: "La última carga no llegó a recorrer todas las publicaciones.",
            };
        }
        if (this.isStalled(webhooks) || this.isStalled(backfill)) {
            return {
                tone: "is-warn",
                title: "Hay trabajos en espera que no avanzan",
                detail: "No se terminó ninguno en los últimos 5 minutos.",
            };
        }
        if (webhooks.paused) {
            return {
                tone: "is-paused",
                title: "Las notificaciones están en pausa",
                detail: "Lo que llega se acumula y se aplica cuando se reanude la cola.",
            };
        }
        if (this.isGrowing) {
            return {
                tone: "is-warn",
                title: "Entran más notificaciones de las que salen",
                detail: "La cola va a seguir creciendo mientras dure este ritmo.",
            };
        }
        if (run?.status === "scanning" || run?.status === "syncing") {
            return {
                tone: "is-busy",
                title:
                    run.status === "scanning"
                        ? "Recorriendo el catálogo"
                        : "Sincronizando el catálogo",
                detail: run.estimated_finish_at
                    ? `Termina cerca de las ${this.time(run.estimated_finish_at)}.`
                    : "Las notificaciones se procesan con normalidad.",
            };
        }
        return {
            tone: "is-ok",
            title: "Todo en orden",
            detail: "Las notificaciones se procesan con normalidad.",
        };
    }

    isStalled(queue) {
        return Boolean(
            !queue.paused && queue.waiting && !queue.active && queue.processed_per_minute === 0
        );
    }

    get isGrowing() {
        const { paused, waiting, incoming_per_minute, processed_per_minute } = this.webhooks;
        return (
            !paused &&
            waiting > 0 &&
            isNumber(incoming_per_minute) &&
            isNumber(processed_per_minute) &&
            incoming_per_minute > processed_per_minute
        );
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
        if (this.isStalled(queue)) {
            return { label: "Sin avance", tone: "is-warn", icon: "fa-exclamation-triangle" };
        }
        return { label: "Procesando", tone: "is-busy", icon: "fa-refresh" };
    }

    // Los puntos de cada carril van mas rapido cuanto mayor es el ritmo. Sin
    // ritmo, o con la cola pausada del lado de salida, quedan quietos.
    lane(rate, stopped) {
        const moving = !stopped && isNumber(rate) && rate > 0;
        const seconds = moving ? Math.min(3, Math.max(0.35, 8 / Math.sqrt(rate + 9))) : 0;
        return {
            className: moving ? "o_lqa_mon__lane is-moving" : "o_lqa_mon__lane",
            style: moving ? `animation-duration: ${seconds.toFixed(1)}s` : "",
        };
    }

    get flow() {
        const queue = this.webhooks;
        const rateHint = (rate) => (isNumber(rate) ? "por minuto" : "sin medición todavía");
        return {
            entering: {
                value: this.num(queue.incoming_per_minute),
                hint: rateHint(queue.incoming_per_minute),
                lane: this.lane(queue.incoming_per_minute, false),
            },
            leaving: {
                value: this.num(queue.processed_per_minute),
                hint: queue.paused ? "en pausa" : rateHint(queue.processed_per_minute),
                lane: this.lane(queue.processed_per_minute, queue.paused),
            },
        };
    }

    get webhookFacts() {
        const queue = this.webhooks;
        let catchUp = this.duration(queue.minutes_to_catch_up);
        if (queue.minutes_to_catch_up === 0) {
            catchUp = "Al día";
        } else if (this.isGrowing) {
            catchUp = "No baja a este ritmo";
        }
        return [
            {
                key: "oldest",
                label: "La más vieja espera hace",
                value: this.since(queue.oldest_waiting_at),
            },
            { key: "catchup", label: "Se pone al día en", value: catchUp },
            { key: "failed", label: "Fallidas guardadas", value: this.num(queue.failed) },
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
        const percent = this.run?.details?.percent;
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
        const total = KINDS.reduce((sum, [key]) => sum + (counts?.[key] || 0), 0);
        return KINDS.map(([key, label]) => ({
            key,
            label,
            count: counts?.[key] || 0,
            value: this.num(counts?.[key]),
            width: total ? ((counts?.[key] || 0) * 100) / total : 0,
        })).filter((kind) => kind.key !== "other" || kind.count);
    }

    get hasSegments() {
        return this.kinds.some((kind) => kind.count);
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
