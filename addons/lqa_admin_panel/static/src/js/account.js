/** @odoo-module **/
// Mi cuenta: activar o desactivar la verificacion en dos pasos.

import { Component, onWillStart, useEffect, useRef, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const SERVICE = "lqa.account.service";

export class LqaAccount extends Component {
    static template = "lqa_admin_panel.Account";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.field = useRef("field");
        this.state = useState({
            account: null,
            // idle | password | qr
            step: "idle",
            // enable | disable
            mode: "",
            password: "",
            code: "",
            wizard: 0,
            qrcode: "",
            secret: "",
            busy: false,
            error: "",
            copied: false,
        });
        onWillStart(async () => {
            this.state.account = await this.orm.call(SERVICE, "get_account", []);
        });
        // Cada paso arranca con el cursor en su campo.
        useEffect(
            () => this.field.el?.focus(),
            () => [this.state.step]
        );
    }

    get initial() {
        return (this.state.account?.name || "?").trim().charAt(0).toUpperCase();
    }

    ask(mode) {
        Object.assign(this.state, { step: "password", mode, password: "", error: "" });
    }

    cancel() {
        Object.assign(this.state, {
            step: "idle",
            mode: "",
            password: "",
            code: "",
            wizard: 0,
            qrcode: "",
            secret: "",
            error: "",
        });
    }

    async run(work) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        this.state.error = "";
        try {
            await work();
        } catch (error) {
            this.state.error = error?.data?.message || "No se pudo completar. Probá de nuevo.";
        } finally {
            this.state.busy = false;
        }
    }

    confirmPassword() {
        return this.run(async () => {
            if (this.state.mode === "disable") {
                this.state.account = await this.orm.call(SERVICE, "totp_disable", [this.state.password]);
                this.cancel();
                this.notification.add("Desactivaste la verificación en dos pasos.", { type: "warning" });
                return;
            }
            const setup = await this.orm.call(SERVICE, "totp_start", [this.state.password]);
            Object.assign(this.state, {
                step: "qr",
                password: "",
                code: "",
                wizard: setup.wizard,
                qrcode: setup.qrcode,
                secret: setup.secret,
            });
        });
    }

    enable() {
        return this.run(async () => {
            this.state.account = await this.orm.call(SERVICE, "totp_enable", [
                this.state.wizard,
                this.state.code,
            ]);
            this.cancel();
            this.notification.add(
                "Listo: la próxima vez que ingreses te vamos a pedir el código.",
                { type: "success" }
            );
        });
    }

    forgetDevices() {
        return this.run(async () => {
            this.state.account = await this.orm.call(SERVICE, "forget_devices", []);
            this.notification.add("Listo: todos los dispositivos van a pedir el código.", {
                type: "success",
            });
        });
    }

    onCode(ev) {
        // Solo numeros; con los 6, se activa solo.
        this.state.code = ev.target.value.replace(/\D/g, "").slice(0, 6);
        ev.target.value = this.state.code;
        if (this.state.code.length === 6) {
            this.enable();
        }
    }

    async copySecret() {
        try {
            await browser.navigator.clipboard.writeText(this.state.secret.replace(/\s/g, ""));
            this.state.copied = true;
            browser.setTimeout(() => (this.state.copied = false), 2000);
        } catch {
            this.state.copied = false;
        }
    }
}

registry.category("actions").add("lqa_admin_panel.account", LqaAccount);
