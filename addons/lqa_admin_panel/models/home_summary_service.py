"""Resumenes del dashboard inicial: cinco contadores de los ultimos 7 dias."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError

from .http_errors import describe_request_exception, log_http_failure, http_timeout

_logger = logging.getLogger(__name__)

ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
UTC = ZoneInfo("UTC")

# En memoria del proceso: la ultima respuesta por base, y las tandas de
# publicacion ya terminadas, que no cambian mas.
_summary_cache = {}
_finished_runs = {}


class LqaHomeSummaryService(models.AbstractModel):
    _name = "lqa.home.summary.service"
    _description = "Resumenes del dashboard inicial"

    DAYS = 7
    CACHE_SECONDS = 120
    REQUEST_TIMEOUT = 10
    RETRY_PAUSE = 0.5
    DEADLINE = 12
    WORKERS = 8
    ORDERS_PAGE = 200
    ORDERS_MAX_PAGES = 10
    RUNS_MAX = 40

    @api.model
    def get_summary(self, force=False):
        """Cada contador trae un valor por dia, de hoy hacia atras 7 dias.

        Si una fuente falla, solo ese contador queda con `error`.
        """
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_commercial_user"):
            raise AccessError(_("No tenés permisos para acceder al panel interno."))
        key = self.env.cr.dbname
        cached = _summary_cache.get(key)
        today = datetime.now(ARGENTINA).date()
        if (
            not force
            and cached
            and time.time() - cached[0] < self.CACHE_SECONDS
            and cached[1]["days"][-1] == str(today)
        ):
            return cached[1]

        days = [today - timedelta(days=back) for back in range(self.DAYS - 1, -1, -1)]
        result = {
            "days": [str(day) for day in days],
            "generated_at": datetime.now(UTC).isoformat(),
            "metrics": self._collect(days),
        }
        if not any(metric.get("error") for metric in result["metrics"].values()):
            _summary_cache[key] = (time.time(), result)
        return result

    # ------------------------------------------------------------ consultas

    def _collect(self, days):
        """Prepara los pedidos aca (los hilos no pueden usar env) y los hace
        todos a la vez: el panel atiende pocos pedidos en simultaneo."""
        builders = {
            "premium": self._premium,
            "orders": self._orders,
            "publications": self._publications,
            "invoices": self._invoices,
            "licuadas": self._licuadas,
        }
        metrics, plans = {}, {}
        for name, builder in builders.items():
            try:
                plans[name] = builder(days)
            except UserError as error:
                metrics[name] = {"error": str(error)}

        executor = ThreadPoolExecutor(max_workers=self.WORKERS)
        try:
            futures = {
                name: [executor.submit(task) for task in tasks]
                for name, (tasks, _build) in plans.items()
            }
            wait(
                [future for group in futures.values() for future in group],
                timeout=self.DEADLINE,
            )
            for name, (_tasks, build) in plans.items():
                if not all(future.done() for future in futures[name]):
                    metrics[name] = {"error": _("Tardó demasiado en responder.")}
                    continue
                try:
                    metrics[name] = build([future.result() for future in futures[name]])
                except requests.RequestException as error:
                    url = error.request.url if error.request is not None else ""
                    metrics[name] = {
                        "error": describe_request_exception(
                            error, url, timeout=self.REQUEST_TIMEOUT
                        )
                    }
                except Exception:  # noqa: BLE001 - un contador no tira el inicio
                    _logger.exception("No se pudo armar el resumen %s", name)
                    metrics[name] = {"error": _("No se pudo leer la respuesta.")}
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        return metrics

    def _request(self, method, url, headers, params=None, payload=None, retry=True):
        try:
            response = requests.request(
                method,
                url,
                headers={"Accept": "application/json", **headers},
                params=params,
                json=payload,
                timeout=http_timeout(self.REQUEST_TIMEOUT),
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as error:
            log_http_failure(method, url, error=error)
            # Todas son consultas: un corte de un instante se reintenta una vez.
            if retry and isinstance(error, requests.ConnectionError):
                time.sleep(self.RETRY_PAUSE)
                return self._request(method, url, headers, params, payload, retry=False)
            raise

    # ------------------------------------------------------------ contadores

    def _premium(self, days):
        """Datadog corta los dias en UTC: se pide por hora y se suma aca."""
        updater = self.env["lqa.updater.service"]
        config = updater._datadog_config()
        if not config["api_key"] or not config["app_key"]:
            raise UserError(_("Falta conectar Datadog en Ajustes."))
        payload = {
            "filter": {
                "query": f"service:{updater.DATADOG_SERVICE} {updater.RESULT_LOG} "
                "(@outcome:queued OR @outcome:dry-run)",
                "from": str(int(self._start(days).timestamp() * 1000)),
                "to": str(int(time.time() * 1000)),
            },
            "compute": [
                {"aggregation": "count", "type": "timeseries", "interval": "1h"}
            ],
            "group_by": [{"facet": "@outcome", "limit": 10}],
        }
        headers = {
            "DD-API-KEY": config["api_key"],
            "DD-APPLICATION-KEY": config["app_key"],
        }

        def fetch():
            return self._request(
                "POST",
                config["url"] + "/api/v2/logs/analytics/aggregate",
                headers,
                payload=payload,
            )

        def build(results):
            counts = {"queued": {}, "dry-run": {}}
            for bucket in (results[0].get("data") or {}).get("buckets") or []:
                by_day = counts.get((bucket.get("by") or {}).get("@outcome"))
                if by_day is None:
                    continue
                for point in (bucket.get("computes") or {}).get("c0") or []:
                    day = self._local_day(point["time"])
                    by_day[day] = by_day.get(day, 0) + int(point["value"] or 0)
            # Las simuladas no tocan Mercado Libre: no se mezclan con las reales.
            simulated = not any(counts["queued"].values())
            return {
                "values": self._by_day(days, counts["dry-run" if simulated else "queued"]),
                "simulated": simulated,
            }

        return [fetch], build

    def _orders(self, days):
        retailers = self.env["lqa.retailers.service"]
        url = retailers._join_url(retailers._madre_base_url(), "/api/orders")
        headers = retailers._madre_internal_headers()

        def fetch():
            items = []
            for _page in range(self.ORDERS_MAX_PAGES):
                page = self._request(
                    "GET",
                    url,
                    headers,
                    params={
                        "marketplace": "fravega",
                        "from": str(days[0]),
                        "limit": self.ORDERS_PAGE,
                        "offset": len(items),
                    },
                )
                found = page.get("items") or []
                items += found
                if not found or not page.get("hasNext"):
                    break
            return items

        def build(results):
            counts, cancelled = {}, 0
            for order in results[0]:
                day = self._local_day(order.get("purchase_date"))
                if day not in days:
                    continue
                counts[day] = counts.get(day, 0) + 1
                cancelled += str(order.get("persistence_status")).upper() == "CANCELLED"
            return {"values": self._by_day(days, counts), "cancelled": cancelled}

        return [fetch], build

    def _publications(self, days):
        """Publicadas con exito, en el dia en que se lanzo la tanda."""
        publisher = self.env["lqa.retailers.publisher.service"]
        since = self._start(days).astimezone(UTC).replace(tzinfo=None)
        runs = []
        for run in self.env["lqa.retailers.publication.run"].search(
            [("triggered_at", ">=", since), ("run_id", "not in", [False, ""])],
            order="triggered_at desc, id desc",
            limit=self.RUNS_MAX,
        ):
            if "fravega" in (run.marketplaces_json or ""):
                runs.append((run.run_id, self._local_day(run.triggered_at)))
        headers = publisher._madre_headers()
        base_url = publisher._madre_base_url()

        def fetch(run_id):
            if (base_url, run_id) in _finished_runs:
                return _finished_runs[base_url, run_id]
            run = self._request(
                "GET",
                publisher._join_url(
                    base_url,
                    publisher.PUBLICATION_RUN_PATH.format(run_id=quote(run_id, safe="")),
                ),
                headers,
            )
            # Madre manda los contadores como texto.
            counts = {
                name: int(run.get(field) or 0)
                for name, field in (
                    ("success", "actual_success_jobs"),
                    ("failed", "actual_failed_jobs"),
                    ("pending", "pending_jobs"),
                    ("processing", "processing_jobs"),
                )
            }
            if counts["success"] and not counts["pending"] + counts["processing"]:
                _finished_runs[base_url, run_id] = counts
            return counts

        def build(results):
            counts = {}
            for (_run_id, day), run in zip(runs, results):
                counts[day] = counts.get(day, 0) + run["success"]
            return {
                "values": self._by_day(days, counts),
                "last_run": results[0] if results else False,
            }

        return [lambda run_id=run_id: fetch(run_id) for run_id, _day in runs], build

    def _invoices(self, days):
        accounting = self.env["lqa.accounting.service"]
        url = accounting._join_url(
            accounting._madre_base_url(), "/api/internal/xubio/comprobantes"
        )
        headers = accounting._madre_headers()

        def fetch(day):
            page = self._request(
                "GET",
                url,
                headers,
                params={
                    "documentKind": "INVOICE",
                    "fechaDesde": str(day),
                    "fechaHasta": str(day),
                    "limit": 1,
                    "offset": 0,
                },
            )
            return int(page["total"])

        return (
            [lambda day=day: fetch(day) for day in days],
            lambda results: {"values": results},
        )

    def _licuadas(self, days):
        """Lotes (factura, CAE y envio a Mercado Libre) mas las emitidas de a una."""
        accounting = self.env["lqa.accounting.service"]
        since = self._start(days).astimezone(UTC).replace(tzinfo=None)
        recent = [("create_date", ">=", since), ("dry_run", "=", False)]
        counts = {}

        def add(day, amount):
            counts[day] = counts.get(day, 0) + amount

        for job in self.env["lqa.accounting.invoice.creation.job"].sudo().search(
            recent
            + [("stop_after", "=", accounting.LICUADORA_MODE), ("state", "=", "done")]
        ):
            created = accounting._loads(job.response_payload).get("createdInvoice") or {}
            if created.get("invoice"):
                add(job.issue_date or self._local_day(job.create_date), 1)

        running = []
        for batch in self.env["lqa.accounting.licuadora.batch"].sudo().search(recent):
            day = batch.issue_date or self._local_day(batch.create_date)
            completed = int(accounting._loads(batch.results_snapshot).get("completed") or 0)
            if batch.state == "running":
                running.append((batch.batch_id, day, completed))
            else:
                add(day, completed)
        if not running:
            return [], lambda _results: {"values": self._by_day(days, counts)}

        # El avance guardado es de la ultima vez que alguien miro el lote.
        base_url = accounting._join_url(
            accounting._invoice_base_url(), accounting.LICUADORA_BULK_PATH
        )
        headers = accounting._invoice_headers()

        def fetch(batch_id, saved):
            batch = self._request("GET", f"{base_url}/{quote(batch_id, safe='')}", headers)
            if batch.get("found") is False:
                return saved
            return int((batch.get("results") or {}).get("completed") or 0)

        def build(results):
            for (_batch_id, day, _saved), completed in zip(running, results):
                add(day, completed)
            return {"values": self._by_day(days, counts)}

        return [
            lambda batch_id=batch_id, saved=saved: fetch(batch_id, saved)
            for batch_id, _day, saved in running
        ], build

    # ------------------------------------------------------------ fechas

    @staticmethod
    def _start(days):
        return datetime(days[0].year, days[0].month, days[0].day, tzinfo=ARGENTINA)

    @staticmethod
    def _local_day(value):
        """Dia argentino de un instante en UTC (texto ISO o Datetime de Odoo)."""
        if not value:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not value.tzinfo:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(ARGENTINA).date()

    @staticmethod
    def _by_day(days, counts):
        return [counts.get(day, 0) for day in days]
