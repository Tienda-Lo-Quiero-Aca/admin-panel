import base64
import csv
from datetime import timedelta
import io
import json
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
import xlsxwriter

from odoo import _, api, fields, models, SUPERUSER_ID
from odoo.exceptions import AccessError, UserError
from odoo.modules.registry import Registry

from .http_errors import http_timeout

# Por que price-api no pudo calcular un item (campo unresolvedReasons, lista).
# Puede traer mas de un motivo; un motivo nuevo se muestra como "otro dato".
UNRESOLVED_REASONS = {
    "product_not_found": "El SKU no está en madre",
    "category_taxes_not_found": "La categoría no tiene impuestos cargados en madre",
    "commission_unavailable": "MercadoLibre no informó la comisión",
    "category_not_found": "El SKU no tiene categoría de MercadoLibre en madre",
}
UNRESOLVED_GENERIC = (
    "A la API de pricing le faltó un dato: el SKU en madre, los impuestos de "
    "la categoría o la comisión de MercadoLibre."
)


def _unresolved_reasons(response):
    reasons = (response or {}).get("unresolvedReasons")
    if not isinstance(reasons, list):
        return []
    return [str(reason) for reason in reasons if reason]


def _unresolved_text(reasons):
    if not reasons:
        return UNRESOLVED_GENERIC
    return ". ".join(
        UNRESOLVED_REASONS.get(reason, "Faltó otro dato (%s)" % reason)
        for reason in reasons
    ) + "."


# Variables del calculo de price-api (dolar, comisiones, costos fijos). Cambian
# pocas veces por dia: se guardan unos minutos por proceso de Odoo.
_VARIABLES_CACHE = {}
_VARIABLES_TTL_SECONDS = 300


class LqaMercadolibrePricingJob(models.Model):
    _name = "lqa.mercadolibre.pricing.job"
    _description = "Job de pricing MercadoLibre"
    _order = "create_date desc, id desc"

    name = fields.Char(required=True, default="Pricing MercadoLibre")
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ("pending", "En cola"),
            ("processing", "Procesando"),
            ("done", "Listo"),
            ("failed", "Error"),
        ],
        default="pending",
        required=True,
        readonly=True,
        index=True,
    )
    source_type = fields.Selection(
        selection=[
            ("csv", "CSV"),
            ("manual", "Manual"),
            ("mla", "MLAs"),
            ("folder", "Carpeta"),
        ],
        default="csv",
        required=True,
        readonly=True,
    )
    input_filename = fields.Char(readonly=True)
    import_id = fields.Many2one(
        "lqa.mercadolibre.pricing.import",
        readonly=True,
        index=True,
        ondelete="set null",
    )
    input_count = fields.Integer(readonly=True)
    success_count = fields.Integer(readonly=True)
    failed_count = fields.Integer(readonly=True)
    error_message = fields.Text(readonly=True)
    result_csv = fields.Text(readonly=True)
    notified = fields.Boolean(default=False, readonly=True)
    started_at = fields.Datetime(readonly=True)
    finished_at = fields.Datetime(readonly=True)
    line_ids = fields.One2many(
        "lqa.mercadolibre.pricing.item",
        "job_id",
        readonly=True,
    )

    @api.model
    def _cron_process_pending_jobs(self, limit=2):
        self.env[
            "lqa.mercadolibre.pricing.service"
        ].sudo().process_pending_folder_imports()
        # Un job que quedo "Procesando" sin avanzar (se reinicio el worker) vuelve
        # a la cola: sus filas ya resueltas se conservan.
        stale = self.search(
            [
                ("state", "=", "processing"),
                ("write_date", "<", fields.Datetime.now() - timedelta(minutes=15)),
            ]
        )
        if stale:
            stale.write({"state": "pending"})
        jobs = self.search(
            [("state", "=", "pending")],
            order="create_date asc, id asc",
            limit=limit,
        )
        service = self.env["lqa.mercadolibre.pricing.service"].sudo()
        for job in jobs:
            service.process_job(job.id)
        service.queue_ready_folder_exports()


class LqaMercadolibrePricingImport(models.Model):
    _name = "lqa.mercadolibre.pricing.import"
    _description = "Importacion de carpeta a Pricing MercadoLibre"
    _order = "create_date desc, id desc"

    folder_id = fields.Many2one(
        "lqa.mercadolibre.selection.folder",
        required=True,
        readonly=True,
        ondelete="cascade",
        index=True,
    )
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        index=True,
    )
    state = fields.Selection(
        [
            ("queued", "En cola"),
            ("running", "Preparando jobs"),
            ("done", "Completada"),
            ("failed", "Fallida"),
        ],
        required=True,
        default="queued",
        readonly=True,
        index=True,
    )
    total_count = fields.Integer(readonly=True)
    processed_count = fields.Integer(readonly=True)
    valid_count = fields.Integer(readonly=True)
    invalid_count = fields.Integer(readonly=True)
    job_count = fields.Integer(readonly=True)
    cursor_id = fields.Integer(readonly=True)
    error_message = fields.Text(readonly=True)
    started_at = fields.Datetime(readonly=True)
    last_progress_at = fields.Datetime(readonly=True)
    finished_at = fields.Datetime(readonly=True)
    export_state = fields.Selection(
        [
            ("idle", "Pendiente"),
            ("queued", "En cola"),
            ("running", "Generando"),
            ("done", "Listo"),
            ("failed", "Error"),
        ],
        default="idle",
        required=True,
        readonly=True,
        index=True,
    )
    export_path = fields.Char(readonly=True)
    export_error = fields.Text(readonly=True)
    export_started_at = fields.Datetime(readonly=True)
    export_finished_at = fields.Datetime(readonly=True)


class LqaMercadolibrePricingItem(models.Model):
    _name = "lqa.mercadolibre.pricing.item"
    _description = "Item de pricing MercadoLibre"
    _order = "sequence asc, id asc"

    job_id = fields.Many2one(
        "lqa.mercadolibre.pricing.job",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    state = fields.Selection(
        selection=[
            ("pending", "En cola"),
            ("done", "Listo"),
            ("failed", "Error"),
        ],
        default="pending",
        required=True,
        readonly=True,
    )
    mla = fields.Char(index=True)
    category_id = fields.Char()
    publication_type = fields.Char()
    sku = fields.Char(index=True)
    sale_price = fields.Float()
    has_meli_contribution = fields.Boolean()
    meli_contribution_percentage = fields.Float()
    input_payload_json = fields.Text(readonly=True)
    response_json = fields.Text(readonly=True)
    error_message = fields.Text(readonly=True)
    # Resultado guardado en columnas para filtrar, ordenar y resumir sin
    # abrir el JSON de cada fila.
    total_costs = fields.Float(readonly=True)
    operating_profit = fields.Float(readonly=True)
    margin_percent = fields.Float(readonly=True)
    suggested_price = fields.Float(readonly=True)
    seller_net_price = fields.Float(readonly=True)
    no_cost = fields.Boolean(readonly=True, index=True)
    # price-api responde en cero y con unresolved=true cuando le falta un dato
    # (el SKU en madre, los impuestos de la categoria o la comision de
    # MercadoLibre): no es "sin costo", es "no se pudo calcular".
    unresolved = fields.Boolean(readonly=True, index=True)

    def to_panel_dict(self):
        self.ensure_one()
        response = self._json_loads(self.response_json)
        return {
            "id": self.id,
            "state": self.state,
            "mla": self.mla or "",
            "categoryId": self.category_id or "",
            "publicationType": self.publication_type or "",
            "sku": self.sku or "",
            "salePrice": self.sale_price,
            "meliContributionPercentage": (
                self.meli_contribution_percentage
                if self.has_meli_contribution
                else False
            ),
            **self._result_panel_values(response, self.state == "done"),
            "marginValue": self.margin_percent if self.state == "done" else None,
            "noCost": bool(self.no_cost) and not self.unresolved,
            "unresolved": bool(self.unresolved or response.get("unresolved")),
            "unresolvedReasons": _unresolved_reasons(response),
            "errorMessage": self.error_message or "",
        }

    @api.model
    def _result_panel_values(self, response, done=True):
        resultados = response.get("resultados") or {}
        precio = response.get("precio") or {}
        prices = response.get("prices") or {}
        return {
            "sellerNetPrice": prices.get("sellerNetPrice"),
            "totalCosts": resultados.get("totalCosts"),
            "operatingProfit": resultados.get("operatingProfit"),
            "operatingProfitPercent": resultados.get("operatingProfitPercent"),
            "suggestedPrice": precio.get("suggestedPrice"),
            "discount": precio.get("discount"),
            "breakdown": self._breakdown(response) if done else None,
        }

    def _breakdown(self, response):
        """Composicion del precio, en el orden en que se lee."""
        prices = response.get("prices") or {}
        base = response.get("datosBase") or {}
        costs = response.get("costosOperativos") or {}
        computed = response.get("costosCalculados") or {}
        rates = response.get("tiposDeCambio") or {}
        results = response.get("resultados") or {}
        precio = response.get("precio") or {}
        rows = [
            ("Precio de venta", prices.get("salePrice"), "money"),
            ("Aporte de MercadoLibre", prices.get("meliContributionAmount"), "money"),
            ("Neto para el vendedor", prices.get("sellerNetPrice"), "money"),
            ("Comisión MercadoLibre", computed.get("comisionMpAmount"), "cost"),
            ("Impuestos MercadoLibre", computed.get("impuestosMeliAmount"), "cost"),
            ("Envío", costs.get("envioMlAmount"), "cost"),
            ("Precio Amazon", costs.get("precioAmzAmount"), "cost"),
            ("Depósito USA", costs.get("depositoUsaAmount"), "cost"),
            ("Costos AMCO", costs.get("costosAmcoAmount"), "cost"),
            ("Impuestos AMCO", costs.get("imptosAmcoAmount"), "cost"),
            ("Costos totales", results.get("totalCosts"), "total"),
            ("Ganancia operativa", results.get("operatingProfit"), "profit"),
        ]
        return {
            "rows": [
                {"label": label, "value": value, "kind": kind}
                for label, value, kind in rows
                if value not in (None, "")
            ],
            "facts": [
                {"label": label, "value": value}
                for label, value in (
                    ("Comisión", f"{costs.get('commissionMpPercentage')}%" if costs.get("commissionMpPercentage") is not None else None),
                    ("Peso", f"{base.get('weightKg')} kg" if base.get("weightKg") is not None else None),
                    ("Peso volumétrico", f"{base.get('volumetricWeightKg')} kg" if base.get("volumetricWeightKg") is not None else None),
                    ("Dólar AMCO", rates.get("tcAmco")),
                    ("Dólar TLQ", rates.get("tcTlq")),
                    ("Descuento posible", precio.get("discount")),
                )
                if value not in (None, "")
            ],
        }

    @staticmethod
    def _json_loads(value):
        if not value:
            return {}
        try:
            return json.loads(value)
        except ValueError:
            return {}


class LqaMercadolibrePricingService(models.AbstractModel):
    _name = "lqa.mercadolibre.pricing.service"
    _description = "Servicio de pricing MercadoLibre"

    DEFAULT_ENDPOINT = (
        "https://api.price.loquieroaca.com/internal/getProfit/details/bulk"
    )
    REQUIRED_FIELDS = ("mla", "categoryId", "publicationType", "sku", "salePrice")
    MAX_ITEMS = 5000
    REQUEST_CHUNK_SIZE = 50
    # Carga por MLAs: el resto de los datos (SKU, tipo, precio, categoria) se
    # buscan en Catalog Sync, una consulta por MLA (~0,7 s) en paralelo.
    MAX_MLA_ITEMS = 2000
    LOOKUP_CONCURRENCY = 8
    LOOKUP_STACK_BYTES = 1024 * 1024
    LOOKUP_TIMEOUT = 20
    MLA_PATTERN = re.compile(r"MLA[-_ ]?(\d{6,})", re.IGNORECASE)
    BARE_ID_PATTERN = re.compile(r"^(\d{8,})\b(.*)$")
    # El precio tiene que ser lo unico que sigue al MLA (separado por espacio,
    # tab, coma, punto y coma o barra): asi los numeros de un link pegado no se
    # toman como precio.
    PRICE_PATTERN = re.compile(r"^[\s,;|]+\$?\s*(\d[\d.,]*)\s*$")
    RESULT_FILTERS = (
        "all",
        "profit",
        "healthy",
        "thin",
        "loss",
        "unresolved",
        "nocost",
        "failed",
        "pending",
    )
    # Desde este margen (%) una publicacion se considera sana.
    HEALTHY_MARGIN = 15
    MAX_CLIPBOARD_ROWS = 5000
    CSV_OUTPUT_COLUMNS = (
        ("mla", "input.mla"),
        ("sku", "input.sku"),
        ("category_id", "input.categoryId"),
        ("publication_type", "input.publicationType"),
        ("sale_price", "input.salePrice"),
        ("meli_contribution_percentage", "input.meliContributionPercentage"),
        ("state", "state"),
        ("error", "error"),
        ("api_sale_price", "prices.salePrice"),
        (
            "api_meli_contribution_percentage",
            "prices.meliContributionPercentage",
        ),
        ("meli_contribution_amount", "prices.meliContributionAmount"),
        ("seller_net_price", "prices.sellerNetPrice"),
        ("base_sku", "datosBase.sku"),
        ("weight_kg", "datosBase.weightKg"),
        ("volumetric_weight_kg", "datosBase.volumetricWeightKg"),
        ("base_seller_net_price", "datosBase.sellerNetPrice"),
        ("base_category_id", "datosBase.categoryId"),
        ("tc_amco", "tiposDeCambio.tcAmco"),
        ("tc_tlq", "tiposDeCambio.tcTlq"),
        ("commission_mp_percentage", "costosOperativos.commissionMpPercentage"),
        ("envio_ml_amount", "costosOperativos.envioMlAmount"),
        ("precio_amz_amount", "costosOperativos.precioAmzAmount"),
        ("deposito_usa_amount", "costosOperativos.depositoUsaAmount"),
        ("costos_amco_amount", "costosOperativos.costosAmcoAmount"),
        ("imptos_amco_amount", "costosOperativos.imptosAmcoAmount"),
        ("iva_cat_aranc", "emo.ivaCatAranc"),
        ("suma_tasas_y_der", "emo.sumaTasasYDer"),
        ("utilidad_amount", "costosCalculados.utilidadAmount"),
        ("impuestos_meli_amount", "costosCalculados.impuestosMeliAmount"),
        ("comision_mp_amount", "costosCalculados.comisionMpAmount"),
        ("total_costs", "resultados.totalCosts"),
        ("operating_profit", "resultados.operatingProfit"),
        ("operating_profit_percent", "resultados.operatingProfitPercent"),
        ("suggested_price", "precio.suggestedPrice"),
        ("discount", "precio.discount"),
    )
    XLSX_OUTPUT_COLUMNS = (
        ("MLA", "input.mla", "text", 18),
        ("SKU", "input.sku", "text", 18),
        ("Categoria", "input.categoryId", "text", 16),
        ("Tipo publicacion", "input.publicationType", "text", 18),
        ("Precio venta", "input.salePrice", "money", 16),
        (
            "Aporte ML %",
            "input.meliContributionPercentage",
            "percentage_points",
            14,
        ),
        ("Estado", "state", "text", 12),
        ("Error", "error", "text", 34),
        ("Precio venta API", "prices.salePrice", "money", 17),
        (
            "Aporte ML % API",
            "prices.meliContributionPercentage",
            "percentage_points",
            17,
        ),
        (
            "Aporte ML monto",
            "prices.meliContributionAmount",
            "money",
            18,
        ),
        ("Precio neto vendedor", "prices.sellerNetPrice", "money", 20),
        ("SKU datos base", "datosBase.sku", "text", 18),
        ("Peso kg", "datosBase.weightKg", "decimal", 12),
        ("Peso volumetrico kg", "datosBase.volumetricWeightKg", "decimal", 20),
        ("Precio neto base", "datosBase.sellerNetPrice", "money", 18),
        ("Categoria datos base", "datosBase.categoryId", "text", 20),
        ("TC AMCO", "tiposDeCambio.tcAmco", "decimal", 12),
        ("TC TLQ", "tiposDeCambio.tcTlq", "decimal", 12),
        (
            "Comision MP %",
            "costosOperativos.commissionMpPercentage",
            "percentage_points",
            16,
        ),
        ("Envio ML", "costosOperativos.envioMlAmount", "money", 15),
        ("Precio Amazon", "costosOperativos.precioAmzAmount", "money", 17),
        ("Deposito USA", "costosOperativos.depositoUsaAmount", "money", 17),
        ("Costos AMCO", "costosOperativos.costosAmcoAmount", "money", 17),
        ("Impuestos AMCO", "costosOperativos.imptosAmcoAmount", "money", 18),
        ("IVA cat. arancelaria", "emo.ivaCatAranc", "percentage_decimal", 19),
        (
            "Tasas y derechos",
            "emo.sumaTasasYDer",
            "percentage_decimal",
            18,
        ),
        ("Utilidad calculada", "costosCalculados.utilidadAmount", "money", 19),
        (
            "Impuestos MercadoLibre",
            "costosCalculados.impuestosMeliAmount",
            "money",
            22,
        ),
        (
            "Comision MercadoPago",
            "costosCalculados.comisionMpAmount",
            "money",
            21,
        ),
        ("Costos totales", "resultados.totalCosts", "money", 18),
        ("Ganancia operativa", "resultados.operatingProfit", "money", 20),
        (
            "Margen operativo",
            "resultados.operatingProfitPercent",
            "percentage_text",
            18,
        ),
        ("Precio sugerido", "precio.suggestedPrice", "money", 18),
        ("Descuento", "precio.discount", "percentage_text", 14),
    )

    @api.model
    def create_job(self, source_type="csv", content="", filename=""):
        self._check_access()
        rows = self._parse_input(content)
        if not rows:
            raise UserError(_("No encontré filas válidas para procesar."))
        if len(rows) > self.MAX_ITEMS:
            raise UserError(_("Podés procesar hasta %s filas por job.") % self.MAX_ITEMS)

        job = self.env["lqa.mercadolibre.pricing.job"].sudo().create(
            {
                "name": self._job_name(source_type, filename),
                "user_id": self.env.user.id,
                "source_type": source_type if source_type in {"csv", "manual"} else "csv",
                "input_filename": filename or "",
                "input_count": len(rows),
                "line_ids": [
                    fields.Command.create(self._line_values(row, index))
                    for index, row in enumerate(rows, start=1)
                ],
            }
        )
        self._spawn_job_worker(job)
        return self._job_to_dict(job)

    @api.model
    def preview_mla_input(self, text):
        """Lo que se va a procesar, sin crear nada: para mostrar antes."""
        self._check_access()
        entries, ignored = self._parse_mla_text(text)
        return {
            "count": len(entries),
            "withPrice": sum(1 for price in entries.values() if price),
            "ignored": ignored[:20],
            "ignoredCount": len(ignored),
            "max": self.MAX_MLA_ITEMS,
        }

    @api.model
    def create_mla_job(self, text, contribution=None, name=""):
        """Pricing para MLAs cargados a mano.

        Alcanza con el MLA; opcionalmente, en la misma linea, un precio de venta
        para simular. SKU, tipo, categoria y precio actual salen de Catalog
        Sync cuando el job se procesa.
        """
        self._check_access()
        entries, ignored = self._parse_mla_text(text)
        if not entries:
            raise UserError(_("No encontré ningún MLA. Pegá uno por línea, por ejemplo MLA2228742950."))
        if len(entries) > self.MAX_MLA_ITEMS:
            raise UserError(
                _("Podés cargar hasta %(max)s MLAs por vez y pegaste %(count)s.")
                % {"max": self.MAX_MLA_ITEMS, "count": len(entries)}
            )
        contribution = self._as_float(contribution, None)
        if contribution is not None and not 0 <= contribution <= 100:
            raise UserError(_("El aporte de MercadoLibre tiene que estar entre 0 y 100."))

        lines = []
        for index, (mla, price) in enumerate(entries.items(), start=1):
            payload = {"mla": mla, "needsLookup": True}
            if price:
                payload["salePrice"] = price
            if contribution is not None:
                payload["meliContributionPercentage"] = contribution
            lines.append(
                fields.Command.create(
                    {
                        "sequence": index,
                        "mla": mla,
                        "sale_price": price or 0,
                        "has_meli_contribution": contribution is not None,
                        "meli_contribution_percentage": contribution or 0,
                        "input_payload_json": json.dumps(payload, ensure_ascii=False),
                    }
                )
            )
        label = self._clean(name) or _("%s MLAs") % len(entries)
        job = self.env["lqa.mercadolibre.pricing.job"].sudo().create(
            {
                "name": label,
                "user_id": self.env.user.id,
                "source_type": "mla",
                "input_count": len(entries),
                "line_ids": lines,
            }
        )
        self._spawn_job_worker(job)
        data = self._job_to_dict(job)
        data["ignored"] = ignored[:20]
        data["ignoredCount"] = len(ignored)
        return data

    def _parse_mla_text(self, text):
        """MLA por linea, con un precio opcional al lado.

        Acepta MLA123, MLA-123, el numero solo o un link de la publicacion, y
        varios MLA en una misma linea separados por coma o espacio.
        """
        entries = {}
        ignored = []
        for raw in str(text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            matches = list(self.MLA_PATTERN.finditer(line))
            if len(matches) > 1:
                for match in matches:
                    entries.setdefault(f"MLA{match.group(1)}", None)
                continue
            if matches:
                match = matches[0]
                mla = f"MLA{match.group(1)}"
                rest = line[match.end():]
            else:
                bare = self.BARE_ID_PATTERN.match(line)
                if not bare:
                    ignored.append(line[:80])
                    continue
                mla = f"MLA{bare.group(1)}"
                rest = bare.group(2)
            number = self.PRICE_PATTERN.match(rest)
            price = self._parse_price(number.group(1)) if number else None
            if price or mla not in entries:
                entries[mla] = price
        return entries, ignored

    @staticmethod
    def _parse_price(value):
        """731399 · 731.399 · 731.399,50 · 731399.50 -> float."""
        value = str(value or "").strip().rstrip(".,")
        if not value:
            return None
        if "." in value and "," in value:
            value = value.replace(".", "").replace(",", ".")
        elif "," in value:
            head, _sep, tail = value.rpartition(",")
            value = f"{head.replace(',', '')}.{tail}" if len(tail) <= 2 else value.replace(",", "")
        elif value.count(".") > 1 or (
            "." in value and len(value.rpartition(".")[2]) == 3
        ):
            value = value.replace(".", "")
        try:
            price = float(value)
        except ValueError:
            return None
        return price if price > 0 else None

    def _spawn_job_worker(self, job):
        """Pide al cron de pricing que corra ya, sin esperar al minuto.

        Antes esto lanzaba un hilo dentro del worker HTTP que atendio el pedido;
        Odoo recicla esos workers (por memoria o cantidad de pedidos) y el hilo
        moria a mitad de camino, dejando el job "Procesando" para siempre. El
        cron corre en su propio proceso, pensado para trabajos largos.
        """
        cron = self.env.ref(
            "lqa_admin_panel.ir_cron_lqa_mercadolibre_pricing_jobs",
            raise_if_not_found=False,
        )
        if cron:
            cron.sudo()._trigger()

    @api.model
    def start_selection_folder_import(self, folder_id):
        self._check_access()
        folder = self.env[
            "lqa.mercadolibre.catalog.service"
        ]._get_folder(folder_id)
        active = (
            self.env["lqa.mercadolibre.pricing.import"]
            .sudo()
            .search(
                [
                    ("folder_id", "=", folder.id),
                    ("state", "in", ["queued", "running"]),
                ],
                limit=1,
            )
        )
        if active:
            return self._folder_import_to_dict(active)
        total = self.env[
            "lqa.mercadolibre.selection.item"
        ].search_count([("folder_id", "=", folder.id)])
        if not total:
            raise UserError(_("La carpeta seleccionada no tiene publicaciones."))
        import_job = self.env["lqa.mercadolibre.pricing.import"].sudo().create(
            {
                "folder_id": folder.id,
                "user_id": self.env.user.id,
                "total_count": total,
            }
        )
        thread = threading.Thread(
            target=self._run_folder_import,
            args=(self.env.cr.dbname, import_job.id),
            name=f"lqa-meli-pricing-import-{import_job.id}",
            daemon=True,
        )
        self.env.cr.postcommit.add(thread.start)
        return self._folder_import_to_dict(import_job)

    @api.model
    def get_active_folder_import(self):
        self._check_access()
        domain = [("user_id", "=", self.env.user.id)]
        import_job = (
            self.env["lqa.mercadolibre.pricing.import"]
            .sudo()
            .search(domain, order="id desc", limit=1)
        )
        return self._folder_import_to_dict(import_job) if import_job else False

    @api.model
    def process_pending_folder_imports(self):
        import_model = self.env["lqa.mercadolibre.pricing.import"].sudo()
        stale_before = fields.Datetime.now() - timedelta(minutes=5)
        stale = import_model.search(
            [
                ("state", "=", "running"),
                "|",
                ("last_progress_at", "=", False),
                ("last_progress_at", "<", stale_before),
            ]
        )
        if stale:
            stale.write({"state": "queued"})
        import_job = (
            import_model
            .search([("state", "=", "queued")], order="id", limit=1)
        )
        if import_job:
            self._process_folder_import(import_job, max_batches=1)
        return True

    @staticmethod
    def _run_folder_import(dbname, import_id):
        with Registry(dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            import_job = env[
                "lqa.mercadolibre.pricing.import"
            ].browse(import_id).exists()
            if not import_job:
                return
            env["lqa.mercadolibre.pricing.service"]._process_folder_import(
                import_job
            )
            cr.commit()

    def _process_folder_import(self, import_job, max_batches=None):
        import_job.write(
            {
                "state": "running",
                "started_at": import_job.started_at or fields.Datetime.now(),
                "last_progress_at": fields.Datetime.now(),
                "error_message": False,
            }
        )
        self.env.cr.commit()
        batches = 0
        try:
            while True:
                lines = self.env[
                    "lqa.mercadolibre.selection.item"
                ].search(
                    [
                        ("folder_id", "=", import_job.folder_id.id),
                        ("id", ">", import_job.cursor_id),
                    ],
                    order="id",
                    limit=self.MAX_ITEMS,
                )
                if not lines:
                    import_job.write(
                        {
                            "state": "done",
                            "finished_at": fields.Datetime.now(),
                            "last_progress_at": fields.Datetime.now(),
                        }
                    )
                    self.env.cr.commit()
                    return

                rows = []
                invalid = 0
                for line in lines:
                    row = {
                        "mla": self._clean(line.item_id),
                        "categoryId": self._clean(line.category_id),
                        "publicationType": self._clean(line.listing_type_id),
                        "sku": self._clean(line.sku),
                        "salePrice": line.price,
                    }
                    if all(
                        row.get(field) not in (None, "")
                        for field in self.REQUIRED_FIELDS
                    ):
                        rows.append(row)
                    else:
                        invalid += 1

                if rows:
                    part = import_job.job_count + 1
                    self.env["lqa.mercadolibre.pricing.job"].sudo().create(
                        {
                            "name": f"{import_job.folder_id.name} - parte {part:03d}",
                            "user_id": import_job.user_id.id,
                            "source_type": "folder",
                            "input_filename": import_job.folder_id.name,
                            "import_id": import_job.id,
                            "input_count": len(rows),
                            "line_ids": [
                                fields.Command.create(
                                    self._line_values(row, index)
                                )
                                for index, row in enumerate(rows, start=1)
                            ],
                        }
                    )
                import_job.write(
                    {
                        "processed_count": import_job.processed_count + len(lines),
                        "valid_count": import_job.valid_count + len(rows),
                        "invalid_count": import_job.invalid_count + invalid,
                        "job_count": import_job.job_count + (1 if rows else 0),
                        "cursor_id": lines[-1].id,
                        "last_progress_at": fields.Datetime.now(),
                    }
                )
                self.env.cr.commit()
                batches += 1
                if max_batches and batches >= max_batches:
                    import_job.write({"state": "queued"})
                    self.env.cr.commit()
                    return
        except Exception as error:
            import_job.write(
                {
                    "state": "failed",
                    "error_message": str(error),
                    "finished_at": fields.Datetime.now(),
                }
            )
            self.env.cr.commit()

    def _folder_import_jobs(self, import_job):
        job_model = self.env["lqa.mercadolibre.pricing.job"].sudo()
        jobs = job_model.search(
            [("import_id", "=", import_job.id)],
            order="id",
        )
        if jobs or not import_job.folder_id:
            return jobs

        # Compatibilidad con procesos iniciados antes de agregar import_id.
        legacy_jobs = job_model.search(
            [
                ("import_id", "=", False),
                ("source_type", "=", "folder"),
                ("user_id", "=", import_job.user_id.id),
                ("input_filename", "=", import_job.folder_id.name),
                ("create_date", ">=", import_job.create_date),
            ],
            order="id",
        )
        if legacy_jobs:
            legacy_jobs.write({"import_id": import_job.id})
        return legacy_jobs

    def _folder_import_to_dict(self, import_job):
        jobs = self._folder_import_jobs(import_job)
        pending_jobs = jobs.filtered(lambda job: job.state in {"pending", "processing"})
        failed_jobs = jobs.filtered(lambda job: job.state == "failed")
        completed_jobs = jobs - pending_jobs
        success_count = sum(jobs.mapped("success_count"))
        failed_count = sum(jobs.mapped("failed_count"))
        pricing_complete = bool(jobs) and not pending_jobs and import_job.state == "done"
        if import_job.state in {"queued", "running"}:
            pricing_state = "preparing"
        elif pending_jobs:
            pricing_state = "processing"
        elif failed_jobs:
            pricing_state = "failed"
        elif pricing_complete:
            pricing_state = "done"
        else:
            pricing_state = import_job.state
        export_ready = bool(
            import_job.export_state == "done"
            and import_job.export_path
            and os.path.isfile(import_job.export_path)
        )
        export_state = (
            "failed"
            if import_job.export_state == "done" and not export_ready
            else import_job.export_state
        )
        return {
            "id": import_job.id,
            "folderId": import_job.folder_id.id,
            "folderName": import_job.folder_id.name,
            "state": import_job.state,
            "total": import_job.total_count,
            "processed": import_job.processed_count,
            "valid": import_job.valid_count,
            "invalid": import_job.invalid_count,
            "jobs": len(jobs) or import_job.job_count,
            "completedJobs": len(completed_jobs),
            "pendingJobs": len(pending_jobs),
            "failedJobs": len(failed_jobs),
            "success": success_count,
            "failed": failed_count,
            "pricingState": pricing_state,
            "pricingComplete": pricing_complete,
            "exportState": export_state,
            "exportError": (
                import_job.export_error
                or (
                    _("El archivo vencio; podés generarlo nuevamente.")
                    if import_job.export_state == "done" and not export_ready
                    else ""
                )
            ),
            "canExport": pricing_complete,
            "downloadUrl": (
                f"/lqa_admin_panel/mercadolibre/pricing/imports/{import_job.id}/xlsx"
                if export_ready
                else ""
            ),
            "error": import_job.error_message or "",
        }

    @api.model
    def queue_ready_folder_exports(self):
        import_model = self.env["lqa.mercadolibre.pricing.import"].sudo()
        candidates = import_model.search(
            [("state", "=", "done"), ("export_state", "=", "idle")],
            order="id",
            limit=5,
        )
        for import_job in candidates:
            jobs = self._folder_import_jobs(import_job)
            if not jobs or jobs.filtered(
                lambda job: job.state in {"pending", "processing", "failed"}
            ):
                continue
            self._queue_folder_export(import_job)
        return True

    @api.model
    def retry_failed_folder_jobs(self, import_id):
        self._check_access()
        import_job = self._get_folder_import(import_id)
        failed_jobs = self._folder_import_jobs(import_job).filtered(
            lambda job: job.state == "failed"
        )
        if not failed_jobs:
            raise UserError(_("No hay lotes con error para reintentar."))
        failed_jobs.mapped("line_ids").write(
            {
                "state": "pending",
                "response_json": False,
                "error_message": False,
            }
        )
        failed_jobs.write(
            {
                "state": "pending",
                "success_count": 0,
                "failed_count": 0,
                "error_message": False,
                "result_csv": False,
                "started_at": False,
                "finished_at": False,
                "notified": False,
            }
        )
        old_path = import_job.export_path
        import_job.write(
            {
                "export_state": "idle",
                "export_path": False,
                "export_error": False,
                "export_started_at": False,
                "export_finished_at": False,
            }
        )
        if old_path and os.path.isfile(old_path):
            os.unlink(old_path)
        return self._folder_import_to_dict(import_job)

    @api.model
    def start_folder_import_export(self, import_id):
        self._check_access()
        import_job = self._get_folder_import(import_id)
        jobs = self._folder_import_jobs(import_job)
        if not jobs or jobs.filtered(
            lambda job: job.state in {"pending", "processing"}
        ):
            raise UserError(
                _("El procesamiento debe terminar antes de generar el Excel.")
            )
        export_ready = bool(
            import_job.export_state == "done"
            and import_job.export_path
            and os.path.isfile(import_job.export_path)
        )
        if import_job.export_state not in {"queued", "running"} and not export_ready:
            self._queue_folder_export(import_job)
        return self._folder_import_to_dict(import_job)

    def _queue_folder_export(self, import_job):
        import_job.write(
            {
                "export_state": "queued",
                "export_error": False,
                "export_started_at": False,
                "export_finished_at": False,
            }
        )
        thread = threading.Thread(
            target=self._run_folder_import_export,
            args=(self.env.cr.dbname, import_job.id),
            name=f"lqa-meli-pricing-export-{import_job.id}",
            daemon=True,
        )
        self.env.cr.postcommit.add(thread.start)

    @staticmethod
    def _run_folder_import_export(dbname, import_id):
        with Registry(dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            service = env["lqa.mercadolibre.pricing.service"]
            import_job = env[
                "lqa.mercadolibre.pricing.import"
            ].browse(import_id).exists()
            if not import_job:
                return
            path = ""
            try:
                import_job.write(
                    {
                        "export_state": "running",
                        "export_started_at": fields.Datetime.now(),
                        "export_error": False,
                    }
                )
                cr.commit()
                path = service._build_folder_import_xlsx(import_job)
                previous_path = import_job.export_path
                import_job.write(
                    {
                        "export_state": "done",
                        "export_path": path,
                        "export_finished_at": fields.Datetime.now(),
                    }
                )
                cr.commit()
                if previous_path and previous_path != path and os.path.isfile(previous_path):
                    os.unlink(previous_path)
            except Exception as error:
                if path and os.path.isfile(path):
                    os.unlink(path)
                import_job.write(
                    {
                        "export_state": "failed",
                        "export_error": str(error),
                        "export_finished_at": fields.Datetime.now(),
                    }
                )
                cr.commit()

    def _build_folder_import_xlsx(self, import_job):
        if import_job.valid_count > 1048575:
            raise UserError(
                _("El resultado supera el limite de filas de una hoja de Excel.")
            )
        descriptor, path = tempfile.mkstemp(
            prefix=f"lqa-pricing-{import_job.id}-",
            suffix=".xlsx",
        )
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
            worksheet = workbook.add_worksheet("Pricing consolidado")
            worksheet.hide_gridlines(2)
            worksheet.freeze_panes(1, 0)
            formats = self._xlsx_formats(workbook)
            for column_index, (header, _, _, width) in enumerate(
                self.XLSX_OUTPUT_COLUMNS
            ):
                worksheet.write(0, column_index, header, formats["header"])
                worksheet.set_column(column_index, column_index, width)
            worksheet.set_row(0, 26)

            row_index = 1
            item_model = self.env["lqa.mercadolibre.pricing.item"].sudo()
            for job in self._folder_import_jobs(import_job):
                last_id = 0
                while True:
                    lines = item_model.search(
                        [("job_id", "=", job.id), ("id", ">", last_id)],
                        order="id",
                        limit=5000,
                    )
                    if not lines:
                        break
                    for line in lines:
                        row_source = self._result_row_source(line)
                        for column_index, (_, value_path, value_type, _) in enumerate(
                            self.XLSX_OUTPUT_COLUMNS
                        ):
                            self._write_xlsx_value(
                                worksheet,
                                row_index,
                                column_index,
                                self._nested_value(row_source, value_path),
                                value_type,
                                formats,
                                is_error_column=value_path == "error",
                            )
                        row_index += 1
                    last_id = lines[-1].id
                    self.env.invalidate_all()

            last_row = max(row_index - 1, 1)
            worksheet.autofilter(
                0,
                0,
                last_row,
                len(self.XLSX_OUTPUT_COLUMNS) - 1,
            )
            worksheet.conditional_format(
                1,
                6,
                last_row,
                6,
                {
                    "type": "text",
                    "criteria": "containing",
                    "value": "Error",
                    "format": formats["error"],
                },
            )
            workbook.close()
            return path
        except Exception:
            workbook.close()
            if os.path.isfile(path):
                os.unlink(path)
            raise

    @api.model
    def get_jobs(self, limit=30):
        self._check_access()
        limit = min(max(self._as_int(limit, 30), 1), 100)
        domain = [("source_type", "!=", "folder")]
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            domain.append(("user_id", "=", self.env.user.id))
        jobs = self.env["lqa.mercadolibre.pricing.job"].search(
            domain,
            order="create_date desc, id desc",
            limit=limit,
        )
        return [self._job_to_dict(job) for job in jobs]

    @api.model
    def get_job(self, job_id, limit=200, offset=0, result_filter="all", search="", sort=""):
        self._check_access()
        job = self._get_job(job_id)
        limit = min(max(self._as_int(limit, 200), 25), 500)
        offset = max(self._as_int(offset, 0), 0)
        if job.state in {"done", "failed"}:
            self._backfill_results(job)
        line_model = self.env["lqa.mercadolibre.pricing.item"].sudo()
        base = [("job_id", "=", job.id)]
        domain = base + self._result_filter_domain(result_filter)
        search = self._clean(search)
        if search:
            domain += ["|", ("mla", "ilike", search), ("sku", "ilike", search)]
        order = self._line_order(sort)
        total = line_model.search_count(domain)
        lines = line_model.search(domain, order=order, limit=limit, offset=offset)
        data = self._job_to_dict(job)
        data["lines"] = [line.to_panel_dict() for line in lines]
        data["summary"] = self._job_summary(line_model, base)
        data["linePagination"] = {
            "offset": offset,
            "limit": limit,
            "total": total,
            "from": offset + 1 if total else 0,
            "to": min(offset + len(lines), total),
            "hasPrevious": offset > 0,
            "hasNext": offset + len(lines) < total,
        }
        return data

    @api.model
    def retry_job(self, job_id, include_unresolved=False):
        self._check_access()
        job = self._get_job(job_id).sudo()
        if job.state in {"pending", "processing"}:
            raise UserError(_("El job todavía se está procesando."))
        self._backfill_results(job)
        failed = job.line_ids.filtered(
            lambda line: line.state == "failed"
            or (include_unresolved and line.state == "done" and line.unresolved)
        )
        if not failed:
            raise UserError(_("Este job no tiene filas para reintentar."))
        # Solo vuelven a la cola las filas con error (y, si se pide, las que
        # price-api no pudo calcular); las listas se conservan. Las cargadas
        # por MLA que no se pudieron completar se vuelven a buscar.
        failed.write(
            {
                "state": "pending",
                "response_json": False,
                "error_message": False,
                "total_costs": 0,
                "operating_profit": 0,
                "margin_percent": 0,
                "suggested_price": 0,
                "seller_net_price": 0,
                "no_cost": False,
                "unresolved": False,
            }
        )
        job.write(
            {
                "state": "pending",
                "failed_count": 0,
                "error_message": False,
                "result_csv": False,
                "finished_at": False,
                "notified": False,
            }
        )
        self._spawn_job_worker(job)
        return self._job_to_dict(job)

    @api.model
    def simulate_line(self, line_id, sale_price, contribution=None):
        """Recalcula una fila con otro precio, sin guardar nada."""
        self._check_access()
        line = self.env["lqa.mercadolibre.pricing.item"].sudo().browse(
            self._as_int(line_id, 0)
        ).exists()
        if not line:
            raise UserError(_("La fila ya no existe."))
        self._get_job(line.job_id.id)
        price = self._as_float(sale_price, 0) or 0
        if price <= 0:
            raise UserError(_("Escribí un precio mayor a cero."))
        payload = self._json_loads(line.input_payload_json)
        payload.pop("needsLookup", None)
        payload.update(
            {
                "mla": line.mla,
                "sku": line.sku,
                "categoryId": line.category_id,
                "publicationType": line.publication_type,
                "salePrice": price,
            }
        )
        missing = [key for key in self.REQUIRED_FIELDS if payload.get(key) in (None, "")]
        if missing:
            raise UserError(_("A esta fila le faltan datos para simular."))
        contribution = self._as_float(contribution, None)
        if contribution is not None:
            if not 0 <= contribution <= 100:
                raise UserError(_("El aporte de MercadoLibre va de 0 a 100."))
            payload["meliContributionPercentage"] = contribution
        endpoint, api_key, timeout = self._pricing_config()
        try:
            response = self.env["lqa.api.client"].request_absolute_json(
                "POST",
                endpoint,
                payload=[payload],
                params={"page": 1, "perPage": 1},
                headers={"x-api-key": api_key},
                timeout=min(timeout, 60),
            )
        except Exception as error:
            raise UserError(_("La API de pricing no respondió: %s") % error) from error
        items = (response or {}).get("items") or []
        item = items[0] if items and isinstance(items[0], dict) else {}
        if not item:
            raise UserError(_("La API de pricing no devolvió resultado."))
        values = self._result_values(item)
        return {
            "lineId": line.id,
            "salePrice": price,
            **self.env["lqa.mercadolibre.pricing.item"]._result_panel_values(item),
            "marginValue": values["margin_percent"],
            "noCost": values["no_cost"],
            "unresolved": values["unresolved"],
            "unresolvedReasons": _unresolved_reasons(item),
        }

    @api.model
    def get_pricing_variables(self, force=False):
        """Valores generales que price-api usa hoy para calcular."""
        self._check_access()
        endpoint, api_key, timeout = self._pricing_config()
        # El endpoint configurado es el del calculo (.../internal/getProfit/...);
        # las variables cuelgan de la misma base.
        base = endpoint.split("/internal/", 1)[0].rstrip("/")
        url = f"{base}/internal/pricing/variables"
        cached = _VARIABLES_CACHE.get(url)
        now = time.time()
        if cached and not force and now - cached["at"] < _VARIABLES_TTL_SECONDS:
            return cached["value"]
        try:
            data = self.env["lqa.api.client"].request_absolute_json(
                "GET",
                url,
                headers={"x-api-key": api_key},
                timeout=min(timeout, 20),
            )
        except UserError as error:
            return {"ok": False, "error": str(error.args[0] if error.args else error)}
        if not isinstance(data, dict) or not isinstance(data.get("dolar"), dict):
            return {"ok": False, "error": _("price-api respondió algo inesperado.")}
        value = {
            "ok": True,
            "variables": data,
            "fetchedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }
        _VARIABLES_CACHE[url] = {"at": now, "value": value}
        return value

    @api.model
    def get_job_rows(self, job_id, result_filter="all", search="", sort=""):
        """MLA, SKU y precios de todas las filas del filtro, para copiar."""
        self._check_access()
        job = self._get_job(job_id)
        line_model = self.env["lqa.mercadolibre.pricing.item"].sudo()
        domain = [("job_id", "=", job.id)] + self._result_filter_domain(result_filter)
        search = self._clean(search)
        if search:
            domain += ["|", ("mla", "ilike", search), ("sku", "ilike", search)]
        lines = line_model.search(
            domain,
            order=self._line_order(sort),
            limit=self.MAX_CLIPBOARD_ROWS,
        )
        return [
            {
                "mla": line.mla or "",
                "sku": line.sku or "",
                "salePrice": line.sale_price,
                "suggestedPrice": line.suggested_price
                if line.state == "done" and not line.no_cost and not line.unresolved
                else None,
            }
            for line in lines
        ]

    def _line_order(self, sort):
        return {
            "margin_asc": "state desc, margin_percent asc, id asc",
            "margin_desc": "margin_percent desc, id asc",
            "profit_desc": "operating_profit desc, id asc",
            "profit_asc": "operating_profit asc, id asc",
            "price_desc": "sale_price desc, id asc",
        }.get(sort, "sequence asc, id asc")

    @api.model
    def process_job(self, job_id):
        job = self.env["lqa.mercadolibre.pricing.job"].sudo().browse(
            self._as_int(job_id, 0)
        ).exists()
        # El cron y el hilo que arranca al crear pueden llegar a la vez: solo
        # sigue el que logra pasarlo de "pending" a "processing".
        if not job or not self._claim_job(job):
            return {}
        self.env.cr.commit()
        try:
            self._resolve_mla_lines(job)
            self._process_job_lines(job)
            self._finish_job(job)
        except Exception as error:
            self.env.cr.rollback()
            job.invalidate_recordset()
            message = str(error)
            job.line_ids.filtered(lambda line: line.state == "pending").write(
                {"state": "failed", "error_message": message}
            )
            job.write(
                {
                    "state": "failed",
                    "success_count": len(job.line_ids.filtered(lambda line: line.state == "done")),
                    "failed_count": len(job.line_ids.filtered(lambda line: line.state == "failed")),
                    "error_message": message,
                    "finished_at": fields.Datetime.now(),
                    "notified": False,
                }
            )
        self.env.cr.commit()
        return self._job_to_dict(job)

    def _claim_job(self, job):
        self.env.cr.execute(
            """
            UPDATE lqa_mercadolibre_pricing_job
               SET state = 'processing',
                   started_at = COALESCE(started_at, (now() at time zone 'utc')),
                   error_message = NULL,
                   write_date = (now() at time zone 'utc')
             WHERE id = %s AND state = 'pending'
         RETURNING id
            """,
            (job.id,),
        )
        claimed = bool(self.env.cr.fetchone())
        job.invalidate_recordset()
        return claimed

    def _resolve_mla_lines(self, job):
        """Completa SKU, tipo, categoria y precio de las filas cargadas por MLA."""
        lines = job.line_ids.filtered(
            lambda line: line.state == "pending"
            and self._json_loads(line.input_payload_json).get("needsLookup")
        )
        if not lines:
            return
        found = self._catalog_lookup(list(dict.fromkeys(lines.mapped("mla"))))
        for line in lines:
            payload = self._json_loads(line.input_payload_json)
            data = found.get(line.mla)
            if not data:
                line.write(
                    {
                        "state": "failed",
                        "error_message": _("El MLA no está en Catalog Sync."),
                    }
                )
                continue
            row = {
                "mla": line.mla,
                "categoryId": self._clean(data.get("category_id")),
                "publicationType": self._clean(data.get("listing_type_id")),
                "sku": self._clean(data.get("sku")),
                "salePrice": payload.get("salePrice") or self._as_float(data.get("price"), None),
            }
            if "meliContributionPercentage" in payload:
                row["meliContributionPercentage"] = payload["meliContributionPercentage"]
            missing = [
                label
                for field, label in (
                    ("sku", "SKU"),
                    ("categoryId", "categoría"),
                    ("publicationType", "tipo de publicación"),
                    ("salePrice", "precio"),
                )
                if row.get(field) in (None, "")
            ]
            if missing:
                line.write(
                    {
                        "state": "failed",
                        "error_message": _("Catalog Sync no tiene %s de este MLA.")
                        % ", ".join(missing),
                    }
                )
                continue
            line.write(
                {
                    "category_id": row["categoryId"],
                    "publication_type": row["publicationType"],
                    "sku": row["sku"],
                    "sale_price": row["salePrice"],
                    "input_payload_json": json.dumps(row, ensure_ascii=False, default=str),
                }
            )
        self.env.cr.commit()

    def _catalog_lookup(self, item_ids):
        if not item_ids:
            return {}
        endpoint = self.env["lqa.mercadolibre.catalog.service"]._catalog_endpoint()
        timeout = http_timeout(self.LOOKUP_TIMEOUT)

        def fetch(item_id):
            for _attempt in range(2):
                try:
                    response = requests.get(
                        endpoint,
                        params={"itemId": item_id, "limit": 1},
                        headers={"Accept": "application/json"},
                        timeout=timeout,
                    )
                    response.raise_for_status()
                    rows = (response.json() or {}).get("products") or []
                    return item_id, rows[0] if rows and isinstance(rows[0], dict) else None
                except (requests.RequestException, ValueError, AttributeError):
                    continue
            return item_id, None

        found = {}
        previous_stack = threading.stack_size()
        try:
            threading.stack_size(self.LOOKUP_STACK_BYTES)
            with ThreadPoolExecutor(
                max_workers=min(self.LOOKUP_CONCURRENCY, len(item_ids))
            ) as executor:
                found = dict(executor.map(fetch, item_ids))
        except RuntimeError:
            for item_id in item_ids:
                if item_id not in found:
                    found[item_id] = fetch(item_id)[1]
        finally:
            threading.stack_size(previous_stack)
        return found

    @api.model
    def get_ready_notifications(self):
        self._check_access()
        jobs = self.env["lqa.mercadolibre.pricing.job"].search(
            [
                ("user_id", "=", self.env.user.id),
                ("source_type", "!=", "folder"),
                ("state", "in", ["done", "failed"]),
                ("notified", "=", False),
            ],
            order="finished_at desc, id desc",
            limit=5,
        )
        return [self._job_to_dict(job) for job in jobs]

    @api.model
    def mark_jobs_notified(self, job_ids):
        self._check_access()
        ids = [self._as_int(job_id, 0) for job_id in (job_ids or [])]
        jobs = self.env["lqa.mercadolibre.pricing.job"].search(
            [("id", "in", ids), ("user_id", "=", self.env.user.id)]
        )
        jobs.write({"notified": True})
        return True

    @api.model
    def download_job_csv(self, job_id):
        self._check_access()
        job = self._get_job(job_id)
        content = job.result_csv or self._build_result_csv(job)
        if not job.result_csv:
            job.sudo().write({"result_csv": content})
        return {
            "filename": f"{self._csv_safe_name(job.name)}-pricing.csv",
            "content": content,
            "count": job.input_count,
        }

    @api.model
    def download_job_xlsx(self, job_id):
        self._check_access()
        job = self._get_job(job_id)
        content = self._build_result_xlsx(job)
        return {
            "filename": f"{self._csv_safe_name(job.name)}-pricing.xlsx",
            "content": base64.b64encode(content).decode("ascii"),
            "mimetype": (
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            "count": job.input_count,
        }

    def _process_job_lines(self, job):
        endpoint, api_key, timeout = self._pricing_config()
        client = self.env["lqa.api.client"]
        lines = job.line_ids.filtered(lambda line: line.state == "pending").sorted("sequence")
        for chunk in self._chunks(lines, self.REQUEST_CHUNK_SIZE):
            payload = [json.loads(line.input_payload_json) for line in chunk]
            try:
                response = client.request_absolute_json(
                    "POST",
                    endpoint,
                    payload=payload,
                    params={"page": 1, "perPage": len(payload)},
                    headers={"x-api-key": api_key},
                    timeout=timeout,
                )
            except Exception as error:
                # Un lote que falla no tira abajo el job: sus filas quedan con
                # error y se pueden reintentar solas.
                self.env.cr.rollback()
                for line in chunk:
                    line.invalidate_recordset()
                    line.write({"state": "failed", "error_message": str(error)})
                self.env.cr.commit()
                continue
            items = (response or {}).get("items") or []
            for index, line in enumerate(chunk):
                item = items[index] if index < len(items) else {}
                if item:
                    line.write(
                        {
                            "state": "done",
                            "response_json": json.dumps(
                                item,
                                ensure_ascii=False,
                                default=str,
                            ),
                            "error_message": "",
                            **self._result_values(item),
                        }
                    )
                else:
                    line.write(
                        {
                            "state": "failed",
                            "error_message": _("La API no devolvio resultado para esta fila."),
                        }
                    )
            # Avance en vivo (y marca de vida para el cron de jobs trabados).
            job.write(
                {
                    "success_count": len(job.line_ids.filtered(lambda line: line.state == "done")),
                    "failed_count": len(job.line_ids.filtered(lambda line: line.state == "failed")),
                }
            )
            self.env.cr.commit()

    def _result_values(self, item):
        item = item if isinstance(item, dict) else {}
        results = item.get("resultados") or {}
        prices = item.get("prices") or {}
        precio = item.get("precio") or {}
        total_costs = self._as_float(results.get("totalCosts"), 0) or 0
        net = self._as_float(prices.get("sellerNetPrice"), 0) or 0
        margin = self._as_float(
            str(results.get("operatingProfitPercent") or "").replace("%", "").strip(),
            0,
        ) or 0
        unresolved = bool(item.get("unresolved"))
        return {
            "total_costs": total_costs,
            "operating_profit": self._as_float(results.get("operatingProfit"), 0) or 0,
            "margin_percent": margin,
            "suggested_price": self._as_float(precio.get("suggestedPrice"), 0) or 0,
            "seller_net_price": net,
            "no_cost": not unresolved and not total_costs and not net,
            "unresolved": unresolved,
        }

    def _backfill_results(self, job):
        """Jobs anteriores a las columnas de resultado: se completan una vez."""
        lines = self.env["lqa.mercadolibre.pricing.item"].sudo().search(
            [
                ("job_id", "=", job.id),
                ("state", "=", "done"),
                ("total_costs", "=", 0),
                ("seller_net_price", "=", 0),
                ("no_cost", "=", False),
            ]
        )
        for line in lines:
            line.write(self._result_values(self._json_loads(line.response_json)))
        # Antes de la columna unresolved, lo que no se pudo calcular quedaba
        # como "sin costo".
        lines = self.env["lqa.mercadolibre.pricing.item"].sudo().search(
            [
                ("job_id", "=", job.id),
                ("state", "=", "done"),
                ("no_cost", "=", True),
                ("unresolved", "=", False),
                ("response_json", "ilike", '"unresolved"'),
            ]
        )
        for line in lines:
            if self._json_loads(line.response_json).get("unresolved"):
                line.write({"no_cost": False, "unresolved": True})

    def _finish_job(self, job):
        success_count = len(job.line_ids.filtered(lambda line: line.state == "done"))
        failed_count = len(job.line_ids.filtered(lambda line: line.state == "failed"))
        job.write(
            {
                "state": "done" if success_count else "failed",
                "success_count": success_count,
                "failed_count": failed_count,
                "result_csv": self._build_result_csv(job),
                "finished_at": fields.Datetime.now(),
                "notified": False,
            }
        )

    def _build_result_csv(self, job):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([column[0] for column in self.CSV_OUTPUT_COLUMNS])
        for line in job.line_ids.sorted("sequence"):
            row_source = self._result_row_source(line)
            writer.writerow(
                [
                    self._nested_value(row_source, path)
                    for _, path in self.CSV_OUTPUT_COLUMNS
                ]
            )
        return buffer.getvalue()

    def _xlsx_formats(self, workbook):
        return {
            "header": workbook.add_format(
                {
                    "bold": True,
                    "font_color": "#FFFFFF",
                    "bg_color": "#2D3277",
                    "border": 1,
                    "border_color": "#D7DEE7",
                    "align": "center",
                    "valign": "vcenter",
                }
            ),
            "text": workbook.add_format({"valign": "top"}),
            "error": workbook.add_format(
                {
                    "font_color": "#A22B2B",
                    "bg_color": "#FFF0F0",
                    "text_wrap": True,
                    "valign": "top",
                }
            ),
            "money": workbook.add_format(
                {
                    "num_format": '$ #,##0.00;[Red]-$ #,##0.00',
                    "valign": "top",
                }
            ),
            "decimal": workbook.add_format(
                {"num_format": "#,##0.00", "valign": "top"}
            ),
            "percentage": workbook.add_format(
                {"num_format": "0.00%", "valign": "top"}
            ),
        }

    def _build_result_xlsx(self, job):
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(
            output,
            {
                "in_memory": True,
                "constant_memory": False,
                "strings_to_formulas": False,
                "strings_to_urls": False,
            },
        )
        worksheet = workbook.add_worksheet("Pricing")
        worksheet.hide_gridlines(2)
        worksheet.freeze_panes(1, 0)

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
        text_format = workbook.add_format({"valign": "top"})
        error_format = workbook.add_format(
            {
                "font_color": "#A22B2B",
                "bg_color": "#FFF0F0",
                "text_wrap": True,
                "valign": "top",
            }
        )
        money_format = workbook.add_format(
            {
                "num_format": '$ #,##0.00;[Red]-$ #,##0.00',
                "valign": "top",
            }
        )
        decimal_format = workbook.add_format(
            {
                "num_format": "#,##0.00",
                "valign": "top",
            }
        )
        percentage_format = workbook.add_format(
            {
                "num_format": "0.00%",
                "valign": "top",
            }
        )

        for column_index, (header, _, _, width) in enumerate(
            self.XLSX_OUTPUT_COLUMNS
        ):
            worksheet.write(0, column_index, header, header_format)
            worksheet.set_column(column_index, column_index, width)
        worksheet.set_row(0, 26)

        for row_index, line in enumerate(job.line_ids.sorted("sequence"), start=1):
            row_source = self._result_row_source(line)
            for column_index, (_, path, value_type, _) in enumerate(
                self.XLSX_OUTPUT_COLUMNS
            ):
                value = self._nested_value(row_source, path)
                self._write_xlsx_value(
                    worksheet,
                    row_index,
                    column_index,
                    value,
                    value_type,
                    {
                        "text": text_format,
                        "error": error_format,
                        "money": money_format,
                        "decimal": decimal_format,
                        "percentage": percentage_format,
                    },
                    is_error_column=path == "error",
                )

        last_row = max(len(job.line_ids), 1)
        worksheet.autofilter(
            0,
            0,
            last_row,
            len(self.XLSX_OUTPUT_COLUMNS) - 1,
        )
        worksheet.conditional_format(
            1,
            6,
            last_row,
            6,
            {
                "type": "text",
                "criteria": "containing",
                "value": "Error",
                "format": error_format,
            },
        )
        workbook.close()
        return output.getvalue()

    def _result_row_source(self, line):
        input_payload = self._json_loads(line.input_payload_json)
        response = self._json_loads(line.response_json)
        state = {
            "pending": "En cola",
            "done": "Listo",
            "failed": "Error",
        }.get(line.state, line.state)
        error = line.error_message or ""
        if line.state == "done" and (line.unresolved or response.get("unresolved")):
            state = "No calculado"
            error = _unresolved_text(_unresolved_reasons(response))
        elif line.state == "done" and line.no_cost:
            state = "Sin costo"
        return {
            "input": input_payload,
            "state": state,
            "error": error,
            **response,
        }

    def _write_xlsx_value(
        self,
        worksheet,
        row,
        column,
        value,
        value_type,
        formats,
        is_error_column=False,
    ):
        if value in (None, ""):
            worksheet.write_blank(row, column, None, formats["text"])
            return
        if value_type in {"money", "decimal"}:
            numeric_value = self._as_float(value, None)
            if numeric_value is not None:
                worksheet.write_number(
                    row,
                    column,
                    numeric_value,
                    formats[value_type],
                )
                return
        if value_type == "percentage_points":
            numeric_value = self._as_float(value, None)
            if numeric_value is not None:
                worksheet.write_number(
                    row,
                    column,
                    numeric_value / 100,
                    formats["percentage"],
                )
                return
        if value_type == "percentage_decimal":
            numeric_value = self._as_float(value, None)
            if numeric_value is not None:
                worksheet.write_number(
                    row,
                    column,
                    numeric_value,
                    formats["percentage"],
                )
                return
        if value_type == "percentage_text":
            numeric_value = self._percentage_decimal(value)
            if numeric_value is not None:
                worksheet.write_number(
                    row,
                    column,
                    numeric_value,
                    formats["percentage"],
                )
                return
        worksheet.write(
            row,
            column,
            str(value),
            formats["error"] if is_error_column and value else formats["text"],
        )

    def _parse_input(self, content):
        content = str(content or "").strip()
        if not content:
            return []
        if content.startswith("["):
            try:
                data = json.loads(content)
            except ValueError as error:
                raise UserError(_("El JSON ingresado no es válido.")) from error
            return [self._normalize_row(row) for row in data if isinstance(row, dict)]

        reader = csv.DictReader(io.StringIO(content))
        if reader.fieldnames:
            return [self._normalize_row(row) for row in reader if any(row.values())]

        raise UserError(_("El contenido debe ser CSV con encabezados o un JSON array."))

    def _normalize_row(self, row):
        normalized = {
            "mla": self._clean(self._pick(row, "mla", "MLA")),
            "categoryId": self._clean(
                self._pick(row, "categoryId", "category_id", "categoria", "categoria_id")
            ),
            "publicationType": self._clean(
                self._pick(
                    row,
                    "publicationType",
                    "publication_type",
                    "tipo_publicacion",
                    "listingTypeId",
                )
            ),
            "sku": self._clean(self._pick(row, "sku", "SKU")),
            "salePrice": self._as_float(
                self._pick(row, "salePrice", "sale_price", "precio", "price"),
                None,
            ),
        }
        contribution = self._as_float(
            self._pick(
                row,
                "meliContributionPercentage",
                "meli_contribution_percentage",
                "aporte_meli_porcentaje",
                "contribucion_meli",
            ),
            None,
        )
        if contribution is not None:
            normalized["meliContributionPercentage"] = contribution

        missing = [
            field
            for field in self.REQUIRED_FIELDS
            if normalized.get(field) in (None, "")
        ]
        if missing:
            raise UserError(
                _("Hay filas con campos obligatorios faltantes: %s")
                % ", ".join(missing)
            )
        return normalized

    def _line_values(self, row, index):
        return {
            "sequence": index,
            "mla": row["mla"],
            "category_id": row["categoryId"],
            "publication_type": row["publicationType"],
            "sku": row["sku"],
            "sale_price": row["salePrice"],
            "has_meli_contribution": "meliContributionPercentage" in row,
            "meli_contribution_percentage": row.get("meliContributionPercentage") or 0,
            "input_payload_json": json.dumps(row, ensure_ascii=False, default=str),
        }

    def _pricing_config(self):
        params = self.env["ir.config_parameter"].sudo()
        endpoint = (
            params.get_param("lqa_admin_panel.mercadolibre_pricing_url")
            or os.environ.get("LQA_MERCADOLIBRE_PRICING_URL")
            or self.DEFAULT_ENDPOINT
        )
        api_key = (
            params.get_param("lqa_admin_panel.mercadolibre_pricing_api_key")
            or os.environ.get("LQA_MERCADOLIBRE_PRICING_API_KEY")
        )
        timeout = self._as_int(
            params.get_param("lqa_admin_panel.mercadolibre_pricing_timeout_seconds")
            or os.environ.get("LQA_MERCADOLIBRE_PRICING_TIMEOUT_SECONDS"),
            300,
        )
        if not endpoint or not api_key:
            raise UserError(_("Configurá la URL y la API key de Pricing."))
        return endpoint, api_key, timeout

    def _get_job(self, job_id):
        job = self.env["lqa.mercadolibre.pricing.job"].browse(
            self._as_int(job_id, 0)
        ).exists()
        if not job:
            raise UserError(_("El job de pricing no existe."))
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and job.user_id != self.env.user
        ):
            raise AccessError(_("No tenés permisos para ver este job."))
        return job

    def _get_folder_import(self, import_id):
        import_job = self.env["lqa.mercadolibre.pricing.import"].sudo().browse(
            self._as_int(import_id, 0)
        ).exists()
        if not import_job:
            raise UserError(_("El proceso masivo de pricing no existe."))
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and import_job.user_id != self.env.user
        ):
            raise AccessError(_("No tenés permisos para ver este proceso."))
        return import_job

    def _priced_domain(self):
        return [
            ("state", "=", "done"),
            ("no_cost", "=", False),
            ("unresolved", "=", False),
        ]

    def _result_filter_domain(self, result_filter):
        priced = self._priced_domain()
        return {
            "profit": priced + [("operating_profit", ">", 0)],
            "healthy": priced
            + [
                ("operating_profit", ">", 0),
                ("margin_percent", ">=", self.HEALTHY_MARGIN),
            ],
            "thin": priced
            + [
                ("operating_profit", ">", 0),
                ("margin_percent", "<", self.HEALTHY_MARGIN),
            ],
            "loss": priced + [("operating_profit", "<=", 0)],
            "unresolved": [("state", "=", "done"), ("unresolved", "=", True)],
            "nocost": [("state", "=", "done"), ("no_cost", "=", True)],
            "failed": [("state", "=", "failed")],
            "pending": [("state", "=", "pending")],
        }.get(result_filter, [])

    def _unresolved_reason_counts(self, line_model, base, total):
        """Cuantas no calculadas hay por cada motivo de price-api."""
        if not total:
            return {}
        domain = base + self._result_filter_domain("unresolved")
        result = {}
        for reason in UNRESOLVED_REASONS:
            count = line_model.search_count(
                domain + [("response_json", "ilike", '"%s"' % reason)]
            )
            if count:
                result[reason] = count
        with_reasons = line_model.search_count(
            domain + [("response_json", "ilike", '"unresolvedReasons"')]
        )
        # Filas calculadas antes de que price-api mandara el motivo.
        if total - with_reasons:
            result["unknown"] = total - with_reasons
        return result

    def _job_summary(self, line_model, base):
        counts = {
            key: line_model.search_count(base + self._result_filter_domain(key))
            for key in self.RESULT_FILTERS
        }
        priced = line_model.search(base + self._priced_domain())
        margins = priced.mapped("margin_percent")
        total_profit = sum(priced.mapped("operating_profit"))
        total_sales = sum(priced.mapped("sale_price"))
        # Cuanto falta (o sobra) para llegar al precio sugerido.
        raise_lines = priced.filtered(
            lambda line: line.suggested_price
            and line.suggested_price > line.sale_price * 1.005
        )
        lower_lines = priced.filtered(
            lambda line: line.suggested_price
            and line.suggested_price < line.sale_price * 0.995
        )
        return {
            "counts": counts,
            "unresolvedReasons": self._unresolved_reason_counts(
                line_model, base, counts.get("unresolved") or 0
            ),
            "avgMargin": round(sum(margins) / len(margins), 2) if margins else None,
            # Margen sobre la facturacion: pesa mas lo que mas vende.
            "weightedMargin": (
                round(total_profit / total_sales * 100, 2) if total_sales else None
            ),
            "totalProfit": round(total_profit, 2),
            "totalSales": round(total_sales, 2),
            "healthyMargin": self.HEALTHY_MARGIN,
            "toRaise": len(raise_lines),
            "toLower": len(lower_lines),
            "bestMargin": round(max(margins), 2) if margins else None,
            "worstMargin": round(min(margins), 2) if margins else None,
        }

    def _job_to_dict(self, job, include_lines=False):
        data = {
            "id": job.id,
            "name": job.name,
            "state": job.state,
            "sourceType": job.source_type,
            "filename": job.input_filename or "",
            "inputCount": job.input_count,
            "successCount": job.success_count,
            "failedCount": job.failed_count,
            "errorMessage": job.error_message or "",
            "createdAt": fields.Datetime.to_string(job.create_date),
            "startedAt": fields.Datetime.to_string(job.started_at),
            "finishedAt": fields.Datetime.to_string(job.finished_at),
            "userName": job.user_id.name,
            # Cuantas filas ya terminaron (listas o con error), para la barra.
            "processedCount": job.success_count + job.failed_count,
            "canDownload": bool(job.result_csv or job.state in {"done", "failed"}),
        }
        if include_lines:
            data["lines"] = [line.to_panel_dict() for line in job.line_ids]
        return data

    def _job_name(self, source_type, filename):
        if filename:
            return filename
        label = {"csv": "CSV", "mla": "MLAs"}.get(source_type, "Manual")
        return f"Pricing {label} {fields.Datetime.now()}"

    def _check_access(self):
        if not self.env.user.has_group(
            "lqa_admin_panel.group_lqa_commercial_user"
        ):
            raise AccessError(_("No tenés permisos para usar Pricing."))

    @staticmethod
    def _chunks(records, size):
        records = list(records)
        for index in range(0, len(records), size):
            yield records[index : index + size]

    @staticmethod
    def _pick(row, *keys):
        lowered = {str(key).strip().lower(): value for key, value in row.items()}
        for key in keys:
            value = lowered.get(str(key).strip().lower())
            if value not in (None, ""):
                return value
        return ""

    @staticmethod
    def _nested_value(source, path):
        current = source
        for key in path.split("."):
            if not isinstance(current, dict):
                return ""
            current = current.get(key)
        return "" if current in (None, False) else current

    @staticmethod
    def _json_loads(value):
        if not value:
            return {}
        try:
            return json.loads(value)
        except ValueError:
            return {}

    @staticmethod
    def _as_int(value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _as_float(value, default):
        if value in (None, ""):
            return default
        try:
            return float(str(value).replace(",", "."))
        except (TypeError, ValueError):
            return default

    def _percentage_decimal(self, value):
        clean_value = self._clean(value)
        if not clean_value:
            return None
        has_percent_sign = clean_value.endswith("%")
        numeric_value = self._as_float(clean_value.rstrip("%").strip(), None)
        if numeric_value is None:
            return None
        return (
            numeric_value / 100
            if has_percent_sign or abs(numeric_value) > 1
            else numeric_value
        )

    @staticmethod
    def _clean(value):
        return str(value or "").strip()

    def _csv_safe_name(self, value):
        clean_value = self._clean(value).lower().replace(" ", "-")
        return "".join(
            character
            for character in clean_value
            if character.isalnum() or character in {"-", "_"}
        ) or "mercadolibre-pricing"
