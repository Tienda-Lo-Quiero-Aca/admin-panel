/** @odoo-module **/

import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const ADVANCED_TEMPLATE = `mla,sku,tipo_publicacion,precio,categoria,meliContributionPercentage
MLA2228742950,B0F47N62NN,gold_special,731399,MLA31040,2.4`;
const MAX_DIRECT_CSV_BYTES = 10 * 1024 * 1024;
const LINE_LIMIT = 100;
// Mientras algo se procesa se consulta seguido; si no, cada tanto.
const FAST_POLL_MS = 3000;
const SLOW_POLL_MS = 20000;

// Mismas reglas que _parse_mla_text en el servidor (el servidor manda).
const MLA_PATTERN = /MLA[-_ ]?(\d{6,})/gi;
const BARE_ID_PATTERN = /^(\d{8,})\b(.*)$/;
const PRICE_PATTERN = /^[\s,;|]+\$?\s*(\d[\d.,]*)\s*$/;

function parsePrice(raw) {
    let value = String(raw || "").trim().replace(/[.,]+$/, "");
    if (!value) {
        return null;
    }
    if (value.includes(".") && value.includes(",")) {
        value = value.replace(/\./g, "").replace(",", ".");
    } else if (value.includes(",")) {
        const tail = value.slice(value.lastIndexOf(",") + 1);
        value = tail.length <= 2
            ? `${value.slice(0, value.lastIndexOf(",")).replace(/,/g, "")}.${tail}`
            : value.replace(/,/g, "");
    } else if ((value.match(/\./g) || []).length > 1 || (value.includes(".") && value.slice(value.lastIndexOf(".") + 1).length === 3)) {
        value = value.replace(/\./g, "");
    }
    const price = Number(value);
    return Number.isFinite(price) && price > 0 ? price : null;
}

function parseMlaText(text) {
    const entries = new Map();
    const ignored = [];
    for (const raw of String(text || "").split(/\r?\n/)) {
        const line = raw.trim();
        if (!line) {
            continue;
        }
        const matches = [...line.matchAll(MLA_PATTERN)];
        if (matches.length > 1) {
            for (const match of matches) {
                const mla = `MLA${match[1]}`;
                if (!entries.has(mla)) {
                    entries.set(mla, null);
                }
            }
            continue;
        }
        let mla;
        let rest;
        if (matches.length) {
            mla = `MLA${matches[0][1]}`;
            rest = line.slice(matches[0].index + matches[0][0].length);
        } else {
            const bare = line.match(BARE_ID_PATTERN);
            if (!bare) {
                ignored.push(line.slice(0, 80));
                continue;
            }
            mla = `MLA${bare[1]}`;
            rest = bare[2];
        }
        const number = rest.match(PRICE_PATTERN);
        const price = number ? parsePrice(number[1]) : null;
        if (price || !entries.has(mla)) {
            entries.set(mla, price);
        }
    }
    return { entries, ignored };
}

const LISTING_LABELS = { gold_special: "Clásica", gold_pro: "Premium", free: "Gratuita" };

const TABS = [
    { id: "mla", label: "Por MLA", icon: "fa-keyboard-o" },
    { id: "csv", label: "Archivo CSV", icon: "fa-file-text-o" },
    { id: "folder", label: "Carpeta de Selecciones", icon: "fa-folder-o" },
    { id: "advanced", label: "Avanzado", icon: "fa-code" },
];

// Orden y textos de las franjas del resultado (de mejor a peor).
const HEALTH = [
    { id: "healthy", label: "Margen sano", hint: "Ganan y el margen llega al objetivo." },
    { id: "thin", label: "Margen bajo", hint: "Ganan, pero por debajo del margen objetivo." },
    { id: "loss", label: "Con pérdida", hint: "Con este precio pierden plata." },
    { id: "unresolved", label: "No calculadas", hint: "A price-api le faltó un dato para calcularlas." },
    { id: "nocost", label: "Sin costo", hint: "La API de pricing no tiene el costo del SKU." },
    { id: "failed", label: "Errores", hint: "No se pudieron mandar a calcular." },
    { id: "pending", label: "Pendientes", hint: "Todavía en cola." },
];
// Hasta este margen (%) la barrita de margen se llena.
// Motivos de price-api (unresolvedReasons). Uno nuevo se muestra con su codigo.
const UNRESOLVED_REASONS = {
    product_not_found: "SKU que no está en madre",
    category_taxes_not_found: "Categoría sin impuestos en madre",
    commission_unavailable: "Sin comisión de MercadoLibre",
    category_not_found: "SKU sin categoría de MercadoLibre",
    unknown: "Sin motivo informado",
};

const GAUGE_FULL_MARGIN = 40;

export class LqaMercadolibrePricing extends Component {
    static template = "lqa_admin_panel.MercadolibrePricing";

    setup() {
        this.notification = useService("notification");
        this.orm = useService("orm");
        // Selecciones abre esta vista con una carpeta ya elegida.
        const contextFolderId = String(this.props.action?.context?.lqa_pricing_folder_id || "");
        this.state = useState({
            tab: contextFolderId ? "folder" : "mla",
            // Por MLA
            // El Catalogo abre esta vista con los MLA que se eligieron alla.
            mlaText: String(this.props.action?.context?.lqa_pricing_mlas || ""),
            mlaName: "",
            mlaContribution: "",
            creatingMla: false,
            // CSV
            csvName: "",
            csvContent: "",
            creatingCsv: false,
            // Avanzado
            manualText: ADVANCED_TEMPLATE,
            creatingManual: false,
            // Carpeta
            selectionFolders: [],
            selectedFolderId: contextFolderId,
            folderImport: null,
            startingFolderImport: false,
            generatingFolderExcel: false,
            retryingFolderImport: false,
            // Procesos
            jobs: [],
            loadingJobs: true,
            selectedJobId: "",
            selectedJob: null,
            loadingJob: false,
            downloadingJobId: "",
            retryingJobId: "",
            // Detalle
            resultFilter: "all",
            search: "",
            sort: "",
            lineOffset: 0,
            expandedLineId: 0,
            jobSearch: "",
            dragging: false,
            copyMenu: false,
            copying: false,
            // Simulador de la fila abierta
            simPrice: "",
            simResult: null,
            simulating: false,
            // Variables del calculo de price-api
            variables: null,
            variablesError: "",
            variablesFetchedAt: "",
            variablesOpen: false,
            loadingVariables: false,
        });

        // El menu de Copiar se cierra al tocar afuera.
        this.onDocumentClick = (event) => {
            if (this.state.copyMenu && !event.target.closest?.(".o_lqa_prc__menuwrap")) {
                this.state.copyMenu = false;
            }
        };
        document.addEventListener("click", this.onDocumentClick, true);

        onWillStart(() => {
            this.lqaInitialLoad = (async () => {
                await Promise.all([
                    this.loadJobs(),
                    this.loadSelectionFolders(),
                    this.loadFolderImport(false),
                ]);
                this.loadVariables();
                this.schedulePoll();
            })();
        });

        onWillUnmount(() => {
            clearTimeout(this.pollTimer);
            clearTimeout(this.searchTimer);
            document.removeEventListener("click", this.onDocumentClick, true);
        });
    }

    // ------------------------------------------------------------ motivos

    reasonLabel(code) {
        return UNRESOLVED_REASONS[code] || `Otro dato (${code})`;
    }

    unresolvedReasonRows(summary) {
        const reasons = summary?.unresolvedReasons || {};
        return Object.entries(reasons)
            .filter(([, count]) => count)
            .map(([code, count]) => ({ code, count, label: this.reasonLabel(code) }))
            .sort((a, b) => b.count - a.count);
    }

    // Todas las no calculadas solo por la comision: casi siempre es la
    // conexion de price-api con MercadoLibre, no los productos.
    onlyCommissionMissing(summary) {
        const reasons = summary?.unresolvedReasons || {};
        const total = summary?.counts?.unresolved || 0;
        const codes = Object.keys(reasons).filter((code) => reasons[code]);
        return (
            total > 1 &&
            codes.length === 1 &&
            codes[0] === "commission_unavailable" &&
            reasons.commission_unavailable === total
        );
    }

    // ------------------------------------------------------------ variables

    get variables() {
        return this.state.variables;
    }

    async loadVariables(force = false) {
        this.state.loadingVariables = true;
        try {
            const result = await this.orm.silent.call(
                "lqa.mercadolibre.pricing.service",
                "get_pricing_variables",
                [force]
            );
            if (result?.ok) {
                this.state.variables = result.variables;
                this.state.variablesFetchedAt = result.fetchedAt;
                this.state.variablesError = "";
            } else {
                this.state.variablesError = result?.error || "price-api no respondió.";
            }
        } catch (error) {
            this.state.variablesError = error?.data?.message || "price-api no respondió.";
        } finally {
            this.state.loadingVariables = false;
        }
    }

    toggleVariables() {
        this.state.variablesOpen = !this.state.variablesOpen;
        if (this.state.variablesOpen && !this.state.variables && !this.state.loadingVariables) {
            this.loadVariables(true);
        }
    }

    get variableGroups() {
        const v = this.state.variables;
        if (!v) {
            return [];
        }
        const usd = (value) => this.formatUsd(value);
        const pct = (value) => {
            const number = Number(value);
            return value === null || value === undefined || !Number.isFinite(number)
                ? "—"
                : `${new Intl.NumberFormat("es-AR", { maximumFractionDigits: 3 }).format(number)}%`;
        };
        const dolar = v.dolar || {};
        const pricing = v.pricing || {};
        const costs = v.costs || {};
        const courier = v.courier || {};
        const duties = v.importDuties || {};
        const channels = v.salesChannelCommissionsPercent || {};
        const channelNames = { megatone: "Megatone", fravega: "Frávega", oncity: "OnCity" };
        return [
            {
                title: "Dólar",
                icon: "fa-usd",
                wide: true,
                rows: [
                    { label: "TLQ", value: this.formatCurrency(dolar.tcTlq), hint: `MEP + ${pct(dolar.tlqSurchargePercent)} · producto, depósito e impuestos` },
                    { label: "AMCO", value: this.formatCurrency(dolar.tcAmco), hint: `Oficial + ${pct(dolar.amcoSurchargePercent)} · courier` },
                    { label: "MEP", value: this.formatCurrency(dolar.mep) },
                    { label: "Oficial", value: this.formatCurrency(dolar.official) },
                    {
                        label: "Cotización",
                        value: dolar.stale ? "Vencida" : this.isoRelative(dolar.updatedAt),
                        hint: dolar.expiresAt ? `Se renueva ${this.isoRelative(dolar.expiresAt)} · ${dolar.source || ""}` : dolar.source,
                    },
                ],
            },
            {
                title: "Cálculo",
                icon: "fa-calculator",
                rows: [
                    { label: "Ganancia objetivo", value: pct(pricing.targetOperatingProfitPercent), hint: "La que busca el precio sugerido" },
                    { label: "Impuestos sobre la venta", value: pct(pricing.salesTaxesPercent) },
                    { label: "Utilidad adicional", value: pct(pricing.utilityPercent) },
                    { label: "Descuento máx. en canales", value: pct(pricing.salesChannelMaxDiscountPercent) },
                ],
            },
            {
                title: "Costos fijos",
                icon: "fa-truck",
                rows: [
                    { label: "Envío promedio", value: this.formatCurrency(costs.averageShippingArs) },
                    { label: "Depósito en USA", value: usd(costs.usaWarehouseUsd), hint: "Por producto" },
                    { label: "Peso volumétrico", value: `× ${this.formatDecimal(costs.volumetricWeightMultiplier)}`, hint: "Sobre el peso real" },
                ],
            },
            {
                title: "Courier",
                icon: "fa-plane",
                rows: [
                    { label: "Fijo por envío", value: usd(courier.fixedUsd) },
                    { label: "Por kilo volumétrico", value: usd(courier.usdPerVolumetricKg) },
                    { label: "Del costo del producto", value: pct(courier.productCostPercent) },
                ],
            },
            {
                title: "Importación",
                icon: "fa-globe",
                rows: [
                    { label: "Franquicia", value: usd(duties.exemptionUsd) },
                    { label: "Flete por kilo", value: usd(duties.freightUsdPerKg) },
                    { label: "Recargo sobre el costo", value: pct(duties.productCostSurchargePercent) },
                ],
            },
            {
                title: "Comisión de otros canales",
                icon: "fa-shopping-bag",
                rows: Object.entries(channels).map(([key, value]) => ({
                    label: channelNames[key] || key,
                    value: pct(value),
                })),
            },
        ];
    }

    get tabs() {
        return TABS;
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    onMlaKeydown(event) {
        if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            if (this.mlaPreview.count && !this.state.creatingMla) {
                this.submitMla();
            }
        }
    }

    isSelectedJob(job) {
        return String(job?.id) === String(this.state.selectedJobId);
    }

    isRetrying(job) {
        return String(job?.id) === String(this.state.retryingJobId);
    }

    isDownloading(job) {
        return String(job?.id) === String(this.state.downloadingJobId);
    }

    noop() {}

    // ------------------------------------------------------------ refresco

    get hasActiveWork() {
        return (
            this.state.jobs.some((job) => ["pending", "processing"].includes(job.state)) ||
            ["queued", "running"].includes(this.state.folderImport?.state) ||
            ["queued", "running"].includes(this.state.folderImport?.exportState) ||
            (this.state.folderImport?.pendingJobs || 0) > 0
        );
    }

    schedulePoll() {
        clearTimeout(this.pollTimer);
        this.pollTimer = setTimeout(async () => {
            await Promise.all([this.loadJobs(false), this.loadFolderImport(true)]);
            this.schedulePoll();
        }, this.hasActiveWork ? FAST_POLL_MS : SLOW_POLL_MS);
    }

    // ------------------------------------------------------------ por MLA

    get mlaPreview() {
        const { entries, ignored } = parseMlaText(this.state.mlaText);
        const prices = [...entries.values()].filter(Boolean).length;
        return { count: entries.size, withPrice: prices, ignored };
    }

    async submitMla() {
        const preview = this.mlaPreview;
        if (!preview.count) {
            this.notification.add("Pegá al menos un MLA.", { type: "warning" });
            return;
        }
        this.state.creatingMla = true;
        try {
            const job = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "create_mla_job",
                [
                    this.state.mlaText,
                    this.state.mlaContribution === "" ? null : Number(this.state.mlaContribution),
                    this.state.mlaName,
                ]
            );
            this.state.mlaText = "";
            this.state.mlaName = "";
            let message = `Calculando ${this.formatNumber(job.inputCount)} MLAs. Los datos se completan solos desde Catalog Sync.`;
            if (job.ignoredCount) {
                message += ` Se ignoraron ${job.ignoredCount} líneas sin MLA.`;
            }
            this.notification.add(message, { type: "success" });
            await this.afterJobCreated(job);
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo crear el pricing.", { type: "danger" });
        } finally {
            this.state.creatingMla = false;
        }
    }

    async afterJobCreated(job) {
        this.resetDetailFilters();
        this.state.selectedJobId = String(job.id);
        await this.loadJobs(false);
        await this.loadJob(job.id);
        this.schedulePoll();
    }

    // ------------------------------------------------------------ CSV

    onCsvDragOver() {
        this.state.dragging = true;
    }

    onCsvDragLeave() {
        this.state.dragging = false;
    }

    async onCsvDrop(event) {
        this.state.dragging = false;
        const file = event.dataTransfer?.files?.[0];
        if (file) {
            await this.readCsvFile(file);
        }
    }

    async onCsvSelected(event) {
        const file = event.target.files?.[0];
        if (!file) {
            return;
        }
        event.target.value = "";
        await this.readCsvFile(file);
    }

    async readCsvFile(file) {
        if (file.size > MAX_DIRECT_CSV_BYTES) {
            this.notification.add(
                "El CSV es demasiado grande para la carga directa: usá una carpeta de Selecciones.",
                { type: "warning" }
            );
            return;
        }
        this.state.csvName = file.name;
        this.state.csvContent = await file.text();
    }

    clearCsv() {
        this.state.csvName = "";
        this.state.csvContent = "";
    }

    async submitCsv() {
        if (!this.state.csvContent) {
            return;
        }
        this.state.creatingCsv = true;
        try {
            const job = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "create_job",
                ["csv", this.state.csvContent, this.state.csvName]
            );
            this.clearCsv();
            this.notification.add("Pricing iniciado.", { type: "success" });
            await this.afterJobCreated(job);
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo procesar el CSV.", { type: "danger" });
        } finally {
            this.state.creatingCsv = false;
        }
    }

    // ------------------------------------------------------------ avanzado

    async submitManual() {
        if (!String(this.state.manualText || "").trim()) {
            return;
        }
        this.state.creatingManual = true;
        try {
            const job = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "create_job",
                ["manual", this.state.manualText, ""]
            );
            this.notification.add("Pricing iniciado.", { type: "success" });
            await this.afterJobCreated(job);
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo procesar la carga.", { type: "danger" });
        } finally {
            this.state.creatingManual = false;
        }
    }

    // ------------------------------------------------------------ carpeta

    async loadSelectionFolders() {
        try {
            this.state.selectionFolders = await this.orm.call(
                "lqa.mercadolibre.catalog.service",
                "get_selection_folders",
                []
            );
            if (!this.state.selectedFolderId && this.state.selectionFolders.length) {
                this.state.selectedFolderId = String(this.state.selectionFolders[0].id);
            }
        } catch {
            this.state.selectionFolders = [];
        }
    }

    async loadFolderImport(notify = true) {
        try {
            const importJob = await this.orm.silent.call(
                "lqa.mercadolibre.pricing.service",
                "get_active_folder_import",
                []
            );
            const previous = this.state.folderImport;
            this.state.folderImport = importJob || null;
            if (notify && previous && importJob) {
                if (importJob.pricingState === "done" && previous.pricingState !== "done") {
                    this.notification.add(
                        `Carpeta procesada: ${this.formatNumber(importJob.success)} publicaciones con pricing.`,
                        { type: "success" }
                    );
                }
                if (importJob.exportState === "done" && previous.exportState !== "done") {
                    this.notification.add("El Excel de la carpeta está listo.", { type: "success" });
                }
            }
        } catch {
            // El proximo ciclo vuelve a intentar.
        }
    }

    async startFolderImport() {
        if (!this.state.selectedFolderId) {
            return;
        }
        this.state.startingFolderImport = true;
        try {
            this.state.folderImport = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "start_selection_folder_import",
                [Number(this.state.selectedFolderId)]
            );
            this.notification.add("Procesando la carpeta en segundo plano.", { type: "info" });
            this.schedulePoll();
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo iniciar la carpeta.", { type: "danger" });
        } finally {
            this.state.startingFolderImport = false;
        }
    }

    get isFolderImportRunning() {
        return ["queued", "running"].includes(this.state.folderImport?.state);
    }

    get folderPricingProgress() {
        const total = Number(this.state.folderImport?.jobs || 0);
        const completed = Number(this.state.folderImport?.completedJobs || 0);
        return total ? Math.min(Math.round((completed / total) * 100), 100) : 0;
    }

    async generateFolderExcel() {
        const importJob = this.state.folderImport;
        if (!importJob?.id) {
            return;
        }
        this.state.generatingFolderExcel = true;
        try {
            this.state.folderImport = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "start_folder_import_export",
                [importJob.id]
            );
            this.schedulePoll();
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo generar el Excel.", { type: "danger" });
        } finally {
            this.state.generatingFolderExcel = false;
        }
    }

    async retryFolderImport() {
        const importJob = this.state.folderImport;
        if (!importJob?.id) {
            return;
        }
        this.state.retryingFolderImport = true;
        try {
            this.state.folderImport = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "retry_failed_folder_jobs",
                [importJob.id]
            );
            this.notification.add("Los lotes con error volvieron a la cola.", { type: "success" });
            this.schedulePoll();
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudieron reintentar los errores.", { type: "danger" });
        } finally {
            this.state.retryingFolderImport = false;
        }
    }

    downloadFolderExcel() {
        if (this.state.folderImport?.downloadUrl) {
            window.location.href = this.state.folderImport.downloadUrl;
        }
    }

    // ------------------------------------------------------------ procesos

    async loadJobs(showLoader = true) {
        if (showLoader) {
            this.state.loadingJobs = true;
        }
        try {
            const previous = new Map(this.state.jobs.map((job) => [job.id, job.state]));
            this.state.jobs = await this.orm.silent.call(
                "lqa.mercadolibre.pricing.service",
                "get_jobs",
                [30]
            );
            if (!this.state.selectedJobId && this.state.jobs.length) {
                this.state.selectedJobId = String(this.state.jobs[0].id);
            }
            const selected = this.selectedJobFromList;
            if (!selected) {
                this.state.selectedJob = null;
            } else if (
                !this.state.selectedJob ||
                ["pending", "processing"].includes(selected.state) ||
                previous.get(selected.id) !== selected.state
            ) {
                // Mientras se procesa, el detalle se actualiza solo.
                await this.loadJob(selected.id, false);
            }
        } catch (error) {
            if (showLoader) {
                this.notification.add(error?.data?.message || "No se pudieron cargar los procesos.", { type: "danger" });
            }
        } finally {
            this.state.loadingJobs = false;
        }
    }

    get filteredJobs() {
        const query = this.state.jobSearch.trim().toLowerCase();
        if (!query) {
            return this.state.jobs;
        }
        return this.state.jobs.filter((job) =>
            `${job.name} ${job.id} ${job.userName || ""}`.toLowerCase().includes(query)
        );
    }

    get selectedJobFromList() {
        return this.state.jobs.find((job) => String(job.id) === String(this.state.selectedJobId));
    }

    async selectJob(job) {
        if (String(job.id) === String(this.state.selectedJobId)) {
            return;
        }
        this.state.selectedJobId = String(job.id);
        this.resetDetailFilters();
        await this.loadJob(job.id);
    }

    resetDetailFilters() {
        this.state.resultFilter = "all";
        this.state.search = "";
        this.state.sort = "";
        this.state.lineOffset = 0;
        this.state.expandedLineId = 0;
        this.state.simResult = null;
        this.state.copyMenu = false;
    }

    async loadJob(jobId, showLoader = true) {
        if (!jobId) {
            return;
        }
        if (showLoader) {
            this.state.loadingJob = true;
        }
        try {
            const job = await this.orm.silent.call(
                "lqa.mercadolibre.pricing.service",
                "get_job",
                [
                    Number(jobId),
                    LINE_LIMIT,
                    this.state.lineOffset,
                    this.state.resultFilter,
                    this.state.search,
                    this.state.sort,
                ]
            );
            if (String(jobId) === String(this.state.selectedJobId)) {
                this.state.selectedJob = job;
            }
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo cargar el proceso.", { type: "danger" });
        } finally {
            this.state.loadingJob = false;
        }
    }

    async setResultFilter(filter) {
        this.state.resultFilter = filter;
        this.state.lineOffset = 0;
        await this.loadJob(this.state.selectedJobId);
    }

    async onSortChange(event) {
        this.state.sort = event.target.value;
        this.state.lineOffset = 0;
        await this.loadJob(this.state.selectedJobId);
    }

    onSearchInput(event) {
        this.state.search = event.target.value;
        clearTimeout(this.searchTimer);
        this.searchTimer = setTimeout(() => {
            this.state.lineOffset = 0;
            this.loadJob(this.state.selectedJobId);
        }, 350);
    }

    async previousLines() {
        const pagination = this.state.selectedJob?.linePagination;
        if (pagination?.hasPrevious) {
            this.state.lineOffset = Math.max(pagination.offset - pagination.limit, 0);
            await this.loadJob(this.state.selectedJobId);
        }
    }

    async nextLines() {
        const pagination = this.state.selectedJob?.linePagination;
        if (pagination?.hasNext) {
            this.state.lineOffset = pagination.offset + pagination.limit;
            await this.loadJob(this.state.selectedJobId);
        }
    }

    toggleLine(line) {
        const opening = this.state.expandedLineId !== line.id;
        this.state.expandedLineId = opening ? line.id : 0;
        this.state.simResult = null;
        if (opening) {
            this.state.simPrice = String(Math.round(line.suggestedPrice || line.salePrice || 0) || "");
        }
    }

    onLineKeydown(event, line) {
        if (event.target !== event.currentTarget) {
            return;
        }
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            this.toggleLine(line);
        }
    }

    // ------------------------------------------------------------ resumen

    pricedCount(summary) {
        const counts = summary?.counts || {};
        return (counts.healthy || 0) + (counts.thin || 0) + (counts.loss || 0);
    }

    hasPriced(summary) {
        return this.pricedCount(summary) > 0;
    }

    coverage(summary) {
        const all = summary?.counts?.all || 0;
        return all ? Math.round((this.pricedCount(summary) / all) * 100) : 0;
    }

    healthSegments(summary) {
        const counts = summary?.counts || {};
        return HEALTH.map((segment) => ({ ...segment, count: counts[segment.id] || 0 })).filter(
            (segment) => segment.count
        );
    }

    healthLabel(summary) {
        return this.healthSegments(summary)
            .map((segment) => `${segment.label}: ${this.formatNumber(segment.count)}`)
            .join(", ");
    }

    marginClass(value) {
        if (value === null || value === undefined) {
            return "is-none";
        }
        if (value <= 0) {
            return "is-danger";
        }
        return value >= this.healthyMargin ? "is-ok" : "is-thin";
    }

    get healthyMargin() {
        return this.state.selectedJob?.summary?.healthyMargin || 15;
    }

    retryableCount(job) {
        const unresolved = job?.summary?.counts?.unresolved || 0;
        return (job?.failedCount || 0) + unresolved;
    }

    // ------------------------------------------------------------ filas

    isPriced(line) {
        return line.state === "done" && !line.noCost && !line.unresolved;
    }

    gaugeWidth(margin) {
        const value = Number(margin);
        if (!Number.isFinite(value) || value <= 0) {
            return 6;
        }
        return Math.max(Math.min((value / GAUGE_FULL_MARGIN) * 100, 100), 6);
    }

    priceDelta(line) {
        const sale = Number(line.salePrice);
        const suggested = Number(line.suggestedPrice);
        if (!sale || !suggested) {
            return null;
        }
        const delta = ((suggested - sale) / sale) * 100;
        return Math.abs(delta) < 0.5 ? null : delta;
    }

    deltaTone(line) {
        return this.priceDelta(line) > 0 ? "is-up" : "is-down";
    }

    breakdownScale(breakdown) {
        return Math.max(...breakdown.rows.map((row) => Math.abs(Number(row.value) || 0)), 1);
    }

    fallWidth(value, scale) {
        const number = Math.abs(Number(value) || 0);
        return number ? Math.max((number / scale) * 100, 1.5) : 0;
    }

    // ------------------------------------------------------------ simulador

    canSimulate(line) {
        return Boolean(line.sku && line.categoryId && line.publicationType);
    }

    simPresets(line) {
        const base = Number(line.salePrice) || 0;
        const presets = [];
        if (line.suggestedPrice) {
            presets.push({ label: "Sugerido", price: Math.round(line.suggestedPrice) });
        }
        if (base) {
            presets.push(
                { label: "−5%", price: Math.round(base * 0.95) },
                { label: "+5%", price: Math.round(base * 1.05) },
                { label: "+10%", price: Math.round(base * 1.1) }
            );
        }
        return presets;
    }

    onSimInput(event) {
        this.state.simPrice = event.target.value;
    }

    onSimKeydown(event, line) {
        if (event.key === "Enter") {
            event.preventDefault();
            this.simulate(line);
        }
    }

    async simulate(line, price = null) {
        if (price !== null) {
            this.state.simPrice = String(price);
        }
        const value = Number(this.state.simPrice);
        if (!value || value <= 0 || this.state.simulating) {
            return;
        }
        this.state.simulating = true;
        try {
            this.state.simResult = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "simulate_line",
                [line.id, value]
            );
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo simular el precio.", { type: "danger" });
        } finally {
            this.state.simulating = false;
        }
    }

    // ------------------------------------------------------------ copiar

    toggleCopyMenu() {
        this.state.copyMenu = !this.state.copyMenu;
    }

    async copyRows(kind) {
        this.state.copyMenu = false;
        this.state.copying = true;
        try {
            const rows = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "get_job_rows",
                [Number(this.state.selectedJobId), this.state.resultFilter, this.state.search, this.state.sort]
            );
            if (!rows.length) {
                this.notification.add("No hay filas para copiar.", { type: "warning" });
                return;
            }
            let text;
            let label;
            let count = rows.length;
            if (kind === "mla") {
                text = rows.map((row) => row.mla).join("\n");
                label = "MLAs";
            } else if (kind === "suggested") {
                const priced = rows.filter((row) => row.suggestedPrice);
                text = priced.map((row) => `${row.mla}\t${Math.round(row.suggestedPrice)}`).join("\n");
                label = "MLAs con precio sugerido";
                count = priced.length;
            } else {
                text = ["MLA\tSKU\tPrecio actual\tPrecio sugerido"]
                    .concat(
                        rows.map((row) =>
                            [row.mla, row.sku, Math.round(row.salePrice || 0), row.suggestedPrice ? Math.round(row.suggestedPrice) : ""].join("\t")
                        )
                    )
                    .join("\n");
                label = "Filas";
            }
            if (!count) {
                this.notification.add("Ninguna fila tiene precio sugerido.", { type: "warning" });
                return;
            }
            await navigator.clipboard.writeText(text);
            this.notification.add(`${label} copiados: ${this.formatNumber(count)}.`, { type: "success" });
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo copiar.", { type: "danger" });
        } finally {
            this.state.copying = false;
        }
    }

    get jobProgress() {
        const job = this.state.selectedJob;
        if (!job?.inputCount) {
            return 0;
        }
        return Math.min(Math.round((job.processedCount / job.inputCount) * 100), 100);
    }

    jobListProgress(job) {
        return job.inputCount ? Math.min(Math.round((job.processedCount / job.inputCount) * 100), 100) : 0;
    }

    isJobActive(job) {
        return ["pending", "processing"].includes(job?.state);
    }

    async retryJob(job) {
        this.state.retryingJobId = String(job.id);
        try {
            await this.orm.call("lqa.mercadolibre.pricing.service", "retry_job", [job.id, true]);
            this.notification.add("Se vuelven a calcular las que no salieron.", { type: "info" });
            await this.loadJobs(false);
            this.schedulePoll();
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo reintentar.", { type: "danger" });
        } finally {
            this.state.retryingJobId = "";
        }
    }

    async downloadJobXlsx(job) {
        this.state.downloadingJobId = String(job.id);
        try {
            const result = await this.orm.call(
                "lqa.mercadolibre.pricing.service",
                "download_job_xlsx",
                [job.id]
            );
            const binary = window.atob(result.content || "");
            const bytes = new Uint8Array(binary.length);
            for (let index = 0; index < binary.length; index++) {
                bytes[index] = binary.charCodeAt(index);
            }
            const url = URL.createObjectURL(new Blob([bytes], { type: result.mimetype }));
            const anchor = document.createElement("a");
            anchor.href = url;
            anchor.download = result.filename || "pricing.xlsx";
            document.body.appendChild(anchor);
            anchor.click();
            anchor.remove();
            URL.revokeObjectURL(url);
        } catch (error) {
            this.notification.add(error?.data?.message || "No se pudo descargar el Excel.", { type: "danger" });
        } finally {
            this.state.downloadingJobId = "";
        }
    }

    async copyText(value, label) {
        try {
            await navigator.clipboard.writeText(String(value));
            this.notification.add(`${label} copiado: ${value}`, { type: "success" });
        } catch {
            this.notification.add("No se pudo copiar.", { type: "warning" });
        }
    }

    // ------------------------------------------------------------ formato

    listingLabel(value) {
        return LISTING_LABELS[value] || value || "—";
    }

    sourceLabel(source) {
        return { csv: "CSV", manual: "Avanzado", mla: "MLAs", folder: "Carpeta" }[source] || source;
    }

    stateLabel(state) {
        return (
            {
                pending: "En cola",
                processing: "Procesando",
                preparing: "Preparando",
                running: "Procesando",
                queued: "En cola",
                done: "Listo",
                failed: "Error",
            }[state] || state
        );
    }

    marginTone(line) {
        if (line.state && line.state !== "done") {
            return "";
        }
        if (line.noCost || line.unresolved) {
            return "is-none";
        }
        if (line.operatingProfit <= 0) {
            return "is-loss";
        }
        return line.marginValue >= this.healthyMargin ? "is-good" : "is-thin";
    }

    signedCurrency(value) {
        const number = Number(value) || 0;
        return `${number >= 0 ? "+" : "−"} ${this.formatCurrency(Math.abs(number))}`;
    }

    mlaUrl(mla) {
        const digits = String(mla || "").replace(/\D/g, "");
        return digits ? `https://articulo.mercadolibre.com.ar/MLA-${digits}` : "";
    }

    relativeTime(value) {
        if (!value) {
            return "";
        }
        const date = new Date(`${value.replace(" ", "T")}Z`);
        const minutes = Math.round((Date.now() - date.getTime()) / 60000);
        if (minutes < 1) {
            return "recién";
        }
        if (minutes < 60) {
            return `hace ${minutes} min`;
        }
        const hours = Math.round(minutes / 60);
        if (hours < 24) {
            return `hace ${hours} h`;
        }
        return this.formatDateTime(value);
    }

    formatDateTime(value) {
        if (!value) {
            return "—";
        }
        const date = new Date(`${value.replace(" ", "T")}Z`);
        if (Number.isNaN(date.getTime())) {
            return value;
        }
        return new Intl.DateTimeFormat("es-AR", {
            day: "2-digit",
            month: "2-digit",
            year: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        }).format(date);
    }

    formatCurrency(value) {
        const number = Number(value);
        if (value === null || value === undefined || value === "" || !Number.isFinite(number)) {
            return "—";
        }
        return new Intl.NumberFormat("es-AR", {
            style: "currency",
            currency: "ARS",
            maximumFractionDigits: 0,
        }).format(number);
    }

    formatUsd(value) {
        const number = Number(value);
        if (value === null || value === undefined || value === "" || !Number.isFinite(number)) {
            return "—";
        }
        return `US$ ${new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 }).format(number)}`;
    }

    formatDecimal(value) {
        const number = Number(value);
        return Number.isFinite(number)
            ? new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 }).format(number)
            : "—";
    }

    // Fechas ISO de price-api (UTC), en pasado o futuro.
    isoRelative(value) {
        if (!value) {
            return "—";
        }
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return value;
        }
        const minutes = Math.round((date.getTime() - Date.now()) / 60000);
        const abs = Math.abs(minutes);
        const unit = abs < 60 ? `${abs} min` : `${Math.round(abs / 60)} h`;
        if (abs < 1) {
            return "recién";
        }
        return minutes > 0 ? `en ${unit}` : `hace ${unit}`;
    }

    formatNumber(value) {
        const number = Number(value);
        return Number.isFinite(number) ? new Intl.NumberFormat("es-AR").format(number) : "0";
    }

    formatPercent(value) {
        const number = Number(value);
        if (value === null || value === undefined || !Number.isFinite(number)) {
            return "—";
        }
        return `${new Intl.NumberFormat("es-AR", { maximumFractionDigits: 1 }).format(number)}%`;
    }

    breakdownValue(row) {
        return row.kind === "cost" ? `− ${this.formatCurrency(row.value)}` : this.formatCurrency(row.value);
    }
}

registry.category("actions").add("lqa_admin_panel.mercadolibre_pricing", LqaMercadolibrePricing);
