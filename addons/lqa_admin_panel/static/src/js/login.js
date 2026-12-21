/** @odoo-module **/
// Pantallas de ingreso: recordar el usuario, ver la contrasena y avisar Bloq Mayus.

import { patch } from "@web/core/utils/patch";
import { UserSwitch } from "@web/core/user_switch/user_switch";

// Odoo ofrece elegir usuario solo si hay mas de uno guardado en el
// navegador. Con uno solo tambien: "Seguir como ...".
patch(UserSwitch.prototype, {
    setup() {
        super.setup();
        if (this.state.users.length === 1) {
            this.state.displayUserChoice = true;
            this.form.classList.add("d-none");
        }
    },
});

function setupPassword(root) {
    const caps = root.querySelector(".o_lqa_login__caps");
    for (const wrap of root.querySelectorAll(".o_lqa_login__password")) {
        const input = wrap.querySelector("input");
        const eye = wrap.querySelector(".o_lqa_login__eye");
        eye.addEventListener("click", () => {
            const show = input.type === "password";
            input.type = show ? "text" : "password";
            const label = show ? "Ocultar contraseña" : "Mostrar contraseña";
            eye.setAttribute("aria-pressed", String(show));
            eye.setAttribute("aria-label", label);
            eye.title = label;
            eye.querySelector("i").className = show ? "fa fa-eye-slash" : "fa fa-eye";
            input.focus();
        });
        const checkCaps = (ev) => {
            if (caps && ev.getModifierState) {
                caps.hidden = !ev.getModifierState("CapsLock");
            }
        };
        input.addEventListener("keydown", checkCaps);
        input.addEventListener("keyup", checkCaps);
        input.addEventListener("blur", () => caps && (caps.hidden = true));
    }
    // Al mandar: la contrasena vuelve a ocultarse (asi el navegador la
    // guarda) y el boton muestra que esta trabajando.
    for (const form of root.querySelectorAll(".o_lqa_login form")) {
        form.addEventListener("submit", () => {
            for (const input of form.querySelectorAll(".o_lqa_login__password input")) {
                input.type = "password";
            }
            const button = form.querySelector("button[type=submit].btn-primary");
            if (button && form.checkValidity()) {
                button.classList.add("is-loading");
                button.setAttribute("aria-busy", "true");
            }
        });
    }
}

function start() {
    if (document.body.classList.contains("o_lqa_login")) {
        setupPassword(document);
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
} else {
    start();
}
