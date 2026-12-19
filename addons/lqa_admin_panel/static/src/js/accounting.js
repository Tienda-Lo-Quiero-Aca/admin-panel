/** @odoo-module **/

import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const emptyXubio = () => ({
    items: [],
    pagination: {
        total: 0,
        count: 0,
        limit: 50,
        offset: 0,
        page: 1,
        has_previous: false,
        has_next: false,
        next_offset: 50,
    },
});

const emptyClientIssues = () => ({
    items: [],
    pagination: {
        total: 0,
        count: 0,
        limit: 100,
        offset: 0,
        page: 1,
        has_previous: false,
        has_next: false,
        next_offset: 100,
    },
});

// Motivos de bloqueo de Invoice API en criollo (ver docs/mensajes.md).
const ISSUE_REASON_LABELS = {
    ALREADY_BILLED: "Ya tiene factura",
    BILLING_VALIDATION_UNAVAILABLE: "Validación no disponible",
    ORDER_STATUS_NOT_INVOICEABLE: "Pedido no facturable aún",
    ORDER_DETAILS_NOT_FOUND: "Pedido sin detalle",
    MISSING_BUYER_CUIT: "Falta CUIT del comprador",
    MISSING_FISCAL_RAZON_SOCIAL: "Falta razón social",
    MISSING_FISCAL_CONDICION_IMPOSITIVA: "Falta condición impositiva",
    FISCAL_INFO_UNAVAILABLE: "AFIP/ARCA no respondió",
    INVALID_FISCAL_DOCUMENT: "CUIT inválido",
    XUBIO_CLIENT_ALREADY_EXISTS: "Cliente ya existe en Xubio",
    XUBIO_EXISTING_CLIENT_LOOKUP_FAILED: "No se pudo buscar el cliente",
    TLQV_SHEET_ITEM_NOT_FOUND: "Falta en la planilla TLQV",
    MADRE_SHEET_ITEM_NOT_FOUND: "Falta en la planilla de Madre",
    SPREADSHEET_SOURCE_DATA_UNAVAILABLE: "Planilla no disponible",
    XUBIO_CLIENTE_ID_NOT_AVAILABLE: "Sin cliente en Xubio",
    INVOICE_BUILD_FAILED: "No se pudo armar la factura",
    INVALID_INVOICE_ISSUE_DATE: "Fecha inválida",
    XUBIO_INVOICE_CREATION_FAILED: "Xubio rechazó la factura",
    XUBIO_INVOICE_DATE_SEQUENCE_ERROR: "Fecha fuera de secuencia",
    TLQV_INVOICE_FLOW_BLOCKED: "Flujo bloqueado",
    TLQV_INVOICE_JOB_FAILED: "Falló el proceso",
};

export class LqaAccounting extends Component {
    static template = "lqa_admin_panel.Accounting";

    setup() {
        const params = this.props.action?.params || {};
        const today = new Date();
        const currentMonthStart = new Date(today.getFullYear(), today.getMonth(), 1);
        const inputDate = (date) =>
            [
                date.getFullYear(),
                String(date.getMonth() + 1).padStart(2, "0"),
                String(date.getDate()).padStart(2, "0"),
            ].join("-");
        this.notification = useService("notification");
        this.orm = useService("orm");
        this.state = useState({
            view: params.view || "dashboard",
            activeTab:
                params.view === "arca_billing"
                    ? "comprobantes"
                    : params.view === "xubio_facturacion"
                    ? "facturacion"
                    : params.view === "xubio"
                    ? "xubio"
                    : "clients",
            clients: {
                activeTab: "fiscal",
                fileName: "",
                fileContent: "",
                manualInput: "",
                running: false,
                loadingJobs: false,
                jobs: [],
                selectedJob: null,
            },
            issueClients: {
                loading: false,
                creating: {},
                manualTlqv: "",
                manualRunning: false,
                filters: {
                    tlqvCode: "",
                    buyerName: "",
                    email: "",
                    documentoNroDigits: "",
                    limit: 100,
                    offset: 0,
                },
                result: emptyClientIssues(),
            },
            xubio: {
                activeTab: "list",
                loading: false,
                exporting: false,
                showExportFields: false,
                exportColumns: [],
                pdfLoadingTlqv: "",
                backfill: {
                    running: false,
                    result: null,
                    form: {
                        fechaDesde: inputDate(currentMonthStart),
                        fechaHasta: inputDate(today),
                        batchSize: 10,
                        windowSizeDays: 1,
                        xubioLimit: 100,
                    },
                },
                filters: {
                    tlqvCode: "",
                    numeroDocumento: "",
                    clienteCodigo: "",
                    mlOrderId: "",
                    documentKind: "",
                    fechaDesde: "",
                    fechaHasta: "",
                    limit: 50,
                    offset: 0,
                },
                result: emptyXubio(),
            },
            dashboard: {
                local: null,
                remote: null,
                loadingLocal: false,
                loadingRemote: false,
                tlqv: "",
            },
            facturacion: {
                // El dashboard inicial abre directo la pestaña de licuadoras.
                activeTab: this.props.action?.context?.lqa_tab || "create",
                creationMode: "single",
                expandedDetails: {},
                queue: {
                    loadingBatches: false,
                    batches: [],
                    selectedBatchId: "",
                    status: null,
                    loadingStatus: false,
                    polling: false,
                    autoRefresh: true,
                    manualBatchId: "",
                },
                issues: {
                    loading: false,
                    result: null,
                    reasons: [],
                    statuses: [],
                    filters: {
                        reason: "",
                        status: "open",
                        limit: 100,
                    },
                },
                invoice: {
                    running: false,
                    loadingJobs: false,
                    jobs: [],
                    selectedJob: null,
                    // Antes de facturar: comprobantes que ya tiene y bloqueos.
                    precheck: { loading: false, code: "", result: null },
                    jobFilter: "all",
                    jobSearch: "",
                    rowConfirmId: 0,
                    rowRunningId: 0,
                    form: {
                        tlqvCode: "",
                        issueDate: inputDate(today),
                        dryRun: true,
                        note: "",
                    },
                },
                // Licuadoras: factura desde la orden de Mercado Libre.
                licuadora: {
                    tlqv: "",
                    running: "",
                    result: null,
                    status: null,
                    verified: false,
                    confirm: false,
                    history: [],
                    loadingHistory: false,
                    // Varias ventas encoladas.
                    mode: "single",
                    bulkText: "",
                    creatingBatch: false,
                    batch: null,
                    batches: [],
                    // "send" (lote real con las listas) o "retry" (las detenidas).
                    confirmReal: "",
                    sending: false,
                },
                bulk: {
                    running: false,
                    result: null,
                    form: {
                        tlqvCodes: "",
                        issueDate: inputDate(today),
                        dryRun: true,
                    },
                },
            },
            notasCredito: {
                activeTab: "emit",
                mode: "single",
                form: {
                    tlqvCode: "",
                    tlqvCodes: "",
                    issueDate: inputDate(today),
                },
                // La previsualizacion es el paso obligatorio antes de emitir:
                // el usuario tiene que ver que factura se anula y por cuanto.
                preview: null,
                previewing: false,
                confirming: false,
                emitting: false,
                result: null,
                batch: {
                    batchId: "",
                    status: null,
                    loading: false,
                    polling: false,
                },
                batches: {
                    loading: false,
                    items: [],
                },
                history: {
                    loading: false,
                    result: null,
                    filters: { tlqvCode: "", limit: 50, offset: 0 },
                },
                issues: {
                    loading: false,
                    items: [],
                    status: "open",
                },
            },
        });

        this.queueTimer = null;

        // Sin await: la vista se dibuja al instante con su estado de carga y los
        // datos llegan despues. Esperarlos dejaba congelada la pantalla anterior
        // (con el overlay de carga) hasta que respondia el servidor.
        onWillStart(() => {
            this.lqaInitialLoad = (async () => {
                if (this.isWorkspace) {
                    await this.loadArcaData();
                } else if (this.isDashboard) {
                    await this.loadDashboard();
                }
            })();
        });
        onWillUnmount(() => {
            clearTimeout(this.licuadoraTimer);
            this.stopQueuePolling();
            this.clearNotaCreditoTimer();
        });
    }

    get isDashboard() {
        return this.state.view === "dashboard";
    }

    get isArcaBilling() {
        return this.state.view === "arca_billing";
    }

    get isClients() {
        return this.state.view === "clients";
    }

    get isXubio() {
        return this.state.view === "xubio";
    }

    get isXubioFacturacion() {
        return this.state.view === "xubio_facturacion";
    }

    get isNotasCredito() {
        return this.state.view === "xubio_notas_credito";
    }

    get isWorkspace() {
        return (
            this.isArcaBilling ||
            this.isClients ||
            this.isXubio ||
            this.isXubioFacturacion ||
            this.isNotasCredito
        );
    }

    get pageTitle() {
        if (this.isClients) {
            return "Clientes";
        }
        if (this.isXubio) {
            return "Xubio";
        }
        if (this.isXubioFacturacion) {
            return "Facturacion Xubio";
        }
        if (this.isNotasCredito) {
            return "Notas de credito";
        }
        return this.isArcaBilling ? "Comprobantes Xubio" : "Administracion";
    }

    get pageSubtitle() {
        if (this.isClients) {
            return "Clientes fiscales, issues de CUIT y altas como consumidor final.";
        }
        if (this.isXubio) {
            return "Clientes y comprobantes contables conectados a Xubio.";
        }
        if (this.isXubioFacturacion) {
            return "Creacion de facturas conectada a Xubio.";
        }
        if (this.isNotasCredito) {
            return "Anulacion de facturas emitidas mediante notas de credito.";
        }
        return this.isArcaBilling
            ? "Consulta y auditoria de comprobantes sincronizados con Xubio."
            : "Area administrativa, contable y fiscal.";
    }

    get selectedJobLines() {
        return this.state.clients.selectedJob?.lines || [];
    }

    get selectedJobSummary() {
        const job = this.state.clients.selectedJob;
        if (!job) {
            return "Sin lote seleccionado";
        }
        const operation =
            job.operationType === "consumer_final"
                ? "consumidor final"
                : "clientes TLQV";
        return `${this.formatNumber(job.inputCount)} ${operation} procesados`;
    }

    async openDashboard() {
        this.state.view = "dashboard";
        await this.loadDashboard();
    }

    // ------------------------------------------------------------ dashboard

    async loadDashboard() {
        const dashboard = this.state.dashboard;
        dashboard.loadingLocal = true;
        dashboard.loadingRemote = true;
        // Lo local responde al instante; Madre e Invoice API pueden tardar.
        const local = this.orm
            .silent.call("lqa.accounting.service", "get_admin_dashboard_local", [])
            .then((result) => (dashboard.local = result))
            .catch((error) => this.notifyError(error, "No se pudo cargar la actividad del panel."))
            .finally(() => (dashboard.loadingLocal = false));
        const remote = this.orm
            .silent.call("lqa.accounting.service", "get_admin_dashboard_remote", [])
            .then((result) => (dashboard.remote = result))
            .catch((error) => {
                dashboard.remote = {
                    errors: { comprobantes: error?.data?.message || "Sin respuesta", issues: error?.data?.message || "Sin respuesta" },
                };
            })
            .finally(() => (dashboard.loadingRemote = false));
        await Promise.all([local, remote]);
    }

    get dashboardTlqv() {
        const match = String(this.state.dashboard.tlqv || "").match(/TLQV[-\s]?(\d+)|^(\d+)$/i);
        return match ? `TLQV-${match[1] || match[2]}` : "";
    }

    onDashboardKeydown(event) {
        if (event.key === "Enter") {
            this.quickComprobantes();
        }
    }

    async quickInvoice() {
        const code = this.dashboardTlqv;
        this.state.facturacion.activeTab = "create";
        this.state.facturacion.creationMode = "single";
        this.state.facturacion.invoice.form.tlqvCode = code;
        this.state.facturacion.invoice.form.dryRun = true;
        await this.openXubioFacturacion();
        if (code) {
            await this.precheckTlqv();
        }
    }

    async quickCreditNote() {
        this.state.notasCredito.activeTab = "emit";
        this.state.notasCredito.mode = "single";
        this.state.notasCredito.form.tlqvCode = this.dashboardTlqv;
        this.state.notasCredito.preview = null;
        await this.openNotasCredito();
    }

    async quickComprobantes() {
        this.state.xubio.filters.tlqvCode = this.dashboardTlqv;
        this.state.xubio.filters.offset = 0;
        await this.openArcaBilling();
    }

    async openIssuesByReason(reason) {
        this.state.facturacion.issues.filters.reason = reason || "";
        this.state.facturacion.issues.filters.status = "open";
        this.state.facturacion.activeTab = "issues";
        await this.openXubioFacturacion();
    }

    issueReasonText(reason) {
        return ISSUE_REASON_LABELS[reason] || this.humanize(reason);
    }

    issueBarWidth(count) {
        const max = Math.max(...(this.state.dashboard.remote?.issues?.byReason || []).map((item) => item.count), 1);
        return `${Math.max(Math.round((count / max) * 100), 4)}%`;
    }

    jobOutcome(job) {
        if (job.state === "failed") {
            // Invoice API responde status "blocked" y deja el motivo real en
            // blockers: "blocked" solo no le dice nada a quien factura.
            const blockers = job.payload?.blockers;
            const blocker = Array.isArray(blockers) ? blockers.find((item) => item?.message) : null;
            if (blocker) {
                return blocker.message;
            }
            const step = (job.steps || []).find((item) => item?.message && ["blocked", "failed", "error"].includes(item.status));
            return step?.message || job.message || "Sin detalle del error";
        }
        if (job.state === "done" && job.dryRun) {
            return "Simulación lista";
        }
        if (job.state === "done") {
            const total = job.invoiceTotal ? ` · ${this.formatCurrency(job.invoiceTotal)}` : "";
            return `Factura ${job.invoiceLetter || ""} creada${total}`.replace("  ", " ");
        }
        return "Procesando…";
    }

    // ------------------------------------------------------------ facturacion: verificacion previa

    async precheckTlqv() {
        const invoice = this.state.facturacion.invoice;
        const code = String(invoice.form.tlqvCode || "").trim().toUpperCase();
        if (!code || code === invoice.precheck.code) {
            return;
        }
        invoice.precheck.loading = true;
        invoice.precheck.code = code;
        invoice.precheck.result = null;
        try {
            const result = await this.orm.silent.call(
                "lqa.accounting.service",
                "check_tlqv_before_invoice",
                [code]
            );
            if (invoice.precheck.code === code) {
                invoice.precheck.result = result;
            }
        } catch (error) {
            invoice.precheck.result = {
                tlqvCode: code,
                comprobantes: [],
                issues: [],
                errors: { general: error?.data?.message || "No se pudo verificar el TLQV." },
            };
        } finally {
            invoice.precheck.loading = false;
        }
    }

    onTlqvKeydown(event) {
        if (event.key === "Enter") {
            this.precheckTlqv();
        }
    }

    onTlqvInput() {
        const invoice = this.state.facturacion.invoice;
        if (String(invoice.form.tlqvCode || "").trim().toUpperCase() !== invoice.precheck.code) {
            invoice.precheck.result = null;
            invoice.precheck.code = "";
        }
    }

    // ------------------------------------------------------------ facturacion: registros

    get invoiceJobCounts() {
        const jobs = this.state.facturacion.invoice.jobs;
        return {
            all: jobs.length,
            failed: jobs.filter((job) => job.state === "failed").length,
            ready: jobs.filter((job) => job.state === "done" && job.dryRun).length,
            created: jobs.filter((job) => job.state === "done" && !job.dryRun).length,
        };
    }

    get filteredInvoiceJobs() {
        const invoice = this.state.facturacion.invoice;
        const query = invoice.jobSearch.trim().toUpperCase();
        return invoice.jobs.filter((job) => {
            if (query && !String(job.tlqvCode || "").toUpperCase().includes(query) && !String(job.user || "").toUpperCase().includes(query)) {
                return false;
            }
            switch (invoice.jobFilter) {
                case "failed":
                    return job.state === "failed";
                case "ready":
                    return job.state === "done" && job.dryRun;
                case "created":
                    return job.state === "done" && !job.dryRun;
                default:
                    return true;
            }
        });
    }

    setInvoiceJobFilter(filter) {
        this.state.facturacion.invoice.jobFilter = filter;
        this.state.facturacion.invoice.rowConfirmId = 0;
    }

    // Una simulacion lista se puede crear en Xubio desde la misma fila.
    canCreateFromSimulation(job) {
        return job.state === "done" && job.dryRun;
    }

    async runJobAgain(job, dryRun) {
        const invoice = this.state.facturacion.invoice;
        if (!dryRun && invoice.rowConfirmId !== job.id) {
            invoice.rowConfirmId = job.id;
            return;
        }
        invoice.rowConfirmId = 0;
        invoice.rowRunningId = job.id;
        // La fecha original si sigue dentro de los 10 dias; si no, hoy.
        const issueDate =
            job.issueDate && job.issueDate >= this.earliestInvoiceIssueDate ? job.issueDate : this.latestInvoiceIssueDate;
        try {
            const result = await this.orm.call("lqa.accounting.service", "create_invoice_from_tlqv", [
                {
                    tlqvCode: job.tlqvCode,
                    issueDate,
                    dryRun,
                    note: dryRun ? `Reintento de #${job.id}` : `Creada desde la simulación #${job.id}`,
                },
            ]);
            await this.loadInvoiceCreationJobs(result.id);
            this.notification.add(
                result.state === "done"
                    ? dryRun
                        ? `${job.tlqvCode}: simulación lista.`
                        : `${job.tlqvCode}: factura creada en Xubio.`
                    : `${job.tlqvCode}: ${result.message || "terminó con error."}`,
                { type: result.state === "done" ? "success" : "danger" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudo ejecutar.");
        } finally {
            invoice.rowRunningId = 0;
        }
    }

    cancelRowConfirm() {
        this.state.facturacion.invoice.rowConfirmId = 0;
    }

    // ------------------------------------------------------------ licuadoras

    get licuadoraCode() {
        const match = String(this.state.facturacion.licuadora.tlqv || "").match(/TLQV[-\s]?(\d+)|^\s*(\d+)\s*$/i);
        return match ? `TLQV-${match[1] || match[2]}` : "";
    }

    onLicuadoraInput() {
        const lic = this.state.facturacion.licuadora;
        if (lic.result && lic.result.tlqvCode !== this.licuadoraCode) {
            lic.result = null;
            lic.status = null;
            lic.verified = false;
            lic.confirm = false;
        }
    }

    onLicuadoraKeydown(event) {
        if (event.key === "Enter") {
            this.licuadoraPreview();
        }
    }

    async licuadoraPreview() {
        const lic = this.state.facturacion.licuadora;
        const code = this.licuadoraCode;
        if (!code) {
            this.notification.add("Ingresá un TLQV, por ejemplo TLQV-23500.", { type: "warning" });
            return;
        }
        if (lic.running) {
            return;
        }
        lic.running = "preview";
        lic.confirm = false;
        lic.result = null;
        try {
            // Primero lo que ya paso con esta venta (emitida o resultado
            // desconocido); despues la vista previa, que puede tardar.
            lic.status = await this.orm.call("lqa.accounting.service", "get_licuadora_status", [code]);
            lic.result = await this.orm.call("lqa.accounting.service", "licuadora_invoice", [code, true, false]);
        } catch (error) {
            this.notifyError(error, "No se pudo armar la vista previa.");
        } finally {
            lic.running = "";
            this.loadLicuadoraHistory();
        }
    }

    get licuadoraCanEmit() {
        const lic = this.state.facturacion.licuadora;
        return (
            !lic.running &&
            lic.result?.state === "preview" &&
            !lic.status?.emitted &&
            (!lic.status?.unknown || lic.verified)
        );
    }

    async licuadoraEmit() {
        const lic = this.state.facturacion.licuadora;
        if (!this.licuadoraCanEmit) {
            return;
        }
        if (!lic.confirm) {
            lic.confirm = true;
            return;
        }
        lic.confirm = false;
        lic.running = "emit";
        const code = lic.result.tlqvCode;
        try {
            lic.result = await this.orm.call("lqa.accounting.service", "licuadora_invoice", [code, false, lic.verified]);
            lic.status = await this.orm.call("lqa.accounting.service", "get_licuadora_status", [code]);
            if (lic.result.state === "emitted") {
                this.notification.add(
                    `Factura ${lic.result.created.numero} emitida. Falta pedir el CAE en Xubio.`,
                    { type: "success", sticky: true }
                );
            } else if (lic.result.state === "unknown") {
                this.notification.add(
                    "No se sabe si la factura se emitió: buscala en Xubio antes de volver a intentar.",
                    { type: "danger", sticky: true }
                );
            }
        } catch (error) {
            this.notifyError(error, "No se pudo emitir la factura.");
        } finally {
            lic.running = "";
            this.loadLicuadoraHistory();
        }
    }

    cancelLicuadoraConfirm() {
        this.state.facturacion.licuadora.confirm = false;
    }

    licuadoraReset() {
        const lic = this.state.facturacion.licuadora;
        lic.tlqv = "";
        lic.result = null;
        lic.status = null;
        lic.verified = false;
        lic.confirm = false;
    }

    async loadLicuadoraHistory() {
        const lic = this.state.facturacion.licuadora;
        lic.loadingHistory = true;
        try {
            lic.history = await this.orm.silent.call("lqa.accounting.service", "get_licuadora_jobs", [30]);
        } catch {
            lic.history = lic.history || [];
        } finally {
            lic.loadingHistory = false;
        }
    }

    openLicuadoraFromHistory(job) {
        const lic = this.state.facturacion.licuadora;
        lic.tlqv = job.tlqvCode;
        lic.result = null;
        lic.status = null;
        lic.verified = false;
        this.licuadoraPreview();
    }

    get licuadoraHasTemporary() {
        return (this.state.facturacion.licuadora.result?.blockers || []).some((item) => item.kind === "temporary");
    }

    licuadoraBlockerTitle(blocker) {
        return (
            {
                billed: "Esta venta ya está facturada",
                temporary: "Problema temporal",
                fix: "Hay que corregir un dato",
                cancelled: "La orden está cancelada: no se factura",
                unknown_outcome: "Xubio no respondió al emitir",
            }[blocker.kind] || "No se pudo facturar"
        );
    }

    licuadoraStateLabel(job) {
        if (job.processing) {
            return "Procesando";
        }
        return (
            {
                preview: "Vista previa",
                emitted: "Emitida",
                blocked: "Bloqueada",
                unknown: "Resultado desconocido",
                connection_error: "Sin respuesta",
            }[job.state] || job.state
        );
    }

    licuadoraStateClass(job) {
        if (job.processing) {
            return "is-blue";
        }
        return { emitted: "is-green", preview: "is-blue", blocked: "is-red", unknown: "is-amber", connection_error: "is-amber" }[job.state] || "";
    }

    // ------------------------------------------------------------ entrega en el dia en lote
    // Invoice API encola cada venta y hace factura + CAE + envio a Mercado
    // Libre de a una. Primero se prueba (dryRun) y despues se manda el lote
    // real solo con las que salieron listas.

    async setLicuadoraMode(mode) {
        this.state.facturacion.licuadora.mode = mode;
        if (mode === "bulk") {
            await this.loadLicuadoraBatches();
            const lic = this.state.facturacion.licuadora;
            // Si quedo un lote en curso (recargo la pagina), se retoma.
            const running = lic.batches.find((batch) => batch.state === "running");
            if (!lic.batch && running) {
                await this.openLicuadoraBatch(running.id);
            }
        }
    }

    get licuadoraBulkPreview() {
        const codes = new Set();
        let ignored = 0;
        for (const raw of String(this.state.facturacion.licuadora.bulkText || "").split(/\r?\n/)) {
            const line = raw.trim();
            if (!line) {
                continue;
            }
            const found = [...line.matchAll(/TLQV[-\s]?(\d+)/gi)].map((match) => `TLQV-${match[1]}`);
            if (!found.length && /^\d{3,}$/.test(line)) {
                found.push(`TLQV-${line}`);
            }
            if (found.length) {
                found.forEach((code) => codes.add(code));
            } else {
                ignored += 1;
            }
        }
        return { count: codes.size, ignored };
    }

    async startLicuadoraBatch(codesOrText, dryRun, sourceId = false) {
        const lic = this.state.facturacion.licuadora;
        if (lic.sending) {
            return;
        }
        lic.sending = true;
        lic.confirmReal = "";
        try {
            const batch = await this.orm.call("lqa.accounting.service", "start_licuadora_batch", [
                codesOrText,
                dryRun,
                sourceId,
            ]);
            if (dryRun) {
                lic.bulkText = "";
            }
            this.setLicuadoraBatch(batch);
            let message = dryRun
                ? `Prueba encolada: ${batch.total} ventas. No se emite ni se envía nada.`
                : `Lote encolado: ${batch.total} ventas. Se factura, se pide el CAE y se envía a Mercado Libre.`;
            if (batch.duplicated) {
                message += ` ${batch.duplicated} repetidas se contaron una vez.`;
            }
            if (batch.ignoredCount) {
                message += ` Se ignoraron ${batch.ignoredCount} líneas sin TLQV.`;
            }
            this.notification.add(message, { type: dryRun ? "info" : "success" });
            await this.loadLicuadoraBatches();
        } catch (error) {
            this.notifyError(error, "No se pudo encolar el lote.");
        } finally {
            lic.sending = false;
        }
    }

    startLicuadoraTest() {
        if (this.licuadoraBulkPreview.count) {
            this.startLicuadoraBatch(this.state.facturacion.licuadora.bulkText, true);
        }
    }

    // Lote real con las que la prueba dio "ready" (y sin aviso de duplicado).
    get licuadoraReadyCodes() {
        const batch = this.state.facturacion.licuadora.batch;
        if (!batch?.dryRun) {
            return [];
        }
        return (batch.jobs || [])
            .filter((job) => job.state === "completed" && job.status === "ready" && !job.warning)
            .map((job) => job.tlqvCode);
    }

    // Las detenidas se pueden reenviar: Invoice API retoma desde donde quedo.
    // Las que tienen "warning" no: durante dos horas emitiria otra factura.
    get licuadoraBlockedCodes() {
        const batch = this.state.facturacion.licuadora.batch;
        if (!batch || batch.dryRun) {
            return [];
        }
        return (batch.jobs || [])
            .filter((job) => job.state === "completed" && job.status === "blocked" && !job.warning)
            .map((job) => job.tlqvCode);
    }

    askLicuadoraReal(kind) {
        this.state.facturacion.licuadora.confirmReal = kind;
    }

    cancelLicuadoraReal() {
        this.state.facturacion.licuadora.confirmReal = "";
    }

    confirmLicuadoraReal() {
        const lic = this.state.facturacion.licuadora;
        const codes = lic.confirmReal === "retry" ? this.licuadoraBlockedCodes : this.licuadoraReadyCodes;
        if (codes.length && lic.batch) {
            this.startLicuadoraBatch(codes, false, lic.batch.id);
        }
    }

    setLicuadoraBatch(batch) {
        const lic = this.state.facturacion.licuadora;
        const wasRunning = lic.batch?.id === batch.id && lic.batch.state === "running";
        lic.batch = batch;
        if (wasRunning && batch.state !== "running") {
            const r = batch.results || {};
            this.notification.add(
                batch.dryRun
                    ? `Prueba terminada: ${r.ready || 0} listas y ${r.blocked || 0} detenidas.`
                    : `Lote terminado: ${r.completed || 0} completas y ${r.blocked || 0} detenidas.`,
                { type: (r.blocked || r.failed) ? "warning" : "success", sticky: !batch.dryRun }
            );
            this.loadLicuadoraBatches();
        }
        this.scheduleLicuadoraPoll();
    }

    get licuadoraBatchActive() {
        return this.state.facturacion.licuadora.batch?.state === "running";
    }

    scheduleLicuadoraPoll() {
        clearTimeout(this.licuadoraTimer);
        if (this.licuadoraBatchActive) {
            this.licuadoraTimer = setTimeout(() => this.refreshLicuadoraBatch(), 5000);
        }
    }

    async refreshLicuadoraBatch() {
        const lic = this.state.facturacion.licuadora;
        if (!lic.batch) {
            return;
        }
        try {
            this.setLicuadoraBatch(
                await this.orm.silent.call("lqa.accounting.service", "get_licuadora_batch", [lic.batch.id])
            );
        } catch {
            this.scheduleLicuadoraPoll();
        }
    }

    async loadLicuadoraBatches() {
        try {
            this.state.facturacion.licuadora.batches = await this.orm.silent.call(
                "lqa.accounting.service",
                "get_licuadora_batches",
                [10]
            );
        } catch {
            // La lista de lotes es secundaria.
        }
    }

    async openLicuadoraBatch(batchId) {
        try {
            const batch = await this.orm.call("lqa.accounting.service", "get_licuadora_batch", [batchId]);
            this.state.facturacion.licuadora.batch = null;
            this.state.facturacion.licuadora.confirmReal = "";
            this.setLicuadoraBatch(batch);
        } catch (error) {
            this.notifyError(error, "No se pudo abrir el lote.");
        }
    }

    closeLicuadoraBatch() {
        clearTimeout(this.licuadoraTimer);
        this.state.facturacion.licuadora.batch = null;
        this.state.facturacion.licuadora.confirmReal = "";
        this.loadLicuadoraBatches();
    }

    get licuadoraBatchProgress() {
        const batch = this.state.facturacion.licuadora.batch;
        if (!batch?.total) {
            return 0;
        }
        return Math.round(((batch.total - batch.pending) / batch.total) * 100);
    }

    licuadoraJobLabel(job) {
        if (["waiting", "delayed", "paused"].includes(job.state)) {
            return "En espera";
        }
        if (job.state === "active") {
            return "Procesando";
        }
        if (job.state === "failed") {
            return "Error";
        }
        if (job.warning) {
            return "Revisar";
        }
        return { completed: "Completa", ready: "Lista", blocked: "Detenida" }[job.status] || job.status || "—";
    }

    licuadoraJobClass(job) {
        if (job.state === "active") {
            return "is-blue";
        }
        if (job.state === "failed" || job.warning) {
            return "is-red";
        }
        if (job.state !== "completed") {
            return "";
        }
        return { completed: "is-green", ready: "is-blue", blocked: "is-amber" }[job.status] || "";
    }

    licuadoraStepLabel(step, value) {
        const labels = {
            invoice: { created: "Emitida", existing: "Ya tenía", ready: "Se emitiría", blocked: "No se pudo" },
            cae: { authorized: "Otorgado", already_had: "Ya tenía", ready: "Se pediría", pending: "—", blocked: "No se obtuvo" },
            meli: { sent: "Enviada", already_sent: "Ya la tenía", ready: "Se enviaría", pending: "—", blocked: "No se pudo" },
        };
        return labels[step]?.[value] || (value ? value : "—");
    }

    licuadoraStepClass(value) {
        if (["created", "existing", "authorized", "already_had", "sent", "already_sent"].includes(value)) {
            return "is-ok";
        }
        if (value === "blocked") {
            return "is-danger";
        }
        if (value === "ready") {
            return "is-ready";
        }
        return "is-muted";
    }

    licuadoraStoppedLabel(job) {
        return (
            {
                invoice: "Sin factura",
                cae: "Con factura, sin CAE",
                meli: "Con factura y CAE, sin enviar a ML",
            }[job.stoppedAt] || ""
        );
    }

    jobKindLabel(job) {
        if (job.stopAfter === "meli_order") {
            return job.dryRun ? "Licuadora · vista previa" : "Licuadora";
        }
        return job.dryRun ? "Simulación" : "Creación";
    }

    async openBack() {
        if (
            this.isClients ||
            this.isArcaBilling ||
            this.isXubioFacturacion ||
            this.isNotasCredito
        ) {
            await this.openXubio();
            return;
        }
        await this.openDashboard();
    }

    async openArcaBilling() {
        this.state.view = "arca_billing";
        this.state.activeTab = "comprobantes";
        await this.loadArcaData();
    }

    async openClients() {
        this.state.view = "clients";
        this.state.activeTab = "clients";
        await this.loadArcaData();
    }

    async openXubio() {
        this.state.view = "xubio";
        this.state.activeTab = "xubio";
        await this.loadArcaData();
    }

    async openXubioFacturacion() {
        this.state.view = "xubio_facturacion";
        this.state.activeTab = "facturacion";
        await this.loadArcaData();
    }

    async openNotasCredito() {
        this.state.view = "xubio_notas_credito";
        this.state.activeTab = "notas_credito";
        await this.loadArcaData();
    }

    async loadArcaData() {
        if (this.isClients) {
            await Promise.all([this.loadClientJobs(), this.searchClientIssues()]);
            return;
        }
        if (this.isArcaBilling) {
            await Promise.all([this.loadXubioExportColumns(), this.searchComprobantes()]);
            return;
        }
        if (this.isXubioFacturacion) {
            await this.loadFacturacionTabData();
            return;
        }
        if (this.isNotasCredito) {
            await this.loadNotasCreditoTabData();
        }
    }

    async loadFacturacionTabData() {
        const tab = this.state.facturacion.activeTab;
        if (tab === "queue") {
            await this.loadInvoiceBatches();
            return;
        }
        if (tab === "issues") {
            await this.loadInvoiceIssues();
            return;
        }
        if (tab === "licuadoras") {
            await Promise.all([this.loadLicuadoraHistory(), this.loadLicuadoraBatches()]);
            return;
        }
        await this.loadInvoiceCreationJobs(
            this.state.facturacion.invoice.selectedJob?.id || false
        );
    }

    async setFacturacionTab(tab) {
        const allowed = ["create", "queue", "issues", "licuadoras"];
        this.state.facturacion.activeTab = allowed.includes(tab) ? tab : "create";
        if (this.state.facturacion.activeTab !== "queue") {
            this.stopQueuePolling();
        }
        await this.loadFacturacionTabData();
    }

    setTab(tab) {
        this.state.activeTab = tab;
        this.state.view =
            tab === "comprobantes"
                ? "arca_billing"
                : tab === "xubio"
                ? "xubio"
                : tab === "facturacion"
                ? "xubio_facturacion"
                : "clients";
        this.loadArcaData();
    }

    setComprobantesTab(tab) {
        this.state.xubio.activeTab = tab;
        if (tab === "list") {
            this.loadArcaData();
        }
    }

    setClientTab(tab) {
        this.state.clients.activeTab = tab;
        if (tab === "consumer") {
            this.searchClientIssues(this.state.issueClients.result.pagination.offset || 0);
        }
        if (tab === "records") {
            this.loadClientJobs(this.state.clients.selectedJob?.id || false);
        }
    }

    async onClientFileChange(event) {
        const file = event.target.files?.[0];
        if (!file) {
            this.state.clients.fileName = "";
            this.state.clients.fileContent = "";
            return;
        }
        this.state.clients.fileName = file.name;
        this.state.clients.fileContent = await this.readTextFile(file);
    }

    readTextFile(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ""));
            reader.onerror = () => reject(reader.error);
            reader.readAsText(file);
        });
    }

    async runClientCreation() {
        if (!this.state.clients.fileContent && !this.state.clients.manualInput) {
            this.notification.add("Cargá un CSV o pegá códigos TLQV.", {
                type: "warning",
            });
            return;
        }
        this.state.clients.running = true;
        try {
            const job = await this.orm.call(
                "lqa.accounting.service",
                "create_clients_from_tlqv_csv",
                [
                    this.state.clients.fileContent,
                    this.state.clients.fileName,
                    this.state.clients.manualInput,
                ]
            );
            this.state.clients.selectedJob = job;
            await this.loadClientJobs(job.id);
            this.notification.add("Lote TLQV procesado.", { type: "success" });
        } catch (error) {
            this.notifyError(error, "No se pudo procesar el lote TLQV.");
        } finally {
            this.state.clients.running = false;
        }
    }

    async loadClientJobs(preferJobId = false) {
        this.state.clients.loadingJobs = true;
        try {
            const jobs = await this.orm.call(
                "lqa.accounting.service",
                "get_tlqv_client_jobs",
                [30]
            );
            this.state.clients.jobs = jobs;
            const selected =
                (preferJobId && jobs.find((job) => job.id === preferJobId)) ||
                jobs.find((job) => job.id === this.state.clients.selectedJob?.id) ||
                jobs[0] ||
                null;
            this.state.clients.selectedJob = selected;
        } catch (error) {
            this.notifyError(error, "No se pudo cargar el historial TLQV.");
        } finally {
            this.state.clients.loadingJobs = false;
        }
    }

    selectJob(job) {
        this.state.clients.selectedJob = job;
    }

    async searchClientIssues(offset = 0) {
        this.state.issueClients.loading = true;
        this.state.issueClients.filters.offset = offset;
        try {
            this.state.issueClients.result = await this.orm.call(
                "lqa.accounting.service",
                "get_client_issue_clients",
                [this.state.issueClients.filters]
            );
        } catch (error) {
            this.state.issueClients.result = emptyClientIssues();
            this.notifyError(error, "No se pudieron cargar clientes con issue.");
        } finally {
            this.state.issueClients.loading = false;
        }
    }

    clearClientIssueFilters() {
        Object.assign(this.state.issueClients.filters, {
            tlqvCode: "",
            buyerName: "",
            email: "",
            documentoNroDigits: "",
            offset: 0,
        });
        this.searchClientIssues();
    }

    previousClientIssuesPage() {
        const pagination = this.state.issueClients.result.pagination;
        if (!pagination.has_previous) {
            return;
        }
        const offset = Math.max(
            Number(pagination.offset || 0) - Number(pagination.limit || 100),
            0
        );
        this.searchClientIssues(offset);
    }

    nextClientIssuesPage() {
        const pagination = this.state.issueClients.result.pagination;
        if (!pagination.has_next) {
            return;
        }
        this.searchClientIssues(Number(pagination.next_offset || 0));
    }

    async createConsumerFinal(issue) {
        const tlqvCode = issue?.tlqvCode;
        await this.createConsumerFinalFromTlqv(tlqvCode);
    }

    async createConsumerFinalManual() {
        const tlqvCode = this.state.issueClients.manualTlqv;
        if (!tlqvCode) {
            this.notification.add("Ingresá un TLQV para crear consumidor final.", {
                type: "warning",
            });
            return;
        }
        this.state.issueClients.manualRunning = true;
        try {
            const created = await this.createConsumerFinalFromTlqv(tlqvCode);
            if (created) {
                this.state.issueClients.manualTlqv = "";
            }
        } finally {
            this.state.issueClients.manualRunning = false;
        }
    }

    async createConsumerFinalFromTlqv(tlqvCode) {
        if (!tlqvCode) {
            this.notification.add("Indicá un TLQV válido.", { type: "warning" });
            return false;
        }
        if (
            !window.confirm(
                `Crear consumidor final en Xubio para ${tlqvCode}?`
            )
        ) {
            return false;
        }
        this.state.issueClients.creating[tlqvCode] = true;
        try {
            const job = await this.orm.call(
                "lqa.accounting.service",
                "create_consumidor_final_from_issue",
                [tlqvCode]
            );
            this.state.clients.selectedJob = job;
            await Promise.all([
                this.loadClientJobs(job.id),
                this.searchClientIssues(this.state.issueClients.result.pagination.offset),
            ]);
            this.notification.add("Consumidor final creado/procesado.", {
                type: "success",
            });
            return true;
        } catch (error) {
            this.notifyError(error, "No se pudo crear el consumidor final.");
            return false;
        } finally {
            this.state.issueClients.creating[tlqvCode] = false;
        }
    }

    async searchComprobantes(offset = 0) {
        this.state.xubio.loading = true;
        this.state.xubio.filters.offset = offset;
        try {
            this.state.xubio.result = await this.orm.call(
                "lqa.accounting.service",
                "get_xubio_comprobantes",
                [this.state.xubio.filters]
            );
        } catch (error) {
            this.state.xubio.result = emptyXubio();
            this.notifyError(error, "No se pudieron cargar comprobantes Xubio.");
        } finally {
            this.state.xubio.loading = false;
        }
    }

    async loadXubioExportColumns() {
        if (this.state.xubio.exportColumns.length) {
            return;
        }
        try {
            const columns = await this.orm.call(
                "lqa.accounting.service",
                "get_xubio_export_columns",
                []
            );
            this.state.xubio.exportColumns = columns.map((column) => ({
                ...column,
                selected: Boolean(column.default),
            }));
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar las columnas de exportación.");
        }
    }

    get xubioSelectedColumnsCount() {
        return this.state.xubio.exportColumns.filter((column) => column.selected).length;
    }

    get xubioCurrentPageTotal() {
        return (this.state.xubio.result.items || []).reduce(
            (total, item) => total + (Number(item.importeTotal) || 0),
            0
        );
    }

    get xubioFiscalCount() {
        return (this.state.xubio.result.items || []).filter(
            (item) => item.fiscalmenteEmitido
        ).length;
    }

    get xubioExportColumnKeys() {
        const selected = this.state.xubio.exportColumns
            .filter((column) => column.selected)
            .map((column) => column.key);
        if (selected.length) {
            return selected;
        }
        return this.state.xubio.exportColumns
            .filter((column) => column.default)
            .map((column) => column.key);
    }

    toggleXubioExportFields() {
        this.state.xubio.showExportFields = !this.state.xubio.showExportFields;
    }

    toggleXubioExportColumn(column) {
        column.selected = !column.selected;
    }

    selectAllXubioExportColumns() {
        for (const column of this.state.xubio.exportColumns) {
            column.selected = true;
        }
    }

    resetXubioExportColumns() {
        for (const column of this.state.xubio.exportColumns) {
            column.selected = Boolean(column.default);
        }
    }

    async exportXubioComprobantes() {
        if (!this.xubioExportColumnKeys.length) {
            this.notification.add("Seleccioná al menos una columna para exportar.", {
                type: "warning",
            });
            return;
        }
        this.state.xubio.exporting = true;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "export_xubio_comprobantes_xlsx",
                [this.state.xubio.filters, this.xubioExportColumnKeys]
            );
            this.downloadBase64File(result.filename, result.content, result.mimetype);
            this.notification.add(
                `Excel generado con ${this.formatNumber(result.total)} comprobantes.`,
                { type: "success" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudo exportar el Excel de comprobantes.");
        } finally {
            this.state.xubio.exporting = false;
        }
    }

    async runXubioBackfillNow() {
        const form = this.state.xubio.backfill.form;
        if (!form.fechaDesde || !form.fechaHasta) {
            this.notification.add("Completá fecha desde y fecha hasta.", {
                type: "warning",
            });
            return;
        }
        this.state.xubio.backfill.running = true;
        this.state.xubio.backfill.result = null;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "run_xubio_comprobantes_backfill_now",
                [
                    {
                        fechaDesde: form.fechaDesde,
                        fechaHasta: form.fechaHasta,
                        batchSize: Number(form.batchSize || 10),
                        windowSizeDays: Number(form.windowSizeDays || 1),
                        xubioLimit: Number(form.xubioLimit || 100),
                    },
                ]
            );
            this.state.xubio.backfill.result = result;
            this.notification.add("Backfill de comprobantes ejecutado.", {
                type: "success",
            });
            await this.searchComprobantes();
        } catch (error) {
            this.notifyError(error, "No se pudo ejecutar el backfill de comprobantes.");
        } finally {
            this.state.xubio.backfill.running = false;
        }
    }

    setInvoiceDryRun(value) {
        this.state.facturacion.invoice.form.dryRun = Boolean(value);
    }

    setInvoiceCreationMode(mode) {
        this.state.facturacion.creationMode = mode === "bulk" ? "bulk" : "single";
    }

    setBulkInvoiceDryRun(value) {
        this.state.facturacion.bulk.form.dryRun = Boolean(value);
    }

    get bulkInvoiceCodes() {
        const matches = String(this.state.facturacion.bulk.form.tlqvCodes || "")
            .toUpperCase()
            .match(/TLQV[-\s]?\d+|\b\d+\b/g) || [];
        return matches.map((value) => {
            const digits = value.match(/\d+/)?.[0] || "";
            return `TLQV-${digits}`;
        });
    }

    get bulkInvoiceUniqueCount() {
        return new Set(this.bulkInvoiceCodes).size;
    }

    get bulkInvoiceDuplicatedCount() {
        return this.bulkInvoiceCodes.length - this.bulkInvoiceUniqueCount;
    }

    get latestInvoiceIssueDate() {
        return this.formatInputDate(new Date());
    }

    get earliestInvoiceIssueDate() {
        const date = new Date();
        date.setDate(date.getDate() - 10);
        return this.formatInputDate(date);
    }

    formatInputDate(date) {
        return [
            date.getFullYear(),
            String(date.getMonth() + 1).padStart(2, "0"),
            String(date.getDate()).padStart(2, "0"),
        ].join("-");
    }

    async createInvoicesBulkFromTlqv() {
        const bulk = this.state.facturacion.bulk;
        const tlqvCodes = this.bulkInvoiceCodes;
        if (!tlqvCodes.length) {
            this.notification.add("Ingresá al menos un TLQV para encolar.", {
                type: "warning",
            });
            return;
        }
        if (
            !bulk.form.dryRun &&
            !window.confirm(
                `Encolar ${this.bulkInvoiceUniqueCount} facturas reales en Xubio?`
            )
        ) {
            return;
        }

        bulk.running = true;
        bulk.result = null;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "create_invoices_bulk_from_tlqv",
                [{
                    tlqvCodes,
                    issueDate: bulk.form.issueDate || "",
                    dryRun: Boolean(bulk.form.dryRun),
                }]
            );
            bulk.result = result;
            const totalQueued = result?.payload?.totalQueued ?? this.bulkInvoiceUniqueCount;
            this.notification.add(
                `${this.formatNumber(totalQueued)} facturas encoladas correctamente.`,
                { type: "success" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudieron encolar las facturas.");
        } finally {
            bulk.running = false;
        }
    }

    async copyBulkBatchId() {
        const batchId = this.state.facturacion.bulk.result?.payload?.batchId || "";
        if (!batchId) {
            return;
        }
        try {
            await navigator.clipboard.writeText(batchId);
            this.notification.add("Batch ID copiado.", { type: "success" });
        } catch (_error) {
            this.notification.add("No se pudo copiar el Batch ID.", { type: "warning" });
        }
    }

    // ------------------------------------------------------------------
    // Seguimiento de la cola de Invoice API
    // ------------------------------------------------------------------

    async loadInvoiceBatches(preferBatchId = "") {
        const queue = this.state.facturacion.queue;
        queue.loadingBatches = true;
        try {
            // silent: el indicador global de Odoo bloquea la pantalla entera.
            // El estado de carga se muestra dentro del panel de la cola.
            const batches = await this.orm.silent.call(
                "lqa.accounting.service",
                "get_invoice_batches",
                [20]
            );
            queue.batches = batches;
            if (preferBatchId) {
                // Un Batch ID pegado a mano puede no estar en la lista local:
                // igual se puede consultar contra Invoice API.
                if (queue.selectedBatchId !== preferBatchId) {
                    queue.selectedBatchId = preferBatchId;
                    queue.status = null;
                }
            } else {
                const target =
                    batches.find((b) => b.batchId === queue.selectedBatchId) ||
                    batches[0] ||
                    null;
                if (target && target.batchId !== queue.selectedBatchId) {
                    queue.selectedBatchId = target.batchId;
                    queue.status = null;
                }
            }
            if (queue.selectedBatchId) {
                await this.refreshBatchStatus(false);
            } else {
                this.stopQueuePolling();
            }
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar los lotes encolados.");
        } finally {
            queue.loadingBatches = false;
        }
    }

    async selectInvoiceBatch(batchId) {
        const queue = this.state.facturacion.queue;
        if (queue.selectedBatchId === batchId) {
            return;
        }
        queue.selectedBatchId = batchId;
        queue.status = null;
        await this.refreshBatchStatus();
    }

    async refreshBatchStatus(showLoader = true) {
        const queue = this.state.facturacion.queue;
        const batchId = queue.selectedBatchId;
        if (!batchId) {
            return;
        }
        if (showLoader) {
            queue.loadingStatus = true;
        } else {
            queue.polling = true;
        }
        try {
            const status = await this.orm.silent.call(
                "lqa.accounting.service",
                "get_invoice_batch_status",
                [batchId]
            );
            queue.status = status;
            if (status.batch) {
                queue.batches = queue.batches.map((batch) =>
                    batch.batchId === status.batchId ? status.batch : batch
                );
            }
            this.syncQueuePolling();
        } catch (error) {
            this.stopQueuePolling();
            this.notifyError(error, "No se pudo consultar el estado del lote.");
        } finally {
            queue.loadingStatus = false;
            queue.polling = false;
        }
    }

    async trackBatch(batchId) {
        const target = String(batchId || "").trim();
        if (!target) {
            this.notification.add("Ingresá un Batch ID para seguir.", {
                type: "warning",
            });
            return;
        }
        this.state.facturacion.activeTab = "queue";
        this.state.facturacion.queue.selectedBatchId = target;
        this.state.facturacion.queue.status = null;
        await this.loadInvoiceBatches(target);
    }

    async trackBulkResultBatch() {
        const batchId =
            this.state.facturacion.bulk.result?.payload?.batchId ||
            this.state.facturacion.bulk.result?.batch?.batchId ||
            "";
        await this.trackBatch(batchId);
    }

    toggleQueueAutoRefresh() {
        const queue = this.state.facturacion.queue;
        queue.autoRefresh = !queue.autoRefresh;
        this.syncQueuePolling();
    }

    syncQueuePolling() {
        const queue = this.state.facturacion.queue;
        const isLive = ["queued", "running"].includes(queue.status?.state);
        if (!queue.autoRefresh || !isLive || this.state.facturacion.activeTab !== "queue") {
            this.stopQueuePolling();
            return;
        }
        if (this.queueTimer) {
            return;
        }
        this.queueTimer = window.setInterval(() => this.refreshBatchStatus(false), 5000);
    }

    stopQueuePolling() {
        if (this.queueTimer) {
            window.clearInterval(this.queueTimer);
            this.queueTimer = null;
        }
        this.state.facturacion.queue.polling = false;
    }

    async copyBatchId(batchId) {
        const value = String(batchId || "").trim();
        if (!value) {
            return;
        }
        try {
            await navigator.clipboard.writeText(value);
            this.notification.add("Batch ID copiado.", { type: "success" });
        } catch (_error) {
            this.notification.add("No se pudo copiar el Batch ID.", { type: "warning" });
        }
    }

    get queueFailedJobs() {
        const jobs = this.state.facturacion.queue.status?.jobs || [];
        return jobs.filter((job) =>
            ["failed", "blocked"].includes(String(job.status || job.state).toLowerCase())
        );
    }

    get queueProgressPercent() {
        const status = this.state.facturacion.queue.status;
        if (!status || !status.totalJobs) {
            return 0;
        }
        const done = (status.counts?.completed || 0) + (status.counts?.failed || 0);
        return Math.min(100, Math.round((done / status.totalJobs) * 100));
    }

    // ------------------------------------------------------------------
    // Comprobantes que no se pudieron facturar
    // ------------------------------------------------------------------

    async loadInvoiceIssues() {
        const issues = this.state.facturacion.issues;
        issues.loading = true;
        try {
            if (!issues.reasons.length) {
                const meta = await this.orm.silent.call(
                    "lqa.accounting.service",
                    "get_invoice_issue_reasons",
                    []
                );
                issues.reasons = meta.reasons || [];
                issues.statuses = meta.statuses || [];
            }
            issues.result = await this.orm.silent.call(
                "lqa.accounting.service",
                "get_invoice_issues",
                [
                    {
                        reason: issues.filters.reason || "",
                        status: issues.filters.status || "",
                        limit: Number(issues.filters.limit) || 100,
                    },
                ]
            );
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar los comprobantes bloqueados.");
        } finally {
            issues.loading = false;
        }
    }

    async filterIssuesByReason(reason) {
        const issues = this.state.facturacion.issues;
        issues.filters.reason = issues.filters.reason === reason ? "" : reason;
        await this.loadInvoiceIssues();
    }

    resetIssueFilters() {
        const issues = this.state.facturacion.issues;
        issues.filters.reason = "";
        issues.filters.status = "open";
        issues.filters.limit = 100;
        return this.loadInvoiceIssues();
    }

    async retryIssueTlqv(tlqvCode) {
        const code = String(tlqvCode || "").trim();
        if (!code) {
            return;
        }
        this.state.facturacion.activeTab = "create";
        this.state.facturacion.creationMode = "single";
        this.state.facturacion.invoice.form.tlqvCode = code;
        this.state.facturacion.invoice.form.dryRun = true;
        this.stopQueuePolling();
        await this.loadInvoiceCreationJobs();
        this.notification.add(
            `${code} cargado en el formulario. Simula antes de crear.`,
            { type: "info" }
        );
    }

    toggleDetail(key) {
        const map = this.state.facturacion.expandedDetails;
        map[key] = !map[key];
    }

    isDetailExpanded(key) {
        return Boolean(this.state.facturacion.expandedDetails[key]);
    }

    issueReasonLabel(reason) {
        return this.humanize(reason);
    }

    issueStatusClass(status) {
        const key = String(status || "").toLowerCase();
        if (key === "resolved") {
            return "is-green";
        }
        if (key === "ignored") {
            return "is-blue";
        }
        return "is-red";
    }

    issueStatusLabel(status) {
        const key = String(status || "").toLowerCase();
        return (
            {
                open: "Abierto",
                resolved: "Resuelto",
                ignored: "Ignorado",
            }[key] || this.humanize(status)
        );
    }

    // ------------------------------------------------------------------
    // Notas de credito
    //
    // Emitir es irreversible: sale con CAE de AFIP. El flujo obliga a
    // previsualizar antes de confirmar, y la confirmacion viaja explicita al
    // backend en vez de depender de un default.
    // ------------------------------------------------------------------

    setNotasCreditoTab(tab) {
        this.state.notasCredito.activeTab = tab;
        this.loadNotasCreditoTabData();
    }

    setNotasCreditoMode(mode) {
        this.state.notasCredito.mode = mode;
        this.state.notasCredito.preview = null;
        this.state.notasCredito.result = null;
    }

    async loadNotasCreditoTabData() {
        const tab = this.state.notasCredito.activeTab;
        if (tab === "runs") {
            await this.loadNotasCreditoBatches();
            return;
        }
        if (tab === "history") {
            await this.searchNotasCreditoHistory();
            return;
        }
        if (tab === "issues") {
            await this.loadNotasCreditoIssues();
        }
    }

    get notasCreditoCodes() {
        return String(this.state.notasCredito.form.tlqvCodes || "")
            .split(/[\s,;]+/)
            .map((code) => code.trim())
            .filter(Boolean);
    }

    get notasCreditoPreviewTotal() {
        const preview = this.state.notasCredito.preview;
        if (!preview) {
            return 0;
        }
        if (preview.kind === "single") {
            return Number(preview.item?.cancelledInvoice?.importeTotal || 0);
        }
        return 0;
    }

    get notasCreditoCanEmit() {
        const preview = this.state.notasCredito.preview;
        if (!preview) {
            return false;
        }
        return preview.kind === "single"
            ? preview.item?.status !== "blocked"
            : Boolean(preview.batchId);
    }

    async previewNotaCredito() {
        const nc = this.state.notasCredito;
        nc.result = null;
        nc.preview = null;
        if (nc.mode === "single") {
            const code = String(nc.form.tlqvCode || "").trim();
            if (!code) {
                this.notification.add("Ingresá un código TLQV.", { type: "warning" });
                return;
            }
            nc.previewing = true;
            try {
                const item = await this.orm.call(
                    "lqa.accounting.service",
                    "preview_nota_credito",
                    [{ tlqvCode: code, issueDate: nc.form.issueDate }]
                );
                nc.preview = { kind: "single", item };
            } catch (error) {
                this.notifyError(error, "No se pudo previsualizar la nota de crédito.");
            } finally {
                nc.previewing = false;
            }
            return;
        }

        const codes = this.notasCreditoCodes;
        if (!codes.length) {
            this.notification.add("Ingresá al menos un código TLQV.", { type: "warning" });
            return;
        }
        nc.previewing = true;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "start_nota_credito_bulk",
                [{ tlqvCodes: codes, dryRun: true, issueDate: nc.form.issueDate }]
            );
            nc.preview = {
                kind: "bulk",
                codes,
                batchId: result.payload?.batchId || "",
                payload: result.payload,
            };
            if (nc.preview.batchId) {
                nc.batch.batchId = nc.preview.batchId;
                await this.pollNotaCreditoBatch(nc.preview.batchId);
            }
        } catch (error) {
            this.notifyError(error, "No se pudo previsualizar el lote.");
        } finally {
            nc.previewing = false;
        }
    }

    openNotaCreditoConfirm() {
        if (!this.notasCreditoCanEmit) {
            return;
        }
        this.state.notasCredito.confirming = true;
    }

    closeNotaCreditoConfirm() {
        this.state.notasCredito.confirming = false;
    }

    async emitNotaCredito() {
        const nc = this.state.notasCredito;
        nc.emitting = true;
        try {
            if (nc.mode === "single") {
                const item = await this.orm.call(
                    "lqa.accounting.service",
                    "create_nota_credito",
                    [
                        {
                            tlqvCode: nc.preview.item.tlqvCode,
                            issueDate: nc.form.issueDate,
                            confirm: true,
                        },
                    ]
                );
                nc.result = { kind: "single", item };
                nc.preview = null;
                this.notification.add(
                    item.createdNumeroDocumento
                        ? `Nota de crédito ${item.createdNumeroDocumento} emitida.`
                        : "La ejecución terminó sin emitir.",
                    { type: item.createdNumeroDocumento ? "success" : "warning" }
                );
            } else {
                const result = await this.orm.call(
                    "lqa.accounting.service",
                    "start_nota_credito_bulk",
                    [
                        {
                            tlqvCodes: nc.preview.codes,
                            dryRun: false,
                            confirm: true,
                            issueDate: nc.form.issueDate,
                        },
                    ]
                );
                nc.result = { kind: "bulk", payload: result.payload };
                nc.preview = null;
                nc.batch.batchId = result.payload?.batchId || "";
                this.notification.add("Lote encolado. Seguí el avance abajo.", {
                    type: "success",
                });
                if (nc.batch.batchId) {
                    await this.pollNotaCreditoBatch(nc.batch.batchId);
                }
            }
        } catch (error) {
            this.notifyError(error, "No se pudo emitir la nota de crédito.");
        } finally {
            nc.emitting = false;
            nc.confirming = false;
        }
    }

    async pollNotaCreditoBatch(batchId) {
        const nc = this.state.notasCredito;
        const id = String(batchId || nc.batch.batchId || "").trim();
        if (!id) {
            return;
        }
        nc.batch.loading = true;
        try {
            const status = await this.orm.call(
                "lqa.accounting.service",
                "get_nota_credito_batch_status",
                [id]
            );
            nc.batch.batchId = id;
            nc.batch.status = status;
            // Mientras queden jobs sin resolver seguimos mirando; el backend
            // recomienda 2-3s y la cola procesa de a uno.
            if (status.found && Number(status.results?.pending || 0) > 0) {
                nc.batch.polling = true;
                this.clearNotaCreditoTimer();
                this.notaCreditoTimer = setTimeout(
                    () => this.pollNotaCreditoBatch(id),
                    3000
                );
            } else {
                nc.batch.polling = false;
                this.clearNotaCreditoTimer();
            }
        } catch (error) {
            nc.batch.polling = false;
            this.clearNotaCreditoTimer();
            this.notifyError(error, "No se pudo consultar el avance del lote.");
        } finally {
            nc.batch.loading = false;
        }
    }

    clearNotaCreditoTimer() {
        if (this.notaCreditoTimer) {
            clearTimeout(this.notaCreditoTimer);
            this.notaCreditoTimer = null;
        }
    }

    async loadNotasCreditoBatches() {
        const nc = this.state.notasCredito;
        nc.batches.loading = true;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "get_nota_credito_batches",
                [20]
            );
            nc.batches.items = result.batches || [];
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar las corridas.");
        } finally {
            nc.batches.loading = false;
        }
    }

    async searchNotasCreditoHistory(offset = 0) {
        const nc = this.state.notasCredito;
        nc.history.loading = true;
        nc.history.filters.offset = offset;
        try {
            nc.history.result = await this.orm.call(
                "lqa.accounting.service",
                "get_nota_credito_comprobantes",
                [{ ...nc.history.filters }]
            );
        } catch (error) {
            this.notifyError(error, "No se pudo cargar el historial.");
        } finally {
            nc.history.loading = false;
        }
    }

    async loadNotasCreditoIssues() {
        const nc = this.state.notasCredito;
        nc.issues.loading = true;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "get_nota_credito_issues",
                [{ status: nc.issues.status, limit: 100 }]
            );
            nc.issues.items = result.items || [];
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar las bloqueadas.");
        } finally {
            nc.issues.loading = false;
        }
    }

    notaCreditoStatusLabel(status) {
        return (
            {
                created: "Emitida",
                skipped: "Sin emitir",
                blocked: "Bloqueada",
                pending: "Pendiente",
            }[String(status || "").toLowerCase()] || this.humanize(status)
        );
    }

    notaCreditoStatusClass(status) {
        return (
            {
                created: "is-green",
                skipped: "is-muted",
                blocked: "is-red",
                pending: "is-amber",
            }[String(status || "").toLowerCase()] || "is-muted"
        );
    }

    selectInvoiceJob(job) {
        this.state.facturacion.invoice.selectedJob = job;
    }

    closeInvoiceJob() {
        this.state.facturacion.invoice.selectedJob = null;
    }

    invoiceModeLabel(job) {
        return job?.dryRun ? "Simulacion" : "Creacion en Xubio";
    }

    async loadInvoiceCreationJobs(preferJobId = false) {
        this.state.facturacion.invoice.loadingJobs = true;
        try {
            const jobs = await this.orm.call(
                "lqa.accounting.service",
                "get_invoice_creation_jobs",
                [100]
            );
            this.state.facturacion.invoice.jobs = jobs;
            // El detalle ahora es un modal, asi que solo se abre cuando el
            // usuario elige una fila o acaba de ejecutar algo. Antes caia en
            // jobs[0] y al entrar a la pantalla se mostraba el resultado de la
            // ultima corrida, de otro dia y sin que nadie lo pidiera.
            const current = this.state.facturacion.invoice.selectedJob;
            this.state.facturacion.invoice.selectedJob =
                (preferJobId && jobs.find((job) => job.id === preferJobId)) ||
                (current && jobs.find((job) => job.id === current.id)) ||
                null;
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar los registros de facturación.");
        } finally {
            this.state.facturacion.invoice.loadingJobs = false;
        }
    }

    async createInvoiceFromTlqv() {
        const form = this.state.facturacion.invoice.form;
        const tlqvCode = String(form.tlqvCode || "").trim().toUpperCase();
        if (!tlqvCode) {
            this.notification.add("Ingresá un TLQV para crear la factura.", {
                type: "warning",
            });
            return;
        }
        const issueDate = form.issueDate || this.formatInputDate(new Date());
        form.issueDate = issueDate;
        const precheck = this.state.facturacion.invoice.precheck;
        const liveWarning =
            precheck.code === tlqvCode && precheck.result?.hasLiveInvoice
                ? "\n\nATENCIÓN: este TLQV ya tiene una factura vigente en Xubio."
                : "";
        if (
            !form.dryRun &&
            !window.confirm(`¿Crear la factura en Xubio para ${tlqvCode}? El flujo se detiene antes de ARCA.${liveWarning}`)
        ) {
            return;
        }

        this.state.facturacion.invoice.running = true;
        try {
            const job = await this.orm.call(
                "lqa.accounting.service",
                "create_invoice_from_tlqv",
                [
                    {
                        tlqvCode,
                        issueDate,
                        dryRun: Boolean(form.dryRun),
                        note: form.note || "",
                    },
                ]
            );
            this.state.facturacion.invoice.selectedJob = job;
            await this.loadInvoiceCreationJobs(job.id);
            this.notification.add(
                job.state === "done"
                    ? "Factura procesada."
                    : "La ejecucion termino con observaciones.",
                { type: job.state === "done" ? "success" : "warning" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudo crear la factura desde TLQV.");
        } finally {
            this.state.facturacion.invoice.running = false;
        }
    }

    async openComprobantePdf(item) {
        const tlqvCode = this.comprobanteTlqvCode(item);
        if (!tlqvCode) {
            this.notification.add("Este comprobante no tiene TLQV para generar PDF.", {
                type: "warning",
            });
            return;
        }

        const pdfWindow = window.open("about:blank", "_blank");
        if (pdfWindow) {
            pdfWindow.document.write(
                "<!doctype html><title>Generando PDF</title><body style=\"font-family: sans-serif; padding: 24px;\">Generando comprobante...</body>"
            );
        }

        this.state.xubio.pdfLoadingTlqv = tlqvCode;
        try {
            const result = await this.orm.call(
                "lqa.accounting.service",
                "create_tlqv_document_cdn",
                [tlqvCode]
            );
            if (!result?.cdnUrl) {
                throw new Error("Invoice API no devolvio una URL de CDN.");
            }
            if (pdfWindow) {
                pdfWindow.location.href = result.cdnUrl;
            } else {
                window.open(result.cdnUrl, "_blank", "noopener");
            }
        } catch (error) {
            if (pdfWindow) {
                pdfWindow.close();
            }
            this.notifyError(error, "No se pudo generar el PDF en CDN.");
        } finally {
            if (this.state.xubio.pdfLoadingTlqv === tlqvCode) {
                this.state.xubio.pdfLoadingTlqv = "";
            }
        }
    }

    canGenerateComprobantePdf(item) {
        return Boolean(this.comprobanteTlqvCode(item));
    }

    comprobanteTlqvCode(item) {
        return String(item?.tlqvCode || "").trim();
    }

    clearComprobantesFilters() {
        Object.assign(this.state.xubio.filters, {
            tlqvCode: "",
            numeroDocumento: "",
            clienteCodigo: "",
            mlOrderId: "",
            documentKind: "",
            fechaDesde: "",
            fechaHasta: "",
            offset: 0,
        });
        this.searchComprobantes();
    }

    previousComprobantesPage() {
        const pagination = this.state.xubio.result.pagination;
        if (!pagination.has_previous) {
            return;
        }
        const offset = Math.max(Number(pagination.offset || 0) - Number(pagination.limit || 50), 0);
        this.searchComprobantes(offset);
    }

    nextComprobantesPage() {
        const pagination = this.state.xubio.result.pagination;
        if (!pagination.has_next) {
            return;
        }
        this.searchComprobantes(Number(pagination.next_offset || 0));
    }

    stateLabel(value) {
        const key = String(value || "").toLowerCase();
        return (
            {
                done: "Listo",
                completed: "Completado",
                partial: "Parcial",
                failed: "Fallido",
                error: "Error",
                blocked: "Bloqueado",
                processing: "Procesando",
                queued: "En cola",
                success: "Creado",
                issue: "Con issue",
                skipped: "Omitido",
                created: "Creada",
                running: "Procesando",
                expired: "Purgado",
                active: "Activo",
                waiting: "En espera",
                delayed: "Demorado",
                paused: "Pausado",
                pending: "Pendiente",
            }[key] || this.humanize(value)
        );
    }

    stateClass(value) {
        const key = String(value || "").toLowerCase();
        if (["done", "success", "completed", "created"].includes(key)) {
            return "is-green";
        }
        if (
            [
                "partial",
                "issue",
                "skipped",
                "queued",
                "processing",
                "running",
                "active",
                "waiting",
                "delayed",
                "paused",
                "pending",
            ].includes(key)
        ) {
            return "is-amber";
        }
        if (["failed", "error", "blocked", "expired"].includes(key)) {
            return "is-red";
        }
        return "is-blue";
    }

    formatNumber(value) {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) {
            return "0";
        }
        return new Intl.NumberFormat("es-AR").format(numericValue);
    }

    formatCurrency(value) {
        const numericValue = Number(value);
        if (!Number.isFinite(numericValue)) {
            return "-";
        }
        return new Intl.NumberFormat("es-AR", {
            style: "currency",
            currency: "ARS",
            maximumFractionDigits: 0,
        }).format(numericValue);
    }

    formatDate(value) {
        if (!value) {
            return "-";
        }
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return value;
        }
        return new Intl.DateTimeFormat("es-AR", {
            dateStyle: "short",
            timeStyle: "short",
        }).format(date);
    }

    formatDateOnly(value) {
        if (!value) {
            return "-";
        }
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return value;
        }
        // Son fechas de calendario (emision, vencimiento): Madre las manda a
        // medianoche UTC y en hora argentina caian el dia anterior.
        return new Intl.DateTimeFormat("es-AR", {
            dateStyle: "short",
            timeZone: "UTC",
        }).format(date);
    }

    formatBool(value) {
        return value ? "Si" : "No";
    }

    formatJson(value) {
        try {
            return JSON.stringify(value || {}, null, 2);
        } catch (_error) {
            return String(value || "");
        }
    }

    downloadBase64File(filename, content, mimetype) {
        const anchor = document.createElement("a");
        anchor.href = `data:${mimetype || "application/octet-stream"};base64,${content}`;
        anchor.download = filename || "xubio-comprobantes.xlsx";
        document.body.appendChild(anchor);
        anchor.click();
        document.body.removeChild(anchor);
    }

    humanize(value) {
        const cleanValue = String(value || "").trim();
        if (!cleanValue) {
            return "Sin dato";
        }
        return cleanValue
            .toLowerCase()
            .replace(/[_-]+/g, " ")
            .replace(/\b\w/g, (letter) => letter.toUpperCase());
    }

    notifyError(error, fallback) {
        const message =
            error?.data?.message ||
            error?.message ||
            error?.toString?.() ||
            fallback;
        this.notification.add(message, { type: "danger" });
    }
}

registry.category("actions").add("lqa_admin_panel.accounting", LqaAccounting);
