"""Actualizador: mantiene las premium de MercadoLibre a partir de sus clasicas.

El proceso es el servicio update-catalog-meli. Las variables de costo
viven en Catalog Sync y los resultados, en Datadog; al servicio solo se le habla
directo para el recalculo completo (updater_recalculation).
"""

import os
import re
import time
from urllib.parse import quote, urlencode

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

VARIABLE_NAME = re.compile(r"^[a-z0-9_-]{1,50}$")
MLA = re.compile(r"^MLA-?(\d{6,})$", re.IGNORECASE)
SKU = re.compile(r"^[\w./ -]{1,80}$")

# Ultima respuesta de get_failures, por base y cuenta de Datadog. Vive en el
# proceso: asi todos los paneles abiertos comparten una sola busqueda.
_failures_cache = {}


class LqaUpdaterVariableChange(models.Model):
    """Quien cambio que. Catalog Sync solo guarda el valor actual."""

    _name = "lqa.updater.variable.change"
    _description = "Cambio en las variables de pricing del Actualizador"
    _order = "id desc"

    name = fields.Char(string="Variable", required=True)
    action = fields.Selection(
        selection=[
            ("create", "Agregada"),
            ("update", "Modificada"),
            ("delete", "Quitada"),
        ],
        required=True,
    )
    value_before = fields.Float(digits=(12, 4))
    value_after = fields.Float(digits=(12, 4))
    total_before = fields.Float(string="Recargo anterior", digits=(12, 4))
    total_after = fields.Float(string="Recargo nuevo", digits=(12, 4))
    user_id = fields.Many2one(
        "res.users",
        string="Usuario",
        default=lambda self: self.env.user,
        ondelete="set null",
    )


class LqaUpdaterService(models.AbstractModel):
    _name = "lqa.updater.service"
    _description = "Actualizador de publicaciones premium"

    # PREMIUM_DEFAULT_PERCENTAGE de update-catalog-meli: lo que suma cuando no
    # hay ninguna variable cargada. La API no lo informa.
    DEFAULT_PERCENTAGE = 18.0
    MAX_PERCENTAGE = 100.0
    VARIABLES_TIMEOUT = 15
    HISTORY_LIMIT = 20

    DATADOG_SERVICE = "update-catalog-meli"
    DATADOG_API_URL = "https://api.us5.datadoghq.com"
    DATADOG_TIMEOUT = 20
    AUDIT_PAGE = 50
    FAILURES_SECONDS = 240
    FAILURES_MAX = 20
    RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400}
    RESULT_LOG = '"Premium listing sync result"'
    FAILED_LOG = '"Classic item update job attempt failed"'
    OUTCOMES = {
        "all": f"({RESULT_LOG} OR {FAILED_LOG})",
        "queued": f"{RESULT_LOG} @outcome:queued",
        "dry-run": f"{RESULT_LOG} @outcome:dry-run",
        "skipped": f"{RESULT_LOG} @outcome:skipped",
        "failed": FAILED_LOG,
    }

    # ------------------------------------------------------- variables

    @api.model
    def get_variables(self):
        self._check_access()
        api_key = self._catalog()._catalog_api_key()
        if not api_key:
            return {"configured": False, "can_configure": self._can_configure()}
        values = self._fetch_variables()
        return {
            "configured": True,
            "can_edit": self._can_edit(),
            "variables": [
                {"name": name, "value": value} for name, value in values.items()
            ],
            "default_percentage": self.DEFAULT_PERCENTAGE,
            "max_percentage": self.MAX_PERCENTAGE,
            "history": self._history(),
        }

    @api.model
    def save_variables(self, values, expected):
        """Deja las variables como `values`. `expected` es lo que veia la
        pantalla: si alguien las cambio en el medio, no se pisa nada.

        Catalog Sync guarda de a una. Si falla a mitad de camino no se tira una
        excepcion, porque borraria del historial lo que si se guardo: se
        devuelve el error junto con cuantas se aplicaron.
        """
        self._check_access()
        if not self._can_edit():
            raise AccessError(
                _("Solo administradores del panel pueden cambiar las variables.")
            )
        wanted = self._clean_values(values)
        current = self._fetch_variables()
        if current != self._clean_values(expected):
            raise UserError(
                _(
                    "Otra persona cambió las variables mientras las editabas. "
                    "Recargá la página y volvé a hacer el cambio."
                )
            )

        # Primero lo que se agrega o cambia: borrar antes podria dejar la lista
        # vacia por un instante, y ahi el Actualizador usa el valor por defecto.
        steps = [
            (name, value)
            for name, value in wanted.items()
            if current.get(name) != value
        ] + [(name, None) for name in current if name not in wanted]

        applied = 0
        cache_cleared = True
        error = False
        for name, value in steps:
            try:
                response = self._write_variable(name, value)
            except UserError as exc:
                error = str(exc)
                break
            cache_cleared = cache_cleared and bool(response.get("cacheInvalidated"))
            before = dict(current)
            if value is None:
                current.pop(name)
            else:
                current[name] = value
            self._log_change(name, before, current)
            applied += 1
        return {"applied": applied, "cache_cleared": cache_cleared, "error": error}

    def _write_variable(self, name, value):
        method = "DELETE" if value is None else "PUT"
        payload = None if value is None else {"value": value, "active": True}
        response = self._variables_request(method, "/" + quote(name, safe=""), payload)
        return response if isinstance(response, dict) else {}

    def _log_change(self, name, before, after):
        if name not in before:
            action = "create"
        elif name not in after:
            action = "delete"
        else:
            action = "update"
        self.env["lqa.updater.variable.change"].sudo().create(
            {
                "name": name,
                "action": action,
                "value_before": before.get(name, 0),
                "value_after": after.get(name, 0),
                "total_before": self._total(before),
                "total_after": self._total(after),
                "user_id": self.env.user.id,
            }
        )

    def _history(self):
        changes = self.env["lqa.updater.variable.change"].sudo().search(
            [], limit=self.HISTORY_LIMIT
        )
        return [
            {
                "id": change.id,
                "name": change.name,
                "action": change.action,
                "value_before": change.value_before,
                "value_after": change.value_after,
                "total_before": change.total_before,
                "total_after": change.total_after,
                "user": change.user_id.name or "",
                "date": fields.Datetime.to_string(change.create_date),
            }
            for change in changes
        ]

    def _total(self, values):
        if not values:
            return self.DEFAULT_PERCENTAGE
        return round(sum(values.values()), 4)

    def _clean_values(self, values):
        if not isinstance(values, dict):
            raise UserError(_("No se entendieron las variables enviadas."))
        clean = {}
        for name, value in values.items():
            if not VARIABLE_NAME.match(str(name)):
                raise UserError(
                    _(
                        "El nombre \"%s\" no es válido: usá hasta 50 letras, "
                        "números o guiones."
                    )
                    % name
                )
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise UserError(_("El porcentaje de \"%s\" no es un número.") % name)
            number = round(float(value), 4)
            if not 0 <= number <= self.MAX_PERCENTAGE:
                raise UserError(
                    _("El porcentaje de \"%s\" tiene que estar entre 0 y 100.") % name
                )
            clean[str(name)] = number
        return clean

    def _fetch_variables(self):
        response = self._variables_request("GET")
        rows = response.get("variables") if isinstance(response, dict) else None
        try:
            return {
                str(row["name"]): round(float(row["value"]), 4) for row in rows
            }
        except (TypeError, KeyError, ValueError) as error:
            raise UserError(
                _("Catalog Sync API respondió algo que el panel no pudo leer.")
            ) from error

    def _variables_request(self, method, suffix="", payload=None):
        catalog = self._catalog()
        base = catalog._catalog_endpoint().split("?", 1)[0].split("/analytics/", 1)[0]
        return self.env["lqa.api.client"].request_absolute_json(
            method,
            base.rstrip("/") + "/update-catalog/variables" + suffix,
            payload=payload,
            headers={"x-internal-api-key": catalog._catalog_api_key()},
            timeout=self.VARIABLES_TIMEOUT,
        )

    # ------------------------------------------------------- auditoria

    @api.model
    def get_audit(self, filters=None, cursor=False, window=False):
        """Que hizo el Actualizador con cada aviso, segun sus logs en Datadog.

        Con `cursor` trae la pagina siguiente de la misma ventana de tiempo, sin
        volver a pedir el resumen.
        """
        self._check_access()
        config = self._datadog_config()
        if not config["api_key"] or not config["app_key"]:
            return {"configured": False, "can_configure": self._can_configure()}

        filters = filters if isinstance(filters, dict) else {}
        start, end = self._audit_window(filters.get("range"), window if cursor else False)
        scope = self._audit_scope(filters.get("search"))
        query = self._audit_query(scope, filters)
        time_filter = {"from": str(start), "to": str(end)}

        page = {"limit": self.AUDIT_PAGE}
        if cursor:
            page["cursor"] = str(cursor)
        found = self._datadog_post(
            config,
            "/api/v2/logs/events/search",
            {
                "filter": dict(time_filter, query=query),
                "sort": "-timestamp",
                "page": page,
            },
        )
        result = {
            "configured": True,
            "rows": [self._audit_row(log) for log in found.get("data") or []],
            "cursor": ((found.get("meta") or {}).get("page") or {}).get("after") or False,
            "window": [start, end],
            "datadog_url": self._datadog_link(config, query, start, end),
        }
        if not cursor:
            result["summary"] = self._audit_summary(config, scope, time_filter)
        return result

    @api.model
    def get_failures(self):
        """Publicaciones que el Actualizador no pudo actualizar en 24 horas.

        Es lo que dispara la alerta del panel. Solo cuenta cuando se agotaron
        los reintentos: antes, el Actualizador suele recuperarse solo. Si la
        publicacion se proceso bien despues, deja de figurar.
        """
        self._check_access()
        config = self._datadog_config()
        if not config["api_key"] or not config["app_key"]:
            return []
        key = (self.env.cr.dbname, config["url"], config["app_key"])
        cached = _failures_cache.get(key)
        if cached and time.time() - cached[0] < self.FAILURES_SECONDS:
            return cached[1]
        failures = self._fetch_failures(config)
        _failures_cache[key] = (time.time(), failures)
        return failures

    def _fetch_failures(self, config):
        failed = {}
        for row in self._latest_logs(config, self.FAILED_LOG):
            item = row["classic_id"]
            if (
                row["outcome"] == "failed"
                and (row["attempt"] or 0) >= (row["max_attempts"] or 1)
                and MLA.match(item)
            ):
                # Vienen de la mas nueva a la mas vieja: queda la ultima.
                failed.setdefault(item, row)
        if not failed:
            return []
        items = list(failed)[: self.FAILURES_MAX]
        joined = " OR ".join(items)
        recovered = {}
        for row in self._latest_logs(
            config,
            f"{self.RESULT_LOG} "
            f"(@classicItemId:({joined}) OR @classic.itemId:({joined}))",
        ):
            recovered.setdefault(row["classic_id"], row["date"])
        return [
            {
                "id": failed[item]["id"],
                "item": item,
                "sku": failed[item]["sku"],
                "date": failed[item]["date"],
                "error": failed[item]["error"],
                "attempts": failed[item]["attempt"],
            }
            for item in items
            if recovered.get(item, "") <= failed[item]["date"]
        ]

    def _latest_logs(self, config, query):
        start, end = self._audit_window("24h", False)
        found = self._datadog_post(
            config,
            "/api/v2/logs/events/search",
            {
                "filter": {
                    "query": f"service:{self.DATADOG_SERVICE} {query}",
                    "from": str(start),
                    "to": str(end),
                },
                "sort": "-timestamp",
                "page": {"limit": 1000},
            },
        )
        return [self._audit_row(log) for log in found.get("data") or []]

    def _audit_window(self, range_code, window):
        if window:
            try:
                start, end = (int(value) for value in window)
                return start, end
            except (TypeError, ValueError) as error:
                raise UserError(_("No se entendió el período pedido.")) from error
        end = int(time.time() * 1000)
        seconds = self.RANGES.get(range_code) or self.RANGES["24h"]
        return end - seconds * 1000, end

    def _audit_scope(self, search):
        scope = f"service:{self.DATADOG_SERVICE}"
        text = str(search or "").strip()
        if not text:
            return scope
        mla = MLA.match(text)
        if mla:
            item = f"MLA{mla.group(1)}"
            # Los logs agrupados (classic.itemId) reemplazan a los planos.
            paths = (
                "classicItemId",
                "premiumItemId",
                "classic.itemId",
                "premium.itemId",
            )
            return f"{scope} ({' OR '.join(f'@{path}:{item}' for path in paths)})"
        if not SKU.match(text):
            raise UserError(_("Buscá por un SKU o un MLA, sin símbolos raros."))
        return f'{scope} @sku:"{text}"'

    def _audit_query(self, scope, filters):
        outcome = filters.get("outcome")
        query = f"{scope} {self.OUTCOMES.get(outcome) or self.OUTCOMES['all']}"
        reason = str(filters.get("reason") or "")
        if outcome == "skipped" and re.match(r"^[a-z-]{1,40}$", reason):
            query += f" @reason:{reason}"
        return query

    def _audit_summary(self, config, scope, time_filter):
        sort = {"type": "measure", "order": "desc", "aggregation": "count"}
        response = self._datadog_post(
            config,
            "/api/v2/logs/analytics/aggregate",
            {
                "filter": dict(time_filter, query=f"{scope} {self.OUTCOMES['all']}"),
                "compute": [{"aggregation": "count"}],
                "group_by": [
                    {"facet": "@outcome", "limit": 10, "sort": sort, "missing": "none"},
                    {"facet": "@reason", "limit": 20, "sort": sort, "missing": "none"},
                ],
            },
        )
        summary = {"queued": 0, "dry-run": 0, "skipped": 0, "failed": 0}
        reasons = {}
        for bucket in (response.get("data") or {}).get("buckets") or []:
            by = bucket.get("by") or {}
            count = int((bucket.get("computes") or {}).get("c0") or 0)
            # Los intentos fallidos no tienen resultado.
            outcome = by.get("@outcome")
            outcome = "failed" if outcome == "none" else outcome
            if outcome not in summary:
                continue
            summary[outcome] += count
            if outcome == "skipped":
                reasons[by.get("@reason")] = count
        return {
            "counts": summary,
            "total": sum(summary.values()),
            "reasons": [
                {"code": code, "count": count}
                for code, count in sorted(reasons.items(), key=lambda item: -item[1])
            ],
        }

    @staticmethod
    def _audit_row(log):
        """Un log -> una fila. Entiende los dos formatos de update-catalog-meli:
        los campos sueltos (classicPrice) y los agrupados (classic.price)."""
        outer = log.get("attributes") or {}
        data = outer.get("attributes") or {}

        def group(name):
            value = data.get(name)
            return value if isinstance(value, dict) else {}

        classic = group("classic")
        premium = group("premium")
        before = premium.get("before") or {}
        after = premium.get("after") or {}
        pricing = group("pricing")

        def pick(flat, nested, key):
            return data[flat] if flat in data else nested.get(key)

        def listed(value, valid):
            return [item for item in value if valid(item)][:10] if isinstance(value, list) else []

        def is_number(value):
            return isinstance(value, (int, float)) and not isinstance(value, bool)

        def is_item(value):
            return isinstance(value, str) and bool(re.match(r"^MLA\d{1,15}$", value))

        def is_status(value):
            return isinstance(value, str) and bool(re.match(r"^[a-z_]{1,30}$", value))

        return {
            "id": log.get("id"),
            "date": outer.get("timestamp"),
            "sku": data.get("sku") or "",
            # Solo los intentos fallidos llegan sin resultado.
            "outcome": data.get("outcome") or "failed",
            "reason": data.get("reason") or "",
            "changed": data.get("changedFields") or [],
            "classic_id": pick("classicItemId", classic, "itemId") or "",
            "classic_price": pick("classicPrice", classic, "price"),
            # Precio de lista (sin promo); los registros viejos no lo traen.
            "classic_list_price": classic.get("listPrice"),
            # classic-prices-differ: los precios de lista de las clasicas del SKU.
            "classic_list_prices": listed(classic.get("listPrices"), is_number),
            "classic_others": listed(classic.get("others"), is_item),
            # premium-not-syncable: en que estados estaban las premium.
            "premium_statuses": listed(premium.get("statusesFound"), is_status),
            "premium_id": pick("premiumItemId", premium, "itemId") or "",
            "price": [
                pick("premiumPriceBefore", before, "price"),
                pick("premiumPriceAfter", after, "price"),
            ],
            "status": [
                pick("premiumStatusBefore", before, "status"),
                pick("premiumStatusAfter", after, "status"),
            ],
            "stock": [
                pick("premiumStockBefore", before, "stock"),
                pick("premiumStockAfter", after, "stock"),
            ],
            "percentage": pick("pricingTotalPercentage", pricing, "totalPercentage"),
            "error": str(data.get("error") or "")[:300],
            "attempt": data.get("attemptsMade"),
            "max_attempts": data.get("maxAttempts"),
        }

    def _datadog_config(self):
        params = self.env["ir.config_parameter"].sudo()

        def read(key, env_name, default=""):
            return (
                params.get_param(f"lqa_admin_panel.{key}")
                or os.environ.get(env_name)
                or default
            ).strip()

        return {
            "url": read(
                "datadog_api_url", "LQA_DATADOG_API_URL", self.DATADOG_API_URL
            ).rstrip("/"),
            "api_key": read("datadog_api_key", "LQA_DATADOG_API_KEY"),
            "app_key": read("datadog_app_key", "LQA_DATADOG_APP_KEY"),
        }

    def _datadog_post(self, config, path, payload):
        try:
            response = self.env["lqa.api.client"].request_absolute_json(
                "POST",
                config["url"] + path,
                payload=payload,
                headers={
                    "DD-API-KEY": config["api_key"],
                    "DD-APPLICATION-KEY": config["app_key"],
                },
                timeout=self.DATADOG_TIMEOUT,
            )
        except UserError as error:
            status = getattr(
                getattr(error.__cause__, "response", None), "status_code", None
            )
            if status in (401, 403):
                raise UserError(
                    _(
                        "Datadog rechazó las claves. Revisalas en Ajustes: la "
                        "Application Key necesita permiso para leer logs "
                        "(logs_read_data)."
                    )
                ) from error
            raise
        if not isinstance(response, dict):
            raise UserError(_("Datadog respondió algo que el panel no pudo leer."))
        return response

    @staticmethod
    def _datadog_link(config, query, start, end):
        site = config["url"].replace("://api.", "://", 1)
        params = {
            "query": query,
            "from_ts": start,
            "to_ts": end,
            "live": "false",
            "stream_sort": "time,desc",
        }
        return f"{site}/logs?{urlencode(params, quote_via=quote)}"

    # ------------------------------------------------------- comun

    def _catalog(self):
        return self.env["lqa.mercadolibre.catalog.service"]

    def _can_edit(self):
        return self.env.user.has_group("lqa_admin_panel.group_lqa_admin")

    def _can_configure(self):
        return self.env.user.has_group("base.group_system")

    def _check_access(self):
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_commercial_user"):
            raise AccessError(_("No tenés permisos para ver el Actualizador."))
