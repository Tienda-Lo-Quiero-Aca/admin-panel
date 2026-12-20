import base64
import csv
import logging
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
import io
import json
import posixpath
import re
import threading
import time
import uuid
import zipfile
from xml.etree import ElementTree

import requests

from odoo import _, api, fields, models, SUPERUSER_ID
from odoo.exceptions import AccessError, UserError

from .http_errors import describe_request_exception, log_http_failure, http_timeout
from odoo.modules.registry import Registry

import xlsxwriter

_logger = logging.getLogger(__name__)


class SelectionLimitError(UserError):
    """A selection cannot continue without changing its requested scope."""


class LqaMercadolibreCatalogService(models.AbstractModel):
    _name = "lqa.mercadolibre.catalog.service"
    _description = "Servicio de catalogo MercadoLibre"

    DEFAULT_ENDPOINT = (
        "https://catalog-meli.loquieroaca.com/analytics/products/performance"
    )
    ALLOWED_FILTERS = {
        "search",
        "brand",
        "categoryId",
        "domainId",
        "status",
        "condition",
        "listingTypeId",
        "skuPrefix",
        "hasOrders",
        "hasVisits",
        "sku",
        "currencyId",
        "minOrders",
        "maxOrders",
        "minRevenue",
        "maxRevenue",
        "minPrice",
        "maxPrice",
        "minAvailableQuantity",
        "maxAvailableQuantity",
        "minUnitsSold",
        "maxUnitsSold",
        "minVisits",
        "maxVisits",
        "minAvgTicket",
        "maxAvgTicket",
        "minOrderConversionRate",
        "maxOrderConversionRate",
        "minCatalogSoldQuantity",
        "maxCatalogSoldQuantity",
        "minDaysToFirstOrder",
        "maxDaysToFirstOrder",
        "createdFrom",
        "createdTo",
        "firstOrderFrom",
        "firstOrderTo",
        "lastOrderFrom",
        "lastOrderTo",
        "sortBy",
        "sortOrder",
        "limit",
        "offset",
    }
    BOOLEAN_FILTERS = {"hasOrders", "hasVisits"}
    CSV_COLUMNS = (
        ("item_id", "mla", "item_id"),
        ("title", "titulo", "title"),
        ("sku", "sku", "sku"),
        ("brand", "marca", "brand"),
        ("status", "estado", "status"),
        ("condition", "condicion", "condition"),
        ("listing_type_id", "tipo_publicacion", "listing_type_id"),
        ("price", "precio", "price"),
        ("currency_id", "moneda", "currency_id"),
        ("available_quantity", "stock", "available_quantity"),
        ("revenue", "facturacion", "revenue"),
        ("orders_count", "ordenes", "orders_count"),
        ("units_sold", "unidades_vendidas", "units_sold"),
        ("total_visits", "visitas", "total_visits"),
        ("order_conversion_rate", "conversion_ordenes", "order_conversion_rate"),
        ("category_id", "categoria", "category_id"),
        ("domain_id", "dominio", "domain_id"),
        ("permalink", "link_publicacion", "permalink"),
        ("date_created", "fecha_creacion", "date_created"),
        ("last_updated", "ultima_actualizacion", "last_updated"),
        ("catalog_sold_quantity", "ventas_catalogo", "catalog_sold_quantity"),
        ("avg_ticket", "ticket_promedio", "avg_ticket"),
        ("first_order_date", "primera_orden", "first_order_date"),
        ("last_order_date", "ultima_orden", "last_order_date"),
        ("unit_conversion_rate", "conversion_unidades", "unit_conversion_rate"),
    )
    DEFAULT_CSV_COLUMNS = (
        "item_id",
        "title",
        "sku",
        "status",
        "listing_type_id",
        "price",
        "available_quantity",
        "category_id",
        "permalink",
    )
    MAX_FILTER_SELECTION_ROWS = 500000
    FILTER_SELECTION_PAGE_SIZE = 1000
    FILTER_SELECTION_FETCH_CONCURRENCY = 4
    FILTER_SELECTION_CYCLE_SECONDS = 55
    FILTER_SELECTION_PAGE_RETRIES = 3
    FILTER_SELECTION_MAX_CYCLE_RETRIES = 10
    FILTER_SELECTION_API_TIMEOUT = 90
    CATALOG_QUERY_TIMEOUT = 180
    CATALOG_QUERY_RETRIES = 2
    # Catalog Sync rehace su vista cada 30 minutos: repetir antes la misma
    # consulta trae casi siempre lo mismo.
    CATALOG_QUERY_CACHE_MINUTES = 10
    # Hasta esta antiguedad un resultado se muestra mientras llega el nuevo.
    CATALOG_QUERY_STALE_HOURS = 24
    CATALOG_TOTAL_CACHE_MINUTES = 30
    # Dos intentos de CATALOG_QUERY_TIMEOUT y margen. Pasado esto, el worker
    # que la corria se reciclo y la consulta no va a terminar nunca.
    CATALOG_QUERY_LOST_MINUTES = 7
    # Ordenar 2,5 millones de publicaciones por facturacion tarda entre 15 y 90
    # segundos, y solo unas 9.000 vendieron algo. En estos ordenes las que
    # vendieron van primero, asi que pedir solo esas (3 a 6 s) trae la misma
    # pagina mientras la ultima fila tenga un valor. Comparado en produccion
    # contra la consulta completa: mismas publicaciones y mismo orden.
    QUICK_SORTS = {
        "revenue": "revenue",
        "ordersCount": "orders_count",
        "unitsSold": "units_sold",
        "avgTicket": "avg_ticket",
        "orderConversionRate": "order_conversion_rate",
        "lastOrderDate": "last_order_date",
    }
    # Con cualquier otro filtro la consulta ya es corta y el atajo no ayuda.
    QUICK_FILTERS = {"status", "listingTypeId", "condition", "currencyId"}
    PAGE_KEYS = {"sortBy", "sortOrder", "limit", "offset"}
    PRODUCT_EXTRA_TIMEOUT = 8
    PRODUCT_VISITS_DAYS = 120
    MAX_SAVED_VIEWS = 20
    MLA_FILE_MAX_BYTES = 20 * 1024 * 1024
    # Un lote solo commitea al terminar, asi que su duracion es lo maximo que
    # podemos perder si el worker se recicla. Con 20 el lote tardaba ~55s y el
    # worker moria antes de escribir una sola vez: el job quedaba en cero para
    # siempre. Con 5 commitea cada ~8s y un reinicio cuesta un lote, no todo.
    MLA_FILE_ENRICH_BATCH_SIZE = 5
    # Catalog API esta topeada en ~0.65 req/s para este origen: con 1 request
    # concurrente cada uno tarda 1.5s y con 10 tarda 11.3s, o sea el mismo
    # throughput con siete veces peor latencia. Mas concurrencia solo acerca
    # cada request al timeout de 25s sin traer un solo MLA extra por segundo.
    MLA_FILE_FETCH_CONCURRENCY = 4
    MLA_FILE_INLINE_CYCLES = 5
    MLA_FILE_API_TIMEOUT = 25
    MLA_FILE_PAGE_RETRIES = 2
    MLA_FILE_SAVE_BATCH_SIZE = 500
    # Pedir 1000 filas cuesta lo mismo que pedir 100 (~10s en los dos casos):
    # el costo del endpoint es por consulta, no por fila.
    EXPORT_PAGE_SIZE = 1000
    EXPORT_CYCLE_SECONDS = 120
    EXPORT_MAX_PARTS = 50
    EXPORT_MAX_ROWS_PER_SHEET = 1048575
    # Tope de filas por exportacion. Catalog Sync pagina por offset: medido en
    # produccion, una pagina de 1.000 tarda 15-55 s hasta el offset 500.000 y
    # pasado el 1.000.000 no responde en 90 s, asi que una exportacion mas
    # grande corre horas y termina fallando por timeout. Mejor decirlo antes.
    EXPORT_MAX_ROWS = 500000
    EXPORT_RETENTION_DAYS = 7
    # Paginas que se piden a la vez: cada consulta tarda lo mismo, asi que
    # pedir 4 juntas cuadruplica la velocidad sin cargar mas el panel.
    EXPORT_FETCH_CONCURRENCY = 4
    # Despues de esto una exportacion terminada deja de mostrarse como tarjeta
    # (sigue en el historial).
    EXPORT_CARD_HOURS = 12
    MLA_FILE_BATCH_DEADLINE = 90
    JOB_HEARTBEAT_STALE_MINUTES = 5
    # Exportaciones y guardados masivos corren en el cron (su propio proceso),
    # nunca en un hilo del worker web: Odoo recicla esos workers al pasar el
    # limite de memoria y el hilo moria a mitad de camino sin dejar error; la
    # exportacion quedaba 5 minutos "trabada" y asi una de 176.000 filas
    # tardaba 9 horas. Cada corrida del cron trabaja este tiempo y se vuelve a
    # disparar si queda trabajo.
    CRON_BUDGET_SECONDS = 150

    @api.model
    def get_products(self, filters=None):
        if not self.env.user.has_group(
            "lqa_admin_panel.group_lqa_commercial_user"
        ):
            raise AccessError(_("No tenés permisos para consultar este catálogo."))

        params = self._prepare_params(filters or {})
        endpoint = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param(
                "lqa_admin_panel.mercadolibre_catalog_url",
                self.DEFAULT_ENDPOINT,
            )
        )
        if not endpoint:
            raise UserError(_("Configurá la URL del catálogo MercadoLibre."))

        response = self.env["lqa.api.client"].request_absolute_json(
            "GET",
            endpoint,
            params=params,
            timeout=self.CATALOG_QUERY_TIMEOUT,
        )
        products = response.get("products") or []

        return {
            "pagination": response.get("pagination") or {},
            "sort": response.get("sort") or {},
            "products": [self._normalize_product(product) for product in products],
        }

    @api.model
    def start_products_query(self, filters=None, force=False):
        """Pide una pagina del catalogo. Devuelve el resultado si hay uno
        reciente; si no, el id de la consulta y, en "stale", lo ultimo que se
        supo de esa misma pagina para mostrar mientras tanto.

        El catalogo es el mismo para todos los que pueden verlo, asi que lo que
        ya pidio una persona le sirve a las demas.
        """
        self._check_access()
        params = self._prepare_params(filters or {})
        filters_json = json.dumps(params, ensure_ascii=False, sort_keys=True)
        Query = self.env["lqa.mercadolibre.catalog.query"].sudo()
        now = fields.Datetime.now()
        last = Query.search(
            [
                ("state", "=", "done"),
                ("filters_json", "=", filters_json),
                (
                    "finished_at",
                    ">=",
                    now - timedelta(hours=self.CATALOG_QUERY_STALE_HOURS),
                ),
            ],
            order="finished_at desc, id desc",
            limit=1,
        )
        if (
            last
            and not force
            and last.finished_at
            >= now - timedelta(minutes=self.CATALOG_QUERY_CACHE_MINUTES)
        ):
            return dict(self._query_to_dict(last), cached=True)

        # La misma consulta ya en curso (otra persona, o la pagina siguiente
        # que se pidio por adelantado): se espera esa en vez de pedirla dos veces.
        query = Query.search(
            [
                ("state", "in", ("queued", "running")),
                ("filters_json", "=", filters_json),
                (
                    "create_date",
                    ">=",
                    now - timedelta(minutes=self.CATALOG_QUERY_LOST_MINUTES),
                ),
            ],
            order="id desc",
            limit=1,
        )
        if not query:
            query = Query.create(
                {
                    "requested_by_id": self.env.user.id,
                    "filters_json": filters_json,
                    "total_key": self._total_key(params),
                }
            )
            thread = threading.Thread(
                target=self._run_products_query,
                args=(self.env.cr.dbname, query.id, bool(force)),
                name=f"lqa-meli-catalog-query-{query.id}",
                daemon=True,
            )
            self.env.cr.postcommit.add(thread.start)
        response = self._query_to_dict(query)
        if last:
            response["stale"] = self._query_to_dict(last)
        return response

    @api.model
    def get_products_query(self, query_id, only_total=False):
        self._check_access()
        query = (
            self.env["lqa.mercadolibre.catalog.query"]
            .sudo()
            .browse(self._as_int(query_id, 0))
            .exists()
        )
        if not query:
            raise UserError(_("La consulta del catálogo no existe."))
        return self._query_to_dict(query, only_total=only_total)

    def _query_to_dict(self, query, only_total=False):
        now = fields.Datetime.now()
        data = {
            "id": query.id,
            "state": query.state,
            "result": {},
            "error": query.error_message or "",
            "totalPending": False,
            "finishedAt": fields.Datetime.to_string(query.finished_at)
            if query.finished_at
            else "",
        }
        if query.state in ("queued", "running"):
            if query.create_date < now - timedelta(
                minutes=self.CATALOG_QUERY_LOST_MINUTES
            ):
                data["state"] = "failed"
                data["error"] = _("La consulta se cortó antes de terminar. Volvé a intentar.")
            return data
        if query.state != "done":
            return data
        result = self._json_loads(query.result_json, {})
        if query.total_pending:
            # La cuenta pudo terminarla otra consulta del mismo filtro.
            total = self._known_total(query.total_key, since=query.finished_at)
            if total is not None:
                self._set_total(result, total)
            else:
                data["totalPending"] = query.finished_at >= now - timedelta(
                    minutes=self.CATALOG_QUERY_LOST_MINUTES
                )
        if only_total:
            result = {"pagination": result.get("pagination") or {}}
        data["result"] = result
        return data

    @staticmethod
    def _set_total(result, total):
        pagination = result.setdefault("pagination", {})
        pagination["total"] = total

    def _total_key(self, params):
        return json.dumps(
            {
                key: value
                for key, value in params.items()
                if key not in self.PAGE_KEYS
            },
            ensure_ascii=False,
            sort_keys=True,
        )

    def _known_total(self, total_key, since):
        """Cuantas publicaciones tiene un filtro, si se conto despues de since."""
        query = (
            self.env["lqa.mercadolibre.catalog.query"]
            .sudo()
            .search(
                [
                    ("total_key", "=", total_key),
                    ("total_known", "=", True),
                    ("total_at", ">=", since),
                ],
                order="total_at desc, id desc",
                limit=1,
            )
        )
        return query.total_count if query else None

    def _quick_params(self, params):
        """La consulta corta equivalente, o None si no la hay."""
        column = self.QUICK_SORTS.get(params.get("sortBy"))
        if not column or params.get("sortOrder") != "desc":
            return None
        if set(params) - self.PAGE_KEYS - self.QUICK_FILTERS:
            return None
        return dict(params, hasOrders="true")

    def _quick_page_is_exact(self, params, products):
        """Si la ultima fila todavia tiene un valor, ninguna publicacion sin
        ventas podria haber entrado en la pagina."""
        if len(products) < params["limit"]:
            return False
        value = products[-1].get(self.QUICK_SORTS[params["sortBy"]])
        if params["sortBy"] == "lastOrderDate":
            return bool(value)
        return self._as_float(value, 0) > 0

    def _fetch_catalog_page(self, params):
        """Devuelve (respuesta, exacta). exacta en False: las publicaciones son
        las correctas pero el total es el de la consulta corta."""
        endpoint = self._catalog_endpoint()
        quick = self._quick_params(params)
        if quick:
            response = self._request_catalog_query(endpoint, quick)
            if self._quick_page_is_exact(params, response.get("products") or []):
                return response, False
        # Un ASIN casi siempre es el comienzo del SKU, y buscarlo asi evita
        # recorrer titulos y marcas. Si no aparece, va la busqueda completa.
        search = str(params.get("search") or "").upper()
        if re.fullmatch(r"B0[A-Z0-9]{8}", search) and not params.get("skuPrefix"):
            by_sku = {key: value for key, value in params.items() if key != "search"}
            response = self._request_catalog_query(
                endpoint, dict(by_sku, skuPrefix=search)
            )
            if (response.get("pagination") or {}).get("total"):
                return response, True
        return self._request_catalog_query(endpoint, params), True

    @staticmethod
    def _run_products_query(dbname, query_id, force=False):
        with Registry(dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            query = env["lqa.mercadolibre.catalog.query"].browse(query_id).exists()
            if not query:
                return
            query.write(
                {"state": "running", "started_at": fields.Datetime.now()}
            )
            cr.commit()
            service = env["lqa.mercadolibre.catalog.service"]
            needs_total = False
            params = {}
            try:
                params = json.loads(query.filters_json or "{}")
                total_key = query.total_key
                started = time.monotonic()
                response, exact = service._fetch_catalog_page(params)
                result = {
                    "pagination": response.get("pagination") or {},
                    "sort": response.get("sort") or {},
                    "products": [
                        service._normalize_product(product)
                        for product in response.get("products") or []
                    ],
                    "took": round(time.monotonic() - started, 1),
                }
                # Los totales que contaron otras consultas mientras tanto solo
                # se ven en una transaccion nueva.
                cr.commit()
                now = fields.Datetime.now()
                values = {
                    "state": "done",
                    "error_message": False,
                    "finished_at": now,
                }
                total = service._as_int(result["pagination"].get("total"), 0)
                if not exact:
                    total = None
                    if not force:
                        total = service._known_total(
                            total_key,
                            now
                            - timedelta(minutes=service.CATALOG_TOTAL_CACHE_MINUTES),
                        )
                    if total is None:
                        needs_total = True
                        # Mientras se cuenta, el ultimo total conocido.
                        total = service._known_total(
                            total_key,
                            now - timedelta(hours=service.CATALOG_QUERY_STALE_HOURS),
                        )
                    service._set_total(result, total)
                else:
                    values.update(
                        {"total_known": True, "total_count": total, "total_at": now}
                    )
                values.update(
                    {
                        "total_pending": needs_total,
                        "result_json": json.dumps(result, ensure_ascii=False),
                    }
                )
                query.write(values)
            except Exception as error:
                cr.rollback()
                needs_total = False
                query.write(
                    {
                        "state": "failed",
                        "error_message": str(error),
                        "finished_at": fields.Datetime.now(),
                    }
                )
            cr.commit()
            if needs_total:
                service._count_products(query, params)
                cr.commit()

    def _count_products(self, query, params):
        """Cuenta el filtro completo despues de haber entregado la pagina."""
        other = query.search(
            [
                ("id", "!=", query.id),
                ("total_key", "=", query.total_key),
                ("total_pending", "=", True),
                ("id", "<", query.id),
                (
                    "finished_at",
                    ">=",
                    fields.Datetime.now() - timedelta(minutes=2),
                ),
            ],
            limit=1,
        )
        if other:
            return
        count_params = {
            key: value for key, value in params.items() if key not in self.PAGE_KEYS
        }
        count_params.update(
            {"limit": 1, "offset": 0, "sortBy": "itemId", "sortOrder": "asc"}
        )
        try:
            response = self._request_catalog_query(
                self._catalog_endpoint(), count_params
            )
        except UserError:
            # La pagina ya esta en pantalla: sin el total se navega igual.
            query.write({"total_pending": False})
            return
        total = self._as_int((response.get("pagination") or {}).get("total"), 0)
        result = self._json_loads(query.result_json, {})
        self._set_total(result, total)
        query.write(
            {
                "total_pending": False,
                "total_known": True,
                "total_count": total,
                "total_at": fields.Datetime.now(),
                "result_json": json.dumps(result, ensure_ascii=False),
            }
        )

    # ------------------------------------------------------- pantalla

    @api.model
    def get_catalog_start(self):
        """Todo lo que la pantalla necesita al abrir, en un solo pedido."""
        self._check_access()
        return {
            "folders": self.get_selection_folders(),
            "selectionJob": self.get_active_selection_job(),
            "exportJob": self.get_active_catalog_export(),
            "views": self.get_saved_views(),
        }

    @api.model
    def get_saved_views(self):
        self._check_access()
        views = (
            self.env["lqa.mercadolibre.catalog.view"]
            .sudo()
            .search([("user_id", "=", self.env.user.id)])
        )
        return [
            {
                "id": view.id,
                "name": view.name,
                "filters": self._json_loads(view.filters_json, {}),
            }
            for view in views
        ]

    @api.model
    def save_view(self, name, filters):
        """Guarda los filtros con un nombre. Repetir el nombre la reemplaza."""
        self._check_access()
        name = self._clean(name)[:40]
        if not name:
            raise UserError(_("Poné un nombre para la vista."))
        filters = filters if isinstance(filters, dict) else {}
        values = {
            "name": name,
            "filters_json": json.dumps(
                {
                    key: str(value)
                    for key, value in filters.items()
                    if key in self.ALLOWED_FILTERS
                    and key not in ("limit", "offset")
                    and value not in (None, "", False)
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
        }
        View = self.env["lqa.mercadolibre.catalog.view"].sudo()
        mine = View.search([("user_id", "=", self.env.user.id)])
        same = mine.filtered(lambda view: view.name.lower() == name.lower())[:1]
        if same:
            same.write(values)
        elif len(mine) >= self.MAX_SAVED_VIEWS:
            raise UserError(
                _("Podés guardar hasta %s vistas. Borrá alguna para sumar otra.")
                % self.MAX_SAVED_VIEWS
            )
        else:
            View.create(dict(values, user_id=self.env.user.id))
        return self.get_saved_views()

    @api.model
    def delete_view(self, view_id):
        self._check_access()
        self.env["lqa.mercadolibre.catalog.view"].sudo().search(
            [
                ("id", "=", self._as_int(view_id, 0)),
                ("user_id", "=", self.env.user.id),
            ]
        ).unlink()
        return self.get_saved_views()

    @api.model
    def get_product_extra(self, item_id, sku="", seller_id=""):
        """Lo que la lista no trae de una publicacion: como esta ahora, sus
        mediciones de visitas y las otras publicaciones del mismo SKU.

        Cada parte puede faltar sin que falten las demas.
        """
        self._check_access()
        item_id = self._clean(item_id).upper()
        sku = self._clean(sku)
        seller_id = self._clean(seller_id)
        if not re.fullmatch(r"MLA\d+", item_id):
            raise UserError(_("El MLA no es válido."))
        api_key = self._catalog_api_key()
        if not api_key:
            return {"configured": False}
        base = self._catalog_endpoint().split("?", 1)[0].rstrip("/")
        base = base.rsplit("/performance", 1)[0]
        since = fields.Date.today() - timedelta(days=self.PRODUCT_VISITS_DAYS)
        requests_by_part = {
            "live": ("/lookup", {"ids": item_id}),
            "visits": (
                "/visit-history",
                {"ids": item_id, "from": since.isoformat(), "limit": 500},
            ),
        }
        if sku and seller_id.isdigit():
            requests_by_part["siblings"] = (
                "/by-sku",
                {"sellerId": seller_id, "sku": sku},
            )

        def fetch(path, params):
            response = requests.get(
                base + path,
                params=params,
                headers={"Accept": "application/json", "x-internal-api-key": api_key},
                timeout=http_timeout(self.PRODUCT_EXTRA_TIMEOUT),
            )
            response.raise_for_status()
            return response.json()

        parts = {}
        with ThreadPoolExecutor(max_workers=len(requests_by_part)) as pool:
            futures = {
                part: pool.submit(fetch, path, params)
                for part, (path, params) in requests_by_part.items()
            }
            for part, future in futures.items():
                try:
                    parts[part] = future.result()
                except (requests.RequestException, ValueError) as error:
                    log_http_failure("GET", base + requests_by_part[part][0], error=error)
                    parts[part] = None
        return self._product_extra_to_dict(item_id, parts)

    def _product_extra_to_dict(self, item_id, parts):
        def rows(part, key):
            data = parts.get(part)
            found = data.get(key) if isinstance(data, dict) else None
            return [row for row in found or [] if isinstance(row, dict)]

        live = next(
            (row for row in rows("live", "products") if row.get("itemId") == item_id),
            None,
        )
        return {
            "configured": True,
            "live": live
            and {
                "price": live.get("price"),
                "status": live.get("status"),
                "updatedAt": live.get("last_updated"),
            },
            "visits": [
                {"at": row.get("capturedAt"), "visits": self._as_int(row.get("visits"), 0)}
                for row in rows("visits", "snapshots")
                if row.get("capturedAt")
            ],
            "visitsFailed": parts.get("visits") is None,
            "siblings": [
                {
                    "itemId": row.get("itemId"),
                    "title": row.get("title"),
                    "listingTypeId": row.get("listingTypeId"),
                    "status": row.get("status"),
                    "price": row.get("price"),
                    "stock": row.get("stock"),
                }
                for row in rows("siblings", "products")
                if row.get("itemId") and row.get("itemId") != item_id
            ][:30],
        }

    def _request_catalog_query(self, endpoint, params):
        last_error = None
        for attempt in range(1, self.CATALOG_QUERY_RETRIES + 1):
            try:
                response = requests.get(
                    endpoint,
                    headers={"Accept": "application/json"},
                    params=params,
                    timeout=http_timeout(self.CATALOG_QUERY_TIMEOUT),
                )
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as error:
                last_error = error
                if attempt < self.CATALOG_QUERY_RETRIES:
                    time.sleep(attempt * 3)
        log_http_failure("GET", endpoint, error=last_error)
        raise UserError(
            _("%s Se intentó %s veces.")
            % (
                describe_request_exception(
                    last_error, endpoint, timeout=self.CATALOG_QUERY_TIMEOUT
                ),
                self.CATALOG_QUERY_RETRIES,
            )
        )

    @api.model
    def get_selection_folders(self):
        self._check_access()
        folders = self.env["lqa.mercadolibre.selection.folder"].search(
            [("active", "=", True)],
            order="write_date desc, id desc",
        )
        return [self._folder_to_dict(folder) for folder in folders]

    @api.model
    def create_selection_folder(self, name, description=False):
        self._check_access()
        name = str(name or "").strip()
        if not name:
            raise UserError(_("Indicá un nombre para la carpeta."))
        folder = self.env["lqa.mercadolibre.selection.folder"].create(
            {
                "name": name,
                "description": str(description or "").strip(),
            }
        )
        return self._folder_to_dict(folder)

    @api.model
    def import_mla_file_to_folder(self, name, filename, content_base64):
        self._check_access()
        name = self._clean(name)
        filename = self._clean(filename)
        if not name:
            raise UserError(_("Indicá un nombre para la carpeta."))
        if not filename or not content_base64:
            raise UserError(_("Seleccioná un archivo CSV o XLSX."))
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension not in {"csv", "xlsx"}:
            raise UserError(_("El archivo debe ser CSV o XLSX."))
        try:
            content = base64.b64decode(content_base64, validate=True)
        except (ValueError, TypeError) as error:
            raise UserError(_("No se pudo leer el archivo enviado.")) from error
        if not content:
            raise UserError(_("El archivo esta vacio."))
        if len(content) > self.MLA_FILE_MAX_BYTES:
            raise UserError(_("El archivo puede pesar como máximo 20 MB."))

        rows = (
            self._read_mla_csv_rows(content)
            if extension == "csv"
            else self._read_mla_xlsx_rows(content)
        )
        mla_codes, invalid_count = self._extract_mla_codes(rows)
        if not mla_codes:
            raise UserError(_("No encontré MLAs válidos en la primera columna."))
        if len(mla_codes) > self.MAX_FILTER_SELECTION_ROWS:
            raise UserError(
                _("El archivo supera el máximo de %s MLAs por carpeta.")
                % self.MAX_FILTER_SELECTION_ROWS
            )

        folder = self.env["lqa.mercadolibre.selection.folder"].create(
            {
                "name": name,
                "description": _("Importada desde %s") % filename,
            }
        )
        job = self.env["lqa.mercadolibre.selection.job"].sudo().create(
            {
                "folder_id": folder.id,
                "requested_by_id": self.env.user.id,
                "source_type": "mla_file",
                "input_filename": filename,
                "mla_codes_json": json.dumps(mla_codes, ensure_ascii=False),
                "filters_json": "{}",
                "matched_count": len(mla_codes),
                "invalid_count": invalid_count,
                "initial_count_recorded": True,
            }
        )
        self._spawn_selection_worker(job, "mla-import")
        return {
            "folder": self._folder_to_dict(folder),
            "job": self._selection_job_to_dict(job),
        }

    @api.model
    def save_products_to_folder(self, folder_id, products):
        self._check_access()
        folder = self._get_folder(folder_id)
        if not isinstance(products, list) or not products:
            raise UserError(_("Seleccioná al menos un producto."))

        current_count = self.env["lqa.mercadolibre.selection.item"].search_count(
            [("folder_id", "=", folder.id)]
        )
        result = self._save_product_batch(
            folder,
            products,
            max_folder_size=self.MAX_FILTER_SELECTION_ROWS,
            current_count=current_count,
        )
        return {
            "folder": self._folder_to_dict(folder),
            **result,
        }

    @api.model
    def save_filtered_products_to_folder(self, folder_id, filters=None):
        self._check_access()
        folder = self._get_folder(folder_id)
        active_job = (
            self.env["lqa.mercadolibre.selection.job"]
            .sudo()
            .search_count(
                [
                    ("folder_id", "=", folder.id),
                    ("state", "in", ["queued", "running"]),
                ]
            )
        )
        if active_job:
            raise UserError(
                _("Esta carpeta ya tiene un guardado masivo en curso.")
            )
        filters = dict(filters or {})
        filters["offset"] = 0
        filters["limit"] = self.FILTER_SELECTION_PAGE_SIZE
        initial_folder_count = self.env[
            "lqa.mercadolibre.selection.item"
        ].search_count([("folder_id", "=", folder.id)])
        job = self.env["lqa.mercadolibre.selection.job"].sudo().create(
            {
                "folder_id": folder.id,
                "requested_by_id": self.env.user.id,
                "filters_json": json.dumps(filters, ensure_ascii=False),
                "initial_folder_count": initial_folder_count,
                "initial_count_recorded": True,
            }
        )
        self._spawn_selection_worker(job, "selection")
        return self._selection_job_to_dict(job)

    @api.model
    def get_selection_job(self, job_id):
        self._check_access()
        job = self._get_selection_job_for_user(job_id)
        self._resume_stale_mla_file_job(job)
        return self._selection_job_to_dict(job)

    @api.model
    def get_active_selection_job(self):
        self._check_access()
        job = (
            self.env["lqa.mercadolibre.selection.job"]
            .sudo()
            .search(
                [
                    ("requested_by_id", "=", self.env.user.id),
                    ("state", "in", ["queued", "running"]),
                ],
                order="id desc",
                limit=1,
            )
        )
        if not job:
            job = (
                self.env["lqa.mercadolibre.selection.job"]
                .sudo()
                .search(
                    [
                        ("requested_by_id", "=", self.env.user.id),
                        ("state", "=", "failed"),
                    ],
                    order="id desc",
                    limit=1,
                )
            )
        return self._selection_job_to_dict(job) if job else False

    @api.model
    def get_latest_mla_file_job(self):
        self._check_access()
        job = (
            self.env["lqa.mercadolibre.selection.job"]
            .sudo()
            .search(
                [
                    ("requested_by_id", "=", self.env.user.id),
                    ("source_type", "=", "mla_file"),
                ],
                order="id desc",
                limit=1,
            )
        )
        if job:
            self._resume_stale_mla_file_job(job)
        return self._selection_job_to_dict(job) if job else False

    def _claim_job(self, job, token):
        """Take exclusive ownership of a job with one atomic UPDATE.

        Postgres serialises concurrent UPDATEs on the same row, so exactly one
        caller can move a job out of `queued` (or steal a `running` job whose
        worker stopped sending heartbeats). Every other caller gets zero rows
        back and must leave the job alone. This is what stops the cron, the
        import thread and each UI poll from all processing the same folder.
        """
        now = fields.Datetime.now()
        stale_before = now - timedelta(minutes=self.JOB_HEARTBEAT_STALE_MINUTES)
        self.env.cr.execute(
            """
            UPDATE lqa_mercadolibre_selection_job
               SET state = 'running',
                   worker_token = %(token)s,
                   started_at = COALESCE(started_at, %(now)s),
                   last_progress_at = %(now)s
             WHERE id = %(job_id)s
               AND (
                     state = 'queued'
                     OR (
                          state = 'running'
                          AND (
                                last_progress_at IS NULL
                                OR last_progress_at < %(stale_before)s
                              )
                        )
                   )
         RETURNING id
            """,
            {
                "token": token,
                "now": now,
                "job_id": job.id,
                "stale_before": stale_before,
            },
        )
        claimed = bool(self.env.cr.fetchone())
        job.invalidate_recordset()
        return claimed

    def _job_still_mine(self, job, token):
        """Read state and owner straight from the row, bypassing the cache."""
        self.env.cr.execute(
            "SELECT state, worker_token"
            "  FROM lqa_mercadolibre_selection_job"
            " WHERE id = %s",
            (job.id,),
        )
        row = self.env.cr.fetchone()
        if not row:
            return False
        state, owner = row
        return state == "running" and owner == token

    @staticmethod
    def _format_job_error(error):
        """Never lose the exception type.

        MemoryError -- and a few others -- stringify to the empty string, so
        storing only str(error) leaves a failed job with a blank reason and
        nothing to go on from the panel.
        """
        detail = str(error).strip()
        name = type(error).__name__
        return f"{name}: {detail}" if detail else name

    def _release_job(self, job, values):
        job.write({"worker_token": False, **values})

    def _spawn_selection_worker(self, job, label):
        self._trigger_cron("lqa_admin_panel.ir_cron_lqa_mercadolibre_selection_jobs")

    def _resume_stale_mla_file_job(self, job):
        """Nudge an abandoned import back to life while its owner watches.

        The spawned worker claims the job atomically before touching anything,
        so it is harmless if the cron -- or another browser tab polling at the
        same moment -- already got there first: the loser exits immediately.
        """
        if job.source_type != "mla_file":
            return
        if job.state not in {"queued", "running"}:
            return
        idle_minutes = 1 if job.state == "queued" else self.JOB_HEARTBEAT_STALE_MINUTES
        stale_before = fields.Datetime.now() - timedelta(minutes=idle_minutes)
        if job.last_progress_at and job.last_progress_at >= stale_before:
            return
        self._spawn_selection_worker(job, "mla-resume")

    @api.model
    def cancel_selection_job(self, job_id):
        self._check_access()
        job = self._get_selection_job_for_user(job_id)
        if job.state not in {"queued", "running"}:
            raise UserError(_("Este proceso ya terminó."))
        # Dropping the token is what stops the running worker: it re-reads the
        # row before every batch and abandons the job when it is no longer its
        # owner. Rows already saved stay in the folder.
        job.write(
            {
                "state": "cancelled",
                "worker_token": False,
                "finished_at": fields.Datetime.now(),
                "error_message": False,
            }
        )
        return self._selection_job_to_dict(job)

    def _get_selection_job_for_user(self, job_id):
        job = (
            self.env["lqa.mercadolibre.selection.job"]
            .sudo()
            .browse(self._as_int(job_id, 0))
            .exists()
        )
        if not job:
            raise UserError(_("El proceso de guardado no existe."))
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and job.requested_by_id != self.env.user
        ):
            raise AccessError(_("No tenés acceso a este proceso."))
        return job

    @api.model
    def retry_selection_job(self, job_id):
        self._check_access()
        job = self._get_selection_job_for_user(job_id)
        if job.state not in {"failed", "cancelled"}:
            raise UserError(
                _("Solo se pueden reintentar procesos fallidos o cancelados.")
            )
        job.write(
            {
                "state": "queued",
                "retry_count": 0,
                "error_message": False,
                "finished_at": False,
                "worker_token": False,
                "last_progress_at": False,
            }
        )
        self._spawn_selection_worker(job, "selection-retry")
        return self._selection_job_to_dict(job)

    @staticmethod
    def _run_filtered_selection_job(dbname, job_id):
        token = uuid.uuid4().hex
        with Registry(dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            job = env["lqa.mercadolibre.selection.job"].browse(job_id).exists()
            if not job:
                return
            service = env["lqa.mercadolibre.catalog.service"]
            max_cycles = (
                service.MLA_FILE_INLINE_CYCLES
                if job.source_type == "mla_file"
                else 1
            )
            for _cycle in range(max_cycles):
                if not service._claim_job(job, token):
                    # Otro worker lo tomo primero, o el usuario lo cancelo.
                    cr.rollback()
                    return
                cr.commit()
                service._process_selection_job_cycle(job, token)
                job.invalidate_recordset()
                if job.state != "queued":
                    break

    @api.model
    def process_pending_selection_jobs(self):
        """Advance one job per cron tick, taking ownership atomically first."""
        job_model = self.env["lqa.mercadolibre.selection.job"].sudo()
        stale_before = fields.Datetime.now() - timedelta(
            minutes=self.JOB_HEARTBEAT_STALE_MINUTES
        )
        candidates = job_model.search(
            [
                "|",
                ("state", "=", "queued"),
                "&",
                ("state", "=", "running"),
                "|",
                ("last_progress_at", "=", False),
                ("last_progress_at", "<", stale_before),
            ],
            order="id",
            limit=20,
        )
        if not candidates:
            return True
        # Atendemos primero al que hace mas tiempo que no avanza (y a los que
        # nunca arrancaron). Ordenar por id dejaba que una carpeta enorme o un
        # job que falla en loop bloqueara para siempre a todo lo que entro
        # despues.
        candidates = candidates.sorted(
            key=lambda job: job.last_progress_at or datetime.min
        )
        token = uuid.uuid4().hex
        for candidate in candidates:
            if not self._claim_job(candidate, token):
                # Otro worker se lo llevo entre el search y el claim.
                continue
            self.env.cr.commit()
            self._process_selection_job_cycle(candidate, token)
            break
        # Si queda algo en cola, el cron vuelve enseguida en vez de esperar el
        # minuto (antes eso lo hacia un hilo del worker web, que moria).
        if job_model.search_count([("state", "in", ["queued", "running"])]):
            self._trigger_cron("lqa_admin_panel.ir_cron_lqa_mercadolibre_selection_jobs")
        return True

    def _process_selection_job_cycle(self, job, token=None):
        """Run one bounded slice of a job. The caller must already own it."""
        try:
            if job.source_type == "mla_file":
                result = self._save_mla_file_products_in_batches(job, token)
            else:
                filters = json.loads(job.filters_json or "{}")
                result = self._save_filtered_products_in_batches(job, filters)
            if result.pop("stopped", False):
                # Cancelado, o robado por otro worker: no pisamos su estado.
                self.env.cr.commit()
                return
            progressed = result.pop("progressed", True)
            if result.pop("completed", False):
                self._release_job(
                    job,
                    {
                        "state": "done",
                        "finished_at": fields.Datetime.now(),
                        "error_message": False,
                        "retry_count": 0,
                        **result,
                    },
                )
            else:
                # Solo limpiamos el contador de reintentos si el ciclo avanzo;
                # asi un job que falla siempre en el mismo lote termina en
                # failed en vez de reintentar para siempre.
                if progressed:
                    result["retry_count"] = 0
                self._release_job(job, {"state": "queued", **result})
        except SelectionLimitError as error:
            self.env.cr.rollback()
            job.invalidate_recordset()
            self._release_job(
                job,
                {
                    "state": "failed",
                    "finished_at": fields.Datetime.now(),
                    "error_message": str(error),
                },
            )
        except Exception as error:
            # Un error de base de datos deja el cursor abortado: sin rollback el
            # write de abajo tambien falla y el job se queda pegado en running
            # hasta que expire el heartbeat. Lo ya commiteado no se pierde.
            self.env.cr.rollback()
            job.invalidate_recordset()
            _logger.exception(
                "Fallo un ciclo del job de seleccion %s (carpeta %s)",
                job.id,
                job.folder_id.id,
            )
            retry_count = job.retry_count + 1
            values = {
                "retry_count": retry_count,
                "error_message": self._format_job_error(error),
                "last_progress_at": fields.Datetime.now(),
            }
            # Reintentar diez veces algo que se quedo sin memoria solo consigue
            # que el worker muera diez veces seguidas. Cortamos de una.
            fatal = isinstance(error, MemoryError)
            if fatal or retry_count >= self.FILTER_SELECTION_MAX_CYCLE_RETRIES:
                values.update(
                    {"state": "failed", "finished_at": fields.Datetime.now()}
                )
            else:
                values["state"] = "queued"
            self._release_job(job, values)
        self.env.cr.commit()

    def _save_mla_file_products_in_batches(self, job, token=None):
        """Save the MLAs first, enrich them against Catalog API afterwards.

        Phase 1 only touches the database, so the folder fills up in seconds and
        a worker that dies mid-import never replays rows it already wrote.
        Phase 2 is the slow part (one HTTP lookup per MLA) and advances its own
        cursor, so a failure there can no longer rewind -- or endlessly replay
        -- what phase 1 already saved.
        """
        mla_codes = json.loads(job.mla_codes_json or "[]")
        total = len(mla_codes)
        save_cursor = min(max(job.cursor_offset or 0, 0), total)
        enrich_cursor = min(max(job.enrich_offset or 0, 0), total)
        cycle_started = time.monotonic()
        added = job.added_count
        updated = job.updated_count
        not_found_total = job.not_found_count
        existing_count = self.env[
            "lqa.mercadolibre.selection.item"
        ].search_count([("folder_id", "=", job.folder_id.id)])

        def snapshot(**extra):
            return {
                "matched_count": total,
                "processed_count": enrich_cursor,
                "cursor_offset": save_cursor,
                "enrich_offset": enrich_cursor,
                "added_count": added,
                "updated_count": updated,
                "not_found_count": not_found_total,
                "last_progress_at": fields.Datetime.now(),
                **extra,
            }

        def out_of_time():
            return (
                time.monotonic() - cycle_started
                >= self.FILTER_SELECTION_CYCLE_SECONDS
            )

        # --- Fase 1: guardar los MLAs tal cual vinieron del archivo ---
        while save_cursor < total:
            if token and not self._job_still_mine(job, token):
                return snapshot(stopped=True)
            codes = mla_codes[
                save_cursor : save_cursor + self.MLA_FILE_SAVE_BATCH_SIZE
            ]
            batch = self._save_product_batch(
                job.folder_id,
                [
                    {
                        "product_key": code,
                        "item_id": code,
                        "title": _("Pendiente de consultar en Catalog API"),
                        "status": "lookup_pending",
                    }
                    for code in codes
                ],
                max_folder_size=self.MAX_FILTER_SELECTION_ROWS,
                current_count=existing_count,
                update_existing=False,
            )
            added += batch["added"]
            existing_count += batch["added"]
            save_cursor += len(codes)
            job.write(snapshot())
            self.env.cr.commit()
            # Sin esto la cache del ORM acumula cada fila tocada durante todo el
            # ciclo y el worker se pasa de limit_memory_soft: Odoo lo mata sin
            # traceback y el thread del import muere con el, a mitad del lote.
            self.env.invalidate_all()
            if out_of_time():
                return snapshot(completed=False, progressed=True)

        # --- Fase 2: completar titulo, precio y stock contra Catalog API ---
        endpoint = self._catalog_endpoint()
        while enrich_cursor < total:
            if token and not self._job_still_mine(job, token):
                return snapshot(stopped=True)
            codes = mla_codes[
                enrich_cursor : enrich_cursor + self.MLA_FILE_ENRICH_BATCH_SIZE
            ]
            params_list = [
                self._prepare_params(
                    {"search": code, "limit": 20, "offset": 0},
                    max_limit=20,
                )
                for code in codes
            ]
            responses = self._fetch_mla_pages(endpoint, params_list)

            products = []
            not_found = 0
            for code, response in zip(codes, responses):
                exact_product = next(
                    (
                        product
                        for product in (response.get("products") or [])
                        if self._normalize_mla(
                            self._first(product, "item_id", "itemId")
                        )
                        == code
                    ),
                    None,
                )
                if exact_product:
                    products.append(
                        {
                            **self._normalize_product(exact_product),
                            "product_key": code,
                        }
                    )
                elif response.get("_lookup_error"):
                    # Dejamos la fila guardada y seguimos: un error de la API no
                    # puede frenar el resto del archivo.
                    products.append(
                        {
                            "product_key": code,
                            "item_id": code,
                            "title": _(
                                "No se pudo consultar esta MLA en Catalog API"
                            ),
                            "status": "lookup_error",
                        }
                    )
                else:
                    not_found += 1
                    products.append(
                        {
                            "product_key": code,
                            "item_id": code,
                            "title": _("MLA no encontrado en Catalog API"),
                            "status": "not_found",
                        }
                    )

            batch_result = self._save_product_batch(
                job.folder_id,
                products,
                max_folder_size=self.MAX_FILTER_SELECTION_ROWS,
                current_count=existing_count,
                update_existing=True,
            )
            added += batch_result["added"]
            updated += batch_result["updated"]
            not_found_total += not_found
            existing_count += batch_result["added"]
            enrich_cursor += len(codes)
            job.write(snapshot())
            self.env.cr.commit()
            self.env.invalidate_all()
            if out_of_time():
                return snapshot(completed=False, progressed=True)

        return snapshot(completed=True, progressed=True)

    def _fetch_mla_pages(self, endpoint, params_list):
        """Fetch a batch of lookups under a hard wall-clock deadline.

        requests' `timeout` does not cover DNS resolution: getaddrinfo has no
        timeout of its own, so an unreachable resolver blocks every worker
        thread indefinitely and the import stalls with nothing in the log. We
        therefore bound the whole batch ourselves and walk away from stragglers
        -- shutdown(wait=False) so a wedged thread cannot hold the import
        hostage. Whatever did not finish is reported as a lookup error, which
        still advances the cursor.
        """
        executor = ThreadPoolExecutor(
            max_workers=min(self.MLA_FILE_FETCH_CONCURRENCY, len(params_list))
        )
        try:
            futures = [
                executor.submit(self._request_mla_file_page, endpoint, params)
                for params in params_list
            ]
            done, pending = wait(futures, timeout=self.MLA_FILE_BATCH_DEADLINE)
            if pending:
                _logger.warning(
                    "%s de %s consultas a Catalog API no respondieron en %ss; "
                    "el lote sigue sin ellas",
                    len(pending),
                    len(futures),
                    self.MLA_FILE_BATCH_DEADLINE,
                )
            responses = []
            for future in futures:
                if future not in done:
                    future.cancel()
                    responses.append(
                        {
                            "products": [],
                            "_lookup_error": _("La consulta no respondio a tiempo."),
                        }
                    )
                    continue
                try:
                    responses.append(future.result())
                except Exception as error:  # noqa: BLE001 - se reporta por fila
                    responses.append(
                        {
                            "products": [],
                            "_lookup_error": self._format_job_error(error),
                        }
                    )
            return responses
        finally:
            executor.shutdown(wait=False)

    def _request_mla_file_page(self, endpoint, params):
        try:
            return self._request_selection_page_http(
                endpoint,
                params,
                self.MLA_FILE_API_TIMEOUT,
                self.MLA_FILE_PAGE_RETRIES,
            )
        except Exception as error:
            return {"products": [], "_lookup_error": str(error)}

    def _save_filtered_products_in_batches(self, job, filters):
        endpoint = self._catalog_endpoint()
        filters = dict(filters or {})
        cursor_offset = job.cursor_offset or job.processed_count or 0
        filters["offset"] = cursor_offset
        filters["limit"] = self.FILTER_SELECTION_PAGE_SIZE
        processed = job.processed_count or 0
        added = job.added_count or 0
        updated = job.updated_count or 0
        matched = job.matched_count or 0
        cycle_started = time.monotonic()
        existing_count = self.env["lqa.mercadolibre.selection.item"].search_count(
            [("folder_id", "=", job.folder_id.id)]
        )
        parallel_safe = False

        while True:
            page_offsets = [cursor_offset]
            if parallel_safe and matched:
                remaining = max(matched - cursor_offset, 0)
                page_count = min(
                    self.FILTER_SELECTION_FETCH_CONCURRENCY,
                    max(
                        1,
                        (remaining + self.FILTER_SELECTION_PAGE_SIZE - 1)
                        // self.FILTER_SELECTION_PAGE_SIZE,
                    ),
                )
                page_offsets = [
                    cursor_offset + index * self.FILTER_SELECTION_PAGE_SIZE
                    for index in range(page_count)
                ]
            params_list = []
            for page_offset in page_offsets:
                page_filters = dict(filters, offset=page_offset)
                params_list.append(
                    self._prepare_params(
                        page_filters,
                        max_limit=self.FILTER_SELECTION_PAGE_SIZE,
                    )
                )
            responses = self._request_selection_pages(
                endpoint,
                params_list,
            )

            for page_offset, response in zip(page_offsets, responses):
                if page_offset != cursor_offset:
                    break
                pagination = response.get("pagination") or {}
                matched = self._as_int(pagination.get("total"), matched)
                if matched > self.MAX_FILTER_SELECTION_ROWS:
                    raise SelectionLimitError(
                        _(
                            "El filtro devuelve %s productos y el máximo por carpeta es %s. Refiná el filtro antes de guardar."
                        )
                        % (matched, self.MAX_FILTER_SELECTION_ROWS)
                    )
                if processed == 0 and (
                    existing_count + matched > self.MAX_FILTER_SELECTION_ROWS
                ):
                    raise SelectionLimitError(
                        _(
                            "La carpeta ya contiene %s productos. Este filtro podria superar el máximo de %s productos por carpeta."
                        )
                        % (existing_count, self.MAX_FILTER_SELECTION_ROWS)
                    )

                products = [
                    self._normalize_product(product)
                    for product in (response.get("products") or [])
                ]
                if not products:
                    return {
                        "completed": True,
                        "matched_count": matched or processed,
                        "processed_count": processed,
                        "cursor_offset": cursor_offset,
                        "added_count": added,
                        "updated_count": updated,
                    }

                batch_result = self._save_product_batch(
                    job.folder_id,
                    products,
                    max_folder_size=self.MAX_FILTER_SELECTION_ROWS,
                    current_count=existing_count,
                    update_existing=False,
                )
                added += batch_result["added"]
                updated += batch_result["updated"]
                existing_count += batch_result["added"]
                processed += len(products)
                cursor_offset += len(products)
                job.write(
                    {
                        "matched_count": matched,
                        "processed_count": processed,
                        "cursor_offset": cursor_offset,
                        "added_count": added,
                        "updated_count": updated,
                        "last_progress_at": fields.Datetime.now(),
                        "error_message": False,
                    }
                )
                self.env.cr.commit()
                self.env.invalidate_all()

                if matched and processed >= matched:
                    return {
                        "completed": True,
                        "matched_count": matched,
                        "processed_count": processed,
                        "cursor_offset": cursor_offset,
                        "added_count": added,
                        "updated_count": updated,
                    }
                expected_page_size = min(
                    self.FILTER_SELECTION_PAGE_SIZE,
                    max(matched - page_offset, 0),
                )
                if len(products) < expected_page_size:
                    parallel_safe = False
                    break
                parallel_safe = len(products) == self.FILTER_SELECTION_PAGE_SIZE

            filters["offset"] = cursor_offset
            if time.monotonic() - cycle_started >= self.FILTER_SELECTION_CYCLE_SECONDS:
                return {
                    "completed": False,
                    "matched_count": matched,
                    "processed_count": processed,
                    "cursor_offset": cursor_offset,
                    "added_count": added,
                    "updated_count": updated,
                }

    def _request_selection_pages(self, endpoint, params_list):
        if len(params_list) == 1:
            return [self._request_selection_page(endpoint, params_list[0])]
        try:
            with ThreadPoolExecutor(max_workers=len(params_list)) as executor:
                return list(
                    executor.map(
                        lambda params: self._request_selection_page_http(
                            endpoint,
                            params,
                            self.FILTER_SELECTION_API_TIMEOUT,
                            self.FILTER_SELECTION_PAGE_RETRIES,
                        ),
                        params_list,
                    )
                )
        except Exception as error:
            raise UserError(
                _("No se pudo consultar un lote paralelo del catálogo: %s")
                % error
            ) from error

    @staticmethod
    def _request_selection_page_http(endpoint, params, timeout, retries):
        last_error = None
        for attempt in range(1, retries + 1):
            try:
                response = requests.get(
                    endpoint,
                    headers={"Accept": "application/json"},
                    params=params,
                    timeout=http_timeout(timeout),
                )
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as error:
                last_error = error
                if attempt < retries:
                    time.sleep(attempt * 2)
        raise last_error

    def _request_selection_page(self, endpoint, params):
        last_error = None
        for attempt in range(1, self.FILTER_SELECTION_PAGE_RETRIES + 1):
            try:
                return self.env["lqa.api.client"].request_absolute_json(
                    "GET",
                    endpoint,
                    params=params,
                    timeout=self.FILTER_SELECTION_API_TIMEOUT,
                )
            except UserError as error:
                last_error = error
                if attempt < self.FILTER_SELECTION_PAGE_RETRIES:
                    time.sleep(attempt * 2)
        raise last_error

    def _save_product_batch(
        self,
        folder,
        products,
        max_folder_size=None,
        current_count=None,
        update_existing=True,
    ):
        line_model = self.env["lqa.mercadolibre.selection.item"]
        values_by_key = {}
        for product in products:
            values = self._selection_values_from_product(folder, product)
            values_by_key[values["product_key"]] = values

        existing_by_key = {
            line.product_key: line
            for line in line_model.search(
                [
                    ("folder_id", "=", folder.id),
                    ("product_key", "in", list(values_by_key)),
                ]
            )
        }
        to_create = []
        updated = 0
        for product_key, values in values_by_key.items():
            existing = existing_by_key.get(product_key)
            if existing:
                if update_existing:
                    existing.write(values)
                updated += 1
            else:
                to_create.append(values)
        if max_folder_size is not None:
            folder_count = (
                current_count
                if current_count is not None
                else line_model.search_count([("folder_id", "=", folder.id)])
            )
            if folder_count + len(to_create) > max_folder_size:
                raise UserError(
                    _("Una carpeta puede contener como máximo %s productos.")
                    % max_folder_size
                )
        if to_create:
            line_model.create(to_create)

        return {
            "added": len(to_create),
            "updated": updated,
            "total": len(to_create) + updated,
        }

    def _selection_job_to_dict(self, job):
        folder_count = job.initial_folder_count + job.added_count
        if not job.initial_count_recorded:
            folder_count = self.env[
                "lqa.mercadolibre.selection.item"
            ].sudo().search_count([("folder_id", "=", job.folder_id.id)])
        return {
            "id": job.id,
            "sourceType": job.source_type,
            "filename": job.input_filename or "",
            "folderId": job.folder_id.id,
            "folderName": job.folder_id.name,
            "state": job.state,
            "matched": job.matched_count,
            "processed": job.processed_count,
            "saved": job.cursor_offset,
            "phase": self._selection_job_phase(job),
            "added": job.added_count,
            "updated": job.updated_count,
            "notFound": job.not_found_count,
            "invalid": job.invalid_count,
            "folderCount": folder_count,
            "retries": job.retry_count,
            "error": job.error_message or "",
            "maxProducts": self.MAX_FILTER_SELECTION_ROWS,
            "canCancel": job.state in ("queued", "running"),
            "canRetry": job.state in ("failed", "cancelled"),
        }

    def _selection_job_phase(self, job):
        """Which of the two import passes the job is currently in."""
        if job.state in ("done", "failed", "cancelled"):
            return job.state
        if job.source_type != "mla_file":
            return "saving"
        return "saving" if job.cursor_offset < job.matched_count else "enriching"

    # ------------------------------------------------------------------
    # Exportacion del catalogo filtrado a Excel
    # ------------------------------------------------------------------

    @api.model
    def start_catalog_export(self, filters=None, columns=None, part_count=1):
        self._check_access()
        column_map = {column[0]: column for column in self.CSV_COLUMNS}
        selected = [key for key in (columns or []) if key in column_map]
        if not selected:
            selected = list(self.DEFAULT_CSV_COLUMNS)
        part_count = min(max(self._as_int(part_count, 1), 1), self.EXPORT_MAX_PARTS)

        running = (
            self.env["lqa.mercadolibre.catalog.export"]
            .sudo()
            .search_count(
                [
                    ("requested_by_id", "=", self.env.user.id),
                    ("state", "in", ["queued", "running"]),
                ]
            )
        )
        if running:
            raise UserError(
                _("Ya tenés una exportación en curso. Esperá a que termine o cancelala.")
            )

        export = self.env["lqa.mercadolibre.catalog.export"].sudo().create(
            {
                "requested_by_id": self.env.user.id,
                "filters_json": json.dumps(dict(filters or {}), ensure_ascii=False),
                "columns_json": json.dumps(selected, ensure_ascii=False),
                "part_count": part_count,
            }
        )
        self._spawn_catalog_export_worker(export)
        return self._catalog_export_to_dict(export)

    @api.model
    def get_catalog_export(self, export_id):
        self._check_access()
        export = self._get_catalog_export_for_user(export_id)
        self._resume_stale_catalog_export(export)
        return self._catalog_export_to_dict(export)

    @api.model
    def get_active_catalog_export(self):
        self._check_access()
        recent = fields.Datetime.now() - timedelta(hours=self.EXPORT_CARD_HOURS)
        export = (
            self.env["lqa.mercadolibre.catalog.export"]
            .sudo()
            .search(
                [
                    ("requested_by_id", "=", self.env.user.id),
                    "|",
                    ("state", "in", ["queued", "running"]),
                    ("finished_at", ">=", recent),
                ],
                order="id desc",
                limit=1,
            )
        )
        if not export:
            return False
        self._resume_stale_catalog_export(export)
        return self._catalog_export_to_dict(export)

    @api.model
    def get_recent_catalog_exports(self, limit=10):
        """Las ultimas exportaciones del usuario, para volver a descargarlas."""
        self._check_access()
        limit = min(max(self._as_int(limit, 10), 1), 30)
        exports = (
            self.env["lqa.mercadolibre.catalog.export"]
            .sudo()
            .search(
                [("requested_by_id", "=", self.env.user.id)],
                order="id desc",
                limit=limit,
            )
        )
        return [self._catalog_export_to_dict(export) for export in exports]

    @api.model
    def cancel_catalog_export(self, export_id):
        self._check_access()
        export = self._get_catalog_export_for_user(export_id)
        if export.state not in {"queued", "running"}:
            raise UserError(_("Esta exportación ya terminó."))
        export.write(
            {
                "state": "cancelled",
                "worker_token": False,
                "finished_at": fields.Datetime.now(),
                "error_message": False,
            }
        )
        self._cleanup_catalog_export_files(export, keep_result=False)
        return self._catalog_export_to_dict(export)

    def _get_catalog_export_for_user(self, export_id):
        export = (
            self.env["lqa.mercadolibre.catalog.export"]
            .sudo()
            .browse(self._as_int(export_id, 0))
            .exists()
        )
        if not export:
            raise UserError(_("La exportación no existe."))
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and export.requested_by_id != self.env.user
        ):
            raise AccessError(_("No tenés acceso a esta exportación."))
        return export

    def _catalog_export_to_dict(self, export):
        total = export.matched_count or 0
        processed = export.processed_count or 0
        return {
            "id": export.id,
            "state": export.state,
            "matched": total,
            "processed": processed,
            "progress": min(round(processed * 100 / total), 100) if total else 0,
            "partCount": export.part_count,
            "columns": self._json_loads(export.columns_json, []),
            "sizeBytes": export.export_size,
            "ready": bool(export.state == "done" and export.export_path),
            "downloadUrl": (
                f"/lqa_admin_panel/mercadolibre/catalog/exports/{export.id}/zip"
                if export.state == "done" and export.export_path
                else ""
            ),
            "error": export.error_message or "",
            "canCancel": export.state in ("queued", "running"),
            "rowsPerPart": export.rows_per_part or 0,
            "parts": [
                {
                    "number": part["number"],
                    "rows": part.get("rows") or 0,
                    "sizeBytes": part.get("size") or 0,
                    "downloadUrl": f"/lqa_admin_panel/mercadolibre/catalog/exports/{export.id}/parts/{part['number']}",
                }
                for part in self._export_parts(export)
                if os.path.isfile(part.get("path") or "")
            ],
            # Para calcular velocidad y tiempo restante en la pantalla.
            "startedAt": fields.Datetime.to_string(export.create_date) or "",
            "finishedAt": fields.Datetime.to_string(export.finished_at) or "",
            "expiresAt": (
                fields.Datetime.to_string(
                    export.finished_at + timedelta(days=self.EXPORT_RETENTION_DAYS)
                )
                if export.state == "done" and export.finished_at
                else ""
            ),
            "expired": bool(export.state == "done" and not export.export_path),
            "filters": {
                key: value
                for key, value in self._json_loads(export.filters_json, {}).items()
                if key not in {"limit", "offset", "sortBy", "sortOrder"}
                and value not in (None, "")
            },
            "maxRows": self.EXPORT_MAX_ROWS,
        }

    def _spawn_catalog_export_worker(self, export):
        self._trigger_cron("lqa_admin_panel.ir_cron_lqa_mercadolibre_catalog_exports")

    def _trigger_cron(self, xmlid):
        cron = self.env.ref(xmlid, raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    def _resume_stale_catalog_export(self, export):
        if export.state not in {"queued", "running"}:
            return
        idle = 1 if export.state == "queued" else self.JOB_HEARTBEAT_STALE_MINUTES
        stale_before = fields.Datetime.now() - timedelta(minutes=idle)
        if export.last_progress_at and export.last_progress_at >= stale_before:
            return
        self._spawn_catalog_export_worker(export)

    def _claim_catalog_export(self, export, token):
        now = fields.Datetime.now()
        stale_before = now - timedelta(minutes=self.JOB_HEARTBEAT_STALE_MINUTES)
        self.env.cr.execute(
            """
            UPDATE lqa_mercadolibre_catalog_export
               SET state = 'running',
                   worker_token = %(token)s,
                   started_at = COALESCE(started_at, %(now)s),
                   last_progress_at = %(now)s
             WHERE id = %(export_id)s
               AND (
                     state = 'queued'
                     OR (
                          state = 'running'
                          AND (
                                last_progress_at IS NULL
                                OR last_progress_at < %(stale_before)s
                              )
                        )
                   )
         RETURNING id
            """,
            {
                "token": token,
                "now": now,
                "export_id": export.id,
                "stale_before": stale_before,
            },
        )
        claimed = bool(self.env.cr.fetchone())
        export.invalidate_recordset()
        return claimed

    def _catalog_export_still_mine(self, export, token):
        self.env.cr.execute(
            "SELECT state, worker_token"
            "  FROM lqa_mercadolibre_catalog_export"
            " WHERE id = %s",
            (export.id,),
        )
        row = self.env.cr.fetchone()
        if not row:
            return False
        state, owner = row
        return state == "running" and owner == token

    @staticmethod
    def _run_catalog_export(dbname, export_id):
        token = uuid.uuid4().hex
        with Registry(dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            export = env["lqa.mercadolibre.catalog.export"].browse(export_id).exists()
            if not export:
                return
            service = env["lqa.mercadolibre.catalog.service"]
            for _cycle in range(10):
                if not service._claim_catalog_export(export, token):
                    cr.rollback()
                    return
                cr.commit()
                service._process_catalog_export_cycle(export, token)
                export.invalidate_recordset()
                if export.state != "queued":
                    break

    @api.model
    def process_pending_catalog_exports(self):
        """Avanza exportaciones durante CRON_BUDGET_SECONDS y se re-dispara."""
        model = self.env["lqa.mercadolibre.catalog.export"].sudo()
        self._purge_expired_catalog_exports()
        started = time.monotonic()
        while time.monotonic() - started < self.CRON_BUDGET_SECONDS:
            stale_before = fields.Datetime.now() - timedelta(
                minutes=self.JOB_HEARTBEAT_STALE_MINUTES
            )
            candidates = model.search(
                [
                    "|",
                    ("state", "=", "queued"),
                    "&",
                    ("state", "=", "running"),
                    "|",
                    ("last_progress_at", "=", False),
                    ("last_progress_at", "<", stale_before),
                ],
                order="id",
                limit=20,
            )
            if not candidates:
                return True
            candidates = candidates.sorted(
                key=lambda export: export.last_progress_at or datetime.min
            )
            token = uuid.uuid4().hex
            for candidate in candidates:
                if not self._claim_catalog_export(candidate, token):
                    continue
                self.env.cr.commit()
                self._process_catalog_export_cycle(candidate, token)
                break
            else:
                return True
        # Se acabo el tiempo de esta corrida y puede quedar trabajo: el cron
        # vuelve enseguida, despues de los demas (hay un solo hilo de cron).
        self._trigger_cron("lqa_admin_panel.ir_cron_lqa_mercadolibre_catalog_exports")
        return True

    def _process_catalog_export_cycle(self, export, token=None):
        try:
            result = self._write_catalog_export_rows(export, token)
            if result.pop("stopped", False):
                self.env.cr.commit()
                return
            if result.pop("completed", False):
                result.update(self._finish_catalog_export(export))
                export.write(
                    {
                        "state": "done",
                        "worker_token": False,
                        "finished_at": fields.Datetime.now(),
                        "error_message": False,
                        "retry_count": 0,
                        **result,
                    }
                )
            else:
                export.write(
                    {"state": "queued", "worker_token": False, "retry_count": 0, **result}
                )
        except SelectionLimitError as error:
            # El filtro no entra en las partes pedidas: reintentar no lo arregla.
            self.env.cr.rollback()
            export.invalidate_recordset()
            export.write(
                {
                    "state": "failed",
                    "worker_token": False,
                    "finished_at": fields.Datetime.now(),
                    "error_message": str(error),
                }
            )
            self._cleanup_catalog_export_files(export, keep_result=False)
        except Exception as error:
            self.env.cr.rollback()
            export.invalidate_recordset()
            _logger.exception("Fallo un ciclo de la exportacion %s", export.id)
            retry_count = export.retry_count + 1
            values = {
                "retry_count": retry_count,
                "error_message": self._format_job_error(error),
                "last_progress_at": fields.Datetime.now(),
                "worker_token": False,
            }
            if isinstance(error, MemoryError) or retry_count >= 5:
                values.update(
                    {"state": "failed", "finished_at": fields.Datetime.now()}
                )
                self._cleanup_catalog_export_files(export, keep_result=False)
            else:
                values["state"] = "queued"
            export.write(values)
        self.env.cr.commit()

    def _write_catalog_export_rows(self, export, token=None):
        """Page through the catalog and append rows to one workbook per part.

        Each part is a separate xlsxwriter workbook opened in constant_memory
        mode, so rows go straight to disk instead of piling up in RAM. A cycle
        closes its workbooks before returning, which is what makes the export
        resumable: the next cycle reopens them in append mode via the staging
        row files.
        """
        filters = self._json_loads(export.filters_json, {})
        columns = [
            column
            for column in self.CSV_COLUMNS
            if column[0] in set(self._json_loads(export.columns_json, []))
        ]
        if not columns:
            raise UserError(_("Seleccioná al menos una columna para exportar."))

        staging_dir = export.staging_dir
        if not staging_dir or not os.path.isdir(staging_dir):
            staging_dir = tempfile.mkdtemp(prefix=f"lqa-meli-export-{export.id}-")
            export.write({"staging_dir": staging_dir})
            self.env.cr.commit()

        # Con la clave de Catalog Sync se baja todo el filtro en una sola
        # consulta. Si el endpoint todavia no existe o la clave no esta, se
        # sigue pagina por pagina como siempre.
        streamed = self._write_catalog_export_stream(export, token, filters, columns, staging_dir)
        if streamed is not None:
            return streamed

        cursor = export.cursor_offset or 0
        matched = export.matched_count or 0
        rows_per_part = export.rows_per_part or 0
        cycle_started = time.monotonic()
        endpoint = self._catalog_endpoint()

        while True:
            if token and not self._catalog_export_still_mine(export, token):
                return {"stopped": True}

            # La primera pagina va sola (todavia no se sabe el total); despues
            # se piden varias a la vez y se escriben en orden.
            page_offsets = [cursor]
            if matched:
                remaining_pages = -(-max(matched - cursor, 0) // self.EXPORT_PAGE_SIZE)
                page_offsets = [
                    cursor + index * self.EXPORT_PAGE_SIZE
                    for index in range(
                        max(min(self.EXPORT_FETCH_CONCURRENCY, remaining_pages), 1)
                    )
                ]
            params_list = [
                self._prepare_params(
                    dict(filters, offset=page_offset, limit=self.EXPORT_PAGE_SIZE),
                    max_limit=self.EXPORT_PAGE_SIZE,
                )
                for page_offset in page_offsets
            ]
            responses = self._request_selection_pages(endpoint, params_list)
            products = [
                product
                for page in responses
                for product in (page.get("products") or [])
            ]
            # has_next sale de la ultima pagina pedida.
            pagination = responses[-1].get("pagination") or {}

            if not matched:
                matched = self._as_int(pagination.get("total"), 0)
                if matched > self.EXPORT_MAX_ROWS:
                    raise SelectionLimitError(
                        _(
                            "El filtro devuelve %(total)s productos y la exportación "
                            "admite hasta %(max)s. Acotá el filtro (por estado, "
                            "marca, categoría o fechas) y volvé a exportar."
                        )
                        % {
                            "total": f"{matched:,}".replace(",", "."),
                            "max": f"{self.EXPORT_MAX_ROWS:,}".replace(",", "."),
                        }
                    )
                # Una hoja de Excel admite 1.048.575 filas: si las partes pedidas
                # no alcanzan, se suben solas en vez de fallar.
                needed_parts = -(-matched // self.EXPORT_MAX_ROWS_PER_SHEET) if matched else 1
                if needed_parts > export.part_count:
                    export.write({"part_count": min(needed_parts, self.EXPORT_MAX_PARTS)})
                # "N partes iguales": el total recien se conoce con la primera
                # pagina, asi que el tamano de cada parte se fija aca.
                rows_per_part = max(
                    -(-matched // export.part_count) if matched else 1, 1
                )
                export.write(
                    {"matched_count": matched, "rows_per_part": rows_per_part}
                )
                self.env.cr.commit()

            if not products:
                return {
                    "completed": True,
                    "processed_count": cursor,
                    "cursor_offset": cursor,
                    "matched_count": matched,
                    "last_progress_at": fields.Datetime.now(),
                }

            self._append_export_rows(
                staging_dir, columns, products, cursor, rows_per_part
            )
            cursor += len(products)
            export.write(
                {
                    "processed_count": cursor,
                    "cursor_offset": cursor,
                    "last_progress_at": fields.Datetime.now(),
                }
            )
            self.env.cr.commit()
            # Las partes que ya tienen todas sus filas se arman ahora: asi la
            # primera se descarga a los minutos, no al final de todo.
            self._build_ready_export_parts(export, columns, cursor, matched, rows_per_part)
            self.env.invalidate_all()

            if matched and cursor >= matched:
                return {
                    "completed": True,
                    "processed_count": cursor,
                    "cursor_offset": cursor,
                    "matched_count": matched,
                    "last_progress_at": fields.Datetime.now(),
                }
            if not pagination.get("has_next", True):
                return {
                    "completed": True,
                    "processed_count": cursor,
                    "cursor_offset": cursor,
                    "matched_count": matched,
                    "last_progress_at": fields.Datetime.now(),
                }
            if time.monotonic() - cycle_started >= self.EXPORT_CYCLE_SECONDS:
                return {
                    "completed": False,
                    "processed_count": cursor,
                    "cursor_offset": cursor,
                    "matched_count": matched,
                    "last_progress_at": fields.Datetime.now(),
                }

    EXPORT_STREAM_CHUNK = 2000
    EXPORT_STREAM_READ_TIMEOUT = 300

    def _catalog_api_key(self):
        return (
            self.env["ir.config_parameter"].sudo().get_param(
                "lqa_admin_panel.mercadolibre_catalog_api_key", ""
            )
            or os.environ.get("LQA_CATALOG_SYNC_API_KEY", "")
        ).strip()

    def _write_catalog_export_stream(self, export, token, filters, columns, staging_dir):
        """Exporta con GET <performance>/export (NDJSON, una sola consulta).

        Devuelve None si no se puede usar (sin clave, o Catalog Sync sin el
        endpoint): el que llama sigue con la paginacion de siempre. No se
        retoma a mitad de camino: si se corta, el proximo ciclo arranca de cero.
        """
        api_key = self._catalog_api_key()
        if not api_key:
            return None
        params = self._prepare_params(dict(filters), max_limit=1)
        params.pop("limit", None)
        params.pop("offset", None)
        params["fields"] = ",".join(sorted({column[2] for column in columns}))
        url = self._catalog_endpoint().rstrip("/") + "/export"
        try:
            response = requests.get(
                url,
                params=params,
                headers={"Accept": "application/x-ndjson", "x-internal-api-key": api_key},
                stream=True,
                timeout=http_timeout(self.EXPORT_STREAM_READ_TIMEOUT),
            )
        except requests.RequestException as error:
            raise UserError(_("No se pudo conectar con Catalog Sync para exportar: %s") % error) from error
        if response.status_code in (401, 403, 404):
            _logger.warning(
                "Exportacion %s: Catalog Sync respondio %s al exportar completo; se pagina",
                export.id,
                response.status_code,
            )
            response.close()
            return None
        if response.status_code == 429:
            response.close()
            raise UserError(_("Catalog Sync tiene otras exportaciones en curso; se reintenta en un rato."))
        if response.status_code != 200:
            detail = response.text[:300]
            response.close()
            raise UserError(_("Catalog Sync respondió %(code)s: %(detail)s") % {"code": response.status_code, "detail": detail})

        # Arranca de cero: descarta lo que hubiera de un intento anterior.
        self._reset_catalog_export_staging(export, staging_dir)
        cursor = 0
        matched = 0
        rows_per_part = 0
        pending = []
        finished = False
        last_check = time.monotonic()
        try:
            for raw in response.iter_lines(chunk_size=65536, decode_unicode=True):
                if not raw:
                    continue
                item = json.loads(raw)
                if "meta" in item:
                    matched = self._as_int((item["meta"] or {}).get("total"), 0)
                    if matched > self.EXPORT_MAX_ROWS:
                        raise SelectionLimitError(
                            _(
                                "El filtro devuelve %(total)s productos y la exportación "
                                "admite hasta %(max)s. Acotá el filtro y volvé a exportar."
                            )
                            % {
                                "total": f"{matched:,}".replace(",", "."),
                                "max": f"{self.EXPORT_MAX_ROWS:,}".replace(",", "."),
                            }
                        )
                    needed_parts = -(-matched // self.EXPORT_MAX_ROWS_PER_SHEET) if matched else 1
                    if needed_parts > export.part_count:
                        export.write({"part_count": min(needed_parts, self.EXPORT_MAX_PARTS)})
                    rows_per_part = max(-(-matched // export.part_count) if matched else 1, 1)
                    export.write(
                        {
                            "matched_count": matched,
                            "rows_per_part": rows_per_part,
                            "processed_count": 0,
                            "cursor_offset": 0,
                            "last_progress_at": fields.Datetime.now(),
                        }
                    )
                    self.env.cr.commit()
                    continue
                if "end" in item:
                    finished = True
                    break
                pending.append(item)
                if len(pending) >= self.EXPORT_STREAM_CHUNK:
                    cursor = self._flush_export_stream_rows(
                        export, staging_dir, columns, pending, cursor, matched, rows_per_part
                    )
                    pending = []
                    if time.monotonic() - last_check > 20:
                        last_check = time.monotonic()
                        if token and not self._catalog_export_still_mine(export, token):
                            return {"stopped": True}
            if pending:
                cursor = self._flush_export_stream_rows(
                    export, staging_dir, columns, pending, cursor, matched, rows_per_part
                )
        finally:
            response.close()
        if not finished:
            raise UserError(_("Catalog Sync cortó la exportación antes de terminar; se reintenta desde el principio."))
        return {
            "completed": True,
            "processed_count": cursor,
            "cursor_offset": cursor,
            "matched_count": matched or cursor,
            "last_progress_at": fields.Datetime.now(),
        }

    def _flush_export_stream_rows(self, export, staging_dir, columns, rows, cursor, matched, rows_per_part):
        self._append_export_rows(staging_dir, columns, rows, cursor, rows_per_part)
        cursor += len(rows)
        export.write(
            {
                "processed_count": cursor,
                "cursor_offset": cursor,
                "last_progress_at": fields.Datetime.now(),
            }
        )
        self.env.cr.commit()
        self._build_ready_export_parts(export, columns, cursor, matched, rows_per_part)
        return cursor

    def _reset_catalog_export_staging(self, export, staging_dir):
        for name in os.listdir(staging_dir):
            if name.startswith("part-") and name.endswith(".jsonl"):
                os.remove(os.path.join(staging_dir, name))
        for part in self._export_parts(export):
            if os.path.isfile(part.get("path") or ""):
                os.remove(part["path"])
        export.write({"parts_json": False, "processed_count": 0, "cursor_offset": 0})
        self.env.cr.commit()

    def _append_export_rows(
        self, staging_dir, columns, products, start_index, rows_per_part
    ):
        """Append rows as JSON lines, one staging file per part.

        We stage as text rather than writing xlsx directly because a cycle can
        stop halfway: xlsxwriter cannot reopen a finished workbook, but a text
        file appends fine across cycles and worker restarts.
        """
        for offset, product in enumerate(products):
            row_index = start_index + offset
            part_index = min(
                row_index // rows_per_part if rows_per_part else 0,
                self.EXPORT_MAX_PARTS - 1,
            )
            normalized = self._normalize_product(product)
            values = [
                self._csv_value(normalized.get(column[2], ""))
                for column in columns
            ]
            path = os.path.join(staging_dir, f"part-{part_index + 1}.jsonl")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(values, ensure_ascii=False) + "\n")

    def _export_parts(self, export):
        parts = self._json_loads(export.parts_json, [])
        return parts if isinstance(parts, list) else []

    def _export_part_filename(self, export, number):
        stem = f"catalogo-mercadolibre-{fields.Date.to_string(export.create_date.date())}"
        if export.part_count == 1:
            return f"{stem}.xlsx"
        return f"{stem}-parte-{number}-de-{export.part_count}.xlsx"

    def _build_ready_export_parts(self, export, columns, cursor, matched, rows_per_part, final=False):
        """Arma el xlsx de cada parte que ya tiene todas sus filas."""
        if not rows_per_part:
            return
        parts = self._export_parts(export)
        built = {part.get("number") for part in parts}
        changed = False
        for index in range(export.part_count):
            number = index + 1
            if number in built:
                continue
            end = min(number * rows_per_part, matched) if matched else number * rows_per_part
            complete = final or (matched and cursor >= end)
            rows_path = os.path.join(export.staging_dir or "", f"part-{number}.jsonl")
            if not complete or not os.path.isfile(rows_path):
                continue
            sheet_path = self._build_export_part_xlsx(columns, rows_path, number, export.part_count)
            start = index * rows_per_part
            parts.append(
                {
                    "number": number,
                    "rows": max(min(end, cursor) - start, 0),
                    "path": sheet_path,
                    "size": os.path.getsize(sheet_path),
                }
            )
            changed = True
        if changed:
            export.write({"parts_json": json.dumps(sorted(parts, key=lambda part: part["number"]))})
            self.env.cr.commit()

    def _finish_catalog_export(self, export):
        """Arma las partes que falten y las junta en un zip."""
        columns = [
            column
            for column in self.CSV_COLUMNS
            if column[0] in set(self._json_loads(export.columns_json, []))
        ]
        self._build_ready_export_parts(
            export,
            columns,
            export.cursor_offset or export.processed_count or 0,
            export.matched_count or 0,
            export.rows_per_part or 0,
            final=True,
        )
        descriptor, zip_path = tempfile.mkstemp(
            prefix=f"lqa-meli-export-{export.id}-", suffix=".zip"
        )
        os.close(descriptor)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as bundle:
            for part in self._export_parts(export):
                if os.path.isfile(part.get("path") or ""):
                    bundle.write(part["path"], arcname=self._export_part_filename(export, part["number"]))

        self._cleanup_catalog_export_staging(export)
        return {
            "export_path": zip_path,
            "export_size": os.path.getsize(zip_path),
            "staging_dir": False,
        }

    def _build_export_part_xlsx(self, columns, rows_path, part_number, part_total):
        descriptor, path = tempfile.mkstemp(prefix="lqa-meli-part-", suffix=".xlsx")
        os.close(descriptor)
        workbook = xlsxwriter.Workbook(
            path,
            {
                "constant_memory": True,
                "strings_to_formulas": False,
                "strings_to_urls": False,
            },
        )
        try:
            title = (
                "Catalogo"
                if part_total == 1
                else f"Catalogo {part_number} de {part_total}"
            )
            sheet = workbook.add_worksheet(title[:31])
            sheet.freeze_panes(1, 0)
            header_format = workbook.add_format(
                {
                    "bold": True,
                    "font_color": "#FFFFFF",
                    "bg_color": "#2D3277",
                    "border": 1,
                    "border_color": "#D7DEE7",
                    "align": "center",
                    "valign": "vcenter",
                }
            )
            for index, column in enumerate(columns):
                sheet.write(0, index, column[1], header_format)
                sheet.set_column(index, index, 20)
            row_number = 1
            with open(rows_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    for index, value in enumerate(json.loads(line)):
                        sheet.write(row_number, index, value)
                    row_number += 1
        finally:
            workbook.close()
        return path

    def _purge_expired_catalog_exports(self):
        """Drop finished export bundles after a week.

        The zip lives in the system temp dir, not the filestore, so nothing
        else would ever reclaim it. A full catalog export is ~100 MB.
        """
        expired = self.env["lqa.mercadolibre.catalog.export"].sudo().search(
            [
                ("state", "in", ["done", "failed", "cancelled"]),
                ("export_path", "!=", False),
                (
                    "finished_at",
                    "<",
                    fields.Datetime.now() - timedelta(days=self.EXPORT_RETENTION_DAYS),
                ),
            ],
            limit=20,
        )
        for export in expired:
            self._cleanup_catalog_export_files(export, keep_result=False)

    def _cleanup_catalog_export_staging(self, export):
        if export.staging_dir and os.path.isdir(export.staging_dir):
            shutil.rmtree(export.staging_dir, ignore_errors=True)

    def _cleanup_catalog_export_files(self, export, keep_result=True):
        self._cleanup_catalog_export_staging(export)
        values = {"staging_dir": False}
        if not keep_result:
            if export.export_path and os.path.isfile(export.export_path):
                os.remove(export.export_path)
            for part in self._export_parts(export):
                if os.path.isfile(part.get("path") or ""):
                    os.remove(part["path"])
            values.update({"export_path": False, "export_size": 0, "parts_json": False})
        export.write(values)

    def _extract_mla_codes(self, rows):
        clean_rows = [row for row in rows if any(self._clean(value) for value in row)]
        if not clean_rows:
            return [], 0
        header = [self._clean(value).lower() for value in clean_rows[0]]
        mla_index = next(
            (
                index
                for index, value in enumerate(header)
                if re.sub(r"[^a-z0-9]", "", value) in {
                    "mla",
                    "itemid",
                    "publicacion",
                    "publicationid",
                }
            ),
            -1,
        )
        data_rows = clean_rows[1:] if mla_index >= 0 else clean_rows
        mla_index = mla_index if mla_index >= 0 else 0
        codes = []
        seen = set()
        invalid = 0
        for row in data_rows:
            raw_value = row[mla_index] if mla_index < len(row) else ""
            code = self._normalize_mla(raw_value)
            if not code:
                if self._clean(raw_value):
                    invalid += 1
                continue
            if code in seen:
                continue
            seen.add(code)
            codes.append(code)
        return codes, invalid

    @staticmethod
    def _normalize_mla(value):
        clean_value = re.sub(r"[\s-]+", "", str(value or "").strip()).upper()
        match = re.fullmatch(r"(?:MLA)?(\d{6,})", clean_value)
        return f"MLA{match.group(1)}" if match else ""

    def _read_mla_csv_rows(self, content):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel_tab if "\t" in text[:4096] else csv.excel
        return list(csv.reader(io.StringIO(text), dialect))

    def _read_mla_xlsx_rows(self, content):
        try:
            workbook = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile as error:
            raise UserError(_("El archivo XLSX no es válido.")) from error
        with workbook:
            shared_strings = self._mla_xlsx_shared_strings(workbook)
            sheet_path = self._mla_xlsx_first_sheet_path(workbook)
            if not sheet_path:
                raise UserError(_("El XLSX no contiene hojas."))
            try:
                sheet_root = ElementTree.fromstring(workbook.read(sheet_path))
            except (KeyError, ElementTree.ParseError) as error:
                raise UserError(_("No se pudo leer la primera hoja del XLSX.")) from error
        namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        rows = []
        for row in sheet_root.findall(".//x:sheetData/x:row", namespace):
            values = {}
            max_column = -1
            for cell in row.findall("x:c", namespace):
                column = self._mla_xlsx_column_index(cell.get("r", ""))
                if column < 0:
                    continue
                values[column] = self._mla_xlsx_cell_value(
                    cell, shared_strings, namespace
                )
                max_column = max(max_column, column)
            if max_column >= 0:
                rows.append([values.get(index, "") for index in range(max_column + 1)])
        return rows

    def _mla_xlsx_shared_strings(self, workbook):
        path = "xl/sharedStrings.xml"
        if path not in workbook.namelist():
            return []
        try:
            root = ElementTree.fromstring(workbook.read(path))
        except ElementTree.ParseError:
            return []
        namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        return [
            "".join(node.text or "" for node in item.findall(".//x:t", namespace))
            for item in root.findall("x:si", namespace)
        ]

    def _mla_xlsx_first_sheet_path(self, workbook):
        namespace = {
            "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
            "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            "p": "http://schemas.openxmlformats.org/package/2006/relationships",
        }
        try:
            root = ElementTree.fromstring(workbook.read("xl/workbook.xml"))
            relationships = ElementTree.fromstring(
                workbook.read("xl/_rels/workbook.xml.rels")
            )
        except (KeyError, ElementTree.ParseError):
            return ""
        sheet = root.find("x:sheets/x:sheet", namespace)
        if sheet is None:
            return ""
        relationship_id = sheet.get(f"{{{namespace['r']}}}id")
        for relationship in relationships.findall("p:Relationship", namespace):
            if relationship.get("Id") == relationship_id:
                target = (relationship.get("Target") or "").lstrip("/")
                return target if target.startswith("xl/") else posixpath.normpath(f"xl/{target}")
        return ""

    def _mla_xlsx_cell_value(self, cell, shared_strings, namespace):
        cell_type = cell.get("t", "")
        if cell_type == "inlineStr":
            return "".join(node.text or "" for node in cell.findall(".//x:t", namespace))
        value_node = cell.find("x:v", namespace)
        value = value_node.text if value_node is not None else ""
        if cell_type == "s":
            index = self._as_int(value, -1)
            return shared_strings[index] if 0 <= index < len(shared_strings) else ""
        return value

    @staticmethod
    def _mla_xlsx_column_index(reference):
        letters = re.match(r"[A-Za-z]+", str(reference or ""))
        if not letters:
            return -1
        result = 0
        for letter in letters.group(0).upper():
            result = result * 26 + ord(letter) - ord("A") + 1
        return result - 1

    def _catalog_endpoint(self):
        endpoint = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param(
                "lqa_admin_panel.mercadolibre_catalog_url",
                self.DEFAULT_ENDPOINT,
            )
        )
        if not endpoint:
            raise UserError(_("Configurá la URL del catálogo MercadoLibre."))
        return endpoint

    def _fetch_filtered_products(self, filters):
        filters = dict(filters or {})
        filters["offset"] = 0
        filters["limit"] = 100
        endpoint = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param(
                "lqa_admin_panel.mercadolibre_catalog_url",
                self.DEFAULT_ENDPOINT,
            )
        )
        if not endpoint:
            raise UserError(_("Configurá la URL del catálogo MercadoLibre."))
        products = []
        seen = set()
        total = 0
        while True:
            params = self._prepare_params(filters)
            response = self.env["lqa.api.client"].request_absolute_json(
                "GET",
                endpoint,
                params=params,
            )
            pagination = response.get("pagination") or {}
            total = self._as_int(pagination.get("total"), total or 0)
            if total > self.MAX_FILTER_SELECTION_ROWS:
                raise UserError(
                    _(
                        "El filtro devuelve %s productos. Refiná el filtro o baja el total a %s para guardar en carpeta."
                    )
                    % (total, self.MAX_FILTER_SELECTION_ROWS)
                )
            page_products = [
                self._normalize_product(product)
                for product in (response.get("products") or [])
            ]
            for product in page_products:
                key = self._product_key(product)
                if key and key not in seen:
                    seen.add(key)
                    products.append(product)
            if not page_products:
                break
            if len(products) >= total and total:
                break
            offset = self._as_int(params.get("offset"), 0) + self._as_int(
                params.get("limit"), 100
            )
            if offset <= self._as_int(params.get("offset"), 0):
                break
            filters["offset"] = offset
            if len(products) >= self.MAX_FILTER_SELECTION_ROWS:
                break
        return products, total or len(products)

    @api.model
    def get_selection_products(
        self, folder_id, limit=200, offset=0, search="", status="", sort="", with_summary=False
    ):
        self._check_access()
        folder = self._get_folder(folder_id)
        limit = min(max(self._as_int(limit, 200), 1), 1000)
        offset = max(self._as_int(offset, 0), 0)
        item_model = self.env["lqa.mercadolibre.selection.item"]
        base = [("folder_id", "=", folder.id)]
        domain = base + self._selection_status_domain(status)
        search = self._clean(search)
        if search:
            domain += [
                "|", "|", "|",
                ("item_id", "ilike", search),
                ("sku", "ilike", search),
                ("title", "ilike", search),
                ("brand", "ilike", search),
            ]
        order = self.SELECTION_SORTS.get(sort, "write_date desc, id desc")
        lines = item_model.search(domain, limit=limit, offset=offset, order=order)
        total = item_model.search_count(domain)
        data = {
            "folder": self._folder_to_dict(folder),
            "products": [line.to_panel_dict() for line in lines],
            "pagination": {
                "total": total,
                "limit": limit,
                "offset": offset,
                "count": len(lines),
                "has_next": offset + limit < total,
                "has_previous": offset > 0,
            },
        }
        if with_summary:
            data["summary"] = self._selection_summary(folder)
        return data

    SELECTION_SORTS = {
        "recent": "write_date desc, id desc",
        "revenue": "revenue desc, id desc",
        "orders": "orders_count desc, id desc",
        "visits": "total_visits desc, id desc",
        "price_desc": "price desc, id desc",
        "price_asc": "price asc, id asc",
        "stock_asc": "available_quantity asc, id asc",
        "title": "title asc, id asc",
    }

    def _selection_status_domain(self, status):
        return {
            "active": [("status", "=", "active")],
            "paused": [("status", "=", "paused")],
            "closed": [("status", "=", "closed")],
            "out_of_stock": [("available_quantity", "<=", 0), ("title", "!=", False)],
            # Guardados por MLA que Catalog Sync todavia no completo.
            "no_data": ["|", ("title", "=", False), ("title", "=", "")],
        }.get(status, [])

    def _selection_summary(self, folder):
        # Una sola pasada por las filas de la carpeta: con siete search_count
        # una carpeta de 370.000 tardaba 30 segundos.
        self.env.cr.execute(
            """
            SELECT count(*),
                   count(*) FILTER (WHERE status = 'active'),
                   count(*) FILTER (WHERE status = 'paused'),
                   count(*) FILTER (WHERE status = 'closed'),
                   count(*) FILTER (WHERE available_quantity <= 0 AND COALESCE(title, '') <> ''),
                   count(*) FILTER (WHERE COALESCE(title, '') = ''),
                   COALESCE(sum(revenue), 0),
                   COALESCE(sum(orders_count), 0),
                   COALESCE(sum(units_sold), 0)
              FROM lqa_mercadolibre_selection_item
             WHERE folder_id = %s
            """,
            (folder.id,),
        )
        row = self.env.cr.fetchone()
        return {
            "counts": {
                "all": row[0],
                "active": row[1],
                "paused": row[2],
                "closed": row[3],
                "out_of_stock": row[4],
                "no_data": row[5],
            },
            "revenue": float(row[6] or 0),
            "orders": int(row[7] or 0),
            "units": int(row[8] or 0),
        }

    @api.model
    def get_selection_summary(self, folder_id):
        self._check_access()
        return self._selection_summary(self._get_folder(folder_id))

    @api.model
    def rename_selection_folder(self, folder_id, name):
        self._check_access()
        folder = self._get_folder(folder_id)
        self._check_folder_owner(folder)
        name = self._clean(name)
        if not name:
            raise UserError(_("Indicá un nombre para la carpeta."))
        folder.write({"name": name[:120]})
        return self._folder_to_dict(folder)

    @api.model
    def remove_selection_products(self, folder_id, line_ids):
        """Saca de la carpeta varios productos guardados."""
        self._check_access()
        folder = self._get_folder(folder_id)
        ids = [self._as_int(line_id, 0) for line_id in (line_ids or [])]
        lines = self.env["lqa.mercadolibre.selection.item"].search(
            [("folder_id", "=", folder.id), ("id", "in", [i for i in ids if i])]
        )
        if not lines:
            raise UserError(_("Elegí al menos un producto de la carpeta."))
        removed = len(lines)
        lines.unlink()
        data = self._folder_to_dict(folder)
        data["removed"] = removed
        return data

    @api.model
    def get_selection_folder_mlas(self, folder_id):
        """Los MLA de la carpeta, para copiarlos o pegarlos en otra herramienta."""
        self._check_access()
        folder = self._get_folder(folder_id)
        lines = self.env["lqa.mercadolibre.selection.item"].search_read(
            [("folder_id", "=", folder.id), ("item_id", "!=", False)],
            ["item_id"],
            order="id",
            limit=200000,
        )
        return [line["item_id"] for line in lines]

    def _check_folder_owner(self, folder):
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and folder.create_uid != self.env.user
        ):
            raise AccessError(_("Solo quien creó la carpeta o un administrador puede cambiarla."))

    @api.model
    def remove_selection_product(self, line_id):
        self._check_access()
        line = self.env["lqa.mercadolibre.selection.item"].browse(
            self._as_int(line_id, 0)
        ).exists()
        if not line:
            raise UserError(_("El producto guardado no existe."))
        folder = line.folder_id
        line.unlink()
        return self._folder_to_dict(folder)

    @api.model
    def delete_selection_folder(self, folder_id):
        self._check_access()
        folder = self._get_folder(folder_id)
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and folder.create_uid != self.env.user
        ):
            raise AccessError(_("Solo podés eliminar carpetas creadas por tu usuario."))
        folder.unlink()
        return {"deleted": True}

    @api.model
    def export_selection_folder_csv(self, folder_id, columns=None):
        self._check_access()
        folder = self._get_folder(folder_id)
        column_map = {column[0]: column for column in self.CSV_COLUMNS}
        requested_columns = [
            self._clean(column)
            for column in (columns or [])
            if self._clean(column) in column_map
        ]
        if not requested_columns:
            requested_columns = list(self.DEFAULT_CSV_COLUMNS)

        lines = self.env["lqa.mercadolibre.selection.item"].search(
            [("folder_id", "=", folder.id)],
            order="id",
        )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([column_map[key][1] for key in requested_columns])
        for line in lines:
            writer.writerow(
                [
                    self._csv_line_value(line, column_map[key])
                    for key in requested_columns
                ]
            )
        return {
            "filename": f"{self._csv_safe_name(folder.name)}-mercadolibre.csv",
            "content": buffer.getvalue(),
            "count": len(lines),
            "columns": requested_columns,
        }

    def _check_access(self):
        if not self.env.user.has_group(
            "lqa_admin_panel.group_lqa_commercial_user"
        ):
            raise AccessError(_("No tenés permisos para consultar este catálogo."))

    def _get_folder(self, folder_id):
        folder = self.env["lqa.mercadolibre.selection.folder"].browse(
            self._as_int(folder_id, 0)
        ).exists()
        if not folder:
            raise UserError(_("La carpeta no existe."))
        return folder

    def _folder_to_dict(self, folder):
        return {
            "id": folder.id,
            "name": folder.name,
            "description": folder.description or "",
            "productCount": folder.product_count,
            "creatorName": folder.create_uid.name or "",
            "creatorLogin": folder.create_uid.login or "",
            "createdAt": fields.Datetime.to_string(folder.create_date),
            "updatedAt": fields.Datetime.to_string(folder.write_date),
            "canDelete": (
                self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
                or folder.create_uid == self.env.user
            ),
        }

    def _selection_values_from_product(self, folder, product):
        product = product if isinstance(product, dict) else {}
        product_key = self._product_key(product)
        if not product_key:
            raise UserError(_("Hay un producto seleccionado sin MLA ni SKU."))
        return {
            "folder_id": folder.id,
            "product_key": product_key,
            "item_id": self._clean(self._first(product, "item_id", "itemId")),
            "title": self._clean(self._first(product, "title")),
            "thumbnail": self._clean(self._first(product, "thumbnail")),
            "status": self._clean(self._first(product, "status")),
            "brand": self._clean(self._first(product, "brand")),
            "sku": self._clean(self._first(product, "sku")),
            "condition": self._clean(self._first(product, "condition")),
            "listing_type_id": self._clean(
                self._first(product, "listing_type_id", "listingTypeId")
            ),
            "price": self._as_float(self._first(product, "price"), 0),
            "currency_id": self._clean(
                self._first(product, "currency_id", "currencyId")
            ),
            "available_quantity": self._as_int(
                self._first(product, "available_quantity", "availableQuantity"), 0
            ),
            "revenue": self._as_float(self._first(product, "revenue"), 0),
            "orders_count": self._as_int(
                self._first(product, "orders_count", "ordersCount"), 0
            ),
            "units_sold": self._as_int(
                self._first(product, "units_sold", "unitsSold"), 0
            ),
            "total_visits": self._as_int(
                self._first(product, "total_visits", "totalVisits"), 0
            ),
            "order_conversion_rate": self._as_float(
                self._first(product, "order_conversion_rate", "orderConversionRate"),
                0,
            ),
            "category_id": self._clean(
                self._first(product, "category_id", "categoryId")
            ),
            "domain_id": self._clean(self._first(product, "domain_id", "domainId")),
            "permalink": self._clean(self._first(product, "permalink")),
            "date_created": self._clean(
                self._first(product, "date_created", "dateCreated")
            ),
            "last_updated": self._clean(
                self._first(product, "last_updated", "lastUpdated")
            ),
            "catalog_sold_quantity": self._as_int(
                self._first(product, "catalog_sold_quantity", "catalogSoldQuantity"),
                0,
            ),
            "avg_ticket": self._as_float(
                self._first(product, "avg_ticket", "avgTicket"),
                0,
            ),
            "first_order_date": self._clean(
                self._first(product, "first_order_date", "firstOrderDate")
            ),
            "last_order_date": self._clean(
                self._first(product, "last_order_date", "lastOrderDate")
            ),
            "unit_conversion_rate": self._as_float(
                self._first(product, "unit_conversion_rate", "unitConversionRate"),
                0,
            ),
            "payload_json": json.dumps(product, ensure_ascii=False),
        }

    def _product_key(self, product):
        # Una clave explicita gana sobre la derivada. La importacion de MLAs la
        # necesita: el placeholder solo conoce el MLA, mientras que la fila ya
        # enriquecida trae ademas sku y permalink. Derivando la clave en cada
        # paso las dos filas nunca coincidirian y el enriquecimiento terminaria
        # duplicando la carpeta en vez de completarla.
        explicit = self._clean(product.get("product_key"))
        if explicit:
            return explicit
        parts = [
            self._clean(self._first(product, "item_id", "itemId")),
            self._clean(self._first(product, "sku")),
            self._clean(self._first(product, "permalink")),
        ]
        return "|".join(part for part in parts if part)

    def _prepare_params(self, filters, max_limit=100):
        params = {}
        for key in self.ALLOWED_FILTERS:
            value = filters.get(key)
            if value is None or value == "":
                continue
            if key in self.BOOLEAN_FILTERS:
                value = str(value).lower()
                if value not in {"true", "false"}:
                    continue
            params[key] = value.strip() if isinstance(value, str) else value

        # Un MLA entero (o el link de la publicacion) se busca por su indice:
        # medio segundo, contra cinco de recorrer todos los titulos.
        search = str(params.get("search") or "")
        is_link = "mercadolibre.com" in search.lower() and "/p/" not in search.lower()
        match = (
            re.search(r"MLA-?(\d{9,})", search, re.I)
            if is_link
            else re.fullmatch(r"MLA-?(\d{9,})", search, re.I)
        )
        if match:
            params.pop("search")
            params["itemId"] = f"MLA{match.group(1)}"

        max_limit = max(self._as_int(max_limit, 100), 1)
        params["limit"] = min(
            max(self._as_int(params.get("limit"), 100), 1),
            max_limit,
        )
        params["offset"] = max(self._as_int(params.get("offset"), 0), 0)
        params.setdefault("sortBy", "revenue")
        params.setdefault("sortOrder", "desc")
        return params

    @staticmethod
    def _as_int(value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _as_float(value, default):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _clean(value):
        return str(value or "").strip()

    @staticmethod
    def _json_loads(raw, default):
        try:
            return json.loads(raw or "")
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _first(source, *keys):
        for key in keys:
            value = source.get(key)
            if value not in (None, ""):
                return value
        return ""

    @staticmethod
    def _csv_value(value):
        if value is None or value is False:
            return ""
        return value

    def _csv_line_value(self, line, column):
        value = getattr(line, column[2], "")
        if value not in (None, False, ""):
            return self._csv_value(value)
        if column[0] == "listing_type_id" and line.payload_json:
            try:
                payload = json.loads(line.payload_json)
            except ValueError:
                payload = {}
            return self._csv_value(
                self._first(payload, "listing_type_id", "listingTypeId")
            )
        return self._csv_value(value)

    def _csv_safe_name(self, value):
        clean_value = self._clean(value).lower().replace(" ", "-")
        return "".join(
            character
            for character in clean_value
            if character.isalnum() or character in {"-", "_"}
        ) or "mercadolibre-seleccion"

    @staticmethod
    def _normalize_product(product):
        result = dict(product)
        thumbnail = result.get("thumbnail") or ""
        if thumbnail.startswith("http://"):
            thumbnail = "https://" + thumbnail.removeprefix("http://")
        result["thumbnail"] = thumbnail
        return result
