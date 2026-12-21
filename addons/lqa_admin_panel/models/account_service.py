"""Mi cuenta: la verificacion en dos pasos de cada usuario.

Usa lo que trae auth_totp (secreto, QR, dispositivos de confianza). Las
acciones de Odoo piden haber confirmado la contrasena hace menos de 10
minutos: el panel la pide en su propia pantalla, en espanol, y deja la marca
en la sesion igual que el dialogo de Odoo.
"""

import re
import time

from odoo import _, api, models
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request

IDENTITY_KEY = "identity-check-last"
IDENTITY_SECONDS = 10 * 60


class LqaAccountService(models.AbstractModel):
    _name = "lqa.account.service"
    _description = "Mi cuenta del panel"

    @api.model
    def get_account(self):
        user = self.env.user
        return {
            "name": user.name,
            "login": user.login,
            "totp": bool(user.totp_enabled),
            "devices": len(user.sudo().totp_trusted_device_ids),
        }

    @api.model
    def totp_start(self, password):
        """Confirma la contrasena y arma el QR para la app de autenticacion."""
        self._confirm_password(password)
        user = self.env.user
        if user.totp_enabled:
            raise UserError(_("Ya tenés activada la verificación en dos pasos."))
        action = user.action_totp_enable_wizard()
        wizard = self.env["auth_totp.wizard"].browse(action["res_id"])
        qrcode = wizard.qrcode or b""
        return {
            "wizard": wizard.id,
            "qrcode": qrcode.decode() if isinstance(qrcode, bytes) else qrcode,
            "secret": wizard.secret,
        }

    @api.model
    def totp_enable(self, wizard_id, code):
        wizard = self.env["auth_totp.wizard"].browse(int(wizard_id or 0)).exists()
        if not wizard or wizard.user_id != self.env.user:
            raise UserError(_("Empezá de nuevo: tocá Activar otra vez."))
        digits = re.sub(r"\s", "", str(code or ""))
        if not re.fullmatch(r"\d{6}", digits):
            raise UserError(_("El código tiene que tener 6 números."))
        self._require_recent_identity()
        wizard.code = digits
        try:
            wizard.enable()
        except UserError:
            raise UserError(
                _(
                    "El código no es correcto. Revisá que la hora del celular "
                    "esté bien y probá con el siguiente que muestre la app."
                )
            ) from None
        if not self.env.user.totp_enabled:
            raise UserError(_("No se pudo activar. Empezá de nuevo."))
        return self.get_account()

    @api.model
    def totp_disable(self, password):
        self._confirm_password(password)
        if self.env.user.totp_enabled:
            self.env.user.action_totp_disable()
        return self.get_account()

    @api.model
    def forget_devices(self):
        """Que vuelva a pedir el codigo en todos los dispositivos."""
        self.env.user._revoke_all_devices()
        return self.get_account()

    # ------------------------------------------------------------ comun

    @api.model
    def _confirm_password(self, password):
        if not request:
            raise UserError(_("Esto solo se puede hacer desde el panel."))
        user = self.env.user
        try:
            user._check_credentials(
                {"login": user.login, "password": password or "", "type": "password"},
                {"interactive": True},
            )
        except AccessDenied:
            raise UserError(_("La contraseña no es correcta.")) from None
        request.session[IDENTITY_KEY] = time.time()

    @api.model
    def _require_recent_identity(self):
        if not request or request.session.get(IDENTITY_KEY, 0) <= time.time() - IDENTITY_SECONDS:
            raise UserError(
                _("Pasaron más de 10 minutos. Tocá Activar y confirmá tu contraseña otra vez.")
            )
