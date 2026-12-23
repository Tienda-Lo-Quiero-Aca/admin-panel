"""Recalculo de todas las premium: lo unico que el panel le pide directo al
servicio update-catalog-meli. Corre alla, en segundo plano; aca solo se lanza,
se cancela y se mira como va.
"""

import os
import re
import time

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError


RUN_ID = re.compile(r"^[A-Za-z0-9:_.-]{1,80}$")


class LqaUpdaterRecalculation(models.AbstractModel):
    _inherit = "lqa.updater.service"

    UPDATER_API_URL = "https://api.update-catalog-meli.loquieroaca.com"
    UPDATER_TIMEOUT = 15
    RECALCULATE_PATH = "/premium-pricing/recalculate"

    @api.model
    def get_recalculation(self):
        """`simulation` dice si lo que se lance ahora escribe en Mercado Libre
        o no. None: no se pudo saber."""
        self._check_access()
        if not self._updater_config()["api_key"]:
            return {"configured": False, "can_configure": self._can_configure()}
        status = self._updater_request("GET", self.RECALCULATE_PATH)
        running = bool(status.get("running"))
        run = self._recalculation_run(status.get("run"), running)
        return {
            "configured": True,
            "can_run": self._can_edit(),
            "running": running,
            "run": run,
            "simulation": run["simulation"] if running and run else self._simulation(),
        }

    @api.model
    def get_recalculation_log(self, run_id, kind="events", cursor=False):
        """Registro de una corrida, desde sus logs en Datadog. Se pide a mano:
        Datadog tiene un tope de consultas por hora que comparten la Auditoria
        y la alerta.

        `events`: inicio, fin, cortes y reintentos. `changes`: las premium que
        cambian, sacadas de las lineas de pagina (hasta 500 por linea), de a
        pocas lineas por vez.
        """
        self._check_access()
        config = self._datadog_config()
        if not config["api_key"] or not config["app_key"]:
            return {"configured": False, "can_configure": self._can_configure()}
        run_id = str(run_id or "").strip()
        if not RUN_ID.match(run_id):
            raise UserError(_("No se entendió qué corrida mirar."))
        if kind not in ("events", "changes"):
            raise UserError(_("No se entendió qué parte del registro mirar."))

        start, end = self._recalculation_window()
        scope = f'service:{self.DATADOG_SERVICE} @runId:"{run_id}"'
        if kind == "changes":
            query = f'{scope} "{self.PAGE_MESSAGE}"'
            limit = self.LOG_CHANGE_PAGES
            sort = "timestamp"
        else:
            query = f'{scope} -"{self.PAGE_MESSAGE}"'
            limit = self.LOG_EVENTS
            sort = "-timestamp"
        page = {"limit": limit}
        if cursor:
            page["cursor"] = str(cursor)
        found = self._datadog_post(
            config,
            "/api/v2/logs/events/search",
            {
                "filter": {"query": query, "from": str(start), "to": str(end)},
                "sort": sort,
                "page": page,
            },
        )
        logs = found.get("data") or []
        result = {
            "configured": True,
            "kind": kind,
            "cursor": ((found.get("meta") or {}).get("page") or {}).get("after") or False,
            "datadog_url": self._datadog_link(config, query, start, end),
        }
        if kind == "changes":
            result["rows"] = [
                row for log in logs for row in self._recalculation_changes(log)
            ]
            result["pages"] = len(logs)
        else:
            result["rows"] = [self._recalculation_event(log) for log in logs]
        return result

    @api.model
    def start_recalculation(self):
        self._check_recalculation_admin()
        self._launch_recalculation("panel")
        return True

    @api.model
    def cancel_recalculation(self):
        self._check_recalculation_admin()
        response = self._updater_request("DELETE", self.RECALCULATE_PATH, "panel")
        return bool(response.get("cancelled"))

    @api.model
    def save_variables(self, values, expected):
        """Guardar las variables lanza el recalculo con las nuevas.

        No tira una excepcion si no arranca: las variables ya quedaron
        guardadas y el historial no se puede perder. Si se guardo solo una
        parte, no se lanza: recalcularia todo con un recargo a medias.
        """
        result = super().save_variables(values, expected)
        recalculation = {"started": False, "error": False}
        if result["applied"] and not result["error"]:
            if not self._updater_config()["api_key"]:
                recalculation["error"] = _("Falta conectar el Actualizador en Ajustes.")
            else:
                try:
                    self._launch_recalculation("panel-variables", replace=True)
                    recalculation["started"] = True
                except UserError as error:
                    recalculation["error"] = str(error)
        return dict(result, recalculation=recalculation)

    # ------------------------------------------------------------- interno

    PAGE_MESSAGE = "Premium recalculate page processed"
    LOG_EVENTS = 50
    LOG_CHANGE_PAGES = 5
    # Una corrida dura horas; los logs del Actualizador se guardan semanas.
    LOG_WINDOW_DAYS = 31
    EVENTS = {
        "started": ("Arrancó", "info"),
        "finished": ("Terminó", "ok"),
        "failed": ("Se cortó", "error"),
        "page attempt failed": ("Falló un intento de una página (se reintenta)", "warn"),
        "cancelled": ("Se canceló", "warn"),
        "expired": ("Se venció", "error"),
        "page discarded": ("Se descartó una página", "warn"),
        "page skipped": ("Se salteó una página", "warn"),
    }

    def _recalculation_window(self):
        end = int(time.time() * 1000)
        return end - self.LOG_WINDOW_DAYS * 86400 * 1000, end

    @staticmethod
    def _log_attributes(log):
        outer = (log or {}).get("attributes") or {}
        inner = outer.get("attributes") or {}
        return outer, inner

    def _recalculation_event(self, log):
        outer, attrs = self._log_attributes(log)
        message = str(outer.get("message") or attrs.get("message") or "")
        key = message.replace("Premium recalculate", "").strip().lower()
        label, tone = self.EVENTS.get(key, (message or _("Evento"), "info"))
        attempts = ""
        if attrs.get("attemptsMade") and attrs.get("maxAttempts"):
            attempts = f"{attrs['attemptsMade']}/{attrs['maxAttempts']}"
        return {
            "id": log.get("id") or "",
            "date": outer.get("timestamp") or "",
            "event": key,
            "label": label,
            "tone": tone,
            "page": attrs.get("page"),
            "pages": attrs.get("pages"),
            "classics": attrs.get("classics"),
            "attempts": attempts,
            "error": str(attrs.get("error") or "")[:500],
            "source": attrs.get("sourceProcess") or "",
            "percentage": attrs.get("pricingTotalPercentage"),
            "outcomes": attrs.get("outcomes") if isinstance(attrs.get("outcomes"), dict) else {},
            "skip_reasons": attrs.get("skipReasons") if isinstance(attrs.get("skipReasons"), dict) else {},
            "duration_ms": attrs.get("durationMs"),
        }

    def _recalculation_changes(self, log):
        outer, attrs = self._log_attributes(log)
        changes = attrs.get("changes")
        if not isinstance(changes, list):
            return []
        rows = []
        for change in changes:
            if not isinstance(change, dict):
                continue
            fields = change.get("changes") if isinstance(change.get("changes"), dict) else {}
            rows.append(
                {
                    "date": outer.get("timestamp") or "",
                    "page": attrs.get("page"),
                    "sku": str(change.get("sku") or ""),
                    "classic": str(change.get("classic") or ""),
                    "premium": str(change.get("premium") or ""),
                    "classic_price": change.get("classicPrice"),
                    "meli_job": str(change.get("meliJobId") or ""),
                    "fields": [
                        {"name": name, "before": pair[0], "after": pair[1]}
                        for name, pair in fields.items()
                        if isinstance(pair, (list, tuple)) and len(pair) == 2
                    ],
                }
            )
        return rows

    def _launch_recalculation(self, source, replace=False):
        """Cada corrida usa hasta el final el recargo con el que arranco. Con
        `replace`, si hay una en curso se cancela y se lanza otra."""
        try:
            self._updater_request("POST", self.RECALCULATE_PATH, source)
            return
        except UserError as error:
            if self._http_status(error) != 409:
                raise self._recalculation_error(error) from error
            if not replace:
                raise UserError(_("Ya hay un recálculo en curso.")) from error
        try:
            self._updater_request("DELETE", self.RECALCULATE_PATH, source)
            self._updater_request("POST", self.RECALCULATE_PATH, source)
        except UserError as error:
            raise self._recalculation_error(error) from error

    def _recalculation_error(self, error):
        status = self._http_status(error)
        if status == 409:
            return UserError(_("Ya hay un recálculo en curso."))
        if status == 503:
            return UserError(
                _(
                    "El Actualizador no pudo leer las variables de Catalog Sync. "
                    "Probá de nuevo en unos minutos."
                )
            )
        return error

    def _simulation(self):
        try:
            config = self._updater_request("GET", "/status").get("config") or {}
        except UserError:
            return None
        dry_run = config.get("dryRun")
        return dry_run if isinstance(dry_run, bool) else None

    @staticmethod
    def _recalculation_run(run, running):
        if not isinstance(run, dict):
            return False
        state = run.get("state") or ""
        if state == "running" and not running:
            # Se le vencio el tiempo maximo y nadie la cerro.
            state = "expired"
        outcomes = run.get("outcomes") or {}
        return {
            "id": run.get("runId") or "",
            "state": state,
            "started_at": run.get("startedAt") or False,
            "finished_at": run.get("finishedAt") or False,
            "simulation": bool(run.get("dryRun")),
            "percentage": (run.get("pricing") or {}).get("totalPercentage"),
            "reviewed": run.get("classics") or 0,
            "changed": (outcomes.get("queued") or 0) + (outcomes.get("dry-run") or 0),
            "unchanged": outcomes.get("skipped") or 0,
            "error": run.get("lastError") or "",
        }

    def _updater_config(self):
        params = self.env["ir.config_parameter"].sudo()

        def read(key, variable, default=""):
            value = params.get_param(f"lqa_admin_panel.{key}") or os.environ.get(variable)
            return (value or default).strip()

        return {
            "url": read(
                "updater_api_url", "LQA_UPDATER_API_URL", self.UPDATER_API_URL
            ).rstrip("/"),
            "api_key": read("updater_api_key", "LQA_UPDATER_API_KEY"),
        }

    def _updater_request(self, method, path, source=None):
        config = self._updater_config()
        if not config["api_key"]:
            raise UserError(_("Falta conectar el Actualizador en Ajustes."))
        headers = {"x-api-key": config["api_key"]}
        if source:
            headers["x-source-process"] = source
        response = self.env["lqa.api.client"].request_absolute_json(
            method,
            config["url"] + path,
            headers=headers,
            timeout=self.UPDATER_TIMEOUT,
        )
        if not isinstance(response, dict):
            raise UserError(_("El Actualizador respondió algo que el panel no pudo leer."))
        return response

    @staticmethod
    def _http_status(error):
        return getattr(getattr(error.__cause__, "response", None), "status_code", None)

    def _check_recalculation_admin(self):
        self._check_access()
        if not self._can_edit():
            raise AccessError(
                _("Solo administradores del panel pueden recalcular las premium.")
            )
