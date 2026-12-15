/** @odoo-module **/

import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const defaultProductFilters = () => ({
    page: 1,
    limit: "20",
    brand: "",
    categoryId: "",
    minPrice: "",
    maxPrice: "",
    minStock: "",
    maxStock: "",
    minVisits: "",
    maxVisits: "",
    minOrders: "",
    maxOrders: "",
    sortBy: "",
    sortOrder: "asc",
    sortKey: "",
});

// Campos que cuentan como "filtro activo" para el badge del boton Filtros.
const FILTER_KEYS = [
    "brand",
    "categoryId",
    "minPrice",
    "maxPrice",
    "minStock",
    "maxStock",
    "minVisits",
    "maxVisits",
    "minOrders",
    "maxOrders",
];

// Tiene que coincidir con CATALOG_RESYNC_BATCH del servicio.
const RESYNC_BATCH = 20;
// Tandas fallidas seguidas antes de frenar: si Catalog Sync esta caido, no
// tiene sentido insistir con las que quedan.
const RESYNC_MAX_FAILURES = 3;

const emptyCatalogState = () => ({
    folderId: "",
    checking: false,
    checked: 0,
    missing: [],
    // Los que Mercado Libre no devolvio: insistir enseguida no cambia nada.
    notFound: [],
    syncing: false,
    stopping: false,
    syncTotal: 0,
    syncDone: 0,
});

export class LqaRetailersPublisher extends Component {
    static template = "lqa_admin_panel.RetailersPublisher";

    setup() {
        this.notification = useService("notification");
        this.orm = useService("orm");
        this.action = useService("action");
        this.fileInput = null;
        this.state = useState({
            folders: [],
            products: [],
            pagination: {},
            selectedFolderId: "",
            selectedProductIds: {},
            loadingFolders: true,
            loadingProducts: false,
            creatingFolder: false,
            addingManual: false,
            importingFile: false,
            deletingProducts: false,
            downloadingTemplate: false,
            confirmDelete: false,
            filtersOpen: false,
            filters: defaultProductFilters(),
            newFolderName: "",
            folderQuery: "",
            addOpen: false,
            copiedId: false,
            confirmDeleteFolder: false,
            deletingFolder: false,
            deleteFolderTyped: "",
            manual: {
                productId: "",
                sellerSku: "",
            },
            upload: {
                name: "",
                content: "",
            },
            catalog: emptyCatalogState(),
        });
        // Cambia con cada carpeta: lo que siga corriendo para otra se descarta.
        this.catalogToken = 0;
        // Resultado de la revision por carpeta, mientras dure la pantalla.
        this.catalogCache = new Map();
        // Datos recien traidos: la copia que lee el panel tarda hasta 30 min.
        this.resynced = new Map();
        onWillUnmount(() => {
            this.catalogToken++;
        });

        // Sin await: la vista se dibuja al instante con su estado de carga y los
        // datos llegan despues. Esperarlos dejaba congelada la pantalla anterior
        // (con el overlay de carga) hasta que respondia el servidor.
        onWillStart(() => {
            this.lqaInitialLoad = (async () => {
                await this.loadFolders();
            })();
        });
    }

    get selectedFolder() {
        return this.state.folders.find(
            (folder) => String(folder.id) === String(this.state.selectedFolderId)
        );
    }

    get filteredFolders() {
        const query = this.state.folderQuery.trim().toLowerCase();
        if (!query) {
            return this.state.folders;
        }
        return this.state.folders.filter(
            (folder) =>
                String(folder.name || "").toLowerCase().includes(query) ||
                String(folder.id) === query.replace(/^#/, "")
        );
    }

    get activeFilterCount() {
        return FILTER_KEYS.filter((key) => String(this.state.filters[key] ?? "").trim())
            .length;
    }

    get rangeLabel() {
        const { page = 1, limit = 20, total = 0 } = this.state.pagination;
        if (!total) {
            return "";
        }
        const from = (page - 1) * limit + 1;
        const to = Math.min(page * limit, total);
        return `${this.formatNumber(from)}–${this.formatNumber(to)} de ${this.formatNumber(total)}`;
    }

    // Conteo desconocido (null) tambien pide tipear el nombre: desconocido
    // puede ser una carpeta de 30.000 productos.
    get folderNeedsTypedConfirm() {
        return this.selectedFolder?.product_count !== 0;
    }

    get canDeleteFolder() {
        if (!this.selectedFolder) {
            return false;
        }
        if (!this.folderNeedsTypedConfirm) {
            return true;
        }
        return this.state.deleteFolderTyped.trim() === String(this.selectedFolder.name).trim();
    }

    get selectedProductIds() {
        return Object.keys(this.state.selectedProductIds).filter(
            (productId) => this.state.selectedProductIds[productId]
        );
    }

    get selectableProducts() {
        return this.state.products.filter((product) => product.delete_id);
    }

    get allCurrentProductsSelected() {
        return (
            this.selectableProducts.length > 0 &&
            this.selectableProducts.every(
                (product) => this.state.selectedProductIds[product.delete_id]
            )
        );
    }

    get catalogNotice() {
        const catalog = this.state.catalog;
        return Boolean(catalog.syncing || catalog.missing.length || catalog.notFound.length);
    }

    get syncPercent() {
        const { syncDone, syncTotal } = this.state.catalog;
        return syncTotal ? Math.round((syncDone / syncTotal) * 100) : 0;
    }

    async refreshAll() {
        this.catalogCache.clear();
        this.resetCatalog();
        await this.loadFolders();
    }

    resetCatalog() {
        this.catalogToken++;
        this.state.catalog = emptyCatalogState();
    }

    recheckCatalog() {
        if (this.selectedFolder) {
            this.catalogCache.delete(String(this.selectedFolder.id));
        }
        this.resetCatalog();
        this.checkCatalog();
    }

    // Recorre la carpeta de a 200 y junta los que Catalog Sync no tiene. Es un
    // aviso: si falla, la carpeta se usa igual que siempre.
    async checkCatalog() {
        const folder = this.selectedFolder;
        if (!folder) {
            return;
        }
        const folderId = String(folder.id);
        if (this.state.catalog.folderId === folderId) {
            return;
        }
        this.resetCatalog();
        const token = this.catalogToken;
        const catalog = this.state.catalog;
        catalog.folderId = folderId;
        const cached = this.catalogCache.get(folderId);
        if (cached) {
            catalog.missing = [...cached.missing];
            catalog.notFound = [...cached.notFound];
            return;
        }
        catalog.checking = true;
        const missing = new Set();
        try {
            for (let page = 1, pages = 1; page <= pages; page++) {
                const result = await this.orm.silent.call(
                    "lqa.retailers.publisher.service",
                    "check_folder_catalog",
                    [folder.id, page]
                );
                if (token !== this.catalogToken) {
                    return;
                }
                if (!result.configured) {
                    return;
                }
                pages = result.total_pages;
                catalog.checked += result.checked;
                result.missing.forEach((id) => missing.add(id));
            }
            catalog.missing = [...missing];
            this.rememberCatalog();
        } catch {
            // Se puede volver a intentar con Actualizar.
        } finally {
            if (token === this.catalogToken) {
                catalog.checking = false;
            }
        }
    }

    rememberCatalog() {
        const { folderId, missing, notFound } = this.state.catalog;
        this.catalogCache.set(folderId, { missing: [...missing], notFound: [...notFound] });
    }

    async resyncMissing() {
        const catalog = this.state.catalog;
        if (catalog.syncing) {
            return;
        }
        const pending = [...catalog.missing, ...catalog.notFound];
        if (!pending.length) {
            return;
        }
        const token = this.catalogToken;
        catalog.missing = pending;
        catalog.notFound = [];
        catalog.syncing = true;
        catalog.stopping = false;
        catalog.syncTotal = pending.length;
        catalog.syncDone = 0;
        let received = 0;
        let failures = 0;
        let lastError = null;
        for (let index = 0; index < pending.length; index += RESYNC_BATCH) {
            if (catalog.stopping || failures >= RESYNC_MAX_FAILURES) {
                break;
            }
            const batch = pending.slice(index, index + RESYNC_BATCH);
            try {
                const result = await this.orm.silent.call(
                    "lqa.retailers.publisher.service",
                    "resync_products",
                    [batch]
                );
                failures = 0;
                result.products.forEach((product) =>
                    this.resynced.set(product.product_id, product)
                );
                received += result.products.length;
                // Otra carpeta, u otra pantalla: lo que llego ya quedo guardado.
                if (token !== this.catalogToken) {
                    return;
                }
                const solved = new Set(batch);
                catalog.missing = catalog.missing.filter((id) => !solved.has(id));
                catalog.notFound.push(...result.not_found);
                this.rememberCatalog();
                this.applyResynced();
            } catch (error) {
                failures++;
                lastError = error;
                if (token !== this.catalogToken) {
                    return;
                }
            }
            catalog.syncDone += batch.length;
        }
        catalog.syncing = false;
        catalog.stopping = false;
        if (received) {
            this.notification.add(
                `Llegaron los datos de ${this.formatNumber(received)} ${
                    received === 1 ? "producto" : "productos"
                }.`,
                { type: "success" }
            );
        }
        if (lastError) {
            this.notifyError(lastError, "No se pudieron traer los datos de algunos productos.");
        }
    }

    stopResync() {
        this.state.catalog.stopping = true;
    }

    applyResynced() {
        for (const product of this.state.products) {
            const fresh = this.resynced.get(String(product.product_id).toUpperCase());
            if (fresh && product.catalog_state) {
                product.title = fresh.title || product.title;
                product.price = fresh.price;
                product.stock = fresh.stock;
                product.catalog_state = "synced";
            }
        }
    }

    productTitle(product) {
        if (product.catalog_state === "missing") {
            return "Sin datos en Catalog Sync";
        }
        if (product.catalog_state === "fresh") {
            return "Datos recién traídos";
        }
        return product.title;
    }

    async loadFolders(preferredFolderId = this.state.selectedFolderId) {
        this.state.loadingFolders = true;
        try {
            // Sin conteos: la lista sale enseguida y los numeros llegan aparte.
            const folders = await this.orm.call(
                "lqa.retailers.publisher.service",
                "get_folders",
                [false]
            );
            this.state.folders = folders || [];
            this.loadFolderCounts();
            const preferredExists = this.state.folders.some(
                (folder) => String(folder.id) === String(preferredFolderId)
            );
            if (preferredExists) {
                this.state.selectedFolderId = String(preferredFolderId);
            } else if (this.state.folders.length) {
                this.state.selectedFolderId = String(this.state.folders[0].id);
            } else {
                this.state.selectedFolderId = "";
            }
            await this.loadFolderProducts();
        } catch (error) {
            this.notifyError(error, "No se pudieron cargar las carpetas de Madre.");
        } finally {
            this.state.loadingFolders = false;
        }
    }

    // En silencio (sin indicador de carga): completa numeros, no bloquea nada.
    async loadFolderCounts() {
        const ids = this.state.folders.map((folder) => folder.id);
        if (!ids.length) {
            return;
        }
        try {
            const counts = await this.orm.silent.call(
                "lqa.retailers.publisher.service",
                "get_folder_counts",
                [ids]
            );
            for (const folder of this.state.folders) {
                const count = counts?.[String(folder.id)];
                // La seleccionada ya trae el total exacto de su paginacion.
                if (count !== undefined && !(this.isSelectedFolder(folder) && folder.product_count !== null)) {
                    folder.product_count = count;
                }
            }
        } catch {
            // Sin conteos la lista sigue usable: muestra un guion.
        }
    }

    async selectFolder(folder) {
        if (String(folder.id) === String(this.state.selectedFolderId)) {
            return;
        }
        this.state.selectedFolderId = String(folder.id);
        this.state.filters = defaultProductFilters();
        this.state.filtersOpen = false;
        this.state.addOpen = false;
        this.state.copiedId = false;
        this.resetCatalog();
        this.clearProductSelection();
        await this.loadFolderProducts();
    }

    async loadFolderProducts() {
        if (!this.selectedFolder) {
            this.state.products = [];
            this.state.pagination = {};
            this.resetCatalog();
            return;
        }
        this.state.loadingProducts = true;
        try {
            const response = await this.orm.call(
                "lqa.retailers.publisher.service",
                "get_folder_products",
                [this.selectedFolder.id, { ...this.state.filters }]
            );
            this.state.products = response.products || [];
            this.state.pagination = response.pagination || {};
            this.state.filters.page = this.state.pagination.page || 1;
            this.applyResynced();
            this.checkCatalog();
            // Con filtros, total es lo que matchea, no lo que tiene la carpeta.
            if (!this.activeFilterCount) {
                this.selectedFolder.product_count = this.state.pagination.total || 0;
            }
        } catch (error) {
            this.state.products = [];
            this.state.pagination = {};
            this.notifyError(error, "No se pudieron cargar los productos de la carpeta.");
        } finally {
            this.state.loadingProducts = false;
        }
    }

    async createFolder() {
        const name = this.state.newFolderName.trim();
        if (!name) {
            this.notification.add("Ingresá un nombre para la carpeta.", {
                type: "warning",
            });
            return;
        }
        this.state.creatingFolder = true;
        try {
            const created = await this.orm.call(
                "lqa.retailers.publisher.service",
                "create_folder",
                [name]
            );
            this.state.newFolderName = "";
            this.state.folderQuery = "";
            this.state.filters = defaultProductFilters();
            await this.loadFolders(created?.id || "");
            // Una carpeta nueva esta vacia: lo siguiente es cargarle productos.
            this.state.addOpen = true;
            this.notification.add(`Carpeta "${name}" creada.`, { type: "success" });
        } catch (error) {
            this.notifyError(error, "No se pudo crear la carpeta.");
        } finally {
            this.state.creatingFolder = false;
        }
    }

    async addManualProduct() {
        if (!this.selectedFolder) {
            this.notification.add("Seleccioná una carpeta.", { type: "warning" });
            return;
        }
        const folderId = this.selectedFolder.id;
        const productId = this.state.manual.productId.trim();
        const sellerSku = this.state.manual.sellerSku.trim();
        if (!productId || !sellerSku) {
            this.notification.add("Completá productId y sellerSku.", {
                type: "warning",
            });
            return;
        }
        this.state.addingManual = true;
        try {
            const result = await this.orm.call(
                "lqa.retailers.publisher.service",
                "add_products",
                [folderId, [{ productId, sellerSku }]]
            );
            this.state.manual.productId = "";
            this.state.manual.sellerSku = "";
            this.state.filters.page = 1;
            await this.loadFolderProducts();
            this.recheckCatalog();
            this.notification.add(
                `${this.formatNumber(result.count)} producto agregado a la carpeta.`,
                { type: "success" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudo agregar el producto.");
        } finally {
            this.state.addingManual = false;
        }
    }

    async onFileChange(event) {
        const file = event.target.files?.[0];
        this.fileInput = event.target;
        if (!file) {
            this.clearUpload();
            return;
        }
        if (!file.name.toLowerCase().endsWith(".xlsx")) {
            this.clearUpload();
            this.notification.add("Seleccioná un archivo de Excel XLSX.", {
                type: "warning",
            });
            return;
        }
        try {
            const dataUrl = await this.readFileAsDataUrl(file);
            this.state.upload.name = file.name;
            this.state.upload.content = dataUrl.split(",", 2)[1] || "";
        } catch {
            this.clearUpload();
            this.notification.add("No se pudo leer el archivo.", { type: "danger" });
        }
    }

    async importFile() {
        if (!this.selectedFolder) {
            this.notification.add("Seleccioná una carpeta.", { type: "warning" });
            return;
        }
        if (!this.state.upload.content) {
            this.notification.add("Seleccioná un archivo de Excel XLSX.", {
                type: "warning",
            });
            return;
        }
        const folderId = this.selectedFolder.id;
        this.state.importingFile = true;
        try {
            const result = await this.orm.call(
                "lqa.retailers.publisher.service",
                "import_products",
                [folderId, this.state.upload.name, this.state.upload.content]
            );
            this.clearUpload();
            this.state.filters.page = 1;
            await this.loadFolderProducts();
            this.recheckCatalog();
            this.notification.add(
                `${this.formatNumber(result.count)} productos agregados en ${this.formatNumber(result.batches)} lote(s).`,
                { type: "success" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudo importar el archivo.");
        } finally {
            this.state.importingFile = false;
        }
    }

    async downloadTemplate() {
        this.state.downloadingTemplate = true;
        try {
            const result = await this.orm.call(
                "lqa.retailers.publisher.service",
                "download_import_template",
                []
            );
            this.downloadBase64File(result.filename, result.content, result.mimetype);
        } catch (error) {
            this.notifyError(error, "No se pudo descargar la plantilla de Excel.");
        } finally {
            this.state.downloadingTemplate = false;
        }
    }

    toggleFilters() {
        this.state.filtersOpen = !this.state.filtersOpen;
    }

    async applyProductFilters() {
        this.state.filters.page = 1;
        this.clearProductSelection();
        await this.loadFolderProducts();
    }

    async clearProductFilters() {
        const { sortKey, sortBy, sortOrder, limit } = this.state.filters;
        this.state.filters = { ...defaultProductFilters(), sortKey, sortBy, sortOrder, limit };
        this.clearProductSelection();
        await this.loadFolderProducts();
    }

    // El select de orden combina campo y direccion ("price:desc"); madre los
    // recibe separados y solo acepta price | stock | visits | soldQuantity.
    async applySort() {
        const [sortBy = "", sortOrder = "desc"] = String(this.state.filters.sortKey || "").split(":");
        this.state.filters.sortBy = sortBy;
        this.state.filters.sortOrder = sortBy ? sortOrder : "asc";
        await this.applyProductFilters();
    }

    toggleAdd() {
        this.state.addOpen = !this.state.addOpen;
    }

    async copyFolderId() {
        if (!this.selectedFolder) {
            return;
        }
        try {
            await navigator.clipboard.writeText(String(this.selectedFolder.id));
            this.state.copiedId = true;
            setTimeout(() => {
                this.state.copiedId = false;
            }, 1600);
        } catch {
            this.notification.add(`ID de la carpeta: ${this.selectedFolder.id}`, {
                type: "info",
            });
        }
    }

    openPublish() {
        if (!this.selectedFolder) {
            return;
        }
        this.action.doAction("lqa_admin_panel.action_lqa_retailers_publisher_execute", {
            additionalContext: { lqa_publisher_folder_id: this.selectedFolder.id },
        });
    }

    openDeleteFolder() {
        this.state.deleteFolderTyped = "";
        this.state.confirmDeleteFolder = true;
    }

    closeDeleteFolder() {
        if (!this.state.deletingFolder) {
            this.state.confirmDeleteFolder = false;
        }
    }

    async confirmDeleteFolder() {
        if (!this.selectedFolder || !this.canDeleteFolder) {
            return;
        }
        const { id, name } = this.selectedFolder;
        this.state.deletingFolder = true;
        try {
            await this.orm.call(
                "lqa.retailers.publisher.service",
                "delete_folder",
                [id, true]
            );
            this.state.confirmDeleteFolder = false;
            this.state.addOpen = false;
            this.clearProductSelection();
            await this.loadFolders("");
            this.notification.add(`Carpeta "${name}" eliminada.`, { type: "success" });
        } catch (error) {
            this.notifyError(error, "No se pudo eliminar la carpeta.");
        } finally {
            this.state.deletingFolder = false;
        }
    }

    async previousProductsPage() {
        this.state.filters.page = Math.max(
            Number(this.state.pagination.page || 1) - 1,
            1
        );
        this.clearProductSelection();
        await this.loadFolderProducts();
    }

    async nextProductsPage() {
        this.state.filters.page = Number(this.state.pagination.page || 1) + 1;
        this.clearProductSelection();
        await this.loadFolderProducts();
    }

    toggleProduct(product) {
        if (!product.delete_id) {
            return;
        }
        this.state.selectedProductIds[product.delete_id] =
            !this.state.selectedProductIds[product.delete_id];
    }

    toggleCurrentPage() {
        const shouldSelect = !this.allCurrentProductsSelected;
        for (const product of this.selectableProducts) {
            this.state.selectedProductIds[product.delete_id] = shouldSelect;
        }
    }

    clearProductSelection() {
        this.state.selectedProductIds = {};
    }

    openDeleteConfirmation() {
        if (!this.selectedProductIds.length) {
            return;
        }
        this.state.confirmDelete = true;
    }

    closeDeleteConfirmation() {
        if (!this.state.deletingProducts) {
            this.state.confirmDelete = false;
        }
    }

    async confirmDeleteProducts() {
        if (!this.selectedFolder || !this.selectedProductIds.length) {
            return;
        }
        const folderId = this.selectedFolder.id;
        const productIds = [...this.selectedProductIds];
        this.state.deletingProducts = true;
        try {
            const result = await this.orm.call(
                "lqa.retailers.publisher.service",
                "delete_products",
                [folderId, productIds]
            );
            this.state.confirmDelete = false;
            this.clearProductSelection();
            await this.loadFolderProducts();
            if (!this.state.products.length && this.state.filters.page > 1) {
                this.state.filters.page -= 1;
                await this.loadFolderProducts();
            }
            this.recheckCatalog();
            this.notification.add(
                `${this.formatNumber(result.count)} productos eliminados de la carpeta.`,
                { type: "success" }
            );
        } catch (error) {
            this.notifyError(error, "No se pudieron eliminar los productos.");
        } finally {
            this.state.deletingProducts = false;
        }
    }

    clearUpload() {
        this.state.upload.name = "";
        this.state.upload.content = "";
        if (this.fileInput) {
            this.fileInput.value = "";
        }
    }

    readFileAsDataUrl(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ""));
            reader.onerror = () => reject(reader.error);
            reader.readAsDataURL(file);
        });
    }

    downloadBase64File(filename, content, mimetype) {
        const binary = window.atob(content || "");
        const bytes = new Uint8Array(binary.length);
        for (let index = 0; index < binary.length; index++) {
            bytes[index] = binary.charCodeAt(index);
        }
        const blob = new Blob([bytes], { type: mimetype });
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = filename || "retailers-publicador-productos.xlsx";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        URL.revokeObjectURL(url);
    }

    isSelectedFolder(folder) {
        return String(folder.id) === String(this.state.selectedFolderId);
    }

    isProductSelected(product) {
        return Boolean(
            product.delete_id && this.state.selectedProductIds[product.delete_id]
        );
    }

    productUrl(product) {
        const match = String(product.product_id || "").match(/^MLA-?(\d+)$/i);
        return match ? `https://articulo.mercadolibre.com.ar/MLA-${match[1]}` : false;
    }

    // madre guarda las miniaturas como http://; en un panel https el navegador
    // las bloquea o las marca como contenido mixto.
    secureImage(url) {
        return String(url || "").replace(/^http:\/\//i, "https://");
    }

    formatCount(value) {
        return value === null || value === undefined ? "—" : this.formatNumber(value);
    }

    formatNumber(value) {
        const numericValue = Number(value);
        return new Intl.NumberFormat("es-AR").format(
            Number.isFinite(numericValue) ? numericValue : 0
        );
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

    notifyError(error, fallback) {
        this.notification.add(error?.data?.message || fallback, {
            type: "danger",
        });
    }
}

registry
    .category("actions")
    .add("lqa_admin_panel.retailers_publisher", LqaRetailersPublisher);
