import base64
import csv
import io
import json
import logging
import os
import re
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
import xlsxwriter

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .http_errors import describe_request_exception, log_http_failure, http_timeout

_logger = logging.getLogger(__name__)


class LqaAccountingTlqvClientJob(models.Model):
    _name = "lqa.accounting.tlqv.client.job"
    _description = "Lote de creacion de clientes TLQV"
    _order = "create_date desc, id desc"

    name = fields.Char(required=True, readonly=True, default="Clientes TLQV")
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ("processing", "Procesando"),
            ("done", "Listo"),
            ("partial", "Parcial"),
            ("failed", "Fallido"),
        ],
        default="processing",
        required=True,
        readonly=True,
        index=True,
    )
    source_filename = fields.Char(readonly=True)
    operation_type = fields.Selection(
        selection=[
            ("tlqv_client", "Cliente desde TLQV"),
            ("consumer_final", "Consumidor final"),
        ],
        default="tlqv_client",
        required=True,
        readonly=True,
        index=True,
    )
    input_count = fields.Integer(readonly=True)
    success_count = fields.Integer(readonly=True)
    failed_count = fields.Integer(readonly=True)
    issue_count = fields.Integer(readonly=True)
    error_message = fields.Text(readonly=True)
    started_at = fields.Datetime(readonly=True)
    finished_at = fields.Datetime(readonly=True)
    line_ids = fields.One2many(
        "lqa.accounting.tlqv.client.line",
        "job_id",
        readonly=True,
    )


class LqaAccountingTlqvClientLine(models.Model):
    _name = "lqa.accounting.tlqv.client.line"
    _description = "Resultado de creacion de cliente TLQV"
    _order = "sequence asc, id asc"

    job_id = fields.Many2one(
        "lqa.accounting.tlqv.client.job",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    tlqv_code = fields.Char(required=True, index=True)
    state = fields.Selection(
        selection=[
            ("success", "Creado"),
            ("issue", "Con issue"),
            ("failed", "Fallido"),
        ],
        required=True,
        default="failed",
        readonly=True,
        index=True,
    )
    http_status = fields.Integer(readonly=True)
    response_status = fields.Char(readonly=True)
    can_continue = fields.Boolean(readonly=True)
    message = fields.Text(readonly=True)
    issues_count = fields.Integer(readonly=True)
    response_payload = fields.Text(readonly=True)
    issues_payload = fields.Text(readonly=True)
    processed_at = fields.Datetime(readonly=True)


class LqaAccountingInvoiceCreationJob(models.Model):
    _name = "lqa.accounting.invoice.creation.job"
    _description = "Registro de creacion de facturas TLQV"
    _order = "create_date desc, id desc"

    name = fields.Char(required=True, readonly=True, default="Factura TLQV")
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ("processing", "Procesando"),
            ("done", "Listo"),
            ("failed", "Fallido"),
        ],
        default="processing",
        required=True,
        readonly=True,
        index=True,
    )
    tlqv_code = fields.Char(required=True, readonly=True, index=True)
    issue_date = fields.Date(readonly=True)
    dry_run = fields.Boolean(readonly=True)
    stop_after = fields.Char(readonly=True, default="invoice_creation")
    note = fields.Text(readonly=True)
    http_status = fields.Integer(readonly=True)
    response_status = fields.Char(readonly=True)
    can_continue = fields.Boolean(readonly=True)
    message = fields.Text(readonly=True)
    invoice_letter = fields.Char(readonly=True)
    invoice_total = fields.Float(readonly=True)
    invoice_description = fields.Char(readonly=True)
    items_count = fields.Integer(readonly=True)
    xubio_cliente_id = fields.Integer(readonly=True)
    response_payload = fields.Text(readonly=True)
    started_at = fields.Datetime(readonly=True)
    finished_at = fields.Datetime(readonly=True)


class LqaAccountingLicuadoraBatch(models.Model):
    """Lote de "entrega en el dia" encolado en Invoice API: factura, pide el
    CAE y envia la factura a Mercado Libre. La cola vive en Invoice API; aca
    queda el batchId y la ultima foto del avance."""

    _name = "lqa.accounting.licuadora.batch"
    _description = "Lote de entrega en el dia (Invoice API)"
    _order = "create_date desc, id desc"

    batch_id = fields.Char(required=True, readonly=True, index=True)
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
        index=True,
    )
    dry_run = fields.Boolean(readonly=True)
    issue_date = fields.Date(readonly=True)
    state = fields.Selection(
        selection=[
            ("running", "En curso"),
            ("done", "Terminado"),
            ("not_found", "Ya no existe en Invoice API"),
        ],
        default="running",
        required=True,
        readonly=True,
        index=True,
    )
    source_batch_id = fields.Many2one(
        "lqa.accounting.licuadora.batch", readonly=True, ondelete="set null"
    )
    total_requested = fields.Integer(readonly=True)
    total_queued = fields.Integer(readonly=True)
    total_duplicated = fields.Integer(readonly=True)
    tlqv_codes_json = fields.Text(readonly=True)
    results_snapshot = fields.Text(readonly=True)
    jobs_snapshot = fields.Text(readonly=True)
    last_checked_at = fields.Datetime(readonly=True)


class LqaAccountingInvoiceBatch(models.Model):
    _name = "lqa.accounting.invoice.batch"
    _description = "Lote de facturacion TLQV encolado en Invoice API"
    _order = "create_date desc, id desc"

    batch_id = fields.Char(required=True, readonly=True, index=True)
    queue_name = fields.Char(readonly=True)
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        index=True,
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ("queued", "En cola"),
            ("running", "Procesando"),
            ("done", "Terminado"),
            ("expired", "Purgado"),
        ],
        default="queued",
        required=True,
        readonly=True,
        index=True,
    )
    dry_run = fields.Boolean(readonly=True)
    issue_date = fields.Date(readonly=True)
    total_requested = fields.Integer(readonly=True)
    total_unique = fields.Integer(readonly=True)
    total_duplicated = fields.Integer(readonly=True)
    total_queued = fields.Integer(readonly=True)
    bull_dashboard_url = fields.Char(readonly=True)
    counts_snapshot = fields.Text(readonly=True)
    results_snapshot = fields.Text(readonly=True)
    last_checked_at = fields.Datetime(readonly=True)


class LqaAccountingNotaCreditoBatch(models.Model):
    _name = "lqa.accounting.nota.credito.batch"
    _description = "Lote de notas de credito TLQV encolado en Invoice API"
    _order = "create_date desc, id desc"

    batch_id = fields.Char(required=True, readonly=True, index=True)
    user_id = fields.Many2one(
        "res.users",
        required=True,
        readonly=True,
        index=True,
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ("queued", "En cola"),
            ("running", "Procesando"),
            ("done", "Terminado"),
            ("expired", "Purgado"),
        ],
        default="queued",
        required=True,
        readonly=True,
        index=True,
    )
    # Guardar si el lote fue una prueba es lo que permite distinguir despues una
    # corrida real de una previsualizacion: la cola las borra con el tiempo.
    dry_run = fields.Boolean(readonly=True)
    issue_date = fields.Date(readonly=True)
    total_requested = fields.Integer(readonly=True)
    total_unique = fields.Integer(readonly=True)
    total_duplicated = fields.Integer(readonly=True)
    total_queued = fields.Integer(readonly=True)
    created_count = fields.Integer(readonly=True)
    skipped_count = fields.Integer(readonly=True)
    blocked_count = fields.Integer(readonly=True)
    failed_count = fields.Integer(readonly=True)
    pending_count = fields.Integer(readonly=True)
    bull_dashboard_url = fields.Char(readonly=True)
    results_snapshot = fields.Text(readonly=True)
    last_checked_at = fields.Datetime(readonly=True)


class LqaAccountingService(models.AbstractModel):
    _name = "lqa.accounting.service"
    _description = "Servicio contable ARCA"

    DEFAULT_INVOICE_API_URL = "https://invoice.loquieroaca.com"
    DEFAULT_MADRE_API_URL = "https://api.madre.loquieroaca.com"
    DEFAULT_TIMEOUT_SECONDS = 120
    MAX_TLQV_CODES = 2000
    INVOICE_ISSUE_REASONS = [
        "ALREADY_BILLED",
        "BILLING_VALIDATION_UNAVAILABLE",
        "ORDER_STATUS_NOT_INVOICEABLE",
        "ORDER_DETAILS_NOT_FOUND",
        "MISSING_BUYER_CUIT",
        "MISSING_FISCAL_RAZON_SOCIAL",
        "MISSING_FISCAL_CONDICION_IMPOSITIVA",
        "FISCAL_INFO_UNAVAILABLE",
        "INVALID_FISCAL_DOCUMENT",
        "XUBIO_CLIENT_ALREADY_EXISTS",
        "XUBIO_EXISTING_CLIENT_LOOKUP_FAILED",
        "TLQV_SHEET_ITEM_NOT_FOUND",
        "MADRE_SHEET_ITEM_NOT_FOUND",
        "SPREADSHEET_SOURCE_DATA_UNAVAILABLE",
        "XUBIO_CLIENTE_ID_NOT_AVAILABLE",
        "INVOICE_BUILD_FAILED",
        "INVALID_INVOICE_ISSUE_DATE",
        "XUBIO_INVOICE_CREATION_FAILED",
        "XUBIO_INVOICE_DATE_SEQUENCE_ERROR",
        "TLQV_INVOICE_FLOW_BLOCKED",
        "TLQV_INVOICE_JOB_FAILED",
    ]
    INVOICE_ISSUE_STATUSES = ["open", "resolved", "ignored"]
    TLQV_PATTERN = re.compile(r"TLQV[-\s]?(\d+)", re.IGNORECASE)
    HEADER_ALIASES = {
        "tlqv",
        "tlqvcode",
        "tlqv_code",
        "codigo",
        "codigo_tlqv",
        "orden",
        "order",
        "numero_orden",
        "numeroorden",
        "codigotlqv",
    }
    XUBIO_EXPORT_COLUMNS = (
        ("numeroDocumento", "Documento", 20),
        ("tipoNombre", "Tipo", 16),
        ("documentKind", "Tipo tecnico", 16),
        ("letraComprobante", "Letra", 10),
        ("tlqvCode", "TLQV", 14),
        ("tlqvNumber", "TLQV numero", 12),
        ("mlOrderId", "Orden ML", 22),
        ("descripcion", "Descripcion", 34),
        ("clienteNombre", "Cliente", 30),
        ("clienteCodigo", "Codigo cliente", 30),
        ("clienteXubioId", "Cliente Xubio ID", 16),
        ("fechaEmision", "Fecha emision", 20),
        ("fechaVencimiento", "Fecha vencimiento", 20),
        ("importeGravado", "Importe gravado", 18),
        ("importeImpuestos", "Importe impuestos", 18),
        ("importeTotal", "Importe total", 18),
        ("monedaCodigo", "Moneda", 20),
        ("cotizacion", "Cotizacion", 12),
        ("cae", "CAE", 20),
        ("caeFechaVencimiento", "CAE vencimiento", 20),
        ("fiscalmenteEmitido", "Fiscalmente emitido", 18),
        ("puntoVentaCodigo", "Punto venta", 14),
        ("depositoCodigo", "Deposito", 24),
        ("circuitoContableCodigo", "Circuito", 18),
        ("productItemsCount", "Items", 10),
        ("productItemsSummary", "Detalle items", 64),
        ("syncedAt", "Sincronizado", 20),
        ("createdAt", "Creado", 20),
        ("updatedAt", "Actualizado", 20),
        ("source", "Fuente", 12),
        ("syncRunId", "Sync run", 12),
        ("xubioTransactionId", "Xubio transaction ID", 18),
    )
    XUBIO_DEFAULT_EXPORT_COLUMNS = (
        "numeroDocumento",
        "tipoNombre",
        "tlqvCode",
        "mlOrderId",
        "clienteNombre",
        "clienteCodigo",
        "fechaEmision",
        "importeGravado",
        "importeImpuestos",
        "importeTotal",
        "monedaCodigo",
        "cae",
        "fiscalmenteEmitido",
        "productItemsCount",
        "syncedAt",
    )
    XUBIO_MAX_EXPORT_ROWS = 20000

    @api.model
    def create_clients_from_tlqv_csv(self, content="", filename="", manual_input=""):
        self._check_access()
        source = "\n".join(
            value for value in (content or "", manual_input or "") if value
        )
        tlqv_codes = self._parse_tlqv_codes(source)
        if not tlqv_codes:
            raise UserError(_("No encontré códigos TLQV válidos para procesar."))
        if len(tlqv_codes) > self.MAX_TLQV_CODES:
            raise UserError(
                _("Podés procesar hasta %s códigos TLQV por lote.")
                % self.MAX_TLQV_CODES
            )

        job = self.env["lqa.accounting.tlqv.client.job"].sudo().create(
            {
                "name": self._job_name(filename, len(tlqv_codes)),
                "user_id": self.env.user.id,
                "operation_type": "tlqv_client",
                "source_filename": self._clean(filename),
                "input_count": len(tlqv_codes),
                "started_at": fields.Datetime.now(),
            }
        )

        try:
            for sequence, tlqv_code in enumerate(tlqv_codes, start=1):
                result = self._create_client_from_tlqv(tlqv_code)
                result["sequence"] = sequence
                result["job_id"] = job.id
                self.env["lqa.accounting.tlqv.client.line"].sudo().create(result)
        except Exception as error:
            job.write(
                {
                    "state": "failed",
                    "error_message": str(error),
                    "finished_at": fields.Datetime.now(),
                }
            )
            raise

        self._finalize_job(job)
        return self._job_to_dict(job, include_lines=True)

    @api.model
    def get_tlqv_client_jobs(self, limit=30):
        self._check_access()
        limit = min(max(self._as_int(limit, 30), 1), 100)
        domain = []
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            domain.append(("user_id", "=", self.env.user.id))
        jobs = self.env["lqa.accounting.tlqv.client.job"].search(
            domain,
            order="create_date desc, id desc",
            limit=limit,
        )
        return [self._job_to_dict(job, include_lines=True) for job in jobs]

    @api.model
    def get_client_issue_clients(self, filters=None):
        self._check_access()
        filters = filters or {}
        limit = min(max(self._as_int(filters.get("limit"), 100), 1), 200)
        offset = max(self._as_int(filters.get("offset"), 0), 0)
        params = {"limit": limit, "offset": offset}
        for key in ("tlqvCode", "buyerName", "email", "documentoNroDigits"):
            value = self._clean(filters.get(key))
            if value:
                params[key] = value

        response = self._request_json(
            "GET",
            self._join_url(
                self._madre_base_url(),
                "/api/internal/invoice/client-issues/clients",
            ),
            params=params,
            headers=self._madre_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        items = self._response_items(payload)
        total = self._as_int(
            payload.get("total")
            or payload.get("count")
            or payload.get("totalCount"),
            len(items),
        )
        return {
            "items": [self._normalize_client_issue(item) for item in items],
            "pagination": {
                "total": total,
                "count": len(items),
                "limit": limit,
                "offset": offset,
                "page": (offset // limit) + 1,
                "has_previous": offset > 0,
                "has_next": offset + limit < total,
                "next_offset": offset + limit,
            },
            "raw": payload,
        }

    @api.model
    def create_consumidor_final_from_issue(self, tlqv_code):
        self._check_access()
        tlqv_code = self._normalize_tlqv(tlqv_code)
        if not tlqv_code:
            raise UserError(_("Indicá un código TLQV válido."))

        job = self.env["lqa.accounting.tlqv.client.job"].sudo().create(
            {
                "name": _("Consumidor final - %s") % tlqv_code,
                "user_id": self.env.user.id,
                "operation_type": "consumer_final",
                "input_count": 1,
                "started_at": fields.Datetime.now(),
            }
        )
        result = self._create_client_from_tlqv(
            tlqv_code,
            "/internal/tlqv-invoice/clientes/create-consumidor-final-from-issue",
        )
        result["sequence"] = 1
        result["job_id"] = job.id
        self.env["lqa.accounting.tlqv.client.line"].sudo().create(result)
        self._finalize_job(job)
        return self._job_to_dict(job, include_lines=True)

    @api.model
    def get_xubio_comprobantes(self, filters=None):
        self._check_access()
        filters = filters or {}
        limit = min(max(self._as_int(filters.get("limit"), 50), 1), 200)
        offset = max(self._as_int(filters.get("offset"), 0), 0)
        params = {"limit": limit, "offset": offset}
        for key in (
            "tlqvCode",
            "numeroDocumento",
            "clienteCodigo",
            "mlOrderId",
            "documentKind",
            "fechaDesde",
            "fechaHasta",
        ):
            value = self._clean(filters.get(key))
            if value:
                params[key] = value

        response = self._request_json(
            "GET",
            self._join_url(
                self._madre_base_url(),
                "/api/internal/xubio/comprobantes",
            ),
            params=params,
            headers=self._madre_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        items = self._response_items(payload)
        total = self._as_int(
            payload.get("total")
            or payload.get("count")
            or payload.get("totalCount"),
            len(items),
        )
        return {
            "items": [self._normalize_comprobante(item) for item in items],
            "pagination": {
                "total": total,
                "count": len(items),
                "limit": limit,
                "offset": offset,
                "page": (offset // limit) + 1,
                "has_previous": offset > 0,
                "has_next": offset + limit < total,
                "next_offset": offset + limit,
            },
            "raw": payload,
        }

    @api.model
    def get_xubio_export_columns(self):
        self._check_access()
        default_keys = set(self.XUBIO_DEFAULT_EXPORT_COLUMNS)
        return [
            {
                "key": key,
                "label": label,
                "default": key in default_keys,
            }
            for key, label, _width in self.XUBIO_EXPORT_COLUMNS
        ]

    @api.model
    def export_xubio_comprobantes_xlsx(self, filters=None, columns=None):
        self._check_access()
        selected_columns = self._selected_xubio_columns(columns)
        rows = self._fetch_all_xubio_comprobantes(filters or {})
        content = self._build_xubio_export_xlsx(rows, selected_columns)
        return {
            "filename": "xubio-comprobantes.xlsx",
            "content": base64.b64encode(content).decode("ascii"),
            "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "total": len(rows),
        }

    @api.model
    def run_xubio_comprobantes_backfill_now(self, options=None):
        self._check_access()
        options = options if isinstance(options, dict) else {}
        fecha_desde = self._clean(options.get("fechaDesde"))
        fecha_hasta = self._clean(options.get("fechaHasta"))
        if not fecha_desde or not fecha_hasta:
            raise UserError(_("Indicá fecha desde y fecha hasta para ejecutar el backfill."))

        try:
            parsed_desde = fields.Date.from_string(fecha_desde)
            parsed_hasta = fields.Date.from_string(fecha_hasta)
        except (TypeError, ValueError):
            raise UserError(_("Las fechas del backfill deben tener formato YYYY-MM-DD."))
        if parsed_desde and parsed_hasta and parsed_desde > parsed_hasta:
            raise UserError(_("La fecha desde no puede ser posterior a la fecha hasta."))

        body = {
            "fechaDesde": fecha_desde,
            "fechaHasta": fecha_hasta,
            "batchSize": max(self._as_int(options.get("batchSize"), 10), 1),
            "windowSizeDays": max(self._as_int(options.get("windowSizeDays"), 1), 1),
            "xubioLimit": max(self._as_int(options.get("xubioLimit"), 100), 1),
        }
        response = self._request_json(
            "POST",
            self._join_url(
                self._invoice_base_url(),
                "/internal/xubio/comprobantes/backfill/run-now",
            ),
            payload=body,
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"]
        if not response["ok"]:
            payload_dict = payload if isinstance(payload, dict) else {}
            message = self._clean(
                payload_dict.get("message")
                or payload_dict.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo ejecutar el backfill de comprobantes: %s")
                % (message or _("sin detalle"))
            )
        return {
            "ok": True,
            "request": body,
            "statusCode": response["status_code"],
            "payload": payload,
            "executedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }

    @api.model
    def refresh_xubio_stock_bue_tlqv_cache(self, options=None):
        self._check_access()
        options = options if isinstance(options, dict) else {}
        body = {
            "pageSize": max(self._as_int(options.get("pageSize"), 100), 1),
        }
        headers = self._invoice_headers()
        headers["Content-Type"] = "application/json"
        response = self._request_json(
            "POST",
            self._join_url(
                self._invoice_base_url(),
                "/internal/xubio/comprobantes/stock-bue/tlqv-cache/refresh",
            ),
            payload=body,
            headers=headers,
            timeout=self._timeout(),
        )
        payload = response["payload"]
        if not response["ok"]:
            payload_dict = payload if isinstance(payload, dict) else {}
            message = self._clean(
                payload_dict.get("message")
                or payload_dict.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo encolar el refresh del cache TLQV: %s")
                % (message or _("sin detalle"))
            )
        return {
            "ok": True,
            "request": body,
            "statusCode": response["status_code"],
            "payload": payload,
            "executedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }

    @api.model
    def create_invoice_from_tlqv(self, options=None):
        self._check_access()
        options = options if isinstance(options, dict) else {}
        tlqv_code = self._normalize_tlqv(options.get("tlqvCode"))
        issue_date = self._clean(options.get("issueDate"))
        dry_run = bool(options.get("dryRun"))
        note = self._clean(options.get("note"))
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))
        if not issue_date:
            issue_date = fields.Date.to_string(fields.Date.context_today(self))
        try:
            parsed_issue_date = fields.Date.from_string(issue_date)
        except (TypeError, ValueError):
            raise UserError(_("La fecha del comprobante debe tener formato YYYY-MM-DD."))
        if not parsed_issue_date:
            raise UserError(_("La fecha del comprobante debe tener formato YYYY-MM-DD."))

        issue_date = fields.Date.to_string(parsed_issue_date)
        body = {
            "tlqvCode": tlqv_code,
            "stopAfter": "invoice_creation",
            "dryRun": dry_run,
            "issueDate": issue_date,
        }
        job = self.env["lqa.accounting.invoice.creation.job"].sudo().create(
            {
                "name": _("Factura %s") % tlqv_code,
                "user_id": self.env.user.id,
                "state": "processing",
                "tlqv_code": tlqv_code,
                "issue_date": issue_date,
                "dry_run": dry_run,
                "stop_after": "invoice_creation",
                "note": note,
                "started_at": fields.Datetime.now(),
            }
        )

        try:
            headers = self._invoice_headers()
            headers["Content-Type"] = "application/json"
            response = self._request_json(
                "POST",
                self._join_url(
                    self._invoice_base_url(),
                    "/internal/tlqv-invoice/facturas/create-from-tlqv",
                ),
                payload=body,
                headers=headers,
                timeout=self._timeout(),
            )
            payload = response["payload"] if isinstance(response["payload"], dict) else {}
            response_status = self._clean(payload.get("status")).lower()
            success = response["ok"] and response_status not in {
                "error",
                "failed",
                "failure",
                "blocked",
            }
            job.write(
                {
                    "state": "done" if success else "failed",
                    "http_status": response["status_code"],
                    "response_status": self._clean(payload.get("status")),
                    "can_continue": bool(payload.get("canContinue")),
                    "message": self._invoice_response_message(payload, response),
                    "response_payload": self._json_dumps(payload if payload else response),
                    "finished_at": fields.Datetime.now(),
                    **self._invoice_payload_summary(payload),
                }
            )
        except Exception as error:
            job.write(
                {
                    "state": "failed",
                    "message": str(error),
                    "response_payload": self._json_dumps(
                        {
                            "error": str(error),
                            "request": body,
                        }
                    ),
                    "finished_at": fields.Datetime.now(),
                }
            )
        return self._invoice_job_to_dict(job)

    @api.model
    def create_invoices_bulk_from_tlqv(self, options=None):
        """Enqueue one Invoice API job per TLQV and return the batch metadata."""
        self._check_access()
        options = options if isinstance(options, dict) else {}
        raw_codes = options.get("tlqvCodes")
        if not isinstance(raw_codes, list) or not raw_codes:
            raise UserError(_("Ingresá al menos un código TLQV."))

        tlqv_codes = []
        invalid_codes = []
        for raw_code in raw_codes:
            normalized = self._normalize_tlqv(raw_code)
            if normalized:
                tlqv_codes.append(normalized)
            else:
                invalid_codes.append(self._clean(raw_code) or _("(vacio)"))
        if invalid_codes:
            raise UserError(
                _("Hay códigos TLQV inválidos: %s") % ", ".join(invalid_codes[:10])
            )

        issue_date = self._clean(options.get("issueDate"))
        if issue_date:
            try:
                parsed_issue_date = fields.Date.from_string(issue_date)
            except (TypeError, ValueError):
                raise UserError(_("La fecha del comprobante debe tener formato YYYY-MM-DD."))
            if not parsed_issue_date:
                raise UserError(_("La fecha del comprobante debe tener formato YYYY-MM-DD."))
            issue_date = fields.Date.to_string(parsed_issue_date)

        body = {
            "tlqvCodes": tlqv_codes,
            "dryRun": bool(options.get("dryRun", True)),
        }
        if issue_date:
            body["issueDate"] = issue_date

        response = self._request_json(
            "POST",
            self._join_url(
                self._invoice_base_url(),
                "/internal/tlqv-invoice/facturas/bulk/create-from-tlqv",
            ),
            payload=body,
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo encolar las facturas: %s")
                % (message or _("sin detalle"))
            )

        bull_board_path = self._clean(payload.get("bullBoardPath")) or "/admin/queues"
        bull_dashboard_url = self._join_url(self._invoice_base_url(), bull_board_path)
        batch = self._store_invoice_batch(payload, body, bull_dashboard_url)
        return {
            "ok": True,
            "request": body,
            "statusCode": response["status_code"],
            "payload": payload,
            "bullDashboardUrl": bull_dashboard_url,
            "batch": self._invoice_batch_to_dict(batch) if batch else False,
            "executedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }

    # ------------------------------------------------------------------
    # Notas de credito
    #
    # Una nota de credito sale con CAE de AFIP y no se deshace. Por eso el
    # backend usa dryRun=True por defecto y aca se respeta lo mismo: emitir
    # exige pedirlo de forma explicita, nunca por omision.
    # ------------------------------------------------------------------

    # Tope por lote: cada TLQV es un comprobante fiscal irreversible, asi que
    # conviene que una equivocacion en la seleccion tenga un techo.
    NOTA_CREDITO_MAX_CODES = 200

    NOTA_CREDITO_BLOCKERS = {
        "ALREADY_CANCELLED": "La factura ya tenia nota de credito.",
        "COMPROBANTES_LOOKUP_FAILED": "No se pudo leer Madre.",
        "NO_LIVE_INVOICE": "El TLQV no tiene ninguna factura.",
        "INVOICE_HAS_NO_ITEMS": "La factura no tiene conceptos en Madre; suele faltar el backfill.",
        "INVOICE_DATA_INCOMPLETE": "Falta cliente, punto de venta o precio de algun concepto.",
        "NOTA_CREDITO_CREATION_FAILED": "Xubio rechazo la emision.",
    }
    NOTA_CREDITO_RETRYABLE = {
        "COMPROBANTES_LOOKUP_FAILED",
        "INVOICE_HAS_NO_ITEMS",
    }

    def _nota_credito_issue_date(self, options):
        issue_date = self._clean(options.get("issueDate"))
        if not issue_date:
            return ""
        try:
            parsed = fields.Date.from_string(issue_date)
        except (TypeError, ValueError):
            parsed = None
        if not parsed:
            raise UserError(
                _("La fecha del comprobante debe tener formato YYYY-MM-DD.")
            )
        return fields.Date.to_string(parsed)

    def _nota_credito_codes(self, raw_codes):
        if not isinstance(raw_codes, list) or not raw_codes:
            raise UserError(_("Seleccioná al menos un código TLQV."))
        codes, invalid = [], []
        for raw in raw_codes:
            normalized = self._normalize_tlqv(raw)
            if normalized:
                codes.append(normalized)
            else:
                invalid.append(self._clean(raw) or _("(vacio)"))
        if invalid:
            raise UserError(
                _("Hay códigos TLQV inválidos: %s") % ", ".join(invalid[:10])
            )
        if len(codes) > self.NOTA_CREDITO_MAX_CODES:
            raise UserError(
                _("Podés anular como máximo %s comprobantes por lote.")
                % self.NOTA_CREDITO_MAX_CODES
            )
        return codes

    def _nota_credito_request(self, path, body):
        response = self._request_json(
            "POST",
            self._join_url(self._invoice_base_url(), path),
            payload=body,
            headers=self._invoice_headers(),
            timeout=self._nota_credito_timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API rechazo la nota de credito: %s")
                % (message or _("sin detalle"))
            )
        return payload

    def _nota_credito_timeout(self):
        # Emitir contra AFIP tarda mas que una lectura; el default del servicio
        # se queda corto en lotes grandes.
        return max(self._timeout(), 120)

    def _nota_credito_to_dict(self, payload):
        payload = payload if isinstance(payload, dict) else {}
        cancelled = (
            payload.get("cancelledInvoice")
            if isinstance(payload.get("cancelledInvoice"), dict)
            else {}
        )
        created = (
            payload.get("createdNotaCredito")
            if isinstance(payload.get("createdNotaCredito"), dict)
            else {}
        )
        created_invoice = (
            created.get("invoice") if isinstance(created.get("invoice"), dict) else {}
        )
        blockers = [
            self._nota_credito_blocker_to_dict(blocker)
            for blocker in self._response_items(payload.get("blockers"))
        ]
        return {
            "status": self._clean(payload.get("status")).lower() or "skipped",
            "tlqvCode": self._clean(payload.get("tlqvCode")),
            "dryRun": bool(payload.get("dryRun")),
            "cancelledInvoice": {
                "xubioTransactionId": cancelled.get("xubioTransactionId") or "",
                "numeroDocumento": self._clean(cancelled.get("numeroDocumento")),
                "letra": self._clean(cancelled.get("letra")),
                "importeTotal": self._as_float(cancelled.get("importeTotal")) or 0.0,
            },
            "notaCredito": payload.get("notaCredito") or {},
            "createdNumeroDocumento": self._clean(
                created_invoice.get("numeroDocumento")
            ),
            "blockers": blockers,
            "payload": payload,
        }

    def _nota_credito_blocker_to_dict(self, blocker):
        if not isinstance(blocker, dict):
            code = self._clean(blocker).upper()
            return {
                "code": code,
                "message": self.NOTA_CREDITO_BLOCKERS.get(code, ""),
                "retryable": code in self.NOTA_CREDITO_RETRYABLE,
            }
        code = self._clean(blocker.get("code")).upper()
        return {
            "code": code,
            "message": self._clean(blocker.get("message"))
            or self.NOTA_CREDITO_BLOCKERS.get(code, ""),
            "retryable": code in self.NOTA_CREDITO_RETRYABLE,
        }

    @api.model
    def preview_nota_credito(self, options=None):
        """Previsualiza una anulacion. Nunca emite: fuerza dryRun."""
        self._check_access()
        options = options if isinstance(options, dict) else {}
        tlqv_code = self._normalize_tlqv(options.get("tlqvCode"))
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))
        body = {"tlqvCode": tlqv_code, "dryRun": True}
        issue_date = self._nota_credito_issue_date(options)
        if issue_date:
            body["issueDate"] = issue_date
        payload = self._nota_credito_request(
            "/internal/tlqv-invoice/facturas/nota-credito", body
        )
        return self._nota_credito_to_dict(payload)

    @api.model
    def create_nota_credito(self, options=None):
        """Emite una nota de credito. Solo admins y solo con confirmacion."""
        self._check_access()
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            raise AccessError(
                _("Solo administradores del panel pueden emitir notas de credito.")
            )
        options = options if isinstance(options, dict) else {}
        tlqv_code = self._normalize_tlqv(options.get("tlqvCode"))
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))
        # La emision es irreversible: exigimos que el panel la pida de forma
        # explicita en vez de heredarla de un default.
        if options.get("confirm") is not True:
            raise UserError(
                _("Falta confirmar la emision de la nota de credito.")
            )
        body = {"tlqvCode": tlqv_code, "dryRun": False}
        issue_date = self._nota_credito_issue_date(options)
        if issue_date:
            body["issueDate"] = issue_date
        payload = self._nota_credito_request(
            "/internal/tlqv-invoice/facturas/nota-credito", body
        )
        return self._nota_credito_to_dict(payload)

    @api.model
    def start_nota_credito_bulk(self, options=None):
        """Encola un lote. dryRun=True salvo confirmacion explicita."""
        self._check_access()
        options = options if isinstance(options, dict) else {}
        codes = self._nota_credito_codes(options.get("tlqvCodes"))
        emit = options.get("dryRun") is False
        if emit:
            if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
                raise AccessError(
                    _("Solo administradores del panel pueden emitir notas de credito.")
                )
            if options.get("confirm") is not True:
                raise UserError(
                    _("Falta confirmar la emision de las notas de credito.")
                )
        body = {"tlqvCodes": codes, "dryRun": not emit}
        issue_date = self._nota_credito_issue_date(options)
        if issue_date:
            body["issueDate"] = issue_date

        payload = self._nota_credito_request(
            "/internal/tlqv-invoice/facturas/bulk/nota-credito", body
        )
        bull_path = self._clean(payload.get("bullBoardPath")) or "/admin/queues"
        bull_url = self._join_url(self._invoice_base_url(), bull_path)
        batch = self._store_nota_credito_batch(payload, body, bull_url)
        return {
            "request": body,
            "payload": payload,
            "bullDashboardUrl": bull_url,
            "batch": self._nota_credito_batch_to_dict(batch) if batch else False,
            "executedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }

    def _store_nota_credito_batch(self, payload, body, bull_dashboard_url):
        batch_id = self._clean(payload.get("batchId"))
        if not batch_id:
            return False
        model = self.env["lqa.accounting.nota.credito.batch"].sudo()
        existing = model.search([("batch_id", "=", batch_id)], limit=1)
        values = {
            "batch_id": batch_id,
            "dry_run": bool(body.get("dryRun")),
            "issue_date": body.get("issueDate") or False,
            "total_requested": self._as_int(payload.get("totalRequested"), 0),
            "total_unique": self._as_int(payload.get("totalUnique"), 0),
            "total_duplicated": self._as_int(payload.get("totalDuplicated"), 0),
            "total_queued": self._as_int(payload.get("totalQueued"), 0),
            "bull_dashboard_url": bull_dashboard_url,
            "state": "queued",
        }
        if existing:
            existing.write(values)
            return existing
        values["user_id"] = self.env.user.id
        return model.create(values)

    def _nota_credito_batch_to_dict(self, batch):
        if not batch:
            return False
        return {
            "id": batch.id,
            "batchId": batch.batch_id,
            "state": batch.state,
            "dryRun": batch.dry_run,
            "issueDate": fields.Date.to_string(batch.issue_date) if batch.issue_date else "",
            "totalRequested": batch.total_requested,
            "totalUnique": batch.total_unique,
            "totalDuplicated": batch.total_duplicated,
            "totalQueued": batch.total_queued,
            "created": batch.created_count,
            "skipped": batch.skipped_count,
            "blocked": batch.blocked_count,
            "failed": batch.failed_count,
            "pending": batch.pending_count,
            "bullDashboardUrl": batch.bull_dashboard_url or "",
            "user": batch.user_id.name or "",
            "requestedAt": fields.Datetime.to_string(batch.create_date)
            if batch.create_date
            else "",
            "lastCheckedAt": fields.Datetime.to_string(batch.last_checked_at)
            if batch.last_checked_at
            else "",
        }

    @api.model
    def get_nota_credito_batch_status(self, batch_id):
        """Avance de una corrida. Refresca el snapshot local de paso."""
        self._check_access()
        batch_id = self._clean(batch_id)
        if not batch_id:
            raise UserError(_("Falta el Batch ID a consultar."))
        response = self._request_json(
            "GET",
            self._join_url(
                self._invoice_base_url(),
                "/internal/tlqv-invoice/facturas/bulk/nota-credito/%s"
                % quote(batch_id, safe=""),
            ),
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo devolver el estado del lote: %s")
                % (message or _("sin detalle"))
            )

        results = (
            payload.get("results") if isinstance(payload.get("results"), dict) else {}
        )
        found = bool(payload.get("found"))
        jobs = [
            self._nota_credito_job_to_dict(job)
            for job in self._response_items(payload.get("jobs"))
        ]
        counters = {
            key: self._as_int(results.get(key), 0)
            for key in ("created", "skipped", "blocked", "failed", "pending")
        }
        local = (
            self.env["lqa.accounting.nota.credito.batch"]
            .sudo()
            .search([("batch_id", "=", batch_id)], limit=1)
        )
        if local:
            local.write(
                {
                    "state": "expired"
                    if not found
                    else ("running" if counters["pending"] else "done"),
                    "created_count": counters["created"],
                    "skipped_count": counters["skipped"],
                    "blocked_count": counters["blocked"],
                    "failed_count": counters["failed"],
                    "pending_count": counters["pending"],
                    "results_snapshot": json.dumps(results, ensure_ascii=False),
                    "last_checked_at": fields.Datetime.now(),
                }
            )
        return {
            "batchId": batch_id,
            "found": found,
            "totalJobs": self._as_int(payload.get("totalJobs"), 0),
            "results": counters,
            "jobs": jobs,
            "batch": self._nota_credito_batch_to_dict(local) if local else False,
        }

    def _nota_credito_job_to_dict(self, job):
        job = job if isinstance(job, dict) else {}
        blockers = [
            self._nota_credito_blocker_to_dict(code)
            for code in self._response_items(job.get("blockerCodes"))
        ]
        status = self._clean(job.get("status")).lower()
        already = any(b["code"] == "ALREADY_CANCELLED" for b in blockers)
        return {
            "tlqvCode": self._clean(job.get("tlqvCode")),
            # state es donde esta el job en la cola; status es que paso con la
            # nota. Un job puede estar completed y no haber emitido nada.
            "state": self._clean(job.get("state")).lower(),
            "status": status or "pending",
            "created": bool(job.get("created")),
            "alreadyCancelled": already,
            "skipReason": "already_cancelled" if already else ("dry_run" if status == "skipped" else ""),
            "numeroDocumento": self._clean(job.get("notaCreditoNumeroDocumento")),
            "blockers": blockers,
        }

    @api.model
    def get_nota_credito_batches(self, limit=20):
        """Ultimas corridas segun Invoice API, para la pantalla de inicio."""
        self._check_access()
        limit = min(max(self._as_int(limit, 20), 1), 100)
        response = self._request_json(
            "GET",
            self._join_url(
                self._invoice_base_url(),
                "/internal/tlqv-invoice/facturas/bulk/nota-credito",
            ),
            params={"limit": limit},
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo devolver las corridas: %s")
                % (message or _("sin detalle"))
            )
        return {
            "total": self._as_int(payload.get("total"), 0),
            "batches": [
                {
                    "batchId": self._clean(item.get("batchId")),
                    "requestedAt": self._clean(item.get("requestedAt")),
                    "dryRun": bool(item.get("dryRun")),
                    "total": self._as_int(item.get("total"), 0),
                    "created": self._as_int(item.get("created"), 0),
                    "skipped": self._as_int(item.get("skipped"), 0),
                    "blocked": self._as_int(item.get("blocked"), 0),
                    "failed": self._as_int(item.get("failed"), 0),
                    "pending": self._as_int(item.get("pending"), 0),
                }
                for item in self._response_items(payload.get("batches"))
            ],
        }

    @api.model
    def get_nota_credito_issues(self, filters=None):
        """Las que no se pudieron emitir. Los issues si son permanentes."""
        self._check_access()
        filters = filters if isinstance(filters, dict) else {}
        params = {"limit": min(max(self._as_int(filters.get("limit"), 50), 1), 500)}
        status = self._clean(filters.get("status")).lower() or "open"
        if status not in self.INVOICE_ISSUE_STATUSES:
            raise UserError(_("Estado de issue no válido: %s") % status)
        params["status"] = status

        response = self._request_json(
            "GET",
            self._join_url(self._invoice_base_url(), "/internal/tlqv-invoice/issues"),
            params=params,
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo devolver los issues: %s")
                % (message or _("sin detalle"))
            )
        items = []
        for raw in self._response_items(payload.get("items")):
            if not self._is_nota_credito_issue(raw):
                continue
            items.append(self._invoice_issue_to_dict(raw))
        return {"items": items, "status": status}

    def _is_nota_credito_issue(self, raw):
        """El endpoint mezcla issues de facturacion y de notas de credito."""
        if not isinstance(raw, dict):
            return False
        metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        if self._clean(metadata.get("kind")).lower() == "nota_credito":
            return True
        return self._clean(raw.get("message")).lower().startswith("nota de credito")

    @api.model
    def get_nota_credito_comprobantes(self, filters=None):
        """Las emitidas de verdad, desde Madre. Es la fuente fiscal."""
        self._check_access()
        filters = dict(filters or {})
        filters["documentKind"] = "CREDIT_NOTE"
        return self.get_xubio_comprobantes(filters)

    # ------------------------------------------------------------------
    # Seguimiento de la cola de Invoice API
    # ------------------------------------------------------------------

    @api.model
    def get_invoice_batches(self, limit=20):
        """Lotes encolados por el panel, con el ultimo snapshot conocido."""
        self._check_access()
        limit = min(max(self._as_int(limit, 20), 1), 100)
        domain = []
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            domain.append(("user_id", "=", self.env.user.id))
        batches = (
            self.env["lqa.accounting.invoice.batch"]
            .sudo()
            .search(domain, limit=limit)
        )
        return [self._invoice_batch_to_dict(batch) for batch in batches]

    @api.model
    def get_invoice_batch_status(self, batch_id):
        """Consulta el estado vivo de un lote y refresca el snapshot local."""
        self._check_access()
        batch_id = self._clean(batch_id)
        if not batch_id:
            raise UserError(_("Falta el Batch ID a consultar."))

        response = self._request_json(
            "GET",
            self._join_url(
                self._invoice_base_url(),
                "/internal/tlqv-invoice/facturas/bulk/%s" % quote(batch_id, safe=""),
            ),
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo devolver el estado del lote: %s")
                % (message or _("sin detalle"))
            )

        counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
        results = payload.get("results") if isinstance(payload.get("results"), dict) else {}
        found = bool(payload.get("found"))
        jobs = [
            self._invoice_batch_job_to_dict(job)
            for job in self._response_items(payload.get("jobs"))
        ]

        record = (
            self.env["lqa.accounting.invoice.batch"]
            .sudo()
            .search([("batch_id", "=", batch_id)], limit=1)
        )
        if record:
            record.write(
                {
                    "state": self._invoice_batch_state(found, counts, payload),
                    "queue_name": self._clean(payload.get("queueName"))
                    or record.queue_name,
                    "counts_snapshot": self._json_dumps(counts),
                    "results_snapshot": self._json_dumps(results),
                    "last_checked_at": fields.Datetime.now(),
                }
            )

        return {
            "batchId": self._clean(payload.get("batchId")) or batch_id,
            "queueName": self._clean(payload.get("queueName")),
            "found": found,
            "state": self._invoice_batch_state(found, counts, payload),
            "totalJobs": self._as_int(payload.get("totalJobs"), 0),
            "counts": {
                key: self._as_int(counts.get(key), 0)
                for key in ("completed", "failed", "active", "waiting", "delayed", "paused")
            },
            "results": {
                key: self._as_int(results.get(key), 0)
                for key in ("created", "skipped", "blocked", "failed", "pending")
            },
            "jobs": jobs,
            "batch": self._invoice_batch_to_dict(record) if record else False,
            "checkedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }

    # ------------------------------------------------------------------
    # Comprobantes que no se pudieron facturar
    # ------------------------------------------------------------------

    @api.model
    def get_invoice_issues(self, filters=None):
        """Snapshot central de TLQVs bloqueados guardados en Madre."""
        self._check_access()
        filters = filters if isinstance(filters, dict) else {}
        params = {}

        reason = self._clean(filters.get("reason")).upper()
        if reason:
            if reason not in self.INVOICE_ISSUE_REASONS:
                raise UserError(_("Motivo de bloqueo no válido: %s") % reason)
            params["reason"] = reason

        status = self._clean(filters.get("status")).lower()
        if status:
            if status not in self.INVOICE_ISSUE_STATUSES:
                raise UserError(_("Estado de issue no válido: %s") % status)
            params["status"] = status

        limit = min(max(self._as_int(filters.get("limit"), 100), 1), 500)
        params["limit"] = limit

        response = self._request_json(
            "GET",
            self._join_url(self._invoice_base_url(), "/internal/tlqv-invoice/issues"),
            params=params,
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo devolver los comprobantes bloqueados: %s")
                % (message or _("sin detalle"))
            )

        items = [
            self._invoice_issue_to_dict(item)
            for item in self._response_items(payload.get("items"))
        ]
        by_reason = {}
        for item in items:
            key = item["reason"] or "-"
            by_reason[key] = by_reason.get(key, 0) + 1
        return {
            "items": items,
            "total": len(items),
            "limit": limit,
            "truncated": len(items) >= limit,
            "byReason": [
                {"reason": key, "count": value}
                for key, value in sorted(
                    by_reason.items(), key=lambda pair: (-pair[1], pair[0])
                )
            ],
            "filters": {"reason": reason, "status": status, "limit": limit},
            "checkedAt": fields.Datetime.to_string(fields.Datetime.now()),
        }

    @api.model
    def get_invoice_issue_reasons(self):
        self._check_access()
        return {
            "reasons": list(self.INVOICE_ISSUE_REASONS),
            "statuses": list(self.INVOICE_ISSUE_STATUSES),
        }

    @api.model
    def get_invoice_issues_by_tlqv(self, tlqv_code):
        """Detalle de todos los issues asociados a un TLQV puntual."""
        self._check_access()
        tlqv_code = self._normalize_tlqv(tlqv_code)
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))

        response = self._request_json(
            "GET",
            self._join_url(
                self._invoice_base_url(),
                "/internal/tlqv-invoice/issues/%s" % quote(tlqv_code, safe=""),
            ),
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo devolver los issues de %s: %s")
                % (tlqv_code, message or _("sin detalle"))
            )
        return {
            "tlqvCode": tlqv_code,
            "items": [
                self._invoice_issue_to_dict(item)
                for item in self._response_items(payload.get("items"))
            ],
        }

    # ------------------------------------------------------------------
    # Helpers de seguimiento
    # ------------------------------------------------------------------

    def _store_invoice_batch(self, payload, body, bull_dashboard_url):
        batch_id = self._clean(payload.get("batchId"))
        if not batch_id:
            return False
        model = self.env["lqa.accounting.invoice.batch"].sudo()
        existing = model.search([("batch_id", "=", batch_id)], limit=1)
        values = {
            "batch_id": batch_id,
            "queue_name": self._clean(payload.get("queueName")),
            "dry_run": bool(body.get("dryRun")),
            "issue_date": body.get("issueDate") or False,
            "total_requested": self._as_int(payload.get("totalRequested"), 0),
            "total_unique": self._as_int(payload.get("totalUnique"), 0),
            "total_duplicated": self._as_int(payload.get("totalDuplicated"), 0),
            "total_queued": self._as_int(payload.get("totalQueued"), 0),
            "bull_dashboard_url": bull_dashboard_url,
            "state": "queued",
        }
        if existing:
            existing.write(values)
            return existing
        values["user_id"] = self.env.user.id
        return model.create(values)

    def _invoice_batch_state(self, found, counts, payload):
        if not found:
            return "expired"
        pending = sum(
            self._as_int(counts.get(key), 0)
            for key in ("active", "waiting", "delayed", "paused")
        )
        if pending:
            return "running"
        total_jobs = self._as_int(payload.get("totalJobs"), 0)
        finished = self._as_int(counts.get("completed"), 0) + self._as_int(
            counts.get("failed"), 0
        )
        if total_jobs and finished >= total_jobs:
            return "done"
        return "running"

    def _invoice_batch_to_dict(self, batch):
        if not batch:
            return False
        return {
            "id": batch.id,
            "batchId": batch.batch_id,
            "queueName": batch.queue_name or "",
            "state": batch.state,
            "dryRun": batch.dry_run,
            "issueDate": fields.Date.to_string(batch.issue_date)
            if batch.issue_date
            else "",
            "totalRequested": batch.total_requested,
            "totalUnique": batch.total_unique,
            "totalDuplicated": batch.total_duplicated,
            "totalQueued": batch.total_queued,
            "bullDashboardUrl": batch.bull_dashboard_url or "",
            "counts": self._loads(batch.counts_snapshot),
            "results": self._loads(batch.results_snapshot),
            "user": batch.user_id.name,
            "createdAt": fields.Datetime.to_string(batch.create_date),
            "lastCheckedAt": fields.Datetime.to_string(batch.last_checked_at)
            if batch.last_checked_at
            else "",
        }

    def _invoice_batch_job_to_dict(self, job):
        job = job if isinstance(job, dict) else {}
        transaccion_id = job.get("transaccionId")
        return {
            "jobId": self._clean(job.get("jobId")),
            "tlqvCode": self._clean(job.get("tlqvCode")),
            "state": self._clean(job.get("state")),
            "status": self._clean(job.get("status")),
            "attemptsMade": self._as_int(job.get("attemptsMade"), 0),
            "created": bool(job.get("created")),
            "skipped": bool(job.get("skipped")),
            "transaccionId": self._as_int(transaccion_id, 0) if transaccion_id else 0,
            "numeroDocumento": self._clean(job.get("numeroDocumento")),
            "message": self._clean(
                job.get("message")
                or job.get("failedReason")
                or job.get("reason")
                or self._first_blocker_message(job.get("blockers"))
            ),
            "reason": self._clean(
                job.get("reason")
                or self._first_blocker_code(job.get("blockers"))
                # El estado del lote trae solo los codigos.
                or next(iter(self._response_items(job.get("blockerCodes"))), "")
            ),
        }

    def _invoice_issue_to_dict(self, item):
        item = item if isinstance(item, dict) else {}
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        return {
            "id": item.get("id") or 0,
            "tlqvCode": self._clean(item.get("tlqvCode")),
            "reason": self._clean(item.get("reason")).upper(),
            "status": self._clean(item.get("status")).lower() or "open",
            "source": self._clean(item.get("source") or metadata.get("source")),
            "message": self._clean(item.get("message")),
            "occurrences": self._as_int(item.get("occurrences"), 0),
            "firstSeenAt": self._clean(item.get("firstSeenAt")),
            "lastSeenAt": self._clean(item.get("lastSeenAt")),
        }

    def _first_blocker_code(self, blockers):
        for blocker in self._response_items(blockers):
            if isinstance(blocker, dict) and blocker.get("code"):
                return blocker.get("code")
        return ""

    def _first_blocker_message(self, blockers):
        for blocker in self._response_items(blockers):
            if isinstance(blocker, dict) and blocker.get("message"):
                return blocker.get("message")
        return ""

    @staticmethod
    def _loads(value):
        if not value:
            return {}
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    # ------------------------------------------------------------------
    # Licuadoras: factura de una venta con entrega en el dia, tomando importe y
    # comprador de su orden de Mercado Libre.
    # ------------------------------------------------------------------

    LICUADORA_PATH = "/internal/tlqv-invoice/facturas/create-from-meli-order"
    LICUADORA_TIMEOUT = 120
    LICUADORA_MODE = "meli_order"
    # Una emision "Procesando" mas vieja que esto se trata como resultado
    # desconocido: el worker pudo morir despues de que Xubio emitiera.
    LICUADORA_STALE_MINUTES = 5
    LICUADORA_BLOCKER_KINDS = {
        "billed": {"ALREADY_BILLED"},
        "temporary": {
            "MELI_ORDER_LOOKUP_FAILED",
            "ORDER_DETAILS_LOOKUP_FAILED",
            "COSTOS_OPERACIONES_LOOKUP_FAILED",
            "FISCAL_INFO_UNAVAILABLE",
            "BILLING_VALIDATION_UNAVAILABLE",
            "XUBIO_EXISTING_CLIENT_LOOKUP_FAILED",
        },
        "fix": {
            "INVOICE_TOTAL_SALE_PRICE_MISMATCH",
            "COSTOS_OPERACIONES_NOT_FOUND",
            "COSTOS_OPERACIONES_SALE_PRICE_MISSING",
            "ORDER_DETAILS_NOT_FOUND",
            "MELI_ORDER_NOT_LINKED",
            "MELI_ORDER_NOT_FOUND",
            "MELI_BILLING_INFO_MISSING",
            "INVALID_FISCAL_DOCUMENT",
            "INVALID_INVOICE_ISSUE_DATE",
            "XUBIO_INVOICE_DATE_SEQUENCE_ERROR",
            "XUBIO_INVOICE_CREATION_FAILED",
            "MISSING_FISCAL_RAZON_SOCIAL",
            "MISSING_FISCAL_CONDICION_IMPOSITIVA",
            "XUBIO_EXISTING_CLIENT_NOT_FOUND",
        },
        "cancelled": {
            "MELI_ORDER_CANCELLED",
            "MELI_ORDER_CURRENCY_NOT_SUPPORTED",
            "MELI_ORDER_TOTAL_INVALID",
        },
        "unknown_outcome": {"XUBIO_INVOICE_OUTCOME_UNKNOWN"},
    }

    def _argentina_today(self):
        return datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()

    def _licuadora_emissions(self, tlqv_code):
        return (
            self.env["lqa.accounting.invoice.creation.job"]
            .sudo()
            .search(
                [
                    ("tlqv_code", "=", tlqv_code),
                    ("stop_after", "=", self.LICUADORA_MODE),
                    ("dry_run", "=", False),
                ]
            )
        )

    def _licuadora_emission_status(self, tlqv_code):
        """Lo que ya paso al emitir esta venta: emitida, desconocido o nada."""
        stale_before = fields.Datetime.now() - timedelta(minutes=self.LICUADORA_STALE_MINUTES)
        unknown = False
        for job in self._licuadora_emissions(tlqv_code):
            payload = self._loads(job.response_payload)
            created = (payload.get("createdInvoice") or {}).get("invoice") or {}
            if job.state == "done" and created:
                return {
                    "emitted": True,
                    "numero": self._clean(created.get("numeroDocumento")),
                    "jobId": job.id,
                    "at": fields.Datetime.to_string(job.finished_at or job.create_date),
                    "user": job.user_id.name,
                }
            if job.response_status == "outcome_unknown" or (
                job.state == "processing" and job.create_date < stale_before
            ):
                unknown = {
                    "jobId": job.id,
                    "at": fields.Datetime.to_string(job.create_date),
                    "user": job.user_id.name,
                }
        return {"emitted": False, "unknown": unknown}

    @api.model
    def get_licuadora_status(self, tlqv_code):
        self._check_access()
        tlqv_code = self._normalize_tlqv(tlqv_code)
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))
        return {"tlqvCode": tlqv_code, **self._licuadora_emission_status(tlqv_code)}

    @api.model
    def licuadora_invoice(self, tlqv_code, dry_run=True, verified_in_xubio=False):
        """Vista previa (dry_run) o emision de la factura de una licuadora."""
        self._check_access()
        tlqv_code = self._normalize_tlqv(tlqv_code)
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))
        dry_run = dry_run is not False
        issue_date = self._argentina_today()

        if not dry_run:
            status = self._licuadora_emission_status(tlqv_code)
            if status["emitted"]:
                raise UserError(
                    _("%(tlqv)s ya se emitió desde el panel (%(numero)s). No se vuelve a emitir.")
                    % {"tlqv": tlqv_code, "numero": status["numero"] or _("sin número")}
                )
            if status["unknown"] and not verified_in_xubio:
                raise UserError(
                    _(
                        "Hay una emisión anterior de %s sin resultado conocido. Buscá la "
                        "factura en Xubio antes de volver a emitir."
                    )
                    % tlqv_code
                )

        job = self.env["lqa.accounting.invoice.creation.job"].sudo().create(
            {
                "name": _("Licuadora %s") % tlqv_code,
                "user_id": self.env.user.id,
                "state": "processing",
                "tlqv_code": tlqv_code,
                "issue_date": issue_date,
                "dry_run": dry_run,
                "stop_after": self.LICUADORA_MODE,
                "note": _("Verificada en Xubio antes de reemitir") if verified_in_xubio else False,
                "started_at": fields.Datetime.now(),
            }
        )
        # La emision puede tardar hasta 2 minutos: el registro queda guardado
        # antes, asi una caida en el medio se ve como "resultado desconocido".
        self.env.cr.commit()

        body = {"tlqvCode": tlqv_code, "dryRun": dry_run, "issueDate": fields.Date.to_string(issue_date)}
        try:
            response = requests.post(
                self._join_url(self._invoice_base_url(), self.LICUADORA_PATH),
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    **self._invoice_headers(),
                },
                json=body,
                timeout=http_timeout(self.LICUADORA_TIMEOUT),
            )
        except requests.RequestException as error:
            log_http_failure("POST", self.LICUADORA_PATH, error=error)
            message = describe_request_exception(error, self.LICUADORA_PATH, timeout=self.LICUADORA_TIMEOUT)
            job.write(
                {
                    "state": "failed",
                    "response_status": "error" if dry_run else "outcome_unknown",
                    "message": message,
                    "response_payload": self._json_dumps({"error": message, "request": body}),
                    "finished_at": fields.Datetime.now(),
                }
            )
            return self._licuadora_result(job, {}, connection_error=message)

        try:
            payload = response.json() if response.text else {}
        except ValueError:
            payload = {"raw": response.text[:2000]}
        payload = payload if isinstance(payload, dict) else {"raw": payload}
        status = self._clean(payload.get("status")).lower()
        blockers = [item for item in self._response_items(payload.get("blockers")) if isinstance(item, dict)]
        unknown = any(item.get("code") == "XUBIO_INVOICE_OUTCOME_UNKNOWN" for item in blockers)
        success = 200 <= response.status_code < 300 and status == "completed"
        message = ""
        if blockers:
            message = self._clean(blockers[0].get("message") or blockers[0].get("code"))
        elif not success:
            message = self._clean(payload.get("message") or payload.get("error")) or _(
                "Invoice API respondió %s."
            ) % response.status_code
        job.write(
            {
                "state": "done" if success else "failed",
                "http_status": response.status_code,
                "response_status": "outcome_unknown" if unknown else status,
                "message": message,
                "response_payload": self._json_dumps(payload),
                "finished_at": fields.Datetime.now(),
                **self._invoice_payload_summary(payload),
            }
        )
        return self._licuadora_result(job, payload)

    def _licuadora_result(self, job, payload, connection_error=""):
        payload = payload if isinstance(payload, dict) else {}
        build = payload.get("invoiceBuild") if isinstance(payload.get("invoiceBuild"), dict) else {}
        invoice = build.get("invoice") if isinstance(build.get("invoice"), dict) else {}
        items = [item for item in self._response_items(invoice.get("items")) if isinstance(item, dict)]
        cliente_flow = payload.get("clienteFlow") if isinstance(payload.get("clienteFlow"), dict) else {}
        fiscal = cliente_flow.get("fiscalInfo") or {}
        created = ((payload.get("createdInvoice") or {}).get("invoice")) or {}
        letter = self._clean((build.get("invoiceLetter") or {}).get("letter") or invoice.get("letter")).upper()
        total = self._as_float(build.get("totalAmount"))
        sent = self._as_float(build.get("amountSentToXubio"))
        blockers = []
        for item in self._response_items(payload.get("blockers")):
            if not isinstance(item, dict):
                continue
            code = self._clean(item.get("code")).upper()
            kind = next(
                (name for name, codes in self.LICUADORA_BLOCKER_KINDS.items() if code in codes),
                "other",
            )
            blockers.append(
                {
                    "code": code,
                    "kind": kind,
                    "step": self._clean(item.get("step")),
                    "message": self._clean(item.get("message")),
                }
            )
        if connection_error:
            state = "connection_error" if job.dry_run else "unknown"
        elif blockers and any(blocker["kind"] == "unknown_outcome" for blocker in blockers):
            state = "unknown"
        elif blockers or job.state == "failed":
            state = "blocked"
        elif created:
            state = "emitted"
        else:
            state = "preview"
        return {
            "jobId": job.id,
            "tlqvCode": job.tlqv_code,
            "dryRun": bool(job.dry_run),
            "state": state,
            "issueDate": fields.Date.to_string(job.issue_date) if job.issue_date else "",
            "message": connection_error or job.message or "",
            "httpStatus": job.http_status,
            "blockers": blockers,
            "amountCheck": payload.get("amountCheck") if isinstance(payload.get("amountCheck"), dict) else None,
            "invoice": {
                "cliente": self._clean(fiscal.get("razonSocial")),
                # created = se dio de alta recien en Xubio; already_exists = ya estaba.
                "clienteNuevo": self._clean(cliente_flow.get("status")) == "created",
                "documento": self._clean(fiscal.get("documentoNro")),
                "condicion": self._clean(fiscal.get("condicionImpositiva")),
                "letra": letter,
                "total": total,
                # Factura A: neto e IVA por separado; B: solo el total.
                "neto": sent if letter == "A" else None,
                "iva": (total - sent) if letter == "A" and total is not None and sent is not None else None,
                "fecha": self._clean(invoice.get("issueDate")),
                "items": [
                    {"description": self._clean(item.get("description")), "unitPrice": item.get("unitPrice")}
                    for item in items
                ],
                "meliOrderIds": [self._clean(order) for order in self._response_items(build.get("meliOrderIds"))]
                if isinstance(build.get("meliOrderIds"), list)
                else [],
            }
            if build
            else None,
            "created": {
                "numero": self._clean(created.get("numeroDocumento")),
                "transaccionId": created.get("transaccionId"),
                "cae": created.get("cae"),
            }
            if created
            else None,
        }

    @api.model
    def get_licuadora_jobs(self, limit=30):
        self._check_access()
        limit = min(max(self._as_int(limit, 30), 1), 100)
        domain = [("stop_after", "=", self.LICUADORA_MODE)]
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            domain.append(("user_id", "=", self.env.user.id))
        jobs = self.env["lqa.accounting.invoice.creation.job"].sudo().search(domain, limit=limit)
        return [
            {
                **self._licuadora_result(job, self._loads(job.response_payload)),
                "user": job.user_id.name,
                "createdAt": fields.Datetime.to_string(job.create_date),
                "processing": job.state == "processing",
            }
            for job in jobs
        ]

    # ------------------------------------------------------------------
    # Entrega en el dia en lote: Invoice API encola cada venta y hace, de a
    # una, factura + CAE + envio a Mercado Libre. El panel manda la lista,
    # guarda el batchId y consulta el avance.
    # ------------------------------------------------------------------

    LICUADORA_BULK_PATH = "/internal/tlqv-invoice/facturas/bulk/entrega-en-el-dia"
    LICUADORA_BATCH_MAX = 200
    BARE_TLQV_PATTERN = re.compile(r"^\s*(\d{3,})\s*$")

    def _parse_licuadora_codes(self, text):
        codes = []
        ignored = []
        lines = text if isinstance(text, list) else str(text or "").splitlines()
        for raw in lines:
            line = str(raw or "").strip()
            if not line:
                continue
            found = [f"TLQV-{number}" for number in self.TLQV_PATTERN.findall(line)]
            if not found:
                bare = self.BARE_TLQV_PATTERN.match(line)
                if bare:
                    found = [f"TLQV-{bare.group(1)}"]
            if found:
                codes.extend(found)
            else:
                ignored.append(line[:60])
        return list(dict.fromkeys(codes)), ignored

    def _get_licuadora_batch(self, batch_id):
        batch = self.env["lqa.accounting.licuadora.batch"].sudo().browse(
            self._as_int(batch_id, 0)
        ).exists()
        if not batch:
            raise UserError(_("El lote no existe."))
        if (
            not self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
            and batch.user_id != self.env.user
        ):
            raise AccessError(_("No tenés acceso a este lote."))
        return batch

    @api.model
    def start_licuadora_batch(self, text, dry_run=True, source_batch_id=False):
        """Encola en Invoice API. dry_run=True es la prueba: no emite, no pide
        CAE ni envia nada (solo puede dar de alta al cliente en Xubio)."""
        self._check_access()
        dry_run = dry_run is not False
        codes, ignored = self._parse_licuadora_codes(text)
        if not codes:
            raise UserError(_("No encontré ningún TLQV. Pegá uno por línea, por ejemplo TLQV-23500."))
        if len(codes) > self.LICUADORA_BATCH_MAX:
            raise UserError(
                _("Podés mandar hasta %(max)s ventas por lote y pegaste %(count)s.")
                % {"max": self.LICUADORA_BATCH_MAX, "count": len(codes)}
            )
        # Un lote a la vez por persona: se procesan de a una entre todos los
        # lotes, asi que dos lotes no aceleran nada y confunden.
        active = self.env["lqa.accounting.licuadora.batch"].sudo().search(
            [("user_id", "=", self.env.user.id), ("state", "=", "running")]
        )
        for batch in active:
            self._refresh_licuadora_batch(batch)
        if active.filtered(lambda batch: batch.state == "running"):
            raise UserError(_("Ya tenés un lote en curso. Esperá a que termine para mandar otro."))

        issue_date = self._argentina_today()
        body = {
            "tlqvCodes": codes,
            "dryRun": dry_run,
            "issueDate": fields.Date.to_string(issue_date),
        }
        response = self._request_json(
            "POST",
            self._join_url(self._invoice_base_url(), self.LICUADORA_BULK_PATH),
            payload=body,
            headers=self._invoice_headers(),
            timeout=60,
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if response["status_code"] == 503:
            raise UserError(_("La cola de Invoice API no está disponible. No se encoló nada: probá de nuevo en un rato."))
        batch_id = self._clean(payload.get("batchId"))
        if not response["ok"] or not batch_id:
            message = self._clean(payload.get("message") or payload.get("error") or response.get("text"))
            raise UserError(
                _("Invoice API no pudo encolar el lote (%(code)s): %(message)s")
                % {"code": response["status_code"], "message": message or _("sin detalle")}
            )
        source = False
        if source_batch_id:
            source = self._get_licuadora_batch(source_batch_id).id
        batch = self.env["lqa.accounting.licuadora.batch"].sudo().create(
            {
                "batch_id": batch_id,
                "user_id": self.env.user.id,
                "dry_run": bool(payload.get("dryRun", dry_run)),
                "issue_date": issue_date,
                "source_batch_id": source,
                "total_requested": self._as_int(payload.get("totalRequested"), len(codes)),
                "total_queued": self._as_int(payload.get("totalQueued"), len(codes)),
                "total_duplicated": self._as_int(payload.get("totalDuplicated"), 0),
                "tlqv_codes_json": self._json_dumps(payload.get("tlqvCodes") or codes),
            }
        )
        data = self._licuadora_batch_to_dict(batch)
        data["ignored"] = ignored[:20]
        data["ignoredCount"] = len(ignored)
        return data

    def _refresh_licuadora_batch(self, batch):
        response = self._request_json(
            "GET",
            self._join_url(
                self._invoice_base_url(),
                f"{self.LICUADORA_BULK_PATH}/{quote(batch.batch_id, safe='')}",
            ),
            headers=self._invoice_headers(),
            timeout=30,
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        if not response["ok"]:
            message = self._clean(payload.get("message") or payload.get("error") or response.get("text"))
            raise UserError(
                _("Invoice API no devolvió el avance del lote (%(code)s): %(message)s")
                % {"code": response["status_code"], "message": message or _("sin detalle")}
            )
        if payload.get("found") is False:
            # Invoice API borra los lotes viejos: queda la ultima foto guardada.
            batch.write({"state": "not_found", "last_checked_at": fields.Datetime.now()})
            return batch
        results = payload.get("results") if isinstance(payload.get("results"), dict) else {}
        jobs = [job for job in self._response_items(payload.get("jobs")) if isinstance(job, dict)]
        pending = self._as_int(results.get("pending"), 0)
        batch.write(
            {
                "state": "done" if pending == 0 and jobs else "running",
                "results_snapshot": self._json_dumps(results),
                "jobs_snapshot": self._json_dumps(jobs),
                "last_checked_at": fields.Datetime.now(),
            }
        )
        return batch

    @api.model
    def get_licuadora_batch(self, batch_id, refresh=True):
        self._check_access()
        batch = self._get_licuadora_batch(batch_id)
        if refresh and batch.state == "running":
            self._refresh_licuadora_batch(batch)
        return self._licuadora_batch_to_dict(batch)

    @api.model
    def get_licuadora_batches(self, limit=10):
        self._check_access()
        domain = []
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            domain.append(("user_id", "=", self.env.user.id))
        batches = self.env["lqa.accounting.licuadora.batch"].sudo().search(
            domain, limit=min(max(self._as_int(limit, 10), 1), 50)
        )
        return [self._licuadora_batch_to_dict(batch, with_jobs=False) for batch in batches]

    def _licuadora_batch_to_dict(self, batch, with_jobs=True):
        results = self._loads(batch.results_snapshot)
        try:
            jobs = json.loads(batch.jobs_snapshot or "[]")
        except (TypeError, ValueError):
            jobs = []
        try:
            codes = json.loads(batch.tlqv_codes_json or "[]")
        except (TypeError, ValueError):
            codes = []
        total = batch.total_queued or len(codes)
        pending = self._as_int(results.get("pending"), total) if results else total
        data = {
            "id": batch.id,
            "batchId": batch.batch_id,
            "dryRun": batch.dry_run,
            "state": batch.state,
            "issueDate": fields.Date.to_string(batch.issue_date) if batch.issue_date else "",
            "user": batch.user_id.name,
            "createdAt": fields.Datetime.to_string(batch.create_date),
            "lastCheckedAt": fields.Datetime.to_string(batch.last_checked_at) if batch.last_checked_at else "",
            "sourceId": batch.source_batch_id.id or False,
            "total": total,
            "duplicated": batch.total_duplicated,
            "pending": pending,
            "results": results,
        }
        if with_jobs:
            # Las que todavia no aparecen en el avance se muestran "En espera".
            seen = {job.get("tlqvCode") for job in jobs}
            data["jobs"] = jobs + [
                {"tlqvCode": code, "state": "waiting"} for code in codes if code not in seen
            ]
        return data

    # ------------------------------------------------------------------
    # Dashboard de Administracion
    # ------------------------------------------------------------------

    DASHBOARD_TIMEOUT = 10

    @api.model
    def get_admin_dashboard_local(self):
        """Lo que el panel guarda: facturas ejecutadas desde aca y lotes."""
        self._check_access()
        is_admin = self.env.user.has_group("lqa_admin_panel.group_lqa_admin")
        own = [] if is_admin else [("user_id", "=", self.env.user.id)]
        since = fields.Datetime.now() - timedelta(days=30)
        job_model = self.env["lqa.accounting.invoice.creation.job"].sudo()
        recent_domain = own + [("create_date", ">=", since)]

        def count(extra):
            return job_model.search_count(recent_domain + extra)

        invoice_batches = self.env["lqa.accounting.invoice.batch"].sudo().search(own, limit=5)
        nc_batches = self.env["lqa.accounting.nota.credito.batch"].sudo().search(own, limit=5)
        return {
            "jobs30d": {
                "created": count([("dry_run", "=", False), ("state", "=", "done")]),
                "createFailed": count([("dry_run", "=", False), ("state", "=", "failed")]),
                "simulated": count([("dry_run", "=", True), ("state", "=", "done")]),
                "simulateFailed": count([("dry_run", "=", True), ("state", "=", "failed")]),
            },
            "recentJobs": [
                self._invoice_job_to_dict(job) for job in job_model.search(own, limit=8)
            ],
            "invoiceBatches": [self._invoice_batch_to_dict(batch) for batch in invoice_batches],
            "ncBatches": [self._nota_credito_batch_to_dict(batch) for batch in nc_batches],
            "activeBatches": self.env["lqa.accounting.invoice.batch"].sudo().search_count(
                own + [("state", "in", ["queued", "running"])]
            )
            + self.env["lqa.accounting.nota.credito.batch"].sudo().search_count(
                own + [("state", "in", ["queued", "running"])]
            ),
        }

    @api.model
    def get_admin_dashboard_remote(self):
        """Lo que vive en Madre e Invoice API. Cada bloque falla por separado."""
        self._check_access()
        today = fields.Date.context_today(self)
        month_start = today.replace(day=1)
        data = {
            "today": fields.Date.to_string(today),
            "monthStart": fields.Date.to_string(month_start),
            "errors": {},
        }

        def comprobantes(kind, desde, limit=1):
            response = self._request_json(
                "GET",
                self._join_url(self._madre_base_url(), "/api/internal/xubio/comprobantes"),
                params={
                    "limit": limit,
                    "offset": 0,
                    "documentKind": kind,
                    "fechaDesde": fields.Date.to_string(desde),
                    "fechaHasta": fields.Date.to_string(today),
                },
                headers=self._madre_headers(),
                timeout=self.DASHBOARD_TIMEOUT,
            )
            if not response["ok"]:
                raise UserError(_("Madre respondió %s") % response["status_code"])
            payload = response["payload"] if isinstance(response["payload"], dict) else {}
            items = self._response_items(payload)
            total = self._as_int(
                payload.get("total") or payload.get("count") or payload.get("totalCount"),
                len(items),
            )
            return total, items

        try:
            today_total, today_items = comprobantes("INVOICE", today, limit=200)
            month_total, _items = comprobantes("INVOICE", month_start)
            nc_month, _items = comprobantes("CREDIT_NOTE", month_start)
            data["comprobantes"] = {
                "invoicesToday": today_total,
                # El importe de hoy se suma de las facturas devueltas: alcanza
                # mientras sean menos de 200 en el dia.
                "invoicedToday": sum(
                    self._as_float(item.get("importeTotal")) or 0 for item in today_items
                ),
                "invoicedTodayPartial": today_total > len(today_items),
                "invoicesMonth": month_total,
                "creditNotesMonth": nc_month,
            }
        except UserError as error:
            data["errors"]["comprobantes"] = str(error)

        try:
            issues = self.get_invoice_issues({"status": "open", "limit": 500})
            data["issues"] = {
                "total": issues["total"],
                "truncated": issues["truncated"],
                "byReason": issues["byReason"][:8],
            }
        except UserError as error:
            data["errors"]["issues"] = str(error)
        return data

    @api.model
    def check_tlqv_before_invoice(self, tlqv_code):
        """Antes de facturar: si ya tiene comprobantes y si esta bloqueado."""
        self._check_access()
        tlqv_code = self._normalize_tlqv(tlqv_code)
        if not tlqv_code:
            raise UserError(_("Ingresá un código TLQV válido."))
        result = {"tlqvCode": tlqv_code, "comprobantes": [], "issues": [], "errors": {}}
        try:
            found = self.get_xubio_comprobantes({"tlqvCode": tlqv_code, "limit": 20})
            result["comprobantes"] = [
                {
                    "documentKind": item["documentKind"],
                    "tipoNombre": item["tipoNombre"],
                    "letra": item["letraComprobante"],
                    "numero": item["numeroDocumento"],
                    "fecha": item["fechaEmision"],
                    "total": item["importeTotal"],
                    "cliente": item["clienteNombre"],
                }
                for item in found["items"]
            ]
        except UserError as error:
            result["errors"]["comprobantes"] = str(error)
        try:
            result["issues"] = [
                issue
                for issue in self.get_invoice_issues_by_tlqv(tlqv_code)["items"]
                if issue["status"] == "open"
            ]
        except UserError as error:
            result["errors"]["issues"] = str(error)
        invoices = sum(1 for item in result["comprobantes"] if item["documentKind"] == "INVOICE")
        credit_notes = sum(
            1 for item in result["comprobantes"] if item["documentKind"] == "CREDIT_NOTE"
        )
        # Una factura sin nota de credito que la anule sigue vigente.
        result["hasLiveInvoice"] = invoices > credit_notes
        return result

    @api.model
    def get_invoice_creation_jobs(self, limit=30):
        self._check_access()
        limit = min(max(self._as_int(limit, 30), 1), 200)
        # Las licuadoras tienen su propia pestaña e historial.
        domain = [("stop_after", "!=", self.LICUADORA_MODE)]
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            domain.append(("user_id", "=", self.env.user.id))
        jobs = (
            self.env["lqa.accounting.invoice.creation.job"]
            .sudo()
            .search(domain, limit=limit)
        )
        return [self._invoice_job_to_dict(job) for job in jobs]

    @api.model
    def create_tlqv_document_cdn(self, tlqv_code):
        self._check_access()
        tlqv_code = self._normalize_tlqv(tlqv_code)
        if not tlqv_code:
            raise UserError(_("El comprobante no tiene TLQV válido para generar PDF."))

        headers = self._invoice_headers()
        headers["Content-Type"] = "application/json"
        response = self._request_json(
            "POST",
            self._join_url(
                self._invoice_base_url(),
                f"/internal/tlqv-invoice/documents/{quote(tlqv_code, safe='')}/cdn",
            ),
            headers=headers,
            timeout=self._timeout(),
        )
        payload = response["payload"] if isinstance(response["payload"], dict) else {}
        cdn_url = self._clean(payload.get("cdnUrl"))
        if not response["ok"] or not cdn_url:
            message = self._clean(
                payload.get("message")
                or payload.get("error")
                or response.get("text")
                or response.get("status_code")
            )
            raise UserError(
                _("Invoice API no pudo generar el PDF de %s en CDN: %s")
                % (tlqv_code, message or _("sin detalle"))
            )
        return {
            "tlqvCode": tlqv_code,
            "filename": self._clean(payload.get("filename"))
            or f"{tlqv_code}-factura.pdf",
            "cdnUrl": cdn_url,
            "cdnKey": self._clean(payload.get("cdnKey")),
            "status": self._clean(payload.get("status")),
            "contentLength": payload.get("contentLength"),
        }

    def _create_client_from_tlqv(self, tlqv_code, endpoint_path=None):
        invoice_response = self._request_json(
            "POST",
            self._join_url(
                self._invoice_base_url(),
                endpoint_path
                or "/internal/tlqv-invoice/clientes/create-from-tlqv",
            ),
            payload={"tlqvCode": tlqv_code},
            headers=self._invoice_headers(),
            timeout=self._timeout(),
        )
        payload = invoice_response["payload"]
        payload_dict = payload if isinstance(payload, dict) else {}
        success = invoice_response["ok"] and self._is_success_payload(payload_dict)
        issues_payload = {}
        issues_count = 0
        if not success:
            issues_response = self._fetch_client_issues(tlqv_code)
            issues_payload = issues_response.get("payload") or {}
            issues_count = len(self._response_items(issues_payload))

        state = "success" if success else "issue" if issues_count else "failed"
        return {
            "tlqv_code": tlqv_code,
            "state": state,
            "http_status": invoice_response["status_code"],
            "response_status": self._clean(payload_dict.get("status")),
            "can_continue": bool(payload_dict.get("canContinue")),
            "message": self._extract_message(payload_dict, issues_payload),
            "issues_count": issues_count,
            "response_payload": self._json_dumps(payload),
            "issues_payload": self._json_dumps(issues_payload),
            "processed_at": fields.Datetime.now(),
        }

    def _normalize_client_issue(self, item):
        item = item if isinstance(item, dict) else {}
        messages = item.get("messages") if isinstance(item.get("messages"), list) else []
        return {
            "id": item.get("id"),
            "issueKey": self._clean(item.get("issueKey")),
            "tlqvCode": self._clean(item.get("tlqvCode")),
            "reason": self._clean(item.get("reason")),
            "source": self._clean(item.get("source")),
            "status": self._clean(item.get("status")),
            "severity": self._clean(item.get("severity")),
            "saleNumber": self._clean(item.get("saleNumber")),
            "buyerName": self._clean(item.get("buyerName")),
            "email": self._clean(item.get("email")),
            "documentoTipo": self._clean(item.get("documentoTipo")),
            "documentoNro": self._clean(item.get("documentoNro")),
            "documentoNroDigits": self._clean(item.get("documentoNroDigits")),
            "message": self._clean(item.get("message") or ", ".join(messages)),
            "occurrenceCount": self._as_int(item.get("occurrenceCount"), 0),
            "firstSeenAt": self._clean(item.get("firstSeenAt")),
            "lastSeenAt": self._clean(item.get("lastSeenAt")),
            "createdAt": self._clean(item.get("createdAt")),
            "updatedAt": self._clean(item.get("updatedAt")),
        }

    def _fetch_client_issues(self, tlqv_code):
        try:
            return self._request_json(
                "GET",
                self._join_url(
                    self._madre_base_url(),
                    (
                        "/api/internal/invoice/client-issues/by-tlqv-code/"
                        f"{quote(tlqv_code, safe='')}"
                    ),
                ),
                headers=self._madre_headers(),
                timeout=self._timeout(),
            )
        except UserError as error:
            return {
                "ok": False,
                "status_code": 0,
                "payload": {"error": str(error)},
                "text": str(error),
            }

    def _request_json(
        self,
        method,
        url,
        payload=None,
        params=None,
        headers=None,
        timeout=None,
    ):
        request_headers = {"Accept": "application/json"}
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        if headers:
            request_headers.update(headers)
        try:
            response = requests.request(
                method=method.upper(),
                url=url,
                headers=request_headers,
                json=payload,
                params=params,
                timeout=http_timeout(timeout or self._timeout()),
            )
        except requests.RequestException as error:
            log_http_failure(method, url, error=error)
            raise UserError(
                describe_request_exception(error, url, timeout=timeout or self._timeout())
            ) from error

        response_text = response.text or ""
        try:
            response_payload = response.json() if response_text else {}
        except ValueError:
            response_payload = {"raw": response_text}
        return {
            "ok": 200 <= response.status_code < 300,
            "status_code": response.status_code,
            "payload": response_payload,
            "text": response_text,
        }

    def _finalize_job(self, job):
        lines = job.line_ids
        success_count = len(lines.filtered(lambda line: line.state == "success"))
        issue_count = len(lines.filtered(lambda line: line.state == "issue"))
        failed_count = len(lines.filtered(lambda line: line.state == "failed"))
        if not lines or (failed_count and not success_count and not issue_count):
            state = "failed"
        elif issue_count or failed_count:
            state = "partial"
        else:
            state = "done"
        job.write(
            {
                "state": state,
                "success_count": success_count,
                "issue_count": issue_count,
                "failed_count": failed_count,
                "finished_at": fields.Datetime.now(),
            }
        )

    def _parse_tlqv_codes(self, content):
        content = (content or "").replace("\ufeff", "").strip()
        if not content:
            return []
        rows = self._csv_rows(content)
        if not rows:
            return []
        header_index = self._header_index(rows[0])
        candidates = []
        data_rows = rows[1:] if header_index is not None else rows
        for row in data_rows:
            cells = row if header_index is None else [row[header_index] if len(row) > header_index else ""]
            for cell in cells:
                code = self._normalize_tlqv(cell)
                if code:
                    candidates.append(code)
        return list(dict.fromkeys(candidates))

    def _csv_rows(self, content):
        sample = content[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(content), dialect)
        return [
            [self._clean(cell) for cell in row]
            for row in reader
            if any(self._clean(cell) for cell in row)
        ]

    def _header_index(self, row):
        for index, value in enumerate(row):
            normalized = re.sub(r"[^a-z0-9_]+", "", value.lower().strip())
            if normalized in self.HEADER_ALIASES:
                return index
        return None

    def _normalize_tlqv(self, value):
        value = self._clean(value)
        if not value:
            return ""
        match = self.TLQV_PATTERN.search(value)
        if match:
            return f"TLQV-{match.group(1)}"
        if value.isdigit():
            return f"TLQV-{value}"
        return ""

    def _is_success_payload(self, payload):
        if not isinstance(payload, dict):
            return True
        if payload.get("canContinue") is False:
            return False
        status = self._clean(payload.get("status")).lower()
        if status in {
            "invalid_fiscal_document",
            "error",
            "failed",
            "failure",
            "blocked",
        }:
            return False
        return True

    def _extract_message(self, response_payload, issues_payload):
        issue_items = self._response_items(issues_payload)
        if issue_items:
            first_issue = issue_items[0]
            if isinstance(first_issue, dict):
                return self._clean(
                    first_issue.get("message")
                    or ", ".join(first_issue.get("messages") or [])
                    or first_issue.get("reason")
                )
        if isinstance(response_payload, dict):
            return self._clean(
                response_payload.get("message")
                or response_payload.get("error")
                or response_payload.get("status")
            )
        return ""

    def _normalize_comprobante(self, item):
        item = item if isinstance(item, dict) else {}
        raw_detail = item.get("rawDetailPayload")
        raw_detail = raw_detail if isinstance(raw_detail, dict) else {}
        product_items = item.get("productItems")
        if not isinstance(product_items, list) or not product_items:
            product_items = (
                raw_detail.get("transaccionProductoItems")
                if isinstance(raw_detail.get("transaccionProductoItems"), list)
                else []
            )
        product_summary = self._product_items_summary(product_items)
        return {
            "id": item.get("id"),
            "syncRunId": item.get("syncRunId"),
            "source": self._clean(item.get("source")),
            "xubioTransactionId": item.get("xubioTransactionId"),
            "externalId": self._clean(item.get("externalId")),
            "numeroDocumento": self._clean(item.get("numeroDocumento")),
            "tipoCodigo": item.get("tipoCodigo"),
            "documentKind": self._clean(item.get("documentKind")),
            "tipoNombre": self._clean(item.get("tipoNombre")),
            "letraComprobante": self._clean(item.get("letraComprobante")),
            "descripcion": self._clean(item.get("descripcion")),
            "tlqvCode": self._clean(item.get("tlqvCode")),
            "tlqvNumber": item.get("tlqvNumber"),
            "mlOrderId": self._clean(item.get("mlOrderId")),
            "fechaVencimiento": self._clean(item.get("fechaVencimiento")),
            "clienteXubioId": item.get("clienteXubioId"),
            "clienteCodigo": self._clean(item.get("clienteCodigo")),
            "clienteNombre": self._clean(item.get("clienteNombre")),
            "fechaEmision": self._clean(item.get("fechaEmision")),
            "importeGravado": item.get("importeGravado"),
            "importeImpuestos": item.get("importeImpuestos"),
            "importeTotal": item.get("importeTotal"),
            "importeMonedaPrincipal": item.get("importeMonedaPrincipal"),
            "monedaId": item.get("monedaId"),
            "monedaCodigo": self._clean(item.get("monedaCodigo")),
            "monedaNombre": self._clean(item.get("monedaNombre")),
            "cotizacion": item.get("cotizacion"),
            "cotizacionListaPrecio": item.get("cotizacionListaPrecio"),
            "circuitoContableCodigo": self._clean(item.get("circuitoContableCodigo")),
            "circuitoContableNombre": self._clean(item.get("circuitoContableNombre")),
            "depositoCodigo": self._clean(item.get("depositoCodigo")),
            "depositoNombre": self._clean(item.get("depositoNombre")),
            "condicionPago": item.get("condicionPago"),
            "puntoVentaCodigo": self._clean(item.get("puntoVentaCodigo")),
            "puntoVentaNombre": self._clean(item.get("puntoVentaNombre")),
            "provinciaCodigo": self._clean(item.get("provinciaCodigo")),
            "provinciaNombre": self._clean(item.get("provinciaNombre")),
            "mailEstado": self._clean(item.get("mailEstado")),
            "cae": self._clean(item.get("cae")),
            "caeFechaVencimiento": self._clean(item.get("caeFechaVencimiento")),
            "fiscalmenteEmitido": bool(item.get("fiscalmenteEmitido")),
            "syncedAt": self._clean(item.get("syncedAt")),
            "createdAt": self._clean(item.get("createdAt")),
            "updatedAt": self._clean(item.get("updatedAt")),
            "productItemsCount": len(product_items),
            "productItemsSummary": product_summary,
        }

    def _selected_xubio_columns(self, columns):
        available = self._xubio_column_map()
        requested = columns if isinstance(columns, list) else []
        keys = [self._clean(key) for key in requested if self._clean(key) in available]
        if not keys:
            keys = list(self.XUBIO_DEFAULT_EXPORT_COLUMNS)
        return [(key, available[key]["label"], available[key]["width"]) for key in keys]

    def _xubio_column_map(self):
        return {
            key: {"label": label, "width": width}
            for key, label, width in self.XUBIO_EXPORT_COLUMNS
        }

    def _fetch_all_xubio_comprobantes(self, filters):
        filters = dict(filters or {})
        limit = min(max(self._as_int(filters.get("limit"), 200), 1), 200)
        offset = 0
        rows = []
        while len(rows) < self.XUBIO_MAX_EXPORT_ROWS:
            filters.update({"limit": limit, "offset": offset})
            result = self.get_xubio_comprobantes(filters)
            batch = result.get("items") or []
            rows.extend(batch)
            pagination = result.get("pagination") or {}
            if not pagination.get("has_next") or not batch:
                break
            offset = self._as_int(pagination.get("next_offset"), offset + limit)
        return rows[: self.XUBIO_MAX_EXPORT_ROWS]

    def _build_xubio_export_xlsx(self, rows, selected_columns):
        buffer = io.BytesIO()
        workbook = xlsxwriter.Workbook(
            buffer,
            {"in_memory": True, "strings_to_numbers": False, "strings_to_urls": False},
        )
        worksheet = workbook.add_worksheet("Comprobantes")
        header_format = workbook.add_format(
            {
                "bold": True,
                "font_color": "#ffffff",
                "bg_color": "#ff4f5a",
                "border": 1,
                "border_color": "#e53e4a",
                "valign": "vcenter",
            }
        )
        text_format = workbook.add_format({"valign": "top", "text_wrap": True})
        money_format = workbook.add_format(
            {"num_format": '"$" #,##0.00', "valign": "top"}
        )
        number_format = workbook.add_format({"num_format": "#,##0.00", "valign": "top"})
        integer_format = workbook.add_format({"num_format": "#,##0", "valign": "top"})
        bool_format = workbook.add_format({"valign": "top", "align": "center"})

        for column_index, (_key, label, width) in enumerate(selected_columns):
            worksheet.write(0, column_index, label, header_format)
            worksheet.set_column(column_index, column_index, width)

        for row_index, row in enumerate(rows, start=1):
            for column_index, (key, _label, _width) in enumerate(selected_columns):
                value = row.get(key)
                self._write_xlsx_cell(
                    worksheet,
                    row_index,
                    column_index,
                    key,
                    value,
                    text_format,
                    money_format,
                    number_format,
                    integer_format,
                    bool_format,
                )

        if selected_columns:
            worksheet.freeze_panes(1, 0)
            worksheet.autofilter(0, 0, max(len(rows), 1), len(selected_columns) - 1)
        workbook.close()
        buffer.seek(0)
        return buffer.read()

    def _write_xlsx_cell(
        self,
        worksheet,
        row_index,
        column_index,
        key,
        value,
        text_format,
        money_format,
        number_format,
        integer_format,
        bool_format,
    ):
        if value is None or value == "":
            worksheet.write_blank(row_index, column_index, None, text_format)
            return
        if isinstance(value, bool):
            worksheet.write(row_index, column_index, "Si" if value else "No", bool_format)
            return
        if key in {"importeGravado", "importeImpuestos", "importeTotal"}:
            numeric = self._as_float(value)
            if numeric is None:
                worksheet.write(row_index, column_index, self._clean(value), text_format)
                return
            worksheet.write_number(row_index, column_index, numeric, money_format)
            return
        if key in {"cotizacion", "tlqvNumber", "productItemsCount", "syncRunId"}:
            numeric = self._as_float(value)
            if numeric is None:
                worksheet.write(row_index, column_index, self._clean(value), text_format)
                return
            if numeric.is_integer():
                worksheet.write_number(row_index, column_index, int(numeric), integer_format)
            else:
                worksheet.write_number(row_index, column_index, numeric, number_format)
            return
        worksheet.write(row_index, column_index, self._clean(value), text_format)

    def _product_items_summary(self, product_items):
        if not isinstance(product_items, list):
            return ""
        summaries = []
        for item in product_items[:8]:
            if not isinstance(item, dict):
                continue
            product = item.get("producto") if isinstance(item.get("producto"), dict) else {}
            description = self._clean(
                item.get("descripcion")
                or product.get("nombre")
                or product.get("codigo")
            )
            quantity = item.get("cantidad")
            total = item.get("total")
            parts = [description] if description else []
            if quantity not in (None, ""):
                parts.append("x %s" % quantity)
            if total not in (None, ""):
                parts.append("$ %s" % total)
            if parts:
                summaries.append(" ".join(parts))
        if len(product_items) > 8:
            summaries.append("+ %s items mas" % (len(product_items) - 8))
        return " | ".join(summaries)

    def _job_to_dict(self, job, include_lines=False):
        data = {
            "id": job.id,
            "name": job.name,
            "state": job.state,
            "user": job.user_id.name,
            "operationType": job.operation_type,
            "sourceFilename": job.source_filename or "",
            "inputCount": job.input_count,
            "successCount": job.success_count,
            "failedCount": job.failed_count,
            "issueCount": job.issue_count,
            "errorMessage": job.error_message or "",
            "createdAt": fields.Datetime.to_string(job.create_date),
            "startedAt": fields.Datetime.to_string(job.started_at) if job.started_at else "",
            "finishedAt": fields.Datetime.to_string(job.finished_at) if job.finished_at else "",
        }
        if include_lines:
            data["lines"] = [self._line_to_dict(line) for line in job.line_ids]
        return data

    def _line_to_dict(self, line):
        return {
            "id": line.id,
            "tlqvCode": line.tlqv_code,
            "state": line.state,
            "httpStatus": line.http_status,
            "responseStatus": line.response_status or "",
            "canContinue": bool(line.can_continue),
            "message": line.message or "",
            "issuesCount": line.issues_count,
            "processedAt": fields.Datetime.to_string(line.processed_at) if line.processed_at else "",
        }

    def _invoice_payload_summary(self, payload):
        payload = payload if isinstance(payload, dict) else {}
        invoice_build = (
            payload.get("invoiceBuild")
            if isinstance(payload.get("invoiceBuild"), dict)
            else {}
        )
        invoice = (
            invoice_build.get("invoice")
            if isinstance(invoice_build.get("invoice"), dict)
            else {}
        )
        invoice_letter_payload = (
            invoice_build.get("invoiceLetter")
            if isinstance(invoice_build.get("invoiceLetter"), dict)
            else {}
        )
        invoice_letter = invoice.get("letter") or invoice_letter_payload.get("letter")
        items = invoice.get("items") if isinstance(invoice.get("items"), list) else []

        total = 0.0
        for item in items:
            if not isinstance(item, dict):
                continue
            value = (
                item.get("total")
                or item.get("importeTotal")
                or item.get("amount")
                or item.get("grossAmount")
            )
            if value is None:
                quantity = self._as_float(item.get("quantity") or item.get("cantidad") or 1) or 1.0
                unit_price = self._as_float(
                    item.get("unitPrice")
                    or item.get("price")
                    or item.get("importeUnitario")
                    or item.get("netUnitPrice")
                    or 0
                )
                value = quantity * unit_price
            total += self._as_float(value) or 0.0

        return {
            "invoice_letter": self._clean(invoice_letter),
            "invoice_total": total,
            "invoice_description": self._clean(invoice.get("description")),
            "items_count": len(items),
            "xubio_cliente_id": self._as_int(payload.get("xubioClienteId"), 0),
        }

    def _invoice_response_message(self, payload, response):
        payload = payload if isinstance(payload, dict) else {}
        steps = payload.get("steps") if isinstance(payload.get("steps"), list) else []
        failed = next(
            (
                step
                for step in steps
                if isinstance(step, dict)
                and self._clean(step.get("status")).lower() in {"failed", "error"}
            ),
            None,
        )
        if failed and failed.get("message"):
            return self._clean(failed.get("message"))
        if payload.get("message"):
            return self._clean(payload.get("message"))
        skipped = next(
            (
                step
                for step in steps
                if isinstance(step, dict)
                and self._clean(step.get("status")).lower() == "skipped"
            ),
            None,
        )
        if skipped and skipped.get("message"):
            return self._clean(skipped.get("message"))
        if payload:
            return self._clean(payload.get("status")) or _("Respuesta recibida de Invoice API.")
        return self._clean(response.get("text")) or _("Respuesta recibida de Invoice API.")

    def _invoice_job_to_dict(self, job):
        try:
            payload = json.loads(job.response_payload or "{}")
        except (TypeError, ValueError):
            payload = {}
        steps = (
            payload.get("steps")
            if isinstance(payload, dict) and isinstance(payload.get("steps"), list)
            else []
        )
        return {
            "id": job.id,
            "name": job.name,
            "state": job.state,
            "user": job.user_id.name,
            "tlqvCode": job.tlqv_code,
            "issueDate": fields.Date.to_string(job.issue_date) if job.issue_date else "",
            "dryRun": bool(job.dry_run),
            "stopAfter": job.stop_after or "",
            "note": job.note or "",
            "httpStatus": job.http_status,
            "responseStatus": job.response_status or "",
            "canContinue": bool(job.can_continue),
            "message": job.message or "",
            "invoiceLetter": job.invoice_letter or "",
            "invoiceTotal": job.invoice_total,
            "invoiceDescription": job.invoice_description or "",
            "itemsCount": job.items_count,
            "xubioClienteId": job.xubio_cliente_id,
            "payload": payload,
            "steps": steps,
            "createdAt": fields.Datetime.to_string(job.create_date),
            "startedAt": fields.Datetime.to_string(job.started_at) if job.started_at else "",
            "finishedAt": fields.Datetime.to_string(job.finished_at) if job.finished_at else "",
        }

    def _response_items(self, payload):
        if isinstance(payload, dict):
            items = payload.get("items")
            if isinstance(items, list):
                return items
            data = payload.get("data")
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return data["items"]
            if isinstance(payload.get("list"), list):
                return payload["list"]
        if isinstance(payload, list):
            return payload
        return []

    def _invoice_base_url(self):
        params = self.env["ir.config_parameter"].sudo()
        return (
            params.get_param("lqa_admin_panel.accounting_invoice_api_url", "")
            or os.environ.get("LQA_ACCOUNTING_INVOICE_API_URL")
            or self.DEFAULT_INVOICE_API_URL
        ).strip()

    def _madre_base_url(self):
        params = self.env["ir.config_parameter"].sudo()
        return (
            params.get_param("lqa_admin_panel.accounting_madre_api_url", "")
            or os.environ.get("LQA_ACCOUNTING_MADRE_API_URL")
            or self.DEFAULT_MADRE_API_URL
        ).strip()

    def _invoice_headers(self):
        key = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("lqa_admin_panel.accounting_invoice_api_key", "")
            or os.environ.get("LQA_ACCOUNTING_INVOICE_API_KEY", "")
        ).strip()
        if not key:
            raise UserError(_("Configurá la clave interna de Invoice ARCA."))
        return {"x-internal-api-key": key}

    def _madre_headers(self):
        key = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("lqa_admin_panel.accounting_madre_api_key", "")
            or os.environ.get("LQA_ACCOUNTING_MADRE_API_KEY", "")
            or os.environ.get("LQA_INTERNAL_API_KEY", "")
        ).strip()
        if not key:
            raise UserError(_("Configurá la clave interna de Madre para contabilidad."))
        return {"x-internal-api-key": key}

    def _timeout(self):
        value = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param(
                "lqa_admin_panel.accounting_timeout_seconds",
                self.DEFAULT_TIMEOUT_SECONDS,
            )
        )
        return min(max(self._as_int(value, self.DEFAULT_TIMEOUT_SECONDS), 20), 300)

    def _check_access(self):
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_commercial_user"):
            raise AccessError(_("No tenés permisos para acceder al modulo contable."))

    def _job_name(self, filename, count):
        filename = self._clean(filename)
        if filename:
            return _("Clientes TLQV - %s") % filename
        return _("Clientes TLQV - %s códigos") % count

    @staticmethod
    def _json_dumps(value):
        return json.dumps(value or {}, ensure_ascii=False, default=str)

    @staticmethod
    def _join_url(base_url, path):
        return "/".join(
            [
                str(base_url or "").rstrip("/"),
                str(path or "").lstrip("/"),
            ]
        )

    @staticmethod
    def _clean(value):
        return str(value or "").strip()

    @staticmethod
    def _as_int(value, default=0):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _as_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
