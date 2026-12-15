from odoo import _, api, models
from odoo.exceptions import AccessError, UserError


class LqaMercadolibreMonitorService(models.AbstractModel):
    _name = "lqa.mercadolibre.monitor.service"
    _description = "Monitor de Catalog Sync"

    # Responde en 1-2 s. La pantalla pregunta cada 15 s: si el servicio esta
    # colgado, esperar mas ocuparia un worker del panel casi todo el tiempo.
    STATUS_TIMEOUT = 10

    @api.model
    def get_live_status(self):
        """Estado en vivo de Catalog Sync (GET /internal/live-status).

        Solo lectura. La clave se queda en el servidor: al navegador viaja
        unicamente la respuesta.
        """
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_commercial_user"):
            raise AccessError(_("No tenés permisos para ver el monitor."))

        catalog = self.env["lqa.mercadolibre.catalog.service"]
        api_key = catalog._catalog_api_key()
        if not api_key:
            # No es una falla: la pantalla explica como cargarla, y solo a quien
            # puede entrar a Ajustes le ofrece ir.
            return {
                "configured": False,
                "can_configure": self.env.user.has_group("base.group_system"),
            }

        status = self.env["lqa.api.client"].request_absolute_json(
            "GET",
            self._live_status_url(catalog._catalog_endpoint()),
            headers={"x-internal-api-key": api_key},
            timeout=self.STATUS_TIMEOUT,
        )
        if (
            not isinstance(status, dict)
            or not isinstance(status.get("webhooks"), dict)
            or not isinstance(status.get("backfill"), dict)
        ):
            raise UserError(
                _("Catalog Sync API respondió algo que el panel no pudo leer.")
            )
        return dict(status, configured=True)

    @staticmethod
    def _live_status_url(catalog_endpoint):
        """Misma base que el catalogo: en Ajustes hay una sola URL para los dos."""
        base = str(catalog_endpoint or "").split("?", 1)[0].split("/analytics/", 1)[0]
        return base.rstrip("/") + "/internal/live-status"
