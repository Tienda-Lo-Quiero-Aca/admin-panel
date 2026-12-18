/** @odoo-module **/

import { onMounted, onWillStart, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { useBus, useService } from "@web/core/utils/hooks";
import { NavBar } from "@web/webclient/navbar/navbar";
import { LoadingIndicator } from "@web/webclient/loading_indicator/loading_indicator";
import { user } from "@web/core/user";

// ---------------------------------------------------------------- precarga
//
// La primera vez que se abre cada seccion, Odoo pide su definicion a
// /web/action/load (~200 ms) antes de dibujar nada; despues la cachea. Al
// abrir el panel se precargan todas las del sidebar en un momento ocioso, asi
// el primer click ya no espera. Esas llamadas no prenden el indicador de
// carga: el usuario no pidio nada.
let lqaPrefetching = false;
const lqaPrefetchRequestIds = new Set();

patch(LoadingIndicator.prototype, {
    requestCall(ev) {
        const detail = ev?.detail;
        if (lqaPrefetching && detail?.url === "/web/action/load") {
            lqaPrefetchRequestIds.add(detail.data?.id);
            return;
        }
        return super.requestCall(...arguments);
    },
    responseCall(ev) {
        const id = ev?.detail?.data?.id;
        if (lqaPrefetchRequestIds.delete(id)) {
            return;
        }
        return super.responseCall(...arguments);
    },
});

patch(NavBar.prototype, {
    setup() {
        super.setup(...arguments);
        this.lqaOrm = useService("orm");
        this.lqaNotification = useService("notification");
        this.lqaNavigation = useState({
            mobileOpen: false,
            collapsed: this.lqaReadCollapsed(),
            expanded: {},
            panelRootMenuId: false,
            favoriteMenuIds: {},
            favoritePending: {},
            activeAreaCode: false,
            activeAreaMenuId: false,
            isRootDashboard: false,
            routeTick: 0,
        });
        // El item marcado se deduce de la accion abierta, que no es estado
        // reactivo: sin esto el sidebar solo se redibujaba si lo arrastraba el
        // webclient, y al navegar quedaba marcada la pantalla anterior.
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", () => {
            this.lqaNavigation.routeTick += 1;
        });
        useBus(this.env.bus, "lqa-dashboard-context-changed", ({ detail }) => {
            this.lqaNavigation.activeAreaCode = detail?.areaCode || false;
            this.lqaNavigation.activeAreaMenuId = detail?.areaMenuId || false;
            this.lqaNavigation.isRootDashboard = Boolean(detail?.isRootDashboard);
        });
        onWillStart(async () => {
            await this.lqaLoadFavorites();
        });
        onMounted(() => {
            document.body.classList.toggle(
                "o_lqa_sidebar_collapsed",
                this.lqaNavigation.collapsed
            );
            this.lqaSchedulePrefetch();
        });
    },

    // El navbar de Odoo esta oculto en todo el panel, asi que el pie del
    // sidebar pasa a ser el unico lugar con identidad de usuario y logout.
    get lqaUserName() {
        return user.name || user.login || "Usuario";
    },

    get lqaUserInitial() {
        return (this.lqaUserName || "?").trim().charAt(0).toUpperCase();
    },

    get lqaCompanyName() {
        return user.activeCompany?.name || "";
    },

    get lqaShouldShowSidebar() {
        return this.lqaSidebarSections.length > 0;
    },

    // El contexto de area llega por bus desde el componente dashboard, que no
    // lo limpia al desmontarse. Al navegar a una client action que no es el
    // dashboard -- toda Administracion, por ejemplo -- los valores quedan
    // pegados del ultimo dashboard visitado: el sidebar se creia en el
    // dashboard raiz y devolvia lista vacia, o mostraba el menu de otra area.
    // Solo los damos por validos mientras la accion en pantalla siga siendo el
    // dashboard; si no, resolvemos el area desde la accion actual.
    get lqaContextIsFresh() {
        const tag = String(this.lqaCurrentAction()?.tag || "").toLowerCase();
        return tag === "lqa_admin_panel.dashboard";
    },

    get lqaSidebarSections() {
        if (this.lqaNavigation.isRootDashboard && this.lqaContextIsFresh) {
            // Sin el navbar de Odoo el sidebar es la unica navegacion
            // persistente, asi que en el dashboard raiz mostramos las areas
            // en vez de dejar el rail vacio.
            return this.lqaPanelRootSections();
        }
        const contextualArea = this.lqaActiveAreaFromContext();
        if (contextualArea?.childrenTree?.length) {
            return contextualArea.childrenTree;
        }
        const directArea = this.lqaCurrentAreaMenu();
        if (directArea?.childrenTree?.length) {
            return directArea.childrenTree;
        }
        const rootSections = this.lqaPanelRootSections();
        if (rootSections.length) {
            const activeArea = this.lqaActiveAreaSection(rootSections);
            if (!activeArea) {
                return [];
            }
            return activeArea.childrenTree?.length
                ? activeArea.childrenTree
                : [activeArea];
        }
        return [];
    },

    lqaActiveAreaFromContext() {
        if (!this.lqaContextIsFresh) {
            return null;
        }
        const menuId = Number(this.lqaNavigation.activeAreaMenuId || 0);
        if (menuId && this.menuService?.getMenu) {
            try {
                const menu = this.menuService.getMenu(menuId);
                if (this.lqaIsAreaMenu(menu)) {
                    return menu;
                }
            } catch {
                // The menu tree may still be loading; fall through to code lookup.
            }
        }
        const areaCode = String(this.lqaNavigation.activeAreaCode || "").toLowerCase();
        if (!areaCode) {
            return null;
        }
        return (
            this.lqaPanelRootSections().find(
                (section) => this.lqaAreaCodeForMenu(section) === areaCode
            ) || null
        );
    },

    lqaCurrentAreaMenu() {
        return (
            [this.lqaCurrentMenu(), this.currentApp].find((menu) =>
                this.lqaIsAreaMenu(menu)
            ) || null
        );
    },

    lqaIsAreaMenu(menu) {
        return Boolean(this.lqaAreaCodeForMenu(menu));
    },

    lqaAreaCodeForMenu(menu) {
        const name = String(menu?.name || "").trim().toLowerCase();
        if (name === "comercial") {
            return "comercial";
        }
        if (name === "administracion") {
            return "administracion";
        }
        if (name === "configuracion" || name === "configuraciones") {
            return "configuracion";
        }
        return "";
    },

    lqaPanelRootSections() {
        const panelRoot = this.lqaPanelRootMenu();
        if (Array.isArray(panelRoot?.childrenTree) && panelRoot.childrenTree.length) {
            return panelRoot.childrenTree;
        }
        if (
            this.lqaIsPanelRootMenu(this.currentApp) &&
            Array.isArray(this.currentApp?.childrenTree) &&
            this.currentApp.childrenTree.length
        ) {
            return this.currentApp.childrenTree;
        }
        if (
            this.lqaIsPanelRootMenu(this.currentApp) &&
            Array.isArray(this.currentAppSections) &&
            this.currentAppSections.length
        ) {
            return this.currentAppSections;
        }
        return [];
    },

    lqaIsPanelRootMenu(menu) {
        const menuId = Number(menu?.id || 0);
        const rootId = Number(this.lqaNavigation.panelRootMenuId || 0);
        return (
            menu?.xmlid === "lqa_admin_panel.menu_lqa_root" ||
            menu?.xmlID === "lqa_admin_panel.menu_lqa_root" ||
            String(menu?.name || "").trim().toLowerCase() === "panel interno" ||
            (rootId && menuId === rootId)
        );
    },

    lqaPanelRootMenu() {
        const rootId = this.lqaNavigation.panelRootMenuId;
        if (!rootId || !this.menuService?.getMenu) {
            return null;
        }
        try {
            return this.menuService.getMenu(rootId);
        } catch {
            return null;
        }
    },

    lqaIsExpanded(section) {
        const explicit = this.lqaNavigation.expanded[section.id];
        if (explicit !== undefined) {
            return explicit;
        }
        // Sin decision previa los grupos arrancan abiertos: el menu es corto
        // y el estado activo ya indica donde estas.
        return true;
    },

    // Los items sin hijos no llevan icono, salvo estos.
    lqaLeafIcon(menu) {
        return (
            {
                "lqa_admin_panel.menu_lqa_updater_variables": "fa fa-cog",
                "lqa_admin_panel.menu_lqa_updater_audit": "fa fa-list-alt",
            }[menu?.xmlid] || ""
        );
    },

    // El sidebar no marcaba la pantalla actual: lo unico que se veia era el
    // outline por defecto del navegador sobre el ultimo boton clickeado, que
    // no es lo mismo y desaparece al hacer clic en otro lado.
    lqaIsCurrentMenu(menu) {
        const current = Number(this.lqaCurrentMenu()?.id || 0);
        return Boolean(current) && Number(menu?.id || 0) === current;
    },

    lqaHasCurrentMenu(menu) {
        const current = Number(this.lqaCurrentMenu()?.id || 0);
        if (!current || !menu) {
            return false;
        }
        return this.lqaMenuContains(menu, current);
    },

    lqaItemClass(menu, base) {
        const classes = [base];
        if (this.lqaIsCurrentMenu(menu)) {
            classes.push("is-current");
        } else if (this.lqaHasCurrentMenu(menu)) {
            classes.push("has-current");
        }
        return classes.join(" ");
    },

    // Manda la accion que esta abierta, no getCurrentMenu(): el servicio se
    // queda con el ultimo menu que se seteo y no se entera de las otras formas
    // de navegar -- URL directa, favorito, F5, atras/adelante, breadcrumb --,
    // asi que creerle dejaba marcada la pantalla anterior (parado en Ordenes
    // seguia iluminado Fravega). La accion abierta es lo que el usuario ve.
    lqaCurrentMenu() {
        // Leer el contador ata este calculo al render: cuando cambia la
        // accion, Owl vuelve a dibujar el sidebar.
        void this.lqaNavigation.routeTick;
        const actionId =
            this.lqaActionIdValue(this.lqaCurrentAction()?.id) ||
            this.lqaCurrentRouteActionId();
        const fromAction = actionId
            ? this.lqaFindMenuByAction(this.lqaPanelRootMenu(), actionId)
            : null;
        if (fromAction) {
            return fromAction;
        }
        // Sin accion resoluble -- un menu que solo agrupa, una vista que no
        // cuelga del sidebar -- el servicio sigue siendo la mejor pista.
        try {
            return this.menuService?.getCurrentMenu?.() || null;
        } catch {
            return null;
        }
    },

    // Gana el item mas profundo: un grupo puede abrir la misma accion que su
    // primer hijo (Publicador y Carpetas abren las dos Carpetas), y marcar el
    // grupo dejaba sin resaltar la pantalla en la que el usuario esta parado.
    lqaFindMenuByAction(menu, actionId) {
        if (!menu || !actionId) {
            return null;
        }
        for (const child of menu.childrenTree || []) {
            const found = this.lqaFindMenuByAction(child, actionId);
            if (found) {
                return found;
            }
        }
        const menuActionId = this.lqaActionIdValue(menu.actionID || menu.actionId);
        return menuActionId && menuActionId === Number(actionId) ? menu : null;
    },

    lqaCurrentAction() {
        const actionService = this.actionService || this.env?.services?.action;
        try {
            return actionService?.currentController?.action || null;
        } catch {
            return null;
        }
    },

    lqaCurrentRouteActionId() {
        const pathname = window.location?.pathname || "";
        const hash = window.location?.hash || "";
        const pathMatch = pathname.match(/\/odoo\/action-(\d+)/);
        if (pathMatch?.[1]) {
            return Number(pathMatch[1]);
        }
        const hashMatch = hash.match(/[?#&]action=(\d+)/);
        return hashMatch?.[1] ? Number(hashMatch[1]) : 0;
    },

    lqaActiveAreaSection(rootSections) {
        const panelRootId = Number(this.lqaNavigation.panelRootMenuId || 0);
        const currentNames = [
            this.lqaCurrentMenu()?.name,
            this.currentApp?.name,
        ]
            .map((name) => String(name || "").trim().toLowerCase())
            .filter(Boolean);
        const currentIds = [
            this.lqaCurrentMenu()?.id,
            this.currentApp?.id,
        ]
            .map((id) => Number(id || 0))
            .filter((id) => id && id !== panelRootId);
        const currentActionIds = [
            this.lqaCurrentAction()?.id,
            this.lqaCurrentAction()?.action_id,
            this.lqaCurrentAction()?.actionId,
            this.lqaCurrentRouteActionId(),
        ]
            .map((id) => this.lqaActionIdValue(id))
            .filter(Boolean);
        if (!currentIds.length && !currentActionIds.length) {
            return this.lqaActiveAreaFromAction(rootSections);
        }
        return (
            rootSections.find((section) =>
                currentNames.includes(String(section.name || "").trim().toLowerCase())
            ) ||
            rootSections.find((section) =>
                currentIds.some((id) => this.lqaMenuContains(section, id)) ||
                currentActionIds.some((id) => this.lqaMenuContainsAction(section, id))
            ) ||
            this.lqaActiveAreaFromAction(rootSections) ||
            null
        );
    },

    lqaActiveAreaFromAction(rootSections) {
        const action = this.lqaCurrentAction();
        const areaName = this.lqaAreaNameFromAction(action);
        if (!areaName) {
            return null;
        }
        return (
            rootSections.find(
                (section) =>
                    String(section.name || "").trim().toLowerCase() === areaName
            ) || null
        );
    },

    lqaAreaNameFromAction(action) {
        const params = action?.params || {};
        const areaCode = String(params.area_code || "").toLowerCase();
        const moduleCode = String(params.module_code || "").toLowerCase();
        const tag = String(action?.tag || "").toLowerCase();
        const name = String(action?.name || "").toLowerCase();
        const resModel = String(action?.res_model || "").toLowerCase();

        if (
            areaCode === "comercial" ||
            ["mercadolibre", "automeli", "retailers"].includes(moduleCode) ||
            tag.includes("mercadolibre") ||
            tag.includes("updater") ||
            tag.includes("automeli") ||
            tag.includes("retailers") ||
            tag.includes("google_merchant")
        ) {
            return "comercial";
        }
        if (
            areaCode === "administracion" ||
            moduleCode === "administracion" ||
            tag.includes("accounting") ||
            name.includes("administracion") ||
            name.includes("facturacion") ||
            name.includes("clientes")
        ) {
            return "administracion";
        }
        if (
            areaCode === "configuracion" ||
            tag.includes("user_management") ||
            resModel === "res.config.settings" ||
            name.includes("configuracion") ||
            name.includes("usuarios")
        ) {
            return "configuracion";
        }
        return "";
    },

    lqaMenuContains(menu, menuId) {
        if (!menu || !menuId) {
            return false;
        }
        if (Number(menu.id) === Number(menuId)) {
            return true;
        }
        return (menu.childrenTree || []).some((child) =>
            this.lqaMenuContains(child, menuId)
        );
    },

    lqaMenuContainsAction(menu, actionId) {
        if (!menu || !actionId) {
            return false;
        }
        const menuActionId = this.lqaActionIdValue(menu.actionID || menu.actionId);
        if (menuActionId && menuActionId === Number(actionId)) {
            return true;
        }
        return (menu.childrenTree || []).some((child) =>
            this.lqaMenuContainsAction(child, actionId)
        );
    },

    lqaActionIdValue(value) {
        if (!value) {
            return 0;
        }
        if (typeof value === "number") {
            return value;
        }
        const text = String(value);
        const match = text.match(/(\d+)$/);
        return match?.[1] ? Number(match[1]) : 0;
    },

    lqaToggleSection(section) {
        // Colapsado los hijos no se ven, asi que tocar un grupo expande el
        // rail en vez de plegar algo invisible.
        if (this.lqaNavigation.collapsed) {
            this.lqaToggleCollapsed();
            this.lqaNavigation.expanded[section.id] = true;
            return;
        }
        this.lqaNavigation.expanded[section.id] = !this.lqaIsExpanded(section);
    },

    // --- Rail colapsable ---------------------------------------------
    // La preferencia es por navegador: el ancho util depende de la pantalla
    // de cada uno, no de la cuenta.
    lqaSchedulePrefetch() {
        const whenIdle =
            window.requestIdleCallback ||
            ((callback) => window.setTimeout(callback, 1500));
        whenIdle(() => this.lqaPrefetchActions(), { timeout: 5000 });
    },

    async lqaPrefetchActions() {
        const actionService = this.actionService || this.env?.services?.action;
        const root = this.lqaPanelRootMenu();
        if (!actionService?.loadAction || !root) {
            return;
        }
        const current = this.lqaActionIdValue(this.lqaCurrentAction()?.id);
        const actionIds = new Set();
        const collect = (menu) => {
            const actionId = this.lqaActionIdValue(menu?.actionID || menu?.actionId);
            if (actionId && actionId !== current) {
                actionIds.add(actionId);
            }
            (menu?.childrenTree || []).forEach(collect);
        };
        collect(root);
        // De a una y con pausa: Odoo corre con dos workers y no tiene sentido
        // ocuparlos mientras el usuario esta usando el panel.
        for (const actionId of actionIds) {
            lqaPrefetching = true;
            try {
                await actionService.loadAction(actionId);
            } catch {
                // Si una falla, esa seccion se carga como siempre al abrirla.
            } finally {
                lqaPrefetching = false;
            }
            await new Promise((resolve) => window.setTimeout(resolve, 60));
        }
    },

    lqaReadCollapsed() {
        try {
            return window.localStorage.getItem("lqa_sidebar_collapsed") === "1";
        } catch {
            return false;
        }
    },

    lqaToggleCollapsed() {
        const next = !this.lqaNavigation.collapsed;
        this.lqaNavigation.collapsed = next;
        document.body.classList.toggle("o_lqa_sidebar_collapsed", next);
        try {
            window.localStorage.setItem("lqa_sidebar_collapsed", next ? "1" : "0");
        } catch {
            // Modo privado: el colapso igual funciona, solo no se recuerda.
        }
    },

    lqaOpenMobileSidebar() {
        this.lqaNavigation.mobileOpen = true;
    },

    lqaCloseMobileSidebar() {
        this.lqaNavigation.mobileOpen = false;
    },

    lqaCanFavorite(menu) {
        const currentApp = this.currentApp;
        const isPanelApp =
            currentApp?.xmlid === "lqa_admin_panel.menu_lqa_root" ||
            currentApp?.xmlID === "lqa_admin_panel.menu_lqa_root" ||
            currentApp?.name === "Panel Comercial" ||
            currentApp?.name === "Panel Interno" ||
            (
                this.lqaNavigation.panelRootMenuId &&
                Number(currentApp?.id) ===
                    Number(this.lqaNavigation.panelRootMenuId)
            ) ||
            this.lqaMenuContains(this.lqaPanelRootMenu(), currentApp?.id);
        return Boolean(
            isPanelApp && (menu?.actionID || menu?.actionId || menu?.action)
        );
    },

    lqaIsFavorite(menu) {
        return Boolean(this.lqaNavigation.favoriteMenuIds[menu?.id]);
    },

    lqaFavoriteTitle(menu) {
        return this.lqaIsFavorite(menu)
            ? `Quitar ${menu.name} de favoritos`
            : `Agregar ${menu.name} a favoritos`;
    },

    async lqaLoadFavorites() {
        try {
            const data = await this.lqaOrm.call(
                "lqa.dashboard.service",
                "get_menu_favorites_state",
                []
            );
            this.lqaSetFavoriteState(data);
        } catch (error) {
            this.lqaNavigation.favoriteMenuIds = {};
            if (["Panel Comercial", "Panel Interno"].includes(this.currentApp?.name)) {
                this.lqaNavigation.panelRootMenuId = this.currentApp.id;
            }
            console.warn("No se pudieron cargar los favoritos del panel.", error);
        }
    },

    lqaSetFavoriteState(data) {
        const favoriteMenuIds = {};
        for (const menuId of data?.favorite_menu_ids || []) {
            favoriteMenuIds[menuId] = true;
        }
        this.lqaNavigation.panelRootMenuId = data?.panel_root_menu_id || false;
        this.lqaNavigation.favoriteMenuIds = favoriteMenuIds;
        this.env.bus.trigger("lqa-favorites-changed", {
            favorites: data?.favorites || [],
        });
    },

    async lqaToggleFavorite(menu, event) {
        event.stopPropagation();
        if (!this.lqaCanFavorite(menu) || this.lqaNavigation.favoritePending[menu.id]) {
            return;
        }
        this.lqaNavigation.favoritePending[menu.id] = true;
        try {
            const wasFavorite = this.lqaIsFavorite(menu);
            const data = await this.lqaOrm.call(
                "lqa.dashboard.service",
                "toggle_menu_favorite",
                [menu.id]
            );
            this.lqaSetFavoriteState(data);
            this.lqaNotification.add(
                wasFavorite
                    ? `${menu.name} se quitó de favoritos.`
                    : `${menu.name} se agregó a favoritos.`,
                { type: "success" }
            );
        } catch (error) {
            this.lqaNotification.add(
                error?.data?.message || "No se pudo actualizar el favorito.",
                { type: "danger" }
            );
        } finally {
            delete this.lqaNavigation.favoritePending[menu.id];
        }
    },

    async lqaOpenPanelHome() {
        const rootMenu = this.lqaPanelRootMenu() || this.currentApp;
        await this.lqaSelectMenu(rootMenu);
    },

    async lqaSelectMenu(menu) {
        if (!menu?.actionID) {
            return;
        }
        await this.actionService.doAction(menu.actionID, {
            clearBreadcrumbs: true,
            noEmptyTransition: true,
            onActionReady: () => {
                this.menuService.setCurrentMenu(menu);
            },
        });
        this.lqaCloseMobileSidebar();
    },
});
