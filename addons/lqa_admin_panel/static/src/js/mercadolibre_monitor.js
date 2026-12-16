/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// Catalog Sync cachea la respuesta 10 s: preguntar mas seguido no trae nada nuevo.
const POLL_MS = 15000;
const TIME_ZONE = "America/Argentina/Buenos_Aires";
const EMPTY = "—";

// Con esto la cola anda, pero lo que muestra el catalogo ya es viejo.
const BEHIND_WAIT_MINUTES = 6 * 60;
const BEHIND_CATCH_UP_MINUTES = 24 * 60;
const JOBS_LISTED = 5;

// Los unicos avisos que Catalog Sync encola hoy; otro se muestra tal cual.
const TOPICS = {
    items: "Cambio en la publicación",
    items_prices: "Cambio de precio",
    public_offers: "Cambio en una oferta",
};

// Que hace cada proceso, tal como esta escrito en Catalog Sync. Si cambian alla
// los horarios o el tamaño de las tandas, hay que actualizarlo aca: la API
// informa cantidades, no configuracion.
const PROCESSES = [
    {
        key: "webhooks",
        name: "Notificaciones",
        icon: "fa-bell-o",
        summary: "Mantienen al día precio, stock y estado.",
        unit: ["notificación en espera", "notificaciones en espera"],
    },
    {
        key: "catalog",
        name: "Catálogo",
        icon: "fa-th-large",
        summary: "Relee todas las publicaciones, por si se perdió algún cambio.",
        unit: ["tanda en espera", "tandas en espera"],
        kinds: ["scan", "details"],
    },
    {
        key: "visits",
        name: "Visitas",
        icon: "fa-eye",
        summary: "Mide cuántas visitas tiene cada publicación.",
        unit: ["tanda en espera", "tandas en espera"],
        kinds: ["visits"],
    },
    {
        key: "orders",
        name: "Órdenes",
        icon: "fa-shopping-bag",
        summary: "Trae las ventas de las publicaciones que cambiaron.",
        unit: ["publicación en espera", "publicaciones en espera"],
        kinds: ["orders"],
    },
];

// El motivo llega en el idioma de quien fallo. Lo que no esta se muestra tal cual.
const FAILURE_REASONS = [
    [
        /visits bulk looks unreliable/i,
        "Mercado Libre devolvió casi todo en cero",
        "La tanda se descartó para no pisar visitas buenas. Esas publicaciones vuelven a entrar en la próxima pasada.",
    ],
    [
        /visits bulk returned nothing/i,
        "Mercado Libre no devolvió ninguna visita",
        "Esas publicaciones vuelven a entrar en la próxima pasada.",
    ],
    [
        /returned 0 products|devolvio vacio/i,
        "Mercado Libre no devolvió las publicaciones",
        "Respondió sin datos en todos los intentos.",
    ],
    [
        /stalled/i,
        "Quedó a medio hacer",
        "El servicio se cortó o se trabó mientras lo procesaba.",
    ],
    [/\b429\b|rate.?limit/i, "Mercado Libre pidió bajar el ritmo", "Se hicieron demasiadas consultas seguidas."],
    [/timeout|timed out|ECONN|socket hang up/i, "Se cortó la conexión", "Una de las partes tardó demasiado en responder."],
    [/status code 5\d\d/i, "Falló el servicio que consulta a Mercado Libre", "Respondió con un error interno."],
];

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
            selected: PROCESSES[0].key,
            // Lo que se ve mientras los contadores van hacia el valor nuevo.
            shown: { webhooks: 0, backfill: 0 },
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

    select(key) {
        this.state.selected = key;
    }

    openSettings() {
        this.action.doAction("lqa_admin_panel.action_lqa_settings");
    }

    // Los dos numeros grandes corren hasta el valor nuevo en vez de saltar.
    animateNumbers() {
        const target = {
            webhooks: this.webhooks.waiting || 0,
            backfill: this.backfill.waiting || 0,
        };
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
                title: "Las colas se están quedando sin memoria",
                detail: `Usan el ${memory}%. Si se llena, no entran más trabajos en ninguna de las dos.`,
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
                title: "Hay una cola que no avanza",
                detail: "Tiene trabajo en espera y no terminó nada en los últimos 5 minutos.",
            };
        }
        if (webhooks.paused) {
            return {
                tone: "is-paused",
                title: "Las notificaciones están en pausa",
                detail: "Los cambios de precio y stock se acumulan y no llegan al catálogo hasta que se reanude la cola.",
            };
        }
        if (this.isGrowing) {
            return {
                tone: "is-warn",
                title: "Entran más notificaciones de las que salen",
                detail: `Ya hay ${this.num(webhooks.waiting)} en espera y a este ritmo no bajan.`,
            };
        }
        if (this.isBehind) {
            const catchUp = webhooks.minutes_to_catch_up;
            return {
                tone: "is-warn",
                title: "Las notificaciones vienen atrasadas",
                detail: catchUp
                    ? `A este ritmo se ponen al día en ${this.duration(catchUp)}. Hasta entonces, los cambios de precio y stock llegan tarde al catálogo.`
                    : "Los cambios de precio y stock están llegando tarde al catálogo.",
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
            detail: "Las dos colas se procesan con normalidad.",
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

    get isBehind() {
        const { paused, waiting, oldest_waiting_at, minutes_to_catch_up } = this.webhooks;
        const oldest = Date.parse(oldest_waiting_at || "");
        return Boolean(
            !paused &&
                waiting &&
                (minutes_to_catch_up > BEHIND_CATCH_UP_MINUTES ||
                    (this.serverNow - oldest) / 60000 > BEHIND_WAIT_MINUTES)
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

    // ------------------------------------------------------------ mapa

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

    get map() {
        const { webhooks, backfill } = this;
        const perMinute = (rate) =>
            isNumber(rate) ? `${this.num(rate)} por minuto` : "Sin medición todavía";
        const out = (queue) =>
            queue.paused ? "En pausa" : perMinute(queue.processed_per_minute);
        return {
            webhooksIn: this.lane(webhooks.incoming_per_minute, false),
            webhooksOut: this.lane(webhooks.processed_per_minute, webhooks.paused),
            webhooksInRate: isNumber(webhooks.incoming_per_minute)
                ? `Entran ${perMinute(webhooks.incoming_per_minute)}`
                : "Sin medición todavía",
            webhooksRate: out(webhooks),
            backfillOut: this.lane(backfill.waiting || backfill.active ? backfill.processed_per_minute : 0, backfill.paused),
            backfillRate: out(backfill),
            linkMoves: !webhooks.paused && webhooks.processed_per_minute > 0,
        };
    }

    // ------------------------------------------------------------ procesos

    kindCount(kinds) {
        const counts = this.backfill.waiting_by_kind;
        return counts ? kinds.reduce((sum, kind) => sum + (counts[kind] || 0), 0) : null;
    }

    // Cada trabajo dice de que proceso es en su propio id.
    processOf(job) {
        const id = job.id || "";
        if (/-visits-/.test(id)) {
            return "visits";
        }
        if (/-orders-/.test(id)) {
            return "orders";
        }
        return /-scan$|-details-/.test(id) ? "catalog" : "";
    }

    jobsOf(key, field) {
        return key === "webhooks"
            ? this.webhooks[field] || []
            : (this.backfill[field] || []).filter((job) => this.processOf(job) === key);
    }

    get processes() {
        return PROCESSES.map((process) => {
            const isWebhooks = process.key === "webhooks";
            const waiting = isWebhooks ? this.webhooks.waiting : this.kindCount(process.kinds);
            return {
                ...process,
                waiting,
                value: this.num(waiting),
                unitLabel: process.unit[waiting === 1 ? 0 : 1],
                badge: this.badge(process.key, waiting),
                isSelected: process.key === this.state.selected,
                segment: waiting || 0,
            };
        });
    }

    get sharedProcesses() {
        return this.processes.filter((process) => process.key !== "webhooks");
    }

    badge(key, waiting) {
        const queue = key === "webhooks" ? this.webhooks : this.backfill;
        const working = key === "webhooks" ? queue.active : this.jobsOf(key, "active_jobs").length;
        if (key === "catalog" && this.run?.status === "scan_failed") {
            return { label: "Falló", tone: "is-danger", icon: "fa-exclamation-triangle" };
        }
        if (waiting === null) {
            return { label: "Sin detalle", tone: "is-paused", icon: "fa-question" };
        }
        if (queue.paused) {
            return { label: "En pausa", tone: "is-paused", icon: "fa-pause" };
        }
        if (!waiting && !working) {
            return { label: "Sin pendientes", tone: "is-ok", icon: "fa-check" };
        }
        if (this.isStalled(queue)) {
            return { label: "Sin avance", tone: "is-warn", icon: "fa-exclamation-triangle" };
        }
        if (key === "webhooks" && (this.isBehind || this.isGrowing)) {
            return { label: "Atrasada", tone: "is-warn", icon: "fa-clock-o" };
        }
        return working
            ? { label: "Procesando", tone: "is-busy", icon: "fa-refresh" }
            : { label: "Espera su turno", tone: "is-paused", icon: "fa-clock-o" };
    }

    // El proceso elegido: el paso a paso, con el numero en vivo en el paso donde
    // ocurre, y lo que esta haciendo en este momento.
    get detail() {
        const process = this.processes.find((item) => item.isSelected);
        const isWebhooks = process.key === "webhooks";
        const queue = isWebhooks ? this.webhooks : this.backfill;
        return {
            ...process,
            ...this[`${process.key}Detail`](process),
            chart: this.chart(queue),
            chartTitle: isWebhooks ? "Notificaciones terminadas por hora" : "Trabajos terminados por hora",
            chartNote: isWebhooks
                ? ""
                : "Suma catálogo, visitas y órdenes: comparten la cola y se cuentan juntos.",
            jobs: this.jobsOf(process.key, "active_jobs")
                .slice(0, JOBS_LISTED)
                .map((job) => ({
                    key: job.id,
                    label: this.jobLabel(job, process.key),
                    item: (job.id || "").match(/MLA\d+/)?.[0] || "",
                    retry: job.attempt > 1 ? `intento ${job.attempt}` : "",
                    elapsed: this.elapsed(job.started_at),
                })),
            failures: this.failureGroups(process.key),
        };
    }

    count(value, one, many) {
        return isNumber(value) ? `${this.num(value)} ${value === 1 ? one : many}` : "";
    }

    webhooksDetail(process) {
        const queue = this.webhooks;
        const orders = this.kindCount(["orders"]);
        let catchUp = this.duration(queue.minutes_to_catch_up);
        if (queue.paused) {
            catchUp = "Cuando se reanude";
        } else if (queue.minutes_to_catch_up === 0) {
            catchUp = "Ya está al día";
        } else if (this.isGrowing) {
            catchUp = "No baja a este ritmo";
        }
        return {
            steps: [
                {
                    title: "Mercado Libre avisa que algo cambió",
                    text: "El aviso dice qué publicación fue, pero no trae los datos nuevos: hay que ir a buscarlos.",
                    live: isNumber(queue.incoming_per_minute)
                        ? `Entran ${this.num(queue.incoming_per_minute)} por minuto`
                        : "",
                },
                {
                    title: "El aviso espera su turno",
                    text: "Se atienden por orden de llegada: primero el más viejo.",
                    live: queue.waiting ? `${process.value} en espera` : "Ninguno en espera",
                },
                {
                    title: "Se junta con otros y se consulta a Mercado Libre",
                    text: "Van en grupos de hasta 100. Si una publicación está repetida en el grupo, se consulta una sola vez.",
                    live: this.count(queue.active, "en curso", "en curso"),
                },
                {
                    title: "Se guarda en el catálogo",
                    text: "Quedan al día precio, stock, estado y detalle de la publicación.",
                    live: queue.paused
                        ? "En pausa"
                        : isNumber(queue.processed_per_minute)
                          ? `Salen ${this.num(queue.processed_per_minute)} por minuto`
                          : "",
                },
                {
                    title: "Si tiene ventas, se piden sus órdenes",
                    text: "Ese pedido pasa a la otra cola, la de cargas.",
                    live: this.count(orders, "pedido de órdenes en espera", "pedidos de órdenes en espera"),
                },
            ],
            facts: [
                { label: "La más vieja espera hace", value: queue.waiting ? this.since(queue.oldest_waiting_at) : EMPTY },
                { label: "Se pone al día en", value: catchUp },
                { label: "Esperan un reintento", value: this.num(queue.delayed) },
                { label: "Fallidas guardadas", value: this.num(queue.failed), hint: "Ya no se reintentan" },
            ],
        };
    }

    catalogDetail() {
        const run = this.run;
        const details = run?.details || {};
        // Sin plantillas anidadas: el minificador de Odoo les come los espacios.
        const total = run?.scan?.total ? " de " + this.num(run.scan.total) : "";
        const scanned = run ? this.num(run.scan?.items) + total + " recorridas" : "";
        return {
            steps: [
                {
                    title: "Arranca sola los domingos a las 02:00",
                    text: "También se puede lanzar a mano desde Catalog Sync.",
                    live: run ? `La última empezó ${this.time(run.started_at)}` : "",
                },
                {
                    title: "Recorre la lista completa de publicaciones",
                    text: "Le pide a Mercado Libre los códigos (MLA) de todo lo que hay publicado.",
                    live: scanned,
                },
                {
                    title: "Las divide en tandas de 20",
                    text: "Cada tanda entra a la cola de cargas y espera su turno.",
                    live: run ? this.count(details.chunks_total, "tanda", "tandas") : "",
                },
                {
                    title: "Pide los datos de cada tanda y los guarda",
                    text: "Precio, stock, estado, fotos y descripción, tal como están hoy en Mercado Libre.",
                    live: run ? `${this.num(details.chunks_done)} hechas` : "",
                },
            ],
            progress: run
                ? {
                      percent: this.runPercent,
                      label: run.status === "scanning" ? "Avance estimado" : "Avance de la última corrida",
                  }
                : null,
            note: run
                ? ""
                : this.backfill.waiting_by_kind
                  ? "Todavía no hay ninguna corrida registrada. El avance aparece acá cuando arranque la próxima."
                  : "Con más de 200.000 trabajos en espera, Catalog Sync no informa el avance ni el detalle por proceso.",
            facts: run
                ? [
                      { label: "Tandas pendientes", value: this.num(details.chunks_pending) },
                      { label: "Tandas fallidas", value: this.num(details.chunks_failed), tone: details.chunks_failed > 0 ? "is-danger" : "" },
                      { label: "Termina (estimado)", value: this.time(run.estimated_finish_at), hint: this.finishHint },
                  ]
                : [],
        };
    }

    visitsDetail(process) {
        return {
            steps: [
                {
                    title: "Todos los días a las 03:00 elige qué medir",
                    text: "Las publicaciones nuevas, todos los días. Las que ya tienen visitas, cada 4 días. El resto, cada 14.",
                },
                {
                    title: "Las divide en tandas de hasta 100",
                    text: "Entran a la cola de cargas con las más importantes primero.",
                    live: this.count(process.waiting, process.unit[0], process.unit[1]),
                },
                {
                    title: "Le pregunta a Mercado Libre, de a una publicación",
                    text: "Es el proceso más lento: Mercado Libre limita estas consultas y contesta solo una parte.",
                },
                {
                    title: "Revisa que la respuesta sea creíble",
                    text: "Si casi todo vuelve en cero, descarta la tanda y reintenta, para no pisar datos buenos.",
                },
                {
                    title: "Guarda la visita nueva y el historial",
                    text: "Lo que Mercado Libre no contestó vuelve a entrar en la próxima pasada.",
                },
            ],
            facts: this.sharedFacts,
        };
    }

    ordersDetail(process) {
        return {
            steps: [
                {
                    title: "Una notificación trae una publicación con ventas",
                    text: "Es la única forma automática de que entren órdenes a esta cola.",
                    live: this.webhooks.paused ? "Las notificaciones están en pausa" : "",
                },
                {
                    title: "Se anota un pedido por publicación",
                    text: "Espera su turno en la cola de cargas, junto con catálogo y visitas.",
                    live: this.count(process.waiting, process.unit[0], process.unit[1]),
                },
                {
                    title: "Pide a Mercado Libre sus órdenes pagas",
                    text: "Las trae de a 50 hasta completar todas las de esa publicación.",
                },
                {
                    title: "Guarda cada orden con sus productos",
                    text: "Si la orden ya estaba, la actualiza.",
                },
            ],
            note: this.webhooks.paused
                ? "Mientras las notificaciones sigan en pausa, no entran órdenes nuevas."
                : this.isBehind || this.isGrowing
                  ? "Las notificaciones vienen atrasadas, así que las órdenes también llegan tarde."
                  : "",
            facts: this.sharedFacts,
        };
    }

    // Visitas y ordenes no tienen medicion propia: la API mide la cola entera.
    get sharedFacts() {
        const queue = this.backfill;
        const rate = queue.processed_per_minute;
        const canEstimate = !queue.paused && rate && this.run?.status !== "scanning";
        return [
            { label: "Toda la cola de cargas", value: this.num(queue.waiting), hint: "Catálogo, visitas y órdenes" },
            {
                label: "Se vacía en",
                value: queue.waiting ? (canEstimate ? this.duration(queue.waiting / rate) : EMPTY) : "Está vacía",
                hint: queue.waiting && canEstimate ? "Aproximado, al ritmo actual" : "",
            },
            { label: "Esperan un reintento", value: this.num(queue.delayed), hint: "De toda la cola" },
        ];
    }

    get runPercent() {
        const percent = this.run?.details?.percent;
        return isNumber(percent) ? Math.min(100, Math.max(0, percent)) : 0;
    }

    get finishHint() {
        const run = this.run;
        if (run.estimated_finish_at) {
            return "";
        }
        if (run.status === "scanning") {
            return "Se calcula al terminar el recorrido";
        }
        if (run.status === "syncing") {
            return this.backfill.paused ? "La cola está en pausa" : "Todavía sin ritmo medido";
        }
        return run.status === "finished" ? "Ya terminó" : "";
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
            alert: percent >= 80 ? "Queda poca: si se llena, no entran más trabajos." : "",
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

    // "meli-webhook-items_prices--items-MLA1-prices-179..." -> "Cambio de precio".
    jobLabel(job, key) {
        const id = job.id || "";
        if (key === "webhooks") {
            const topic = id.match(/^meli-webhook-([a-z_]+)-/i)?.[1];
            return topic ? TOPICS[topic] || `Aviso de ${topic}` : "Aviso";
        }
        if (key === "visits") {
            return /-enqueue$/.test(id) ? "Eligiendo qué medir" : "Midiendo una tanda";
        }
        if (key === "orders") {
            return "Trayendo órdenes";
        }
        return /-scan$/.test(id) ? "Recorriendo la lista" : "Actualizando una tanda";
    }

    // La misma falla suele repetirse muchas veces: se muestra una vez, contada.
    failureGroups(key) {
        const groups = new Map();
        for (const job of this.jobsOf(key, "recent_failures")) {
            const reason = job.reason || "";
            const known = FAILURE_REASONS.find(([pattern]) => pattern.test(reason));
            const title = known ? known[1] : reason || "Sin motivo informado";
            const group = groups.get(title);
            if (group) {
                group.count++;
                group.at = Math.max(group.at, Date.parse(job.failed_at || "") || 0);
                continue;
            }
            groups.set(title, {
                key: title,
                title,
                text: known ? known[2] : "",
                original: known ? reason : "",
                id: job.id || "",
                count: 1,
                at: Date.parse(job.failed_at || "") || 0,
            });
        }
        return [...groups.values()]
            .sort((a, b) => b.at - a.at)
            .map((group) => ({
                ...group,
                when: group.at ? this.time(new Date(group.at).toISOString()) : EMPTY,
            }));
    }

    // La API manda las 10 ultimas de cada cola, no las de cada proceso.
    get failuresNote() {
        const isWebhooks = this.state.selected === "webhooks";
        const queue = isWebhooks ? this.webhooks : this.backfill;
        const listed = (queue.recent_failures || []).length;
        if (!listed || queue.failed <= listed) {
            return "";
        }
        const shown = listed === 1 ? "solo la más reciente" : `solo las ${listed} más recientes`;
        return `Catalog Sync informa ${shown} de las ${this.num(queue.failed)} guardadas en ${
            isWebhooks ? "esta cola" : "la cola de cargas"
        }.`;
    }
}

registry.category("actions").add("lqa_admin_panel.mercadolibre_monitor", LqaMercadolibreMonitor);
