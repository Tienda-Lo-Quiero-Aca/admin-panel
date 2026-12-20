/** @odoo-module **/

import {
    Component,
    markRaw,
    onMounted,
    onPatched,
    onWillStart,
    onWillUnmount,
    useRef,
    useState,
} from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// Filtros de un valor, con su rotulo para las etiquetas de filtros aplicados.
const SIMPLE_FILTERS = {
    search: "Búsqueda",
    status: "Estado",
    brand: "Marca",
    categoryId: "Categoría",
    domainId: "Dominio",
    sku: "SKU",
    skuPrefix: "SKU empieza con",
    condition: "Condición",
    listingTypeId: "Tipo",
    currencyId: "Moneda",
    hasOrders: "Con órdenes",
    hasVisits: "Con visitas",
};

// Rangos (minimo y maximo) que acepta Catalog Sync.
const RANGE_FILTERS = [
    { id: "price", label: "Precio", min: "minPrice", max: "maxPrice", kind: "money" },
    { id: "stock", label: "Stock disponible", min: "minAvailableQuantity", max: "maxAvailableQuantity", kind: "number" },
    { id: "revenue", label: "Facturación", min: "minRevenue", max: "maxRevenue", kind: "money" },
    { id: "orders", label: "Órdenes", min: "minOrders", max: "maxOrders", kind: "number" },
    { id: "units", label: "Unidades vendidas", min: "minUnitsSold", max: "maxUnitsSold", kind: "number" },
    { id: "visits", label: "Visitas", min: "minVisits", max: "maxVisits", kind: "number" },
    { id: "conversion", label: "Conversión (%)", min: "minOrderConversionRate", max: "maxOrderConversionRate", kind: "percent" },
    { id: "ticket", label: "Ticket promedio", min: "minAvgTicket", max: "maxAvgTicket", kind: "money" },
    { id: "catalogSold", label: "Ventas de catálogo", min: "minCatalogSoldQuantity", max: "maxCatalogSoldQuantity", kind: "number" },
    { id: "daysToFirst", label: "Días hasta la 1ª venta", min: "minDaysToFirstOrder", max: "maxDaysToFirstOrder", kind: "number" },
];

const DATE_FILTERS = [
    { id: "created", label: "Publicada", min: "createdFrom", max: "createdTo", kind: "date" },
    { id: "firstOrder", label: "Primera venta", min: "firstOrderFrom", max: "firstOrderTo", kind: "date" },
    { id: "lastOrder", label: "Última venta", min: "lastOrderFrom", max: "lastOrderTo", kind: "date" },
];

const RANGES = [...RANGE_FILTERS, ...DATE_FILTERS];

const FILTER_KEYS = [
    ...Object.keys(SIMPLE_FILTERS),
    ...RANGES.flatMap((range) => [range.min, range.max]),
];

// Filtros que viven en "Más filtros"; si alguno esta aplicado, el panel abre.
const ADVANCED_KEYS = FILTER_KEYS.filter((key) => key !== "search" && key !== "status");

const VALUE_LABELS = {
    status: { active: "Activa", paused: "Pausada", closed: "Cerrada", under_review: "En revisión" },
    condition: { new: "Nuevo", used: "Usado", refurbished: "Reacondicionado" },
    listingTypeId: { gold_special: "Clásica", gold_pro: "Premium", free: "Gratuita" },
    hasOrders: { true: "Sí", false: "No" },
    hasVisits: { true: "Sí", false: "No" },
};

const defaultFilters = () => ({
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, ""])),
    sortBy: "revenue",
    sortOrder: "desc",
    limit: "100",
    offset: 0,
});

const STATUS_OPTIONS = [
    { id: "", label: "Todas" },
    { id: "active", label: "Activas" },
    { id: "paused", label: "Pausadas" },
    { id: "closed", label: "Cerradas" },
];

const SORT_OPTIONS = [
    { id: "revenue:desc", label: "Más facturación" },
    { id: "ordersCount:desc", label: "Más órdenes" },
    { id: "unitsSold:desc", label: "Más unidades vendidas" },
    { id: "totalVisits:desc", label: "Más visitas" },
    { id: "orderConversionRate:desc", label: "Mejor conversión" },
    { id: "avgTicket:desc", label: "Mayor ticket promedio" },
    { id: "price:desc", label: "Mayor precio" },
    { id: "price:asc", label: "Menor precio" },
    { id: "stock:desc", label: "Más stock" },
    { id: "stock:asc", label: "Menos stock" },
    { id: "dateCreated:desc", label: "Más nuevas" },
    { id: "dateCreated:asc", label: "Más viejas" },
    { id: "lastOrderDate:desc", label: "Venta más reciente" },
    { id: "title:asc", label: "Título (A-Z)" },
];

const MAX_FOLDER_PRODUCTS = 500000;
// Igual que EXPORT_MAX_ROWS del servidor (el servidor lo informa en el job).
const MAX_EXPORT_ROWS = 500000;
// Medido contra Catalog Sync en produccion: 15-55 s por pagina de 1.000.
// Se piden 4 paginas a la vez: ~10 s por cada 1.000 productos.
const EXPORT_SECONDS_PER_PAGE = 10;
const EXPORT_DISMISSED_KEY = "lqa_meli_export_dismissed";
// Igual que EXPORT_MAX_PARTS del servidor.
const MAX_EXPORT_PARTS = 50;
const VIEW_KEY = "lqa_meli_catalog_view";
const COLUMNS_KEY = "lqa_meli_catalog_columns";
const FILTERS_KEY = "lqa_meli_catalog_filters";

// Columnas de la tabla. sort es el nombre del orden en Catalog Sync.
const TABLE_COLUMNS = [
    { id: "status", label: "Estado", sort: "status" },
    { id: "listing", label: "Tipo", sort: "listingTypeId" },
    { id: "price", label: "Precio", sort: "price", num: true },
    { id: "stock", label: "Stock", sort: "availableQuantity", num: true },
    { id: "revenue", label: "Facturación", sort: "revenue", num: true },
    { id: "orders", label: "Órdenes", sort: "ordersCount", num: true },
    { id: "units", label: "Unidades", sort: "unitsSold", num: true },
    { id: "visits", label: "Visitas", sort: "totalVisits", num: true },
    { id: "conversion", label: "Conversión", sort: "orderConversionRate", num: true },
    { id: "ticket", label: "Ticket prom.", sort: "avgTicket", num: true },
    { id: "lastOrder", label: "Última venta", sort: "lastOrderDate" },
    { id: "created", label: "Publicada", sort: "dateCreated" },
];
const DEFAULT_COLUMNS = ["status", "price", "stock", "revenue", "orders", "visits", "conversion"];

const daysAgo = (days) => {
    const date = new Date(Date.now() - days * 86400000);
    const pad = (value) => String(value).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};

// Preguntas frecuentes ya armadas. filters es una funcion por las fechas.
const QUICK_VIEWS = [
    {
        id: "top",
        label: "Más facturan",
        icon: "fa-trophy",
        hint: "Todo el catálogo, ordenado por facturación",
        filters: () => ({}),
    },
    {
        id: "out",
        label: "Vendían, sin stock",
        icon: "fa-battery-empty",
        hint: "Publicaciones pausadas sin stock que ya tuvieron ventas",
        filters: () => ({ status: "paused", hasOrders: "true", maxAvailableQuantity: "0" }),
    },
    {
        id: "low",
        label: "Últimas unidades",
        icon: "fa-hourglass-end",
        hint: "Activas con ventas y entre 1 y 3 unidades",
        filters: () => ({
            status: "active",
            hasOrders: "true",
            minAvailableQuantity: "1",
            maxAvailableQuantity: "3",
        }),
    },
    {
        id: "cold",
        label: "Visitas sin ventas",
        icon: "fa-eye",
        hint: "Activas con 100 visitas o más que todavía no vendieron",
        filters: () => ({ status: "active", hasOrders: "false", minVisits: "100", sortBy: "totalVisits" }),
    },
    {
        id: "convert",
        label: "Convierten bien",
        icon: "fa-bolt",
        hint: "Activas con 50 visitas o más y conversión desde 2%",
        filters: () => ({
            status: "active",
            minVisits: "50",
            minOrderConversionRate: "2",
            sortBy: "orderConversionRate",
        }),
    },
    {
        id: "new",
        label: "Nuevas",
        icon: "fa-calendar-plus-o",
        hint: "Publicadas en los últimos 7 días",
        filters: () => ({ createdFrom: daysAgo(7), sortBy: "dateCreated" }),
    },
];

// Paginas ya vistas en esta pestaña del navegador: volver a una es inmediato,
// y al entrar de nuevo a la pantalla se ve lo ultimo mientras se actualiza.
const pageCache = new Map();
const PAGE_CACHE_SIZE = 25;
const PAGE_FRESH_MS = 5 * 60 * 1000;
// Solo se pide por adelantado la pagina siguiente si la consulta es liviana.
const PREFETCH_MAX_SECONDS = 5;
const POLL_STEPS = [350, 450, 600, 800, 1000, 1500, 2000];

const pageKey = (filters) =>
    JSON.stringify(
        Object.keys(defaultFilters())
            .map((key) => [key, String(filters[key] ?? "").trim()])
            .filter(([, value]) => value)
    );

// Crear un Intl.NumberFormat por celda hacia lenta cada seleccion: se arman
// una sola vez por moneda y tipo.
const formatters = new Map();
function cachedFormat(kind, key, build) {
    const id = `${kind}:${key}`;
    if (!formatters.has(id)) {
        formatters.set(id, build());
    }
    return formatters.get(id);
}
const integerFormat = new Intl.NumberFormat("es-AR");
const percentFormat = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 });
const dayFormat = new Intl.DateTimeFormat("es-AR", { day: "2-digit", month: "2-digit", year: "numeric" });

function readJson(storage, key) {
    try {
        return JSON.parse(window[storage].getItem(key) || "null");
    } catch {
        return null;
    }
}

function writeJson(storage, key, value) {
    try {
        window[storage].setItem(key, JSON.stringify(value));
    } catch {
        // Solo es una preferencia.
    }
}

function rememberedFilters() {
    const saved = readJson("sessionStorage", FILTERS_KEY);
    const filters = defaultFilters();
    for (const key of Object.keys(filters)) {
        if (saved && typeof saved === "object" && saved[key] !== undefined && saved[key] !== null) {
            filters[key] = saved[key];
        }
    }
    return filters;
}

function rememberedColumns() {
    const saved = readJson("localStorage", COLUMNS_KEY);
    const known = Array.isArray(saved)
        ? TABLE_COLUMNS.map((column) => column.id).filter((id) => saved.includes(id))
        : [];
    return known.length ? known : [...DEFAULT_COLUMNS];
}

const CSV_COLUMNS = [
    { key: "item_id", label: "MLA", group: "Publicación" },
    { key: "title", label: "Título", group: "Publicación" },
    { key: "sku", label: "SKU", group: "Publicación" },
    { key: "brand", label: "Marca", group: "Publicación" },
    { key: "status", label: "Estado", group: "Publicación" },
    { key: "condition", label: "Condición", group: "Publicación" },
    { key: "listing_type_id", label: "Tipo de publicación", group: "Publicación" },
    { key: "category_id", label: "Categoría", group: "Publicación" },
    { key: "domain_id", label: "Dominio", group: "Publicación" },
    { key: "permalink", label: "Link", group: "Publicación" },
    { key: "price", label: "Precio", group: "Precio y stock" },
    { key: "currency_id", label: "Moneda", group: "Precio y stock" },
    { key: "available_quantity", label: "Stock", group: "Precio y stock" },
    { key: "revenue", label: "Facturación", group: "Rendimiento" },
    { key: "orders_count", label: "Órdenes", group: "Rendimiento" },
    { key: "units_sold", label: "Unidades vendidas", group: "Rendimiento" },
    { key: "total_visits", label: "Visitas", group: "Rendimiento" },
    { key: "order_conversion_rate", label: "Conversión de órdenes", group: "Rendimiento" },
    { key: "unit_conversion_rate", label: "Conversión de unidades", group: "Rendimiento" },
    { key: "avg_ticket", label: "Ticket promedio", group: "Rendimiento" },
    { key: "catalog_sold_quantity", label: "Ventas de catálogo", group: "Rendimiento" },
    { key: "date_created", label: "Fecha de creación", group: "Fechas" },
    { key: "last_updated", label: "Última actualización", group: "Fechas" },
    { key: "first_order_date", label: "Primera orden", group: "Fechas" },
    { key: "last_order_date", label: "Última orden", group: "Fechas" },
];

const COLUMN_GROUPS = ["Publicación", "Precio y stock", "Rendimiento", "Fechas"];

const EXPORT_PRESETS = {
    basic: [
        "item_id", "title", "sku", "status", "listing_type_id",
        "price", "available_quantity", "category_id", "permalink",
    ],
    performance: [
        "item_id", "title", "sku", "brand", "status", "price", "available_quantity",
        "revenue", "orders_count", "units_sold", "total_visits", "order_conversion_rate",
        "avg_ticket", "last_order_date",
    ],
};

const EXPORT_PRESET_OPTIONS = [
    { id: "basic", label: "Básicas" },
    { id: "performance", label: "Rendimiento" },
    { id: "all", label: "Todas" },
];

const DEFAULT_EXPORT_COLUMNS = EXPORT_PRESETS.basic;

function readStorage(key) {
    try {
        return window.localStorage.getItem(key) || "";
    } catch {
        return "";
    }
}

function writeStorage(key, value) {
    try {
        window.localStorage.setItem(key, value);
    } catch {
        // Solo es una preferencia.
    }
}

function readView() {
    return readStorage(VIEW_KEY) === "table" ? "table" : "grid";
}

function parseServerDate(value) {
    if (!value) {
        return null;
    }
    // Odoo manda UTC sin zona.
    const iso = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(value)
        ? `${value.replace(" ", "T")}Z`
        : value;
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? null : date;
}

class CatalogBase extends Component {
    formatCurrency(value, currency = "ARS") {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) {
            return "—";
        }
        const code = currency || "ARS";
        return cachedFormat("money", code, () =>
            new Intl.NumberFormat("es-AR", { style: "currency", currency: code, maximumFractionDigits: 0 })
        ).format(numericValue);
    }

    formatCompactCurrency(value, currency = "ARS") {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) {
            return "—";
        }
        const code = currency || "ARS";
        return cachedFormat("compact", code, () =>
            new Intl.NumberFormat("es-AR", {
                style: "currency",
                currency: code,
                notation: "compact",
                maximumFractionDigits: 1,
            })
        ).format(numericValue);
    }

    formatNumber(value) {
        const numericValue = Number(value);
        return Number.isFinite(numericValue) ? integerFormat.format(numericValue) : "0";
    }

    formatPercent(value) {
        const numericValue = Number(value);
        return Number.isFinite(numericValue) ? `${percentFormat.format(numericValue)}%` : "0%";
    }

    formatDate(value) {
        if (!value) {
            return "—";
        }
        // Una fecha sin hora es ese dia, no la medianoche de Londres.
        const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
        return Number.isNaN(date.getTime()) ? value : dayFormat.format(date);
    }

    statusLabel(status) {
        return VALUE_LABELS.status[status] || status || "Sin estado";
    }

    statusTone(status) {
        return { active: "is-active", paused: "is-paused", closed: "is-closed" }[status] || "is-other";
    }

    listingLabel(value) {
        return VALUE_LABELS.listingTypeId[value] || value || "—";
    }

    isOut(product) {
        return !Number(product?.available_quantity);
    }

    productKey(product) {
        return product?.item_id || product?.itemId || product?.sku || product?.permalink || "";
    }
}

// La lista va aparte para que escribir en el buscador o mover el reloj no
// vuelva a dibujar cien productos: solo cambia si cambian sus props.
export class LqaCatalogResults extends CatalogBase {
    static template = "lqa_admin_panel.MercadolibreCatalogResults";
    static props = {
        products: Array,
        selectedIds: Object,
        view: String,
        columns: Array,
        sortBy: String,
        sortOrder: String,
        stale: Boolean,
        activeKey: String,
        toggle: Function,
        open: Function,
        sort: Function,
    };

    get visibleColumns() {
        return TABLE_COLUMNS.filter((column) => this.props.columns.includes(column.id));
    }

    isSelected(product) {
        return Boolean(this.props.selectedIds[this.productKey(product)]);
    }

    isActive(product) {
        return Boolean(this.props.activeKey) && this.props.activeKey === this.productKey(product);
    }

    sortState(column) {
        return this.props.sortBy === column.sort ? this.props.sortOrder : "";
    }

    noop() {}

    cell(column, product) {
        switch (column.id) {
            case "listing":
                return this.listingLabel(product.listing_type_id);
            case "price":
                return this.formatCurrency(product.price, product.currency_id);
            case "stock":
                return this.formatNumber(product.available_quantity);
            case "revenue":
                return this.formatCompactCurrency(product.revenue || 0, product.currency_id);
            case "orders":
                return this.formatNumber(product.orders_count);
            case "units":
                return this.formatNumber(product.units_sold);
            case "visits":
                return this.formatNumber(product.total_visits);
            case "conversion":
                return this.formatPercent(product.order_conversion_rate);
            case "ticket":
                return Number(product.avg_ticket)
                    ? this.formatCompactCurrency(product.avg_ticket, product.currency_id)
                    : "—";
            case "lastOrder":
                return this.formatDate(product.last_order_date);
            case "created":
                return this.formatDate(product.date_created);
        }
        return "";
    }

    cellClass(column, product) {
        const classes = [column.num ? "is-num" : ""];
        if (column.id === "stock" && this.isOut(product)) {
            classes.push("is-out");
        }
        if (column.id === "revenue") {
            classes.push("is-strong");
        }
        if (["orders", "units", "revenue", "conversion"].includes(column.id) && !Number(product.orders_count)) {
            classes.push("is-zero");
        }
        return classes.join(" ");
    }
}

export class LqaMercadolibreCatalog extends CatalogBase {
    static template = "lqa_admin_panel.MercadolibreCatalog";
    static components = { LqaCatalogResults };

    setup() {
        this.notification = useService("notification");
        this.orm = useService("orm");
        this.action = useService("action");
        this.root = useRef("root");
        this.searchInput = useRef("search");
        const remembered = rememberedFilters();
        this.state = useState({
            // Consulta del catalogo. loading: todavia no hay nada de lo que se
            // pidio. refreshing: se ve lo ultimo que se supo y viene lo nuevo.
            loading: true,
            refreshing: false,
            totalPending: false,
            dataAt: 0,
            took: 0,
            pageLoading: "",
            catalogError: "",
            catalogQueryId: null,
            queryStartedAt: 0,
            now: Date.now(),
            products: markRaw([]),
            pagination: {},
            filters: { ...remembered },
            // Lo que efectivamente se consulto: exportar y guardar usan esto,
            // no lo que este escrito en el formulario sin aplicar.
            appliedFilters: { ...remembered },
            showAdvanced: false,
            view: readView(),
            columns: rememberedColumns(),
            showColumns: false,
            // Vistas guardadas
            savedViews: [],
            showSaveView: false,
            saveViewToLeft: false,
            newViewName: "",
            savingView: false,
            // Seleccion y carpetas
            selectedIds: {},
            folders: [],
            foldersLoading: true,
            selectedFolderId: "",
            newFolderName: "",
            creatingFolder: false,
            savingSelection: false,
            savingFilteredSelection: false,
            confirmSaveFiltered: false,
            selectionJob: null,
            retryingSelection: false,
            // Eliminar
            showDeleteConfirmation: false,
            deleting: false,
            appKey: "default",
            deleteReason: "",
            // Exportar
            showExportModal: false,
            exportColumns: {},
            exportPartCount: "1",
            startingExport: false,
            cancellingExport: false,
            exportJob: null,
            // Panel de detalle
            detailProduct: null,
            detailExtra: null,
            detailExtraLoading: false,
            visitsHover: null,
            showExportHistory: false,
            exportHistory: [],
            exportHistoryLoading: false,
        });
        this.state.exportColumns = Object.fromEntries(
            CSV_COLUMNS.map((column) => [column.key, DEFAULT_EXPORT_COLUMNS.includes(column.key)])
        );

        // Reloj para el cronometro de la consulta, "hace X minutos" y el tiempo
        // restante de la exportacion.
        this.clock = setInterval(() => {
            const busy = this.state.loading || this.exportIsActive || this.isSelectionJobRunning;
            if (busy || Date.now() - this.state.now > 30000) {
                this.state.now = Date.now();
            }
        }, 1000);
        this.queryToken = 0;
        this.extraCache = new Map();
        this.onKeydown = this.onKeydown.bind(this);

        // Sin await: la vista se dibuja al instante y los datos llegan despues.
        onWillStart(() => {
            this.lqaInitialLoad = (async () => {
                await Promise.all([this.loadStart(), this.loadProducts()]);
            })();
        });

        onMounted(() => window.addEventListener("keydown", this.onKeydown));

        onPatched(() => {
            // Pagina o filtro nuevo: se lee desde arriba.
            if (this.scrollTopPending) {
                this.scrollTopPending = false;
                if (this.root.el && this.root.el.scrollTop > 220) {
                    this.root.el.scrollTop = 0;
                }
            }
        });

        onWillUnmount(() => {
            this.queryToken++;
            clearInterval(this.clock);
            window.removeEventListener("keydown", this.onKeydown);
            for (const timer of [
                this.selectionJobTimer,
                this.catalogQueryTimer,
                this.exportTimer,
                this.extraTimer,
            ]) {
                if (timer) {
                    clearTimeout(timer);
                }
            }
        });
    }

    // Carpetas, procesos en curso y vistas guardadas, en un solo pedido.
    async loadStart() {
        try {
            const start = await this.orm.call("lqa.mercadolibre.catalog.service", "get_catalog_start", []);
            this.state.savedViews = start.views || [];
            this.setFolders(start.folders || []);
            this.setExportJob(start.exportJob);
            this.setSelectionJob(start.selectionJob);
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudieron cargar las carpetas.", {
                type: "danger",
            });
        } finally {
            this.state.foldersLoading = false;
        }
    }

    // ------------------------------------------------------------ teclado

    onKeydown(event) {
        const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(event.target?.tagName);
        if (event.key === "Escape") {
            if (this.state.showColumns || this.state.showSaveView) {
                this.state.showColumns = false;
                this.state.showSaveView = false;
            } else if (this.state.detailProduct) {
                this.closeDetailPanel();
            }
            return;
        }
        if (typing || event.metaKey || event.ctrlKey || event.altKey) {
            return;
        }
        if (this.state.detailProduct) {
            if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                event.preventDefault();
                this.stepDetail(event.key === "ArrowRight" ? 1 : -1);
            }
            return;
        }
        if (event.key === "/" && this.searchInput.el) {
            event.preventDefault();
            this.searchInput.el.focus();
            this.searchInput.el.select();
        }
    }

    // ------------------------------------------------------------ vistas

    get quickViews() {
        return QUICK_VIEWS;
    }

    viewFilters(view) {
        const filters = typeof view.filters === "function" ? view.filters() : view.filters;
        return { ...defaultFilters(), ...filters, limit: this.state.appliedFilters.limit, offset: 0 };
    }

    isCurrentView(view) {
        const wanted = this.viewFilters(view);
        return Object.keys(wanted).every(
            (key) => key === "offset" || String(wanted[key]) === String(this.state.appliedFilters[key] ?? "")
        );
    }

    async openView(view) {
        this.state.filters = this.viewFilters(view);
        await this.loadProducts();
    }

    // Solo vale la pena guardar algo distinto de las vistas que ya estan.
    get canSaveView() {
        return ![...QUICK_VIEWS, ...this.state.savedViews].some((view) => this.isCurrentView(view));
    }

    toggleSaveView(event) {
        this.state.newViewName = "";
        // Si el boton quedo cerca del borde, la ventanita se abre hacia adentro.
        const box = event.currentTarget.getBoundingClientRect();
        this.state.saveViewToLeft = box.left + 300 > window.innerWidth;
        this.state.showSaveView = !this.state.showSaveView;
    }

    async saveView() {
        const name = this.state.newViewName.trim();
        if (!name || this.state.savingView) {
            return;
        }
        this.state.savingView = true;
        try {
            this.state.savedViews = await this.orm.call("lqa.mercadolibre.catalog.service", "save_view", [
                name,
                { ...this.state.appliedFilters },
            ]);
            this.state.showSaveView = false;
            this.notification.add(`Vista "${name}" guardada.`, { type: "success" });
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo guardar la vista.", { type: "danger" });
        } finally {
            this.state.savingView = false;
        }
    }

    async deleteView(view) {
        try {
            this.state.savedViews = await this.orm.call("lqa.mercadolibre.catalog.service", "delete_view", [
                view.id,
            ]);
            this.notification.add(`Vista "${view.name}" borrada.`, { type: "info" });
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo borrar la vista.", { type: "danger" });
        }
    }

    // ------------------------------------------------------------ columnas

    get tableColumns() {
        return TABLE_COLUMNS;
    }

    toggleColumns() {
        this.state.showColumns = !this.state.showColumns;
    }

    hasColumn(id) {
        return this.state.columns.includes(id);
    }

    toggleColumn(id) {
        const next = TABLE_COLUMNS.map((column) => column.id).filter((column) =>
            column === id ? !this.hasColumn(id) : this.hasColumn(column)
        );
        if (next.length) {
            this.state.columns = next;
            writeJson("localStorage", COLUMNS_KEY, next);
        }
    }

    async sortByColumn(column) {
        const { sortBy, sortOrder } = this.state.appliedFilters;
        this.state.filters.sortBy = column.sort;
        this.state.filters.sortOrder =
            sortBy === column.sort ? (sortOrder === "desc" ? "asc" : "desc") : "desc";
        await this.applyFilters();
    }

    // ------------------------------------------------------------ opciones

    get statusOptions() {
        return STATUS_OPTIONS;
    }

    // Desde los encabezados se puede ordenar por algo que no esta en la lista.
    get sortOptions() {
        if (SORT_OPTIONS.some((option) => option.id === this.sortKey)) {
            return SORT_OPTIONS;
        }
        const column = TABLE_COLUMNS.find((item) => item.sort === this.state.filters.sortBy);
        const arrow = this.state.filters.sortOrder === "asc" ? "menor a mayor" : "mayor a menor";
        return [{ id: this.sortKey, label: `${column?.label || "Otro orden"} (${arrow})` }, ...SORT_OPTIONS];
    }

    get exportCsvColumns() {
        return CSV_COLUMNS;
    }

    get sortKey() {
        return `${this.state.filters.sortBy}:${this.state.filters.sortOrder}`;
    }

    // ------------------------------------------------------------ filtros

    filterIsSet(filters, key) {
        const value = filters[key];
        return value !== undefined && value !== null && String(value).trim() !== "";
    }

    get filtersDirty() {
        // Mientras busca, lo escrito ya esta en camino: no es "sin aplicar".
        if (this.state.loading) {
            return false;
        }
        return FILTER_KEYS.some(
            (key) => String(this.state.filters[key] ?? "") !== String(this.state.appliedFilters[key] ?? "")
        );
    }

    get advancedActiveCount() {
        return this.chipsFor(this.state.appliedFilters).filter(
            (chip) => chip.keys.some((key) => ADVANCED_KEYS.includes(key))
        ).length;
    }

    get activeChips() {
        return this.chipsFor(this.state.appliedFilters);
    }

    get rangeFilters() {
        return RANGE_FILTERS;
    }

    get dateFilters() {
        return DATE_FILTERS;
    }

    // Etiquetas legibles de un juego de filtros: sirve para los filtros
    // aplicados y para mostrar con que filtro se hizo cada exportacion.
    chipsFor(filters) {
        filters = filters || {};
        const chips = [];
        for (const [key, label] of Object.entries(SIMPLE_FILTERS)) {
            if (this.filterIsSet(filters, key)) {
                chips.push({ id: key, keys: [key], label, value: this.simpleValue(key, filters[key]) });
            }
        }
        for (const range of RANGES) {
            const hasMin = this.filterIsSet(filters, range.min);
            const hasMax = this.filterIsSet(filters, range.max);
            if (!hasMin && !hasMax) {
                continue;
            }
            const min = hasMin ? this.rangeValue(range.kind, filters[range.min]) : "";
            const max = hasMax ? this.rangeValue(range.kind, filters[range.max]) : "";
            let value;
            if (hasMin && hasMax) {
                value = `${min} – ${max}`;
            } else if (range.kind === "date") {
                value = hasMin ? `desde ${min}` : `hasta ${max}`;
            } else {
                value = hasMin ? `≥ ${min}` : `≤ ${max}`;
            }
            chips.push({ id: range.id, keys: [range.min, range.max], label: range.label, value });
        }
        return chips;
    }

    simpleValue(key, value) {
        const labels = VALUE_LABELS[key];
        if (!labels) {
            return String(value);
        }
        return String(value)
            .split(",")
            .map((part) => labels[part.trim()] || part.trim())
            .join(", ");
    }

    rangeValue(kind, value) {
        if (kind === "money") {
            return this.formatCurrency(value);
        }
        if (kind === "percent") {
            return this.formatPercent(value);
        }
        if (kind === "date") {
            return this.formatDate(value);
        }
        return this.formatNumber(value);
    }

    async removeChip(chip) {
        const defaults = defaultFilters();
        for (const key of chip.keys) {
            this.state.filters[key] = defaults[key];
        }
        await this.applyFilters();
    }

    async clearAdvanced() {
        const defaults = defaultFilters();
        for (const key of ADVANCED_KEYS) {
            this.state.filters[key] = defaults[key];
        }
        await this.applyFilters();
    }

    toggleAdvanced() {
        this.state.showAdvanced = !this.state.showAdvanced;
    }

    async setStatus(status) {
        this.state.filters.status = status;
        await this.applyFilters();
    }

    async onSortChange(event) {
        const [sortBy, sortOrder] = String(event.target.value).split(":");
        this.state.filters.sortBy = sortBy;
        this.state.filters.sortOrder = sortOrder || "desc";
        await this.applyFilters();
    }

    async onLimitChange(event) {
        this.state.filters.limit = String(event.target.value);
        await this.applyFilters();
    }

    get rangeStart() {
        return Number(this.state.pagination.offset || 0) + 1;
    }

    get rangeEnd() {
        return Number(this.state.pagination.offset || 0) + this.state.products.length;
    }

    setView(view) {
        this.state.view = view;
        this.state.showColumns = false;
        writeStorage(VIEW_KEY, view);
    }

    async applyFilters() {
        this.state.filters.offset = 0;
        await this.loadProducts();
    }

    async clearFilters() {
        const { sortBy, sortOrder, limit } = this.state.filters;
        this.state.filters = { ...defaultFilters(), sortBy, sortOrder, limit };
        await this.loadProducts();
    }

    async searchEveryStatus() {
        await this.setStatus("");
    }

    // ------------------------------------------------------------ consulta

    get queryElapsed() {
        if (!this.state.loading || !this.state.queryStartedAt) {
            return 0;
        }
        return Math.max(0, Math.floor((this.state.now - this.state.queryStartedAt) / 1000));
    }

    get dataAgeLabel() {
        if (!this.state.dataAt) {
            return "";
        }
        const minutes = Math.floor(Math.max(this.state.now - this.state.dataAt, 0) / 60000);
        if (minutes < 1) {
            return "recién actualizado";
        }
        if (minutes < 60) {
            return `actualizado hace ${minutes} min`;
        }
        return `actualizado hace ${Math.floor(minutes / 60)} h`;
    }

    async refresh() {
        if (!this.state.loading && !this.state.refreshing) {
            this.state.filters = { ...this.state.appliedFilters };
            await this.loadProducts({ force: true });
        }
    }

    async loadProducts({ force = false } = {}) {
        clearTimeout(this.catalogQueryTimer);
        const token = ++this.queryToken;
        const requested = { ...this.state.filters };
        const key = pageKey(requested);
        const known = pageCache.get(key);
        this.pollStep = 0;
        this.state.catalogError = "";
        this.state.catalogQueryId = null;
        this.state.refreshing = false;
        this.state.totalPending = false;
        this.state.queryStartedAt = Date.now();
        this.state.now = Date.now();
        if (known) {
            this.showResult(requested, known);
            if (!force && !known.totalPending && Date.now() - this.state.dataAt < PAGE_FRESH_MS) {
                return;
            }
            this.state.refreshing = true;
        } else {
            this.state.loading = true;
        }
        try {
            const query = await this.orm.silent.call(
                "lqa.mercadolibre.catalog.service",
                "start_products_query",
                [requested, force]
            );
            if (token !== this.queryToken) {
                return;
            }
            this.pendingFilters = requested;
            this.state.catalogQueryId = query.id;
            if (query.state === "done") {
                this.showResult(requested, query);
            } else if (query.stale && this.state.loading) {
                this.showResult(requested, query.stale);
                this.state.refreshing = true;
            }
            this.scheduleCatalogQueryPolling();
        } catch (error) {
            if (token === this.queryToken) {
                this.failQuery(error?.data?.message || "No se pudo iniciar la consulta del catálogo.");
            }
        }
    }

    // Deja en pantalla una pagina que llego del servidor o de la memoria.
    showResult(filters, query) {
        const result = query.result || {};
        const key = pageKey(filters);
        const moved = key !== this.shownKey;
        this.shownKey = key;
        this.state.products = markRaw(result.products || []);
        this.state.pagination = result.pagination || {};
        this.state.took = Number(result.took || 0);
        this.state.appliedFilters = { ...filters };
        this.state.dataAt = parseServerDate(query.finishedAt)?.getTime() || Date.now();
        this.state.now = Date.now();
        this.state.loading = false;
        this.state.refreshing = false;
        this.state.totalPending = Boolean(query.totalPending);
        this.state.pageLoading = "";
        this.state.catalogError = "";
        this.scrollTopPending = moved;
        this.rememberPage(key, query);
        writeJson("sessionStorage", FILTERS_KEY, filters);
    }

    rememberPage(key, query) {
        pageCache.delete(key);
        pageCache.set(key, {
            result: query.result,
            finishedAt: query.finishedAt,
            totalPending: Boolean(query.totalPending),
        });
        if (pageCache.size > PAGE_CACHE_SIZE) {
            pageCache.delete(pageCache.keys().next().value);
        }
    }

    failQuery(message) {
        const hadSomething = !this.state.loading;
        this.state.loading = false;
        this.state.refreshing = false;
        this.state.totalPending = false;
        this.state.pageLoading = "";
        if (hadSomething) {
            this.notification.add(`${message} Se mantienen los resultados anteriores.`, { type: "warning" });
            return;
        }
        this.state.catalogError = message;
    }

    // Abandona la consulta en curso: el servidor la termina igual, pero la
    // pantalla deja de esperarla y conserva los resultados anteriores.
    cancelQuery() {
        clearTimeout(this.catalogQueryTimer);
        this.queryToken++;
        this.state.catalogQueryId = null;
        this.state.loading = false;
        this.state.pageLoading = "";
        this.state.filters = { ...this.state.appliedFilters };
    }

    get isWaiting() {
        return this.state.loading || this.state.refreshing || this.state.totalPending;
    }

    scheduleCatalogQueryPolling() {
        clearTimeout(this.catalogQueryTimer);
        if (!this.isWaiting || !this.state.catalogQueryId) {
            return;
        }
        // Al principio pregunta seguido, porque muchas consultas tardan dos o
        // tres segundos; despues se espacia.
        const delay = POLL_STEPS[Math.min(this.pollStep++, POLL_STEPS.length - 1)];
        this.catalogQueryTimer = setTimeout(() => this.pollCatalogQuery(), delay);
    }

    async pollCatalogQuery() {
        const queryId = this.state.catalogQueryId;
        const token = this.queryToken;
        if (!queryId) {
            return;
        }
        const onlyTotal = !this.state.loading && !this.state.refreshing;
        try {
            const query = await this.orm.silent.call(
                "lqa.mercadolibre.catalog.service",
                "get_products_query",
                [queryId, onlyTotal]
            );
            if (token !== this.queryToken) {
                return;
            }
            if (query.state === "failed") {
                this.failQuery(query.error || "Catalog Sync API no pudo completar la consulta.");
            } else if (query.state === "done" && onlyTotal) {
                this.state.totalPending = query.totalPending;
                this.state.pagination = query.result.pagination || this.state.pagination;
                const page = pageCache.get(this.shownKey);
                if (page) {
                    page.totalPending = query.totalPending;
                    page.result = { ...page.result, pagination: { ...this.state.pagination } };
                }
            } else if (query.state === "done") {
                this.pollStep = 2;
                this.showResult(this.pendingFilters, query);
            }
        } catch (error) {
            if (token === this.queryToken) {
                this.failQuery(error?.data?.message || "No se pudo consultar el progreso.");
            }
        }
        if (token === this.queryToken) {
            this.scheduleCatalogQueryPolling();
        }
    }

    // ------------------------------------------------------------ paginas

    get pageLimit() {
        return Number(this.state.pagination.limit || this.state.appliedFilters.limit || 100);
    }

    get totalIsKnown() {
        return Number.isFinite(this.state.pagination.total);
    }

    get currentPage() {
        return Math.floor(Number(this.state.pagination.offset || 0) / this.pageLimit) + 1;
    }

    get totalPages() {
        return Math.max(Math.ceil(Number(this.state.pagination.total || 0) / this.pageLimit), 1);
    }

    get hasPreviousPage() {
        return Number(this.state.pagination.offset || 0) > 0;
    }

    get hasNextPage() {
        return this.totalIsKnown
            ? this.currentPage < this.totalPages
            : this.state.products.length >= this.pageLimit;
    }

    async goToPage(page, direction = "jump") {
        if (this.state.loading || page < 1 || page === this.currentPage) {
            return;
        }
        this.state.filters = { ...this.state.appliedFilters, offset: (page - 1) * this.pageLimit };
        this.state.pageLoading = direction;
        await this.loadProducts();
    }

    async previousPage() {
        if (this.hasPreviousPage) {
            await this.goToPage(this.currentPage - 1, "prev");
        }
    }

    async nextPage() {
        if (this.hasNextPage) {
            await this.goToPage(this.currentPage + 1, "next");
        }
    }

    async onPageInput(event) {
        const wanted = Math.round(Number(event.target.value));
        const last = this.totalIsKnown ? this.totalPages : wanted;
        const page = Math.min(Math.max(wanted || this.currentPage, 1), last);
        event.target.value = page;
        await this.goToPage(page);
    }

    // Bajando por la lista (o al acercarse a "Siguiente") se va pidiendo la
    // pagina que sigue, asi al tocarla ya esta.
    onScroll(event) {
        const el = event.currentTarget;
        if (el.scrollTop > (el.scrollHeight - el.clientHeight) * 0.55) {
            this.prefetchNext();
        }
    }

    async prefetchNext() {
        if (this.isWaiting || !this.hasNextPage || this.state.took > PREFETCH_MAX_SECONDS) {
            return;
        }
        const filters = {
            ...this.state.appliedFilters,
            offset: Number(this.state.pagination.offset || 0) + this.pageLimit,
        };
        const key = pageKey(filters);
        if (pageCache.has(key) || this.prefetchedKey === key) {
            return;
        }
        this.prefetchedKey = key;
        try {
            const query = await this.orm.silent.call(
                "lqa.mercadolibre.catalog.service",
                "start_products_query",
                [filters]
            );
            if (query.state === "done") {
                this.rememberPage(key, query);
            }
        } catch {
            // Era un adelanto: al tocar Siguiente se vuelve a pedir.
        }
    }

    // ------------------------------------------------------------ exportar

    setExportJob(job) {
        // Una exportacion terminada que el usuario ya cerro no vuelve a
        // aparecer como tarjeta (queda en "Mis exportaciones").
        const dismissed = readStorage(EXPORT_DISMISSED_KEY);
        const active = ["queued", "running"].includes(job?.state);
        this.state.exportJob = job && (active || String(job.id) !== dismissed) ? job : null;
        this.scheduleExportPoll();
    }

    get selectedExportColumns() {
        return CSV_COLUMNS.filter((c) => this.state.exportColumns[c.key]).map((c) => c.key);
    }

    get exportIsActive() {
        return ["queued", "running"].includes(this.state.exportJob?.state);
    }

    get exportTotal() {
        return Number(this.state.pagination?.total || 0);
    }

    get maxExportRows() {
        return MAX_EXPORT_ROWS;
    }

    // Antes de arrancar: si el filtro aplicado supera el tope, no tiene
    // sentido encolar algo que va a correr horas y terminar fallando.
    get exportBlocked() {
        return this.exportTotal > MAX_EXPORT_ROWS;
    }

    get exportEstimateLabel() {
        const total = this.exportTotal;
        if (!total) {
            return "";
        }
        return this.durationLabel(Math.ceil(total / 1000) * EXPORT_SECONDS_PER_PAGE);
    }

    get exportEstimateIsLong() {
        return Math.ceil(this.exportTotal / 1000) * EXPORT_SECONDS_PER_PAGE > 30 * 60;
    }

    get exportRowsPerPart() {
        const parts = Math.max(Number(this.state.exportPartCount || 1), 1);
        return Math.ceil(this.exportTotal / parts);
    }

    get exportSizeLabel() {
        const bytes = Number(this.state.exportJob?.sizeBytes || 0);
        if (!bytes) {
            return "";
        }
        const mb = bytes / (1024 * 1024);
        return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(Math.round(bytes / 1024), 1)} KB`;
    }

    // Velocidad real y tiempo restante a partir de lo procesado hasta ahora.
    get exportEta() {
        const job = this.state.exportJob;
        const started = parseServerDate(job?.startedAt);
        const processed = Number(job?.processed || 0);
        const total = Number(job?.matched || 0);
        if (!started || !processed || !total || processed >= total) {
            return null;
        }
        const elapsed = Math.max((this.state.now - started.getTime()) / 1000, 1);
        const perMinute = (processed / elapsed) * 60;
        const remaining = ((total - processed) / processed) * elapsed;
        return { perMinute: Math.round(perMinute), remaining: this.durationLabel(remaining) };
    }

    durationLabel(seconds) {
        if (seconds < 90) {
            return "menos de 2 minutos";
        }
        const minutes = Math.round(seconds / 60);
        if (minutes < 60) {
            return `~${minutes} min`;
        }
        const hours = Math.floor(minutes / 60);
        const rest = minutes % 60;
        return rest ? `~${hours} h ${rest} min` : `~${hours} h`;
    }

    openExportModal() {
        if (this.exportIsActive) {
            this.notification.add("Ya hay una exportación en curso: esperá a que termine o cancelala.", {
                type: "warning",
            });
            return;
        }
        this.state.showExportModal = true;
    }

    closeExportModal() {
        if (!this.state.startingExport) {
            this.state.showExportModal = false;
        }
    }

    toggleExportColumn(key) {
        this.state.exportColumns[key] = !this.state.exportColumns[key];
    }

    get exportColumnGroups() {
        return COLUMN_GROUPS.map((group) => ({
            group,
            columns: CSV_COLUMNS.filter((column) => column.group === group),
        }));
    }

    get exportPresetOptions() {
        return EXPORT_PRESET_OPTIONS;
    }

    get exportPreset() {
        const selected = this.selectedExportColumns;
        if (selected.length === CSV_COLUMNS.length) {
            return "all";
        }
        for (const [id, keys] of Object.entries(EXPORT_PRESETS)) {
            if (keys.length === selected.length && keys.every((key) => selected.includes(key))) {
                return id;
            }
        }
        return "custom";
    }

    selectExportColumns(mode) {
        for (const column of CSV_COLUMNS) {
            this.state.exportColumns[column.key] =
                mode === "all" || Boolean(EXPORT_PRESETS[mode]?.includes(column.key));
        }
    }

    toggleExportGroup(group) {
        const columns = CSV_COLUMNS.filter((column) => column.group === group);
        const select = !columns.every((column) => this.state.exportColumns[column.key]);
        for (const column of columns) {
            this.state.exportColumns[column.key] = select;
        }
    }

    isGroupSelected(group) {
        return CSV_COLUMNS.filter((column) => column.group === group).every(
            (column) => this.state.exportColumns[column.key]
        );
    }

    setExportParts(count) {
        const value = Math.min(Math.max(Math.round(Number(count) || 1), 1), MAX_EXPORT_PARTS);
        this.state.exportPartCount = String(value);
    }

    onExportPartsInput(event) {
        this.setExportParts(event.target.value);
    }

    // Opciones por tamaño de archivo: mas facil de pensar que "en cuantos".
    get exportPartSuggestions() {
        const total = this.exportTotal;
        return [10000, 25000, 50000, 100000]
            .map((rows) => ({ rows, parts: Math.ceil(total / rows) }))
            .filter((item) => item.parts > 1 && item.parts <= MAX_EXPORT_PARTS);
    }

    // El primer archivo sale cuando se exportaron sus filas, no al final.
    get exportFirstPartLabel() {
        const parts = Math.max(Number(this.state.exportPartCount || 1), 1);
        if (parts <= 1 || !this.exportTotal) {
            return "";
        }
        return this.durationLabel((Math.ceil(this.exportRowsPerPart / 1000) * EXPORT_SECONDS_PER_PAGE));
    }

    get exportPartsList() {
        const job = this.state.exportJob;
        if (!job) {
            return [];
        }
        const ready = new Map((job.parts || []).map((part) => [part.number, part]));
        return Array.from({ length: job.partCount || 1 }, (_, index) => {
            const number = index + 1;
            return ready.get(number) || { number, pending: true };
        });
    }

    partSizeLabel(part) {
        const bytes = Number(part?.sizeBytes || 0);
        if (!bytes) {
            return "";
        }
        const mb = bytes / (1024 * 1024);
        return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(Math.round(bytes / 1024), 1)} KB`;
    }

    get exportPartOptions() {
        return [1, 2, 5, 10, 20];
    }

    get maxExportParts() {
        return MAX_EXPORT_PARTS;
    }

    get exportJobChips() {
        return this.chipsFor(this.state.exportJob?.filters);
    }

    // En que esta la exportacion, en palabras.
    get exportStage() {
        const job = this.state.exportJob;
        if (!job) {
            return "";
        }
        if (job.state === "queued" && !job.processed) {
            return "En cola, arranca en segundos…";
        }
        if (!job.matched) {
            return "Contando los productos del filtro…";
        }
        if (job.processed >= job.matched) {
            return "Armando el Excel…";
        }
        return `Bajando productos: ${this.formatNumber(job.processed)} de ${this.formatNumber(job.matched)}`;
    }

    async openExportHistory() {
        this.state.showExportHistory = true;
        await this.loadExportHistory();
    }

    closeExportHistory() {
        this.state.showExportHistory = false;
    }

    async loadExportHistory() {
        this.state.exportHistoryLoading = true;
        try {
            this.state.exportHistory = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "get_recent_catalog_exports",
                [10]
            );
        } catch (error) {
            this.notification.add(
                error?.data?.message || "No se pudieron cargar las exportaciones.",
                { type: "danger" }
            );
        } finally {
            this.state.exportHistoryLoading = false;
        }
    }

    exportStateLabel(job) {
        return (
            {
                queued: "En cola",
                running: "Exportando",
                done: job?.expired ? "Vencida" : "Lista",
                failed: "Falló",
                cancelled: "Cancelada",
            }[job?.state] || job?.state
        );
    }

    exportStateTone(job) {
        if (job?.state === "done") {
            return job.expired ? "is-closed" : "is-active";
        }
        if (job?.state === "failed") {
            return "is-failed";
        }
        if (job?.state === "cancelled") {
            return "is-closed";
        }
        return "is-other";
    }

    formatDateTime(value) {
        const date = parseServerDate(value);
        if (!date) {
            return "—";
        }
        return new Intl.DateTimeFormat("es-AR", {
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
        }).format(date);
    }

    expiresLabel(job) {
        const date = parseServerDate(job?.expiresAt);
        if (!date) {
            return "";
        }
        const days = Math.ceil((date.getTime() - Date.now()) / 86400000);
        if (days <= 0) {
            return "vence hoy";
        }
        return days === 1 ? "vence mañana" : `vence en ${days} días`;
    }

    async startExport() {
        if (!this.selectedExportColumns.length) {
            this.notification.add("Elegí al menos una columna.", { type: "warning" });
            return;
        }
        if (this.exportBlocked) {
            return;
        }
        this.state.startingExport = true;
        try {
            this.state.exportJob = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "start_catalog_export",
                [
                    { ...this.state.appliedFilters },
                    this.selectedExportColumns,
                    Number(this.state.exportPartCount || 1),
                ]
            );
            this.state.showExportModal = false;
            this.scheduleExportPoll();
            this.notification.add("Exportación iniciada. Podés seguir usando el panel.", {
                type: "success",
            });
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo iniciar la exportación.", {
                type: "danger",
            });
        } finally {
            this.state.startingExport = false;
        }
    }

    scheduleExportPoll() {
        if (this.exportTimer) {
            clearTimeout(this.exportTimer);
        }
        if (!this.exportIsActive) {
            return;
        }
        this.exportTimer = setTimeout(() => this.refreshExport(), 4000);
    }

    async refreshExport() {
        const current = this.state.exportJob;
        if (!current?.id) {
            return;
        }
        try {
            const updated = await this.orm.silent.call(
                "lqa.mercadolibre.catalog.service",
                "get_catalog_export",
                [current.id]
            );
            const before = (current.parts || []).length;
            this.state.exportJob = updated;
            const newParts = (updated.parts || []).length;
            if (updated.state !== "done" && newParts > before) {
                this.notification.add(
                    `Parte ${newParts} de ${updated.partCount} lista para descargar.`,
                    { type: "success" }
                );
            }
            if (updated.state === "done") {
                this.notification.add("El Excel está listo para descargar.", { type: "success" });
            } else if (updated.state === "failed") {
                this.notification.add(updated.error || "La exportación falló.", { type: "danger" });
            }
        } catch {
            // El proximo ciclo vuelve a consultar.
        }
        this.scheduleExportPoll();
    }

    async cancelExport() {
        const current = this.state.exportJob;
        if (!current?.id || this.state.cancellingExport) {
            return;
        }
        this.state.cancellingExport = true;
        try {
            this.state.exportJob = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "cancel_catalog_export",
                [current.id]
            );
            this.notification.add("Exportación cancelada.", { type: "info" });
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo cancelar.", { type: "danger" });
        } finally {
            this.state.cancellingExport = false;
        }
    }

    dismissExport() {
        if (this.state.exportJob?.id) {
            writeStorage(EXPORT_DISMISSED_KEY, String(this.state.exportJob.id));
        }
        this.state.exportJob = null;
    }

    // ------------------------------------------------------------ carpetas

    async loadFolders() {
        this.state.foldersLoading = true;
        try {
            this.setFolders(
                await this.orm.call("lqa.mercadolibre.catalog.service", "get_selection_folders", [])
            );
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudieron cargar las carpetas.", {
                type: "danger",
            });
        } finally {
            this.state.foldersLoading = false;
        }
    }

    setFolders(folders) {
        this.state.folders = folders;
        if (!this.state.selectedFolderId && folders.length) {
            this.state.selectedFolderId = String(folders[0].id);
        }
    }

    setSelectionJob(job) {
        if (job) {
            this.state.selectionJob = job;
            this.state.selectedFolderId = String(job.folderId || "");
            this.updateSelectionFolderProgress(job);
            this.scheduleSelectionJobPolling();
        }
    }

    async createFolder() {
        const name = String(this.state.newFolderName || "").trim();
        if (!name || this.state.creatingFolder) {
            return;
        }
        this.state.creatingFolder = true;
        try {
            const folder = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "create_selection_folder",
                [name]
            );
            this.state.newFolderName = "";
            this.state.selectedFolderId = String(folder.id);
            await this.loadFolders();
            this.notification.add(`Carpeta "${name}" creada.`, { type: "success" });
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo crear la carpeta.", {
                type: "danger",
            });
        } finally {
            this.state.creatingFolder = false;
        }
    }

    isFolderSelected(folder) {
        return String(folder.id) === String(this.state.selectedFolderId);
    }

    get selectedFolderName() {
        return this.selectedFolder?.name || "la carpeta";
    }

    selectFolder(folderId) {
        this.state.selectedFolderId = String(folderId || "");
    }

    openSelections() {
        this.action.doAction("lqa_admin_panel.action_lqa_mercadolibre_selections", {
            additionalContext: { lqa_selection_folder_id: this.state.selectedFolderId },
        });
    }

    async saveSelectionToFolder() {
        if (!this.selectedCount || !this.state.selectedFolderId || this.state.savingSelection) {
            return;
        }
        this.state.savingSelection = true;
        try {
            const result = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "save_products_to_folder",
                [Number(this.state.selectedFolderId), this.selectedProductsList]
            );
            await this.loadFolders();
            this.clearSelection();
            this.notification.add(
                `Guardado en "${this.selectedFolder?.name || "la carpeta"}": ${this.formatNumber(result.added)} nuevos y ${this.formatNumber(result.updated)} actualizados.`,
                { type: "success" }
            );
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo guardar la selección.", {
                type: "danger",
            });
        } finally {
            this.state.savingSelection = false;
        }
    }

    get filterExceedsFolderLimit() {
        return Number(this.state.pagination.total || 0) > MAX_FOLDER_PRODUCTS;
    }

    get maxFolderProducts() {
        return MAX_FOLDER_PRODUCTS;
    }

    openSaveFiltered() {
        if (!this.state.pagination.total || this.filterExceedsFolderLimit) {
            return;
        }
        this.state.confirmSaveFiltered = true;
    }

    closeSaveFiltered() {
        if (!this.state.savingFilteredSelection) {
            this.state.confirmSaveFiltered = false;
        }
    }

    async saveFilteredSelectionToFolder() {
        if (this.state.savingFilteredSelection || !this.state.selectedFolderId) {
            return;
        }
        this.state.savingFilteredSelection = true;
        try {
            const job = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "save_filtered_products_to_folder",
                [Number(this.state.selectedFolderId), { ...this.state.appliedFilters }]
            );
            this.state.selectionJob = job;
            this.state.confirmSaveFiltered = false;
            this.updateSelectionFolderProgress(job);
            this.notification.add("El guardado arrancó y sigue en segundo plano.", { type: "info" });
            this.scheduleSelectionJobPolling();
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo guardar todo el filtro.", {
                type: "danger",
            });
        } finally {
            this.state.savingFilteredSelection = false;
        }
    }

    scheduleSelectionJobPolling() {
        if (this.selectionJobTimer) {
            clearTimeout(this.selectionJobTimer);
        }
        if (!this.isSelectionJobRunning) {
            return;
        }
        this.selectionJobTimer = setTimeout(() => this.pollSelectionJob(), 2500);
    }

    async pollSelectionJob() {
        const jobId = this.state.selectionJob?.id;
        if (!jobId) {
            return;
        }
        try {
            const job = await this.orm.silent.call(
                "lqa.mercadolibre.catalog.service",
                "get_selection_job",
                [jobId]
            );
            this.state.selectionJob = job;
            this.updateSelectionFolderProgress(job);
            if (job.state === "done") {
                await this.loadFolders();
                this.notification.add(
                    `Filtro guardado: ${this.formatNumber(job.added)} nuevos y ${this.formatNumber(job.updated)} actualizados.`,
                    { type: "success" }
                );
            } else if (job.state === "failed") {
                this.notification.add(job.error || "El guardado masivo falló.", { type: "danger" });
            }
        } catch (error) {
            this.notification.add(
                error?.data?.message || "No se pudo consultar el progreso del guardado.",
                { type: "danger" }
            );
        } finally {
            this.scheduleSelectionJobPolling();
        }
    }

    async retrySelectionJob() {
        const jobId = this.state.selectionJob?.id;
        if (!jobId || this.state.selectionJob?.state !== "failed" || this.state.retryingSelection) {
            return;
        }
        this.state.retryingSelection = true;
        try {
            this.state.selectionJob = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "retry_selection_job",
                [jobId]
            );
            this.updateSelectionFolderProgress(this.state.selectionJob);
            this.notification.add("Se retoma desde el último lote guardado.", { type: "info" });
            this.scheduleSelectionJobPolling();
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo reintentar el guardado.", {
                type: "danger",
            });
        } finally {
            this.state.retryingSelection = false;
        }
    }

    dismissSelectionJob() {
        this.state.selectionJob = null;
    }

    updateSelectionFolderProgress(job) {
        const folderId = String(job?.folderId || "");
        const folderCount = Number(job?.folderCount);
        if (!folderId || !Number.isFinite(folderCount)) {
            return;
        }
        this.state.folders = this.state.folders.map((folder) =>
            String(folder.id) === folderId ? { ...folder, productCount: folderCount } : folder
        );
    }

    get selectedFolder() {
        return this.state.folders.find(
            (folder) => String(folder.id) === String(this.state.selectedFolderId)
        );
    }

    get isSelectionJobRunning() {
        return ["queued", "running"].includes(this.state.selectionJob?.state);
    }

    get selectionJobProgress() {
        const processed = Number(this.state.selectionJob?.processed || 0);
        const matched = Number(this.state.selectionJob?.matched || 0);
        if (!matched) {
            return 0;
        }
        return Math.min(Math.round((processed / matched) * 100), 100);
    }

    // ------------------------------------------------------------ seleccion

    get selectedCount() {
        return Object.keys(this.state.selectedIds).length;
    }

    get selectedProductsList() {
        return Object.values(this.state.selectedIds || {});
    }

    get selectedMlaIds() {
        return this.selectedProductsList
            .map((product) => product.item_id || product.itemId)
            .filter(Boolean);
    }

    get allPageSelected() {
        return (
            this.state.products.length > 0 &&
            this.state.products.every((product) => this.isSelected(this.productKey(product)))
        );
    }

    isSelected(itemId) {
        return Boolean(itemId && this.state.selectedIds[itemId]);
    }

    toggleProduct(product, event) {
        const itemId = this.productKey(product);
        if (!itemId) {
            return;
        }
        const selectedIds = { ...this.state.selectedIds };
        // Con Shift se marca todo lo que hay entre el anterior y este.
        const position = (key) => this.state.products.findIndex((item) => this.productKey(item) === key);
        const from = event?.shiftKey && this.lastToggled ? position(this.lastToggled) : -1;
        const to = position(itemId);
        this.lastToggled = itemId;
        if (from >= 0 && to >= 0 && from !== to) {
            window.getSelection?.()?.removeAllRanges();
            for (const item of this.state.products.slice(Math.min(from, to), Math.max(from, to) + 1)) {
                selectedIds[this.productKey(item)] = item;
            }
            this.state.selectedIds = selectedIds;
            return;
        }
        if (selectedIds[itemId]) {
            delete selectedIds[itemId];
        } else {
            selectedIds[itemId] = product;
        }
        this.state.selectedIds = selectedIds;
    }

    togglePage() {
        const selectedIds = { ...this.state.selectedIds };
        const select = !this.allPageSelected;
        for (const product of this.state.products) {
            const itemId = this.productKey(product);
            if (!itemId) {
                continue;
            }
            if (select) {
                selectedIds[itemId] = product;
            } else {
                delete selectedIds[itemId];
            }
        }
        this.state.selectedIds = selectedIds;
    }

    clearSelection() {
        this.state.selectedIds = {};
    }

    // Primeros elegidos, para revisar antes de eliminar.
    get selectedPreview() {
        return this.selectedProductsList.slice(0, 6);
    }

    async copySelected(field, label) {
        const values = [...new Set(this.selectedProductsList.map((product) => product[field]).filter(Boolean))];
        if (!values.length) {
            this.notification.add(`La selección no tiene ${label}.`, { type: "warning" });
            return;
        }
        try {
            await navigator.clipboard.writeText(values.join("\n"));
            this.notification.add(`${this.formatNumber(values.length)} ${label} copiados.`, { type: "success" });
        } catch {
            this.notification.add("No se pudo copiar al portapapeles.", { type: "warning" });
        }
    }

    openPricing(ids) {
        this.action.doAction("lqa_admin_panel.action_lqa_mercadolibre_pricing", {
            additionalContext: { lqa_pricing_mlas: ids.join("\n") },
        });
    }

    // ------------------------------------------------------------ detalle

    get detailKey() {
        return this.productKey(this.state.detailProduct);
    }

    get detailIndex() {
        return this.state.products.findIndex((product) => this.productKey(product) === this.detailKey);
    }

    openDetailPanel(product) {
        this.state.detailProduct = product;
        this.state.visitsHover = null;
        const known = this.extraCache.get(product.item_id);
        this.state.detailExtra = known || null;
        this.state.detailExtraLoading = !known;
        clearTimeout(this.extraTimer);
        if (!known) {
            // Pasando rapido con las flechas no se pide lo de cada uno.
            this.extraTimer = setTimeout(() => this.loadDetailExtra(product), 180);
        }
    }

    closeDetailPanel() {
        clearTimeout(this.extraTimer);
        this.state.detailProduct = null;
    }

    stepDetail(step) {
        const product = this.state.products[this.detailIndex + step];
        if (this.detailIndex >= 0 && product) {
            this.openDetailPanel(product);
        }
    }

    async loadDetailExtra(product) {
        let extra = null;
        try {
            extra = await this.orm.silent.call("lqa.mercadolibre.catalog.service", "get_product_extra", [
                product.item_id,
                product.sku || "",
                String(product.seller_id || ""),
            ]);
            this.extraCache.set(product.item_id, markRaw(extra));
        } catch {
            extra = { configured: false };
        }
        if (this.state.detailProduct && this.detailKey === this.productKey(product)) {
            this.state.detailExtra = markRaw(extra);
            this.state.detailExtraLoading = false;
        }
    }

    // Como esta ahora la publicacion, y si difiere de lo que dice la lista.
    get liveInfo() {
        const live = this.state.detailExtra?.live;
        const product = this.state.detailProduct;
        if (!live || !product) {
            return null;
        }
        const price = live.price !== null && Math.round(live.price) !== Math.round(Number(product.price));
        const status = Boolean(live.status) && live.status !== product.status;
        return { ...live, changed: price || status, priceChanged: price, statusChanged: status };
    }

    get visitsChart() {
        const points = this.state.detailExtra?.visits || [];
        if (points.length < 2) {
            return null;
        }
        const width = 480;
        const height = 96;
        const times = points.map((point) => new Date(point.at).getTime());
        const span = times[times.length - 1] - times[0] || 1;
        const max = Math.max(...points.map((point) => point.visits), 1);
        const dots = points.map((point, index) => ({
            x: ((times[index] - times[0]) / span) * width,
            y: height - 6 - (point.visits / max) * (height - 16),
            visits: point.visits,
            at: point.at,
        }));
        const line = dots.map((dot, index) => `${index ? "L" : "M"}${dot.x.toFixed(1)} ${dot.y.toFixed(1)}`).join("");
        return {
            width,
            height,
            dots,
            line,
            area: `${line}L${width} ${height}L0 ${height}Z`,
            from: points[0].at,
            to: points[points.length - 1].at,
            last: points[points.length - 1].visits,
        };
    }

    onVisitsMove(event) {
        const chart = this.visitsChart;
        const box = event.currentTarget.getBoundingClientRect();
        if (!chart || !box.width) {
            return;
        }
        const x = ((event.clientX - box.left) / box.width) * chart.width;
        let nearest = 0;
        chart.dots.forEach((dot, index) => {
            if (Math.abs(dot.x - x) < Math.abs(chart.dots[nearest].x - x)) {
                nearest = index;
            }
        });
        this.state.visitsHover = nearest;
    }

    onVisitsLeave() {
        this.state.visitsHover = null;
    }

    get visitsPoint() {
        const chart = this.visitsChart;
        return chart && this.state.visitsHover !== null ? chart.dots[this.state.visitsHover] : null;
    }

    siblingUrl(sibling) {
        return `https://articulo.mercadolibre.com.ar/MLA-${String(sibling.itemId).replace(/\D/g, "")}-_JM`;
    }

    async copyText(value, label) {
        if (!value) {
            return;
        }
        try {
            await navigator.clipboard.writeText(String(value));
            this.notification.add(`${label} copiado: ${value}`, { type: "success" });
        } catch {
            this.notification.add("No se pudo copiar al portapapeles.", { type: "warning" });
        }
    }

    // Todo lo que trae Catalog Sync de una publicacion, agrupado y legible.
    productDetails(product) {
        const money = (value) =>
            value === null || value === undefined || value === "" ? "—" : this.formatCurrency(value, product.currency_id);
        const number = (value) => (value === null || value === undefined || value === "" ? "—" : this.formatNumber(value));
        const dateTime = (value) => this.formatDateTimeLong(value);
        const listing = VALUE_LABELS.listingTypeId[product.listing_type_id] || product.listing_type_id || "—";
        const condition = VALUE_LABELS.condition[product.condition] || product.condition || "—";
        return [
            {
                title: "Publicación",
                icon: "fa-tag",
                rows: [
                    { label: "MLA", value: product.item_id || "—", copy: product.item_id, mono: true },
                    { label: "SKU", value: product.sku || "—", copy: product.sku, mono: true },
                    { label: "Marca", value: product.brand || "—" },
                    { label: "Categoría", value: product.category_id || "—", copy: product.category_id, mono: true },
                    { label: "Dominio", value: product.domain_id || "—", mono: true },
                    { label: "Tipo", value: listing },
                    { label: "Condición", value: condition },
                    { label: "Vendedor", value: product.seller_id || "—", mono: true },
                ],
            },
            {
                title: "Precio y stock",
                icon: "fa-usd",
                rows: [
                    { label: "Precio", value: money(product.price), strong: true },
                    { label: "Precio promedio vendido", value: money(product.avg_unit_price) },
                    { label: "Moneda", value: product.currency_id || "—" },
                    { label: "Stock", value: number(product.stock), danger: this.isOut(product) },
                    { label: "Disponible", value: number(product.available_quantity), danger: this.isOut(product) },
                    { label: "Ventas de catálogo", value: number(product.catalog_sold_quantity) },
                ],
            },
            {
                title: "Rendimiento",
                icon: "fa-line-chart",
                rows: [
                    { label: "Facturación", value: money(product.revenue), strong: true },
                    { label: "Órdenes", value: number(product.orders_count) },
                    { label: "Unidades vendidas", value: number(product.units_sold) },
                    { label: "Ticket promedio", value: money(product.avg_ticket) },
                    { label: "Visitas", value: number(product.total_visits) },
                    { label: "Conversión de órdenes", value: this.formatPercent(product.order_conversion_rate) },
                    { label: "Conversión de unidades", value: this.formatPercent(product.unit_conversion_rate) },
                ],
            },
            {
                title: "Fechas",
                icon: "fa-calendar",
                rows: [
                    { label: "Publicada", value: dateTime(product.date_created) },
                    { label: "Última actualización", value: dateTime(product.last_updated) },
                    { label: "Primera venta", value: dateTime(product.first_order_date) },
                    { label: "Última venta", value: dateTime(product.last_order_date) },
                    {
                        label: "Días hasta la 1ª venta",
                        value: product.days_to_first_order === null || product.days_to_first_order === undefined
                            ? "Sin ventas"
                            : `${this.formatNumber(product.days_to_first_order)} días`,
                    },
                    { label: "Visitas medidas", value: dateTime(product.visits_captured_at) },
                    { label: "Sincronizado", value: dateTime(product.last_synced_at) },
                ],
            },
        ];
    }

    formatDateTimeLong(value) {
        if (!value) {
            return "—";
        }
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return String(value);
        }
        return new Intl.DateTimeFormat("es-AR", {
            day: "2-digit",
            month: "2-digit",
            year: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        }).format(date);
    }

    // ------------------------------------------------------------ eliminar

    openDeleteConfirmation() {
        if (!this.selectedMlaIds.length) {
            this.notification.add("La selección no tiene IDs MLA válidos.", { type: "warning" });
            return;
        }
        this.state.deleteReason = "";
        this.state.showDeleteConfirmation = true;
    }

    closeDeleteConfirmation() {
        if (!this.state.deleting) {
            this.state.showDeleteConfirmation = false;
        }
    }

    async confirmSelectedDeletion() {
        if (!this.state.deleteReason.trim() || this.state.deleting) {
            return;
        }
        this.state.deleting = true;
        try {
            const result = await this.orm.call(
                "lqa.mercadolibre.deletion.service",
                "delete_products",
                [this.selectedMlaIds, this.state.appKey, this.state.deleteReason.trim()]
            );
            this.notification.add(result.message, { type: result.ok ? "success" : "danger" });
            this.state.showDeleteConfirmation = false;
            if (result.deleted_count) {
                this.clearSelection();
                pageCache.clear();
                await this.loadProducts({ force: true });
            }
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo ejecutar la eliminación.", {
                type: "danger",
            });
        } finally {
            this.state.deleting = false;
        }
    }
}

registry
    .category("actions")
    .add("lqa_admin_panel.mercadolibre_catalog", LqaMercadolibreCatalog);
