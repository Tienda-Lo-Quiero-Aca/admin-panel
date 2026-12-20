import json
import logging

from odoo import api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

READ, WRITE, EMIT = "consulta", "accion", "emision"
KIND_OF_BATCH = ["facturas", "notas_credito", "entrega_en_el_dia"]
# Produccion tiene dos procesos web. Las herramientas lentas van de a una para
# que siempre quede el otro atendiendo el panel.
SLOW_LOCK = 718281828


def _text(description, **extra):
    return dict({"type": "string", "description": description}, **extra)


def _int(description, default=None, maximum=None, minimum=0):
    schema = {"type": "integer", "description": description, "minimum": minimum}
    if default is not None:
        schema["default"] = default
    if maximum is not None:
        schema["maximum"] = maximum
    return schema


def _codes(description, maximum=200):
    return {
        "type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": maximum,
        "description": description,
    }


TLQV = _text("Código de la venta, por ejemplo TLQV-22281.", minLength=1)
DATE = _text("Fecha del comprobante, AAAA-MM-DD. Si no se indica, hoy.")
CODE = _text("El `codigo` que devolvió la simulación.", minLength=1)
APPROVED = _codes("Las ventas que la persona aprobó, de las que salieron listas en la simulación.")
SIMULATE = _codes("Códigos TLQV a simular, hasta 200.")

# nombre -> (tipo, titulo, descripcion, propiedades, obligatorias). El metodo
# que la atiende es _tool_<nombre>. Lo que no esta aca no se puede llamar.
TOOLS = {
    "administracion_resumen": (
        READ, "Resumen de Administración",
        "Facturado hoy y en el mes, notas de crédito, ventas frenadas por motivo y lotes en curso. "
        "Buen punto de partida.",
        {}, [],
    ),
    "venta_consultar": (
        READ, "Situación de una venta",
        "Comprobantes que ya tiene una venta y motivos por los que no se pudo facturar.",
        {"tlqv": TLQV}, ["tlqv"],
    ),
    "comprobantes_buscar": (
        READ, "Buscar comprobantes",
        "Facturas, notas de crédito y de débito que hay en Xubio. La copia puede tener hasta 2 horas de atraso. "
        "`total` dice cuántos hay.",
        {
            "tlqv": _text("Código TLQV."),
            "numero": _text("Número de comprobante."),
            "orden_mercado_libre": _text("Número de orden de Mercado Libre."),
            "tipo": _text("Tipo de comprobante.", enum=["INVOICE", "CREDIT_NOTE", "DEBIT_NOTE"]),
            "fecha_desde": _text("Desde, AAAA-MM-DD."),
            "fecha_hasta": _text("Hasta, AAAA-MM-DD."),
            "limite": _int("Cuántos traer.", 20, 100, 1),
            "desde": _int("Cuántos saltear, para la página siguiente.", 0),
        }, [],
    ),
    "ventas_frenadas": (
        READ, "Ventas que no se pudieron facturar",
        "Ventas frenadas con su motivo. `por_motivo` agrupa lo traído; `hay_mas` avisa si quedó algo afuera.",
        {
            "motivo": _text("Código de motivo, tal como sale en `por_motivo`."),
            "estado": _text("Estado.", enum=["open", "resolved", "ignored"], default="open"),
            "limite": _int("Cuántas traer.", 50, 200, 1),
        }, [],
    ),
    "facturas_historial": (
        READ, "Facturas pedidas de a una",
        "Últimas facturas simuladas o emitidas de a una desde el panel o desde Claude, con quién las pidió.",
        {"limite": _int("Cuántas traer.", 20, 100, 1)}, [],
    ),
    "lotes_listar": (
        READ, "Lotes",
        "Últimos lotes de facturas, notas de crédito o entrega en el día, con sus totales.",
        {
            "tipo": _text("Qué lotes.", enum=KIND_OF_BATCH, default="facturas"),
            "limite": _int("Cuántos traer.", 10, 50, 1),
        }, [],
    ),
    "lote_ver": (
        READ, "Detalle de un lote",
        "Avance de un lote y resultado de cada venta.",
        {
            "tipo": _text("Qué lote.", enum=KIND_OF_BATCH),
            "lote": _text("El `lote` que devuelve lotes_listar.", minLength=1),
        }, ["tipo", "lote"],
    ),
    "clientes_con_problemas": (
        READ, "Clientes que no se pudieron crear",
        "Compradores sin datos fiscales en AFIP/ARCA. Se resuelven con cliente_consumidor_final.",
        {
            "tlqv": _text("Código TLQV."),
            "nombre": _text("Nombre del comprador."),
            "limite": _int("Cuántos traer.", 20, 100, 1),
            "desde": _int("Cuántos saltear, para la página siguiente.", 0),
        }, [],
    ),
    "operacion_ver": (
        READ, "Ver una simulación o emisión",
        "Avance y resultado de una simulación o emisión pedida desde Claude, por su código.",
        {"codigo": CODE}, ["codigo"],
    ),
    "factura_pdf": (
        WRITE, "PDF de una factura",
        "Genera el PDF de la factura de una venta y devuelve un enlace. Cualquiera que tenga el enlace puede abrirlo.",
        {"tlqv": TLQV}, ["tlqv"],
    ),
    "clientes_crear": (
        WRITE, "Crear clientes en Xubio",
        "Da de alta en Xubio a los compradores de hasta 10 ventas, con los datos de AFIP/ARCA. No hace falta antes "
        "de facturar: la factura ya crea al cliente.",
        {"tlqvs": _codes("Códigos TLQV, hasta 10.", 10)}, ["tlqvs"],
    ),
    "cliente_consumidor_final": (
        WRITE, "Crear cliente consumidor final",
        "Da de alta en Xubio al comprador de una venta como consumidor final, con su DNI. Solo para ventas que "
        "están en clientes_con_problemas.",
        {"tlqv": TLQV}, ["tlqv"],
    ),
    "facturas_simular": (
        WRITE, "Simular facturas",
        "Paso 1 de facturar. Arma la factura de una o varias ventas sin emitirla y devuelve un código. Con una sola "
        "venta muestra importe, letra y conceptos; con varias, cuáles salen y cuáles quedan frenadas. Si el "
        "cliente no existe en Xubio, lo crea.",
        {"tlqvs": SIMULATE, "fecha": dict(DATE, description=DATE["description"] + " Hasta 10 días atrás.")},
        ["tlqvs"],
    ),
    "facturas_emitir": (
        EMIT, "Emitir facturas",
        "Paso 2 de facturar. Emite en Xubio las facturas simuladas, sin CAE. Solo después de mostrar la simulación "
        "y de que la persona diga que sí.",
        {"codigo": CODE, "tlqvs": APPROVED}, ["codigo", "tlqvs"],
    ),
    "entrega_en_el_dia_simular": (
        WRITE, "Simular entrega en el día",
        "Paso 1 para ventas con entrega en el día. Muestra qué factura saldría y su importe, sin emitir, pedir el "
        "CAE ni enviar nada. Devuelve un código. Si el cliente no existe en Xubio, lo crea.",
        {"tlqvs": SIMULATE}, ["tlqvs"],
    ),
    "entrega_en_el_dia_emitir": (
        EMIT, "Emitir entrega en el día",
        "Paso 2. Emite la factura, pide el CAE y se la manda al comprador por Mercado Libre. NO SE PUEDE DESHACER. "
        "Solo después de mostrar la simulación y de que la persona diga que sí.",
        {"codigo": CODE, "tlqvs": APPROVED}, ["codigo", "tlqvs"],
    ),
    "notas_credito_simular": (
        WRITE, "Simular notas de crédito",
        "Paso 1 para anular facturas. Muestra qué factura anularía cada nota, sin emitirla. Devuelve un código.",
        {"tlqvs": SIMULATE, "fecha": DATE}, ["tlqvs"],
    ),
    "notas_credito_emitir": (
        EMIT, "Emitir notas de crédito",
        "Paso 2. Anula las facturas simuladas. NO SE PUEDE DESHACER. Solo administradores, y solo después de mostrar "
        "la simulación y de que la persona diga que sí.",
        {"codigo": CODE, "tlqvs": APPROVED}, ["codigo", "tlqvs"],
    ),
}
ADMIN_ONLY = {"notas_credito_emitir"}


class LqaMcpTools(models.AbstractModel):
    """Herramientas del MCP.

    Cada una delega en el mismo servicio que usan las pantallas, con el usuario
    que autorizo la conexion: valen sus mismos permisos.
    """

    _name = "lqa.mcp.tools"
    _description = "Herramientas MCP"

    # ------------------------------------------------------------------
    @api.model
    def _mcp_visible(self, name):
        return name not in ADMIN_ONLY or self.env.user.has_group("lqa_admin_panel.group_lqa_admin")

    @api.model
    def _mcp_has(self, name):
        return isinstance(name, str) and name in TOOLS and self._mcp_visible(name)

    @api.model
    def _mcp_list(self):
        return [
            {
                "name": name,
                "title": title,
                "description": description,
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                "annotations": {
                    "title": title,
                    "readOnlyHint": kind == READ,
                    "destructiveHint": kind == EMIT,
                    "idempotentHint": kind == READ,
                    "openWorldHint": kind != READ,
                },
            }
            for name, (kind, title, description, properties, required) in TOOLS.items()
            if self._mcp_visible(name)
        ]

    @api.model
    def _mcp_call(self, name, arguments):
        # Sin savepoint: emitir confirma la base a mitad de camino.
        cr = self.env.cr
        slow = TOOLS[name][0] != READ
        if slow:
            cr.execute("SELECT pg_try_advisory_lock(%s)", [SLOW_LOCK])
            if not cr.fetchone()[0]:
                return self._mcp_result(
                    "Hay otra operación de Administración en curso desde Claude. No se hizo nada: probá de nuevo "
                    "en unos segundos, de a una.", is_error=True,
                )
        try:
            values = self._mcp_arguments(name, arguments)
            data = getattr(self, "_tool_%s" % name)(**values)
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
            self.env.flush_all()
        except UserError as error:
            cr.rollback()
            return self._mcp_result(str(error), is_error=True)
        except Exception:  # noqa: BLE001 - el detalle va al log, no a Claude
            cr.rollback()
            _logger.exception("MCP: fallo %s", name)
            return self._mcp_result("Falló el panel. El detalle quedó en el log.", is_error=True)
        finally:
            if slow:
                cr.execute("SELECT pg_advisory_unlock(%s)", [SLOW_LOCK])
        _logger.info("MCP: %s uso %s", self.env.user.login, name)
        return self._mcp_result(text)

    @api.model
    def _mcp_result(self, text, is_error=False):
        return {"content": [{"type": "text", "text": text}], "isError": is_error}

    @api.model
    def _mcp_arguments(self, name, arguments):
        _kind, _title, _description, properties, required = TOOLS[name]
        if not isinstance(arguments, dict):
            raise UserError("Los argumentos tienen que ser un objeto.")
        unknown = set(arguments) - set(properties)
        if unknown:
            raise UserError("Argumentos desconocidos: %s." % ", ".join(sorted(unknown)))
        values = {}
        for key, schema in properties.items():
            value = arguments.get(key)
            if value is None:
                if key in required:
                    raise UserError("Falta el argumento %s." % key)
                values[key] = schema.get("default")
            elif schema["type"] == "integer":
                if isinstance(value, bool) or not isinstance(value, int):
                    raise UserError("%s tiene que ser un número entero." % key)
                if value < schema["minimum"] or value > schema.get("maximum", value):
                    raise UserError("%s tiene que estar entre %s y %s." % (
                        key, schema["minimum"], schema.get("maximum", "∞"),
                    ))
                values[key] = value
            elif schema["type"] == "array":
                if not isinstance(value, list) or not all(isinstance(one, str) for one in value):
                    raise UserError("%s tiene que ser una lista de textos." % key)
                if not value or len(value) > schema["maxItems"]:
                    raise UserError("%s lleva entre 1 y %s elementos." % (key, schema["maxItems"]))
                values[key] = value
            else:
                if not isinstance(value, str):
                    raise UserError("%s tiene que ser texto." % key)
                value = value.strip()
                if not value and key in required:
                    raise UserError("Falta el argumento %s." % key)
                if value and schema.get("enum") and value not in schema["enum"]:
                    raise UserError("%s tiene que ser uno de: %s." % (key, ", ".join(schema["enum"])))
                values[key] = value or schema.get("default")
        return values

    # ------------------------------------------------------------------
    @property
    def _service(self):
        return self.env["lqa.accounting.service"]

    @api.model
    def _pick(self, row, *keys):
        """Solo lo que sirve para contestar, y sin los vacios."""
        return {key: row[key] for key in keys if row.get(key) not in (None, "", [], {})}

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------
    @api.model
    def _tool_administracion_resumen(self):
        local = self._service.get_admin_dashboard_local()
        remote = self._service.get_admin_dashboard_remote()
        return {
            **self._pick(remote, "today", "monthStart", "comprobantes", "issues", "errors"),
            "pedidas_en_el_panel_30_dias": local["jobs30d"],
            "lotes_en_curso": local["activeBatches"],
        }

    @api.model
    def _tool_venta_consultar(self, tlqv):
        return self._service.check_tlqv_before_invoice(tlqv)

    @api.model
    def _tool_comprobantes_buscar(self, tlqv, numero, orden_mercado_libre, tipo, fecha_desde, fecha_hasta, limite, desde):
        code = self._service._normalize_tlqv(tlqv)
        if tlqv and not code:
            raise UserError("No es un código TLQV: %s." % tlqv)
        page = self._service.get_xubio_comprobantes({
            "tlqvCode": code, "numeroDocumento": numero, "mlOrderId": orden_mercado_libre, "documentKind": tipo,
            "fechaDesde": fecha_desde, "fechaHasta": fecha_hasta, "limit": limite, "offset": desde,
        })
        return {
            "total": page["pagination"]["total"],
            "comprobantes": [
                self._pick(
                    row, "tlqvCode", "numeroDocumento", "tipoNombre", "letraComprobante", "fechaEmision",
                    "clienteNombre", "importeTotal", "cae", "mlOrderId", "productItemsSummary",
                )
                for row in page["items"]
            ],
        }

    @api.model
    def _tool_ventas_frenadas(self, motivo, estado, limite):
        page = self._service.get_invoice_issues({"reason": motivo, "status": estado, "limit": limite})
        return {
            "traidas": page["total"],
            "hay_mas": page["truncated"],
            "por_motivo": page["byReason"],
            "ventas": [
                self._pick(row, "tlqvCode", "reason", "message", "occurrences", "firstSeenAt", "lastSeenAt")
                for row in page["items"]
            ],
        }

    @api.model
    def _tool_facturas_historial(self, limite):
        return [
            self._pick(
                row, "tlqvCode", "state", "dryRun", "user", "issueDate", "invoiceLetter", "invoiceTotal",
                "message", "note", "createdAt",
            )
            for row in self._service.get_invoice_creation_jobs(limite)
        ]

    @api.model
    def _tool_lotes_listar(self, tipo, limite):
        if tipo == "notas_credito":
            rows = self._service.get_nota_credito_batches(limite)["batches"]
            return [dict(self._pick(row, *(key for key in row if key != "batchId")), lote=row["batchId"]) for row in rows]
        if tipo == "entrega_en_el_dia":
            rows = [dict(row, lote=str(row["id"])) for row in self._service.get_licuadora_batches(limite)]
        else:
            rows = [dict(row, lote=row["batchId"]) for row in self._service.get_invoice_batches(limite)]
        return [
            self._pick(
                row, "lote", "state", "dryRun", "user", "issueDate", "createdAt", "total", "totalQueued", "pending",
                "results", "lastCheckedAt",
            )
            for row in rows
        ]

    @api.model
    def _tool_lote_ver(self, tipo, lote):
        if tipo == "entrega_en_el_dia":
            if not lote.isdigit():
                raise UserError("En entrega en el día, lote es el número que devuelve lotes_listar.")
            batch = self._service.get_licuadora_batch(int(lote))
        elif tipo == "notas_credito":
            batch = self._service.get_nota_credito_batch_status(lote)
        else:
            batch = self._service.get_invoice_batch_status(lote)
        if batch.get("found") is False:
            raise UserError("Invoice API ya no tiene ese lote. Lo emitido está en comprobantes_buscar.")
        return {
            **self._pick(batch, "state", "dryRun", "issueDate", "user", "createdAt", "results"),
            "ventas": [
                self._pick(
                    job, "tlqvCode", "state", "status", "stoppedAt", "numeroDocumento", "totalAmount", "cae",
                    "message", "reason", "failedReason", "blockers", "warning",
                )
                for job in batch["jobs"]
            ],
        }

    @api.model
    def _tool_clientes_con_problemas(self, tlqv, nombre, limite, desde):
        page = self._service.get_client_issue_clients({
            "tlqvCode": self._service._normalize_tlqv(tlqv) or tlqv, "buyerName": nombre,
            "limit": limite, "offset": desde,
        })
        return {
            "total": page["pagination"]["total"],
            "clientes": [
                self._pick(row, "tlqvCode", "buyerName", "documentoTipo", "documentoNro", "reason", "message", "lastSeenAt")
                for row in page["items"]
            ],
        }

    @api.model
    def _tool_operacion_ver(self, codigo):
        operation = self.env["lqa.mcp.operation"]._by_code(codigo)
        operation._refresh()
        return operation._to_dict()

    # ------------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------------
    @api.model
    def _tool_factura_pdf(self, tlqv):
        return self._pick(self._service.create_tlqv_document_cdn(tlqv), "tlqvCode", "filename", "cdnUrl")

    @api.model
    def _client_lines(self, job):
        return [self._pick(line, "tlqvCode", "state", "responseStatus", "message") for line in job["lines"]]

    @api.model
    def _tool_clientes_crear(self, tlqvs):
        codes = self.env["lqa.mcp.operation"]._normalize(tlqvs)
        return self._client_lines(self._service.create_clients_from_tlqv_csv(manual_input="\n".join(codes)))

    @api.model
    def _tool_cliente_consumidor_final(self, tlqv):
        return self._client_lines(self._service.create_consumidor_final_from_issue(tlqv))

    # ------------------------------------------------------------------
    # Simular y emitir
    # ------------------------------------------------------------------
    @api.model
    def _tool_facturas_simular(self, tlqvs, fecha):
        return self.env["lqa.mcp.operation"]._simulate("factura", tlqvs, fecha)

    @api.model
    def _tool_facturas_emitir(self, codigo, tlqvs):
        return self.env["lqa.mcp.operation"]._emit("factura", codigo, tlqvs)

    @api.model
    def _tool_entrega_en_el_dia_simular(self, tlqvs):
        return self.env["lqa.mcp.operation"]._simulate("entrega_en_el_dia", tlqvs)

    @api.model
    def _tool_entrega_en_el_dia_emitir(self, codigo, tlqvs):
        return self.env["lqa.mcp.operation"]._emit("entrega_en_el_dia", codigo, tlqvs)

    @api.model
    def _tool_notas_credito_simular(self, tlqvs, fecha):
        return self.env["lqa.mcp.operation"]._simulate("nota_credito", tlqvs, fecha)

    @api.model
    def _tool_notas_credito_emitir(self, codigo, tlqvs):
        return self.env["lqa.mcp.operation"]._emit("nota_credito", codigo, tlqvs)
