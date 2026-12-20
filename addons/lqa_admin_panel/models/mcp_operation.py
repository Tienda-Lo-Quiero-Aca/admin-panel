"""Emisiones pedidas desde Claude: primero la simulacion, despues la emision.

La regla no depende de que Claude la respete. Para emitir hace falta el codigo
de una simulacion terminada, del mismo usuario y del mismo tipo, que vence a
los 30 minutos y sirve una sola vez. Solo se emiten las ventas que esa
simulacion dio como listas.
"""
import json
import logging
import secrets
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

KINDS = [
    ("factura", "Facturas"),
    ("entrega_en_el_dia", "Entrega en el día"),
    ("nota_credito", "Notas de crédito"),
]
KIND_LABELS = dict(KINDS)
EMIT_TOOLS = {
    "factura": "facturas_emitir",
    "entrega_en_el_dia": "entrega_en_el_dia_emitir",
    "nota_credito": "notas_credito_emitir",
}

# Resultado de cada venta. "lista" solo existe en una simulacion.
READY, EMITTED, BLOCKED, SKIPPED, PENDING, UNKNOWN = (
    "lista", "emitida", "frenada", "sin_cambios", "pendiente", "desconocido",
)
CHECK_XUBIO = "No se sabe si el comprobante salió. Buscalo en Xubio antes de volver a pedirlo."
UNKNOWN_CODES = {"XUBIO_INVOICE_OUTCOME_UNKNOWN", "NOTA_CREDITO_CREATION_FAILED"}
# Los lotes de facturas devuelven solo el codigo del motivo. El detalle de cada
# venta esta en venta_consultar.
REASONS = {
    "ALREADY_BILLED": "La venta ya tiene una factura vigente.",
    "ORDER_STATUS_NOT_INVOICEABLE": "El pedido todavía no llegó a Buenos Aires.",
    "TLQV_SALE_CANCELLED": "Venta cancelada: no tiene precio final en la planilla.",
    "TLQV_COMISIONES_FLETE_MISSING": "Faltan las comisiones o el flete en la planilla.",
    "INVOICE_TOTAL_SALE_PRICE_MISMATCH": "Los conceptos no suman lo que pagó el cliente.",
    "ORDER_DETAILS_NOT_FOUND": "No se encontró el detalle del pedido.",
    "TLQV_SHEET_ITEM_NOT_FOUND": "La venta no está en la planilla TLQV.",
    "MADRE_SHEET_ITEM_NOT_FOUND": "La venta no está en la solapa MADRE de la planilla.",
    "MISSING_BUYER_CUIT": "Falta el CUIT del comprador.",
    "INVALID_FISCAL_DOCUMENT": "El CUIT o DNI del comprador no es válido.",
    "FISCAL_INFO_UNAVAILABLE": "AFIP/ARCA no respondió.",
    "BILLING_VALIDATION_UNAVAILABLE": "No se pudo comprobar si la venta ya está facturada.",
    "SPREADSHEET_SOURCE_DATA_UNAVAILABLE": "No se pudo leer la planilla.",
    "XUBIO_INVOICE_CREATION_FAILED": "Xubio rechazó la factura.",
    "XUBIO_INVOICE_DATE_SEQUENCE_ERROR": "Ya hay una factura con fecha posterior.",
}


class LqaMcpOperation(models.Model):
    _name = "lqa.mcp.operation"
    _description = "Emision pedida desde Claude"
    _order = "id desc"
    _rec_name = "code"

    MAX_CODES = 200
    READY_TTL = timedelta(minutes=30)
    # Una venta con resultado desconocido no se puede volver a pedir desde
    # Claude durante este tiempo. Madre se sincroniza con Xubio cada 2 horas.
    UNKNOWN_HOLD = timedelta(hours=24)
    MAX_DAYS_BACK = 10
    # Una llamada a Invoice API corta a los 2 minutos. Pasado este tiempo sin
    # respuesta guardada, el proceso se corto mientras emitia.
    EMIT_LIMIT = timedelta(minutes=10)

    code = fields.Char(required=True, readonly=True, index=True)
    user_id = fields.Many2one("res.users", required=True, readonly=True, index=True, ondelete="cascade")
    grant_id = fields.Many2one("lqa.mcp.grant", readonly=True, ondelete="set null")
    kind = fields.Selection(KINDS, required=True, readonly=True)
    state = fields.Selection(
        [
            ("simulating", "Simulando"),
            ("ready", "Simulada"),
            ("nothing", "Nada para emitir"),
            ("emitting", "Emitiendo"),
            ("done", "Terminada"),
            ("unknown", "Revisar en Xubio"),
        ],
        required=True, readonly=True, default="simulating", index=True,
    )
    issue_date = fields.Date(readonly=True)
    codes_json = fields.Text(readonly=True)
    # Ultimo resultado por venta: el de la simulacion y despues el de la emision.
    simulation_json = fields.Text(readonly=True)
    emission_json = fields.Text(readonly=True)
    # Con que consultar el lote: batchId de Invoice API, o el id local en
    # entrega en el dia.
    simulation_ref = fields.Char(readonly=True)
    emission_ref = fields.Char(readonly=True)
    message = fields.Text(readonly=True)
    ready_at = fields.Datetime(readonly=True)
    emitted_at = fields.Datetime(readonly=True, index=True)

    _sql_constraints = [("code_unique", "unique(code)", "Código repetido.")]

    # ------------------------------------------------------------------
    # Paso 1: simular
    # ------------------------------------------------------------------
    @api.model
    def _simulate(self, kind, raw_codes, issue_date=None):
        service = self.env["lqa.accounting.service"]
        service._check_access()
        codes = self._normalize(raw_codes)
        issue_date = self._issue_date(kind, issue_date)
        self._check_unresolved(kind, codes)
        operation = self.sudo().create({
            "code": secrets.token_hex(4),
            "user_id": self.env.user.id,
            "grant_id": self.env.context.get("lqa_mcp_grant_id"),
            "kind": kind,
            "issue_date": issue_date,
            "codes_json": json.dumps(codes),
        }).sudo(False)
        lines, ref = operation._send(codes, dry_run=True)
        values = {"simulation_ref": ref}
        if lines is not None:
            values.update(operation._simulated(lines))
        operation.sudo().write(values)
        return operation._to_dict()

    def _simulated(self, lines):
        if any(line["resultado"] == PENDING for line in lines):
            return {"simulation_json": json.dumps(lines)}
        return {
            "simulation_json": json.dumps(lines),
            "state": "ready" if any(line["resultado"] == READY for line in lines) else "nothing",
            "ready_at": fields.Datetime.now(),
        }

    # ------------------------------------------------------------------
    # Paso 2: emitir
    # ------------------------------------------------------------------
    @api.model
    def _emit(self, kind, code, raw_codes):
        self.env["lqa.accounting.service"]._check_access()
        operation = self._by_code(code)
        if operation.kind != kind:
            raise UserError(_("Ese código es de una simulación de %s.") % KIND_LABELS[operation.kind])
        # Dos pedidos con el mismo codigo: el segundo espera aca y despues ve
        # que ya se uso.
        self.env.cr.execute("SELECT id FROM lqa_mcp_operation WHERE id = %s FOR UPDATE", [operation.id])
        operation.invalidate_recordset()
        if operation.state == "simulating":
            raise UserError(_("La simulación todavía no terminó de mostrarse. Miralá con operacion_ver."))
        if operation.state == "nothing":
            raise UserError(_("La simulación no dejó ninguna venta lista para emitir."))
        if operation.state != "ready":
            raise UserError(_("Este código ya se usó. Mirá el resultado con operacion_ver."))
        if fields.Datetime.now() - operation.ready_at > self.READY_TTL:
            raise UserError(_("La simulación venció. Volvé a simular y a mostrarla antes de emitir."))
        if kind == "entrega_en_el_dia" and operation.issue_date != self._today():
            raise UserError(_("La simulación es de otro día. Volvé a simular."))
        self._check_can_emit(kind)

        codes = self._normalize(raw_codes)
        ready = {line["tlqv"] for line in operation._lines("simulation_json") if line["resultado"] == READY}
        extra = [one for one in codes if one not in ready]
        if extra:
            raise UserError(_("Estas ventas no salieron listas en la simulación: %s.") % ", ".join(extra[:10]))
        self._check_unresolved(kind, codes)

        # Se confirma ANTES de llamar a Invoice API. Si despues algo se corta,
        # o si Odoo repite el pedido por un choque en la base, el codigo ya
        # figura usado y no se emite dos veces.
        operation.sudo().write({
            "state": "emitting",
            "emitted_at": fields.Datetime.now(),
            "emission_json": json.dumps([{"tlqv": one, "resultado": PENDING} for one in codes]),
        })
        self.env.cr.commit()
        _logger.info("MCP: %s emite %s de %s ventas (%s)", self.env.user.login, kind, len(codes), operation.code)

        try:
            lines, ref = operation._send(codes, dry_run=False)
        except Exception as error:  # noqa: BLE001 - pudo haber salido: nunca se pierde
            self.env.cr.rollback()
            _logger.warning("MCP: %s quedo sin resultado conocido: %s", operation.code, error)
            detail = str(error) if isinstance(error, UserError) else _("Se cortó la comunicación.")
            operation.sudo().write({
                "state": "unknown",
                "message": detail,
                "emission_json": json.dumps([
                    {"tlqv": one, "resultado": UNKNOWN, "motivo": CHECK_XUBIO, "no_reintentar": True}
                    for one in codes
                ]),
            })
            self.env.cr.commit()
            return operation._to_dict()
        values = {"emission_ref": ref}
        if lines is not None:
            values.update(operation._emitted(lines))
        operation.sudo().write(values)
        self.env.cr.commit()
        return operation._to_dict()

    @api.model
    def _check_can_emit(self, kind):
        """Lo que Invoice API o el panel rechazarian sin emitir nada. Se mira
        antes de gastar el codigo: despues ya cuenta como resultado dudoso."""
        service = self.env["lqa.accounting.service"]
        if kind == "nota_credito" and not self.env.user.has_group("lqa_admin_panel.group_lqa_admin"):
            raise AccessError(_("Solo administradores del panel pueden emitir notas de crédito."))
        if kind == "entrega_en_el_dia":
            for batch in self.env["lqa.accounting.licuadora.batch"].sudo().search([
                ("user_id", "=", self.env.user.id), ("state", "=", "running"),
            ]):
                if service.get_licuadora_batch(batch.id)["state"] == "running":
                    raise UserError(_("Ya tenés un lote de entrega en el día en curso. Esperá a que termine."))

    def _emitted(self, lines):
        values = {"emission_json": json.dumps(lines)}
        if not any(line["resultado"] == PENDING for line in lines):
            unknown = any(line["resultado"] == UNKNOWN for line in lines)
            values["state"] = "unknown" if unknown else "done"
        return values

    # ------------------------------------------------------------------
    # Seguimiento
    # ------------------------------------------------------------------
    @api.model
    def _by_code(self, code):
        operation = self.sudo().search(
            [("code", "=", (code or "").strip()), ("user_id", "=", self.env.user.id)], limit=1
        )
        if not operation:
            raise UserError(_("No hay ninguna simulación tuya con ese código."))
        return operation.sudo(False)

    def _refresh(self):
        """Trae el avance del lote, si hay uno en curso."""
        self.ensure_one()
        emitting = self.state == "emitting"
        ref = self.emission_ref if emitting else self.simulation_ref
        if emitting and not ref and fields.Datetime.now() - self.emitted_at > self.EMIT_LIMIT:
            self.sudo().write(self._emitted(self._give_up()))
            return
        if self.state not in ("simulating", "emitting") or not ref:
            return
        codes = [line["tlqv"] for line in self._lines("emission_json")] if emitting else json.loads(self.codes_json)
        lines = self._batch_lines(ref, codes, dry_run=not emitting)
        if lines is None:
            # Invoice API ya borro el lote. En una simulacion no importa; en
            # una emision, lo que no se llego a ver queda sin saberse.
            if not emitting:
                raise UserError(_("Invoice API ya no tiene esta simulación. Volvé a simular."))
            lines = self._give_up()
        self.sudo().write(self._emitted(lines) if emitting else self._simulated(lines))

    def _give_up(self):
        return [
            line if line["resultado"] != PENDING else self._line(line["tlqv"], UNKNOWN)
            for line in self._lines("emission_json")
        ]

    def _lines(self, field):
        return json.loads(self[field] or "[]")

    def _check_unresolved(self, kind, codes):
        """Frena las ventas de las que no se sabe si ya salieron."""
        kinds = ["nota_credito"] if kind == "nota_credito" else ["factura", "entrega_en_el_dia"]
        since = fields.Datetime.now() - self.UNKNOWN_HOLD
        pending = set(codes)
        held = []
        for operation in self.sudo().search([
            ("kind", "in", kinds), ("emitted_at", ">=", since), ("state", "in", ["emitting", "done", "unknown"]),
        ]):
            lines = operation._lines("emission_json")
            if operation.state == "emitting" and any(
                line["tlqv"] in pending and line["resultado"] == PENDING for line in lines
            ):
                operation._refresh()
                lines = operation._lines("emission_json")
            held += [
                line["tlqv"] for line in lines
                if line["tlqv"] in pending and (line["resultado"] in (PENDING, UNKNOWN) or line.get("no_reintentar"))
            ]
        if kind != "nota_credito":
            # Lo mismo con las que se pidieron desde la pantalla.
            for job in self.env["lqa.accounting.invoice.creation.job"].sudo().search([
                ("tlqv_code", "in", codes), ("dry_run", "=", False), ("create_date", ">=", since),
            ]):
                if self._job_unknown(job.state, job.http_status, job.response_status, job.response_payload):
                    held.append(job.tlqv_code)
        if held:
            raise UserError(_(
                "Hay un pedido anterior sin resultado confirmado para %s. Buscá el comprobante en Xubio. "
                "Si no salió, emitilo desde el panel: por acá queda frenado 24 horas para no duplicarlo."
            ) % ", ".join(list(dict.fromkeys(held))[:10]))

    @api.model
    def _job_unknown(self, state, http_status, response_status, payload):
        if state == "processing":
            return True
        if state != "failed":
            return False
        return (
            not http_status or http_status >= 500
            or response_status == "outcome_unknown"
            or "XUBIO_INVOICE_OUTCOME_UNKNOWN" in (payload or "")
        )

    # ------------------------------------------------------------------
    # Invoice API, por medio del mismo servicio que usan las pantallas
    # ------------------------------------------------------------------
    def _send(self, codes, dry_run):
        """(resultado por venta, None) o (None, referencia del lote)."""
        self.ensure_one()
        service = self.env["lqa.accounting.service"]
        date = fields.Date.to_string(self.issue_date)
        if self.kind == "entrega_en_el_dia":
            return None, str(service.start_licuadora_batch(codes, dry_run=dry_run)["id"])
        options = {"issueDate": date, "dryRun": dry_run}
        if len(codes) > 1:
            options["tlqvCodes"] = codes
            if self.kind == "factura":
                batch = service.create_invoices_bulk_from_tlqv(options)
            else:
                batch = service.start_nota_credito_bulk(dict(options, confirm=not dry_run))
            ref = batch["payload"].get("batchId")
            if not ref:
                raise UserError(_("Invoice API no devolvió el número de lote."))
            return None, ref
        options["tlqvCode"] = codes[0]
        if self.kind == "factura":
            job = service.create_invoice_from_tlqv(dict(options, note=_("Desde Claude (%s)") % self.code))
            return [self._invoice_line(job, dry_run)], None
        if dry_run:
            return [self._credit_note_line(codes[0], service.preview_nota_credito(options), True)], None
        return [self._credit_note_line(codes[0], service.create_nota_credito(dict(options, confirm=True)), False)], None

    @api.model
    def _line(self, code, result, reason="", **extra):
        line = {"tlqv": code, "resultado": result}
        if result == UNKNOWN:
            extra["no_reintentar"] = True
            reason = " ".join(part for part in (reason, CHECK_XUBIO) if part)
        if reason:
            line["motivo"] = reason
        line.update({key: value for key, value in extra.items() if value not in (None, "", [], False)})
        return line

    def _invoice_line(self, job, dry_run):
        payload = job["payload"] if isinstance(job["payload"], dict) else {}
        build = payload.get("invoiceBuild") or {}
        items = ((build.get("invoice") or {}).get("items")) or []
        client = ((payload.get("clienteFlow") or {}).get("fiscalInfo")) or {}
        letter = job["invoiceLetter"]
        extra = {
            "letra": letter,
            "cliente": client.get("razonSocial"),
            # En una A, Xubio le suma el IVA al importe que se manda.
            "importe_neto_sin_iva" if letter == "A" else "importe_total": job["invoiceTotal"] or None,
            "conceptos": [
                {"descripcion": item.get("description"), "importe": item.get("unitPrice")}
                for item in items if isinstance(item, dict)
            ],
        }
        code = job["tlqvCode"]
        if job["state"] != "done":
            unknown = not dry_run and self._job_unknown(
                job["state"], job["httpStatus"], job["responseStatus"], json.dumps(payload)
            )
            reasons = [
                one.get("message") or one.get("code") for one in payload.get("blockers") or [] if isinstance(one, dict)
            ]
            reason = " ".join(one for one in reasons if one) or job["message"]
            return self._line(code, UNKNOWN if unknown else BLOCKED, reason)
        if dry_run:
            return self._line(code, READY, **extra)
        created = ((payload.get("createdInvoice") or {}).get("invoice")) or {}
        if not created:
            return self._line(code, UNKNOWN, job["message"])
        sync = payload.get("madreSync") or {}
        failed_sync = sync.get("status") == "failed"
        return self._line(
            code, EMITTED, numero=created.get("numeroDocumento"), no_reintentar=failed_sync,
            aviso=sync.get("message") if failed_sync else None, **extra
        )

    def _credit_note_line(self, code, note, dry_run):
        invoice = note["cancelledInvoice"]
        extra = {"anula_factura": invoice["numeroDocumento"], "importe_total": invoice["importeTotal"]}
        blockers = note["blockers"]
        codes = {one["code"] for one in blockers}
        reason = " ".join(one["message"] or one["code"] for one in blockers)
        if "ALREADY_CANCELLED" in codes:
            return self._line(code, SKIPPED, reason, **extra)
        if not dry_run and codes & UNKNOWN_CODES:
            return self._line(code, UNKNOWN, reason, **extra)
        if note["status"] == "blocked" or blockers:
            return self._line(code, BLOCKED, reason, **extra)
        if dry_run:
            return self._line(code, READY, **extra)
        if note["status"] != "created" and not note["createdNumeroDocumento"]:
            return self._line(code, UNKNOWN, **extra)
        sync = note["payload"].get("madreSync") or {}
        failed_sync = sync.get("status") == "failed"
        return self._line(
            code, EMITTED, numero=note["createdNumeroDocumento"], no_reintentar=failed_sync,
            aviso=sync.get("message") if failed_sync else None, **extra
        )

    def _batch_lines(self, ref, codes, dry_run):
        """Resultado por venta de un lote. None si Invoice API ya no lo tiene."""
        service = self.env["lqa.accounting.service"].with_user(self.user_id)
        if self.kind == "entrega_en_el_dia":
            batch = service.get_licuadora_batch(int(ref))
            if batch["state"] == "not_found":
                return None
            line_of = self._delivery_job_line
        elif self.kind == "factura":
            batch = service.get_invoice_batch_status(ref)
            line_of = self._invoice_job_line
        else:
            batch = service.get_nota_credito_batch_status(ref)
            line_of = self._credit_note_job_line
        if batch.get("found") is False:
            return None
        jobs = {job.get("tlqvCode"): job for job in batch["jobs"]}
        return [
            line_of(code, jobs[code], dry_run) if code in jobs else self._line(code, PENDING)
            for code in codes
        ]

    def _invoice_job_line(self, code, job, dry_run):
        number = {"numero": job["numeroDocumento"]}
        if job["state"] == "failed":
            return self._line(code, BLOCKED if dry_run else UNKNOWN, job["message"])
        if job["state"] != "completed":
            return self._line(code, PENDING)
        if job["status"] == "blocked":
            unknown = not dry_run and job["reason"] in UNKNOWN_CODES
            return self._line(code, UNKNOWN if unknown else BLOCKED, job["message"] or REASONS.get(job["reason"], job["reason"]))
        if dry_run:
            return self._line(code, READY)
        return self._line(code, EMITTED if job["created"] else UNKNOWN, **number)

    def _credit_note_job_line(self, code, job, dry_run):
        codes = {one["code"] for one in job["blockers"]}
        reason = " ".join(one["message"] or one["code"] for one in job["blockers"])
        if job["state"] == "failed":
            return self._line(code, BLOCKED if dry_run else UNKNOWN, reason)
        if job["state"] != "completed":
            return self._line(code, PENDING)
        if job["alreadyCancelled"]:
            return self._line(code, SKIPPED, reason)
        if codes:
            return self._line(code, UNKNOWN if not dry_run and codes & UNKNOWN_CODES else BLOCKED, reason)
        if dry_run:
            return self._line(code, READY)
        return self._line(code, EMITTED if job["created"] else UNKNOWN, numero=job["numeroDocumento"])

    def _delivery_job_line(self, code, job, dry_run):
        extra = {
            "numero": job.get("numeroDocumento"), "importe_total": job.get("totalAmount"), "cae": job.get("cae"),
            "orden_mercado_libre": job.get("meliOrderId"), "aviso": job.get("warning"),
            "no_reintentar": bool(job.get("warning")),
        }
        state, status = job.get("state"), job.get("status")
        if state == "failed":
            return self._line(code, BLOCKED if dry_run else UNKNOWN, job.get("failedReason") or "")
        if state != "completed":
            return self._line(code, PENDING)
        if status == "blocked":
            stopped = {
                "invoice": "Sin factura.",
                "cae": "Con factura, sin CAE.",
                "meli": "Con factura y CAE, sin enviar al comprador.",
            }.get(job.get("stoppedAt"), "")
            codes = job.get("blockerCodes") or []
            detail = job.get("message") or " ".join(REASONS.get(one, one) for one in codes)
            # En una prueba no hay nada a medio hacer que aclarar.
            reason = detail if dry_run else " ".join(part for part in (stopped, detail) if part)
            unknown = not dry_run and "XUBIO_INVOICE_OUTCOME_UNKNOWN" in codes
            return self._line(code, UNKNOWN if unknown else BLOCKED, reason, **extra)
        if dry_run:
            # "completed" en una prueba: la venta ya tenia todo hecho.
            return self._line(code, READY if status == "ready" else SKIPPED, **extra)
        return self._line(code, EMITTED if status == "completed" else UNKNOWN, **extra)

    # ------------------------------------------------------------------
    # Datos de entrada y salida
    # ------------------------------------------------------------------
    @api.model
    def _today(self):
        return self.env["lqa.accounting.service"]._argentina_today()

    @api.model
    def _normalize(self, raw_codes):
        service = self.env["lqa.accounting.service"]
        codes, invalid = [], []
        for raw in raw_codes or []:
            code = service._normalize_tlqv(raw)
            (codes if code else invalid).append(code or str(raw)[:30])
        if invalid:
            raise UserError(_("No son códigos TLQV: %s.") % ", ".join(invalid[:10]))
        codes = list(dict.fromkeys(codes))
        if not codes:
            raise UserError(_("Indicá al menos una venta, por ejemplo TLQV-22281."))
        if len(codes) > self.MAX_CODES:
            raise UserError(_("Hasta %s ventas por vez.") % self.MAX_CODES)
        return codes

    @api.model
    def _issue_date(self, kind, value):
        today = self._today()
        if not value:
            return today
        try:
            date = fields.Date.from_string(value)
        except ValueError:
            date = None
        if not date:
            raise UserError(_("La fecha va como AAAA-MM-DD."))
        if date > today:
            raise UserError(_("La fecha no puede ser futura."))
        if kind == "factura" and (today - date).days > self.MAX_DAYS_BACK:
            raise UserError(_("La fecha puede ser de hasta %s días atrás.") % self.MAX_DAYS_BACK)
        return date

    def _to_dict(self):
        self.ensure_one()
        emission = self.state in ("emitting", "done", "unknown")
        lines = self._lines("emission_json" if emission else "simulation_json") or [
            {"tlqv": code, "resultado": PENDING} for code in json.loads(self.codes_json or "[]")
        ]
        totals = {}
        for line in lines:
            totals[line["resultado"]] = totals.get(line["resultado"], 0) + 1
        data = {
            "codigo": self.code,
            "tipo": KIND_LABELS[self.kind],
            "etapa": "emision" if emission else "simulacion",
            "estado": {
                "simulating": "en_curso", "ready": "lista", "nothing": "nada_para_emitir",
                "emitting": "en_curso", "done": "terminada", "unknown": "revisar_en_xubio",
            }[self.state],
            "fecha_comprobante": fields.Date.to_string(self.issue_date),
            "totales": totals,
            "ventas": lines,
            "siguiente": self._next_step(),
        }
        if self.message:
            data["mensaje"] = self.message
        amounts = [line["importe_total"] for line in lines if line.get("importe_total") and line["resultado"] in (READY, EMITTED)]
        if amounts and len(amounts) == totals.get(READY, 0) + totals.get(EMITTED, 0):
            data["importe_total"] = round(sum(amounts), 2)
        return data

    def _next_step(self):
        if self.state in ("simulating", "emitting"):
            return "Sigue en curso. Consultá el avance con operacion_ver en unos segundos."
        if self.state == "ready":
            warning = "" if self.kind == "factura" else "Aclará que no se puede deshacer. "
            return (
                "Todavía no se emitió nada. Mostrale a la persona las ventas listas y las frenadas. %s"
                "Solo si dice que sí, llamá a %s con este código y las ventas que aprobó. Vence en 30 minutos."
            ) % (warning, EMIT_TOOLS[self.kind])
        if self.state == "nothing":
            return "No hay nada para emitir. Contá el motivo de cada venta."
        if self.state == "unknown":
            return "Hay ventas sin resultado confirmado. No las repitas: hay que buscarlas en Xubio."
        if self.kind == "factura":
            return "Terminó. Las facturas están en Xubio sin CAE: el CAE se pide en Xubio."
        if self.kind == "nota_credito":
            return "Terminó. Las notas están en Xubio sin CAE. Hay que pedir el CAE antes de tocar la ficha del cliente."
        return "Terminó."

    # ------------------------------------------------------------------
    # Pantalla
    # ------------------------------------------------------------------
    @api.model
    def get_operations(self, limit=50):
        """Lo que se pidio desde Claude: lo propio o, si es administrador, todo."""
        self.env["lqa.accounting.service"]._check_access()
        operations = self.search([], limit=min(max(int(limit), 1), 200))
        # Solo las emisiones: una simulacion la tiene que traer Claude, que es
        # quien se la muestra a la persona.
        for operation in operations.filtered(lambda one: one.state == "emitting")[:3]:
            try:
                with self.env.cr.savepoint():
                    operation._refresh()
            except UserError as error:
                _logger.info("MCP: no se pudo actualizar %s: %s", operation.code, error)
        items = []
        for operation in operations:
            data = operation._to_dict()
            expired = operation.state == "ready" and fields.Datetime.now() - operation.ready_at > self.READY_TTL
            items.append({
                "id": operation.id,
                "kind": operation.kind,
                "kindLabel": KIND_LABELS[operation.kind],
                "state": "expired" if expired else operation.state,
                "emission": data["etapa"] == "emision",
                "userName": operation.sudo().user_id.name,
                "createdAt": fields.Datetime.to_string(operation.create_date),
                "issueDate": data["fecha_comprobante"],
                "total": len(data["ventas"]),
                "amount": data.get("importe_total") or 0,
                "lines": data["ventas"],
                "message": operation.message or "",
            })
        return items
