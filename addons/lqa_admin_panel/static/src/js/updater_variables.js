/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { LqaUpdaterRecalculation, useRecalculation } from "@lqa_admin_panel/js/updater_recalculation";

const EXAMPLE_PRICE = 100000;

// Un color por variable, en este orden: los vecinos se distinguen entre si
// tambien con daltonismo. A partir de la septima van todas en gris.
const COLORS = ["#4450c9", "#14a38b", "#8b4fe0", "#e0567f", "#1f7fd1", "#0b6b5d"];
const REST_COLOR = "#64748b";
const SLIDER_MAX = 50;

// Catalog Sync solo acepta minusculas, numeros y guiones.
function toCode(label) {
    return label
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .trim()
        .toLowerCase()
        .replace(/\s+/g, "_")
        .replace(/[^a-z0-9_-]/g, "")
        .slice(0, 50);
}

// "18,5" y "18.5" valen lo mismo. null si no es un numero.
function toNumber(text) {
    const clean = text.trim().replace(",", ".");
    return /^\d+(\.\d{1,4})?$/.test(clean) ? parseFloat(clean) : null;
}

const round = (value) => Math.round(value * 10000) / 10000;

export class LqaUpdaterVariables extends Component {
    static template = "lqa_admin_panel.UpdaterVariables";
    static components = { LqaUpdaterRecalculation };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.recalculation = useRecalculation();
        this.nextKey = 1;
        this.state = useState({
            data: null,
            rows: [],
            error: "",
            loading: false,
            saving: false,
            example: new Intl.NumberFormat("es-AR").format(EXAMPLE_PRICE),
        });
        // Sin await: la vista se dibuja al instante y los datos llegan despues.
        onWillStart(() => {
            this.load();
        });
    }

    async load() {
        this.state.loading = true;
        this.state.error = "";
        try {
            this.state.data = await this.orm.call("lqa.updater.service", "get_variables", []);
            this.resetRows();
        } catch (error) {
            this.state.error = error?.data?.message || "No se pudieron cargar las variables.";
        } finally {
            this.state.loading = false;
        }
    }

    resetRows() {
        this.state.rows = (this.state.data?.variables || []).map((variable) => ({
            key: this.nextKey++,
            code: variable.name,
            label: "",
            value: this.plain(variable.value),
            isNew: false,
            removed: false,
        }));
    }

    // ------------------------------------------------------------ edicion

    get canEdit() {
        return Boolean(this.state.data?.can_edit);
    }

    addRow() {
        this.state.rows.push({
            key: this.nextKey++,
            code: "",
            label: "",
            value: "",
            isNew: true,
            removed: false,
        });
    }

    removeRow(row) {
        if (row.isNew) {
            this.state.rows = this.state.rows.filter((item) => item.key !== row.key);
        } else {
            row.removed = !row.removed;
        }
    }

    // Una fila nueva sin tocar no es un error: recien la agregaron.
    rowError(row) {
        if (row.removed || (row.isNew && !row.label && !row.value)) {
            return "";
        }
        if (row.isNew) {
            const code = toCode(row.label);
            if (!code) {
                return "Ponele un nombre.";
            }
            const repeated = this.state.rows.some(
                (item) => item.key !== row.key && this.rowCode(item) === code
            );
            if (repeated) {
                return "Ya hay una variable con ese nombre.";
            }
        }
        const value = toNumber(row.value);
        if (value === null) {
            return "Poné un porcentaje, por ejemplo 18,5.";
        }
        const max = this.state.data.max_percentage;
        return value > max ? "El máximo es " + this.plain(max) + " %." : "";
    }

    rowCode(row) {
        return row.isNew ? toCode(row.label) : row.code;
    }

    isChanged(row) {
        return !row.isNew && !row.removed && toNumber(row.value) !== this.saved[row.code];
    }

    get saved() {
        return Object.fromEntries(
            (this.state.data?.variables || []).map((item) => [item.name, item.value])
        );
    }

    get draftRows() {
        return this.state.rows.filter(
            (row) => !row.removed && this.rowCode(row) && toNumber(row.value) !== null
        );
    }

    get draft() {
        return Object.fromEntries(
            this.draftRows.map((row) => [this.rowCode(row), toNumber(row.value)])
        );
    }

    get isDirty() {
        return this.state.rows.some((row) => row.isNew || row.removed || this.isChanged(row));
    }

    get canSave() {
        return (
            !this.state.saving &&
            this.state.rows.every((row) => {
                const untouched = row.isNew && !row.label && !row.value;
                return !untouched && !this.rowError(row);
            })
        );
    }

    // Sin la clave del Actualizador se guarda igual, pero no se recalcula.
    get recalculates() {
        return this.recalculation.data?.configured !== false;
    }

    askSave() {
        if (!this.recalculates) {
            return this.save();
        }
        this.recalculation.ask({
            title: "Guardar y recalcular",
            confirmLabel: "Guardar y recalcular",
            saves: true,
            percentage: this.draftTotal,
            confirm: () => this.save(),
        });
    }

    async save() {
        this.state.saving = true;
        try {
            const result = await this.orm.call("lqa.updater.service", "save_variables", [
                this.draft,
                this.saved,
            ]);
            if (result.error) {
                this.notification.add(
                    result.applied
                        ? "Se guardó solo una parte de los cambios. " + result.error
                        : result.error,
                    { type: "danger" }
                );
            } else if (result.recalculation.started) {
                // Al arrancar, el recalculo borra los valores viejos del Actualizador.
                this.notification.add("Variables guardadas. Arrancó el recálculo de las premium.", {
                    type: "success",
                });
            } else if (this.recalculates && result.recalculation.error) {
                this.notification.add(
                    "Las variables se guardaron, pero no arrancó el recálculo. " +
                        result.recalculation.error +
                        " Lanzalo con «Recalcular ahora».",
                    { type: "warning", sticky: true }
                );
            } else if (!result.cache_cleared) {
                this.notification.add(
                    "Se guardó, pero no se pudo avisar al Actualizador. Puede seguir usando los valores anteriores hasta 24 horas.",
                    { type: "warning", sticky: true }
                );
            } else {
                this.notification.add("Variables guardadas.", { type: "success" });
            }
            await Promise.all([this.load(), this.recalculation.load()]);
        } catch (error) {
            this.notification.add(
                error?.data?.message || "No se pudieron guardar las variables.",
                { type: "danger" }
            );
        } finally {
            this.state.saving = false;
        }
    }

    // ------------------------------------------------------------- calculo

    total(values) {
        const list = Object.values(values);
        return list.length
            ? round(list.reduce((sum, value) => sum + value, 0))
            : this.state.data.default_percentage;
    }

    get savedTotal() {
        return this.total(this.saved);
    }

    get draftTotal() {
        return this.total(this.draft);
    }

    get examplePrice() {
        const digits = this.state.example.replace(/\D/g, "");
        return digits ? parseInt(digits, 10) : 0;
    }

    onExample(ev) {
        const digits = ev.target.value.replace(/\D/g, "").slice(0, 10);
        this.state.example = digits ? this.num(parseInt(digits, 10)) : "";
        ev.target.value = this.state.example;
    }

    color(index) {
        return COLORS[index] || REST_COLOR;
    }

    rowStyle(row) {
        const filled = Math.min((this.sliderValue(row) / SLIDER_MAX) * 100, 100);
        return "--c: " + this.color(this.state.rows.indexOf(row)) + "; --filled: " + filled + "%";
    }

    // Las partes del precio de la premium: lo que se suma, en orden.
    get parts() {
        const price = this.examplePrice;
        const part = (key, label, value, color) => ({
            key,
            label,
            percent: this.percent(value),
            amount: this.money((price * value) / 100),
            style: "--c: " + color + "; --size: " + value,
        });
        if (!this.draftRows.length) {
            return [part("default", "Recargo fijo", this.state.data.default_percentage, COLORS[0])];
        }
        return this.draftRows.map((row) =>
            part(
                row.key,
                this.title(this.rowCode(row)),
                toNumber(row.value),
                this.color(this.state.rows.indexOf(row))
            )
        );
    }

    // El deslizador llega a 50; mas alto se escribe.
    get sliderMax() {
        return SLIDER_MAX;
    }

    sliderValue(row) {
        return toNumber(row.value) || 0;
    }

    onSlide(row, ev) {
        row.value = this.plain(parseFloat(ev.target.value));
    }

    initials(name) {
        return (name || "?")
            .split(/\s+/)
            .slice(0, 2)
            .map((word) => word.charAt(0).toUpperCase())
            .join("");
    }

    get premiumPrice() {
        return this.money(this.examplePrice * (1 + this.draftTotal / 100));
    }

    get saveHint() {
        const before = this.percent(this.savedTotal);
        const after = this.percent(this.draftTotal);
        return before === after
            ? "El recargo total queda en " + after + "."
            : "El recargo total pasa de " + before + " a " + after + ".";
    }

    // ------------------------------------------------------------- formato

    num(value) {
        return new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 }).format(value);
    }

    plain(value) {
        return String(round(value)).replace(".", ",");
    }

    percent(value) {
        return this.plain(value) + " %";
    }

    // Sin centavos si es redondo; si no, siempre con los dos.
    money(value) {
        const decimals = Number.isInteger(round(value)) ? 0 : 2;
        return "$ " + new Intl.NumberFormat("es-AR", {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
        }).format(value);
    }

    title(code) {
        const text = code.replace(/[_-]+/g, " ").trim() || code;
        return text.charAt(0).toUpperCase() + text.slice(1);
    }

    changeText(change) {
        if (change.action === "create") {
            return "agregó " + this.title(change.name) + " con " + this.percent(change.value_after);
        }
        if (change.action === "delete") {
            return "quitó " + this.title(change.name) + ", que tenía " + this.percent(change.value_before);
        }
        return (
            "cambió " + this.title(change.name) + " de " +
            this.percent(change.value_before) + " a " + this.percent(change.value_after)
        );
    }

    changeTotal(change) {
        return this.percent(change.total_before) + " → " + this.percent(change.total_after);
    }

    // Odoo guarda UTC sin zona.
    dateTime(value) {
        return new Intl.DateTimeFormat("es-AR", {
            day: "2-digit",
            month: "2-digit",
            year: "numeric",
            hour: "2-digit",
            minute: "2-digit",
            hour12: false,
        }).format(new Date(value.replace(" ", "T") + "Z"));
    }

    openSettings() {
        this.action.doAction("lqa_admin_panel.action_lqa_settings");
    }
}

registry.category("actions").add("lqa_admin_panel.updater_variables", LqaUpdaterVariables);
