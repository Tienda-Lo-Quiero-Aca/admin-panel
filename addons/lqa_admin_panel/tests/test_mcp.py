import base64
import hashlib
import json
import json as jsonlib
import re
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged

from ..models.mcp_tools import ADMIN_ONLY, READ, TOOLS

CLIENT = "https://claude.ai/oauth/claude-code-client-metadata"
WEB = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 43
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
BASE = "https://panel.example.test"


class FakeInvoiceApi:
    """Invoice API de mentira: anota cada emision real que le piden."""

    def __init__(self):
        self.emitted = []
        self.batches = {}
        self.blocked = {"TLQV-9"}
        self.fail = None
        self.pending = False

    def __call__(self, method, url, json=None, params=None, **_kwargs):
        path = urlsplit(url).path
        if method == "POST" and json and json.get("dryRun") is False:
            if self.fail == "timeout":
                self.emitted.append((path, json.get("tlqvCodes") or [json["tlqvCode"]]))
                raise requests.ConnectionError("se corto")
            self.emitted.append((path, json.get("tlqvCodes") or [json["tlqvCode"]]))
        return self._response(self._body(method, path, json))

    def _response(self, body):
        response = requests.Response()
        response.status_code = 200
        response._content = jsonlib.dumps(body).encode()
        return response

    def _body(self, method, path, data):
        if path.endswith("/create-from-tlqv") and "/bulk/" not in path:
            return self._invoice(data["tlqvCode"], data["dryRun"])
        if path.endswith("/facturas/nota-credito"):
            return self._credit_note(data["tlqvCode"], data["dryRun"])
        if method == "POST" and "/bulk/" in path:
            ref = "lote-%s" % (len(self.batches) + 1)
            self.batches[ref] = (path.rsplit("/", 1)[1], data["tlqvCodes"], data["dryRun"])
            return {"batchId": ref, "dryRun": data["dryRun"], "totalQueued": len(data["tlqvCodes"]), "tlqvCodes": data["tlqvCodes"]}
        if "/bulk/" in path:
            return self._batch(path.rsplit("/", 1)[1])
        return {"items": [], "total": 0}

    def _invoice(self, code, dry_run):
        if code in self.blocked:
            return {"status": "blocked", "dryRun": dry_run, "blockers": [{"code": "ALREADY_BILLED", "message": "Ya tiene factura."}]}
        body = {"status": "completed", "dryRun": dry_run, "invoiceBuild": {"invoice": {"letter": "B", "items": [
            {"description": "Producto", "quantity": 1, "unitPrice": 1500.5}]}}}
        if not dry_run:
            body["createdInvoice"] = {"invoice": {"numeroDocumento": "B-1-" + code}}
        return body

    def _credit_note(self, code, dry_run):
        body = {"status": "skipped" if dry_run else "created", "tlqvCode": code, "dryRun": dry_run, "blockers": [],
                "cancelledInvoice": {"numeroDocumento": "B-1", "importeTotal": 99}}
        if not dry_run:
            body["createdNotaCredito"] = {"invoice": {"numeroDocumento": "NC-1"}}
        return body

    def _batch(self, ref):
        if ref not in self.batches:
            return {"found": False}
        kind, codes, dry_run = self.batches[ref]
        jobs = []
        for code in codes:
            job = {"tlqvCode": code, "state": "waiting"}
            if not self.pending:
                blocked = code in self.blocked
                job = {"tlqvCode": code, "state": "completed", "blockerCodes": ["ALREADY_BILLED"] if blocked else []}
                if kind == "entrega-en-el-dia":
                    job.update(status="blocked" if blocked else "ready" if dry_run else "completed", totalAmount=10,
                               stoppedAt="invoice" if blocked else None)
                elif kind == "nota-credito":
                    job.update(status="blocked" if blocked else "skipped" if dry_run else "created", created=not (dry_run or blocked))
                else:
                    job.update(status="blocked" if blocked else "completed", created=not (dry_run or blocked))
            jobs.append(job)
        counts = {"waiting" if self.pending else "completed": len(jobs)}
        return {"found": True, "totalJobs": len(jobs), "counts": counts, "jobs": jobs,
                "results": {"pending": len(jobs) if self.pending else 0}}


@tagged("post_install", "-at_install")
class TestLqaMcp(HttpCase):
    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].set_param("lqa_admin_panel.mcp_base_url", BASE)
        self.user = new_test_user(self.env, "mcp_user", groups="base.group_user,lqa_admin_panel.group_lqa_commercial_user", password="mcp_user_pw")
        self.admin = new_test_user(
            self.env, "mcp_admin", groups="base.group_user,lqa_admin_panel.group_lqa_admin", password="mcp_admin_pw"
        )
        params = self.env["ir.config_parameter"]
        params.set_param("lqa_admin_panel.accounting_invoice_api_key", "test")
        params.set_param("lqa_admin_panel.accounting_madre_api_key", "test")
        self.api = FakeInvoiceApi()
        patcher = patch("odoo.addons.lqa_admin_panel.models.accounting_arca.requests.request", self.api)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- ayudas ---------------------------------------------------------
    def _params(self, **changes):
        params = {
            "response_type": "code", "client_id": CLIENT, "redirect_uri": WEB, "state": "xyz",
            "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": BASE + "/mcp",
        }
        params.update(changes)
        return {key: value for key, value in params.items() if value is not None}

    def _get(self, **changes):
        return self.url_open(
            "/mcp/oauth/authorize?" + urlencode(self._params(**changes)), allow_redirects=False
        )

    def _approve(self, decision="allow", **changes):
        page = self._get(**changes)
        self.assertEqual(page.status_code, 200, page.text)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        response = self.url_open(
            "/mcp/oauth/authorize",
            data=dict(self._params(**changes), csrf_token=csrf, decision=decision),
            allow_redirects=False,
        )
        self.assertEqual(response.status_code, 303, response.text)
        return response.headers["Location"]

    def _code(self, **changes):
        self.authenticate("mcp_user", "mcp_user_pw")
        return parse_qs(urlsplit(self._approve(**changes)).query)["code"][0]

    def _token(self, **data):
        return self.url_open("/mcp/oauth/token", data=dict({"client_id": CLIENT}, **data))

    def _exchange(self, code, **changes):
        return self._token(**dict({
            "grant_type": "authorization_code", "code": code, "redirect_uri": WEB,
            "code_verifier": VERIFIER, "resource": BASE + "/mcp",
        }, **changes))

    def _connect(self, login="mcp_user"):
        self.authenticate(login, login + "_pw")
        code = parse_qs(urlsplit(self._approve()).query)["code"][0]
        tokens = self._exchange(code).json()
        self.logout()
        return tokens

    def _rpc(self, token, method, params=None, headers=None, **extra):
        message = dict({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, **extra)
        return self.url_open("/mcp", data=json.dumps(message), headers=dict({
            "Content-Type": "application/json", "Authorization": "Bearer %s" % token,
        }, **(headers or {})))

    def _tool(self, token, name, error=False, **arguments):
        result = self._rpc(token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
        text = result["content"][0]["text"]
        self.assertEqual(result["isError"], error, text)
        return text if error else json.loads(text)

    # -- descubrimiento -------------------------------------------------
    def test_discovery(self):
        response = self.url_open("/mcp", data="{}", headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 401)
        self.assertIn(BASE + "/.well-known/oauth-protected-resource/mcp", response.headers["WWW-Authenticate"])
        for path in ("", "/mcp"):
            data = self.url_open("/.well-known/oauth-protected-resource" + path).json()
            self.assertEqual(data["resource"], BASE + "/mcp")
            self.assertEqual(data["authorization_servers"], [BASE])
        data = self.url_open("/.well-known/oauth-authorization-server").json()
        self.assertEqual(data["issuer"], BASE)
        self.assertEqual(data["code_challenge_methods_supported"], ["S256"])
        self.assertTrue(data["client_id_metadata_document_supported"])
        self.assertIn("none", data["token_endpoint_auth_methods_supported"])

    # -- autorizacion ---------------------------------------------------
    def test_authorize_asks_for_login_and_comes_back(self):
        location = self._get().headers["Location"]
        self.assertIn("/web/login", location)
        back = parse_qs(urlsplit(location).query)["redirect"][0]
        self.assertEqual(parse_qs(urlsplit(back).query)["code_challenge"], [CHALLENGE])

    def test_authorize_rejects_strangers_without_redirecting(self):
        self.authenticate("mcp_user", "mcp_user_pw")
        for changes in (
            {"client_id": "https://evil.test/client"}, {"client_id": "https://claude.ai.evil.test/x"},
            {"client_id": "https://claude.ai@evil.test/x"}, {"client_id": None},
            {"redirect_uri": "https://evil.test/cb"}, {"redirect_uri": WEB + "/../x"},
            {"redirect_uri": "http://localhost.evil.test/callback"},
            {"redirect_uri": "http://localhost:80@evil.test/callback"}, {"redirect_uri": None},
        ):
            response = self._get(**changes)
            self.assertEqual(response.status_code, 400, changes)
            self.assertNotIn("Location", response.headers)

    def test_authorize_errors_go_back_to_claude(self):
        self.authenticate("mcp_user", "mcp_user_pw")
        for changes, error in (
            ({"code_challenge": None}, "invalid_request"),
            ({"code_challenge_method": "plain"}, "invalid_request"),
            ({"resource": "https://otro.test/mcp"}, "invalid_target"),
            ({"response_type": "token"}, "unsupported_response_type"),
        ):
            query = parse_qs(urlsplit(self._get(**changes).headers["Location"]).query)
            self.assertEqual((query["error"], query["state"], query["iss"]), ([error], ["xyz"], [BASE]))

    def test_consent(self):
        self.authenticate("mcp_user", "mcp_user_pw")
        self.assertEqual(self._get().headers["X-Frame-Options"], "DENY")
        self.assertTrue(self._approve(decision="deny").startswith(WEB + "?error=access_denied"))
        self.assertFalse(self.env["lqa.mcp.grant"].search([("user_id", "=", self.user.id)]))
        # Sin el csrf del formulario nadie autoriza por el usuario.
        response = self.url_open(
            "/mcp/oauth/authorize", data=dict(self._params(), decision="allow"), allow_redirects=False
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.env["lqa.mcp.grant"].search([("user_id", "=", self.user.id)]))

    def test_user_without_panel_access_cannot_connect(self):
        new_test_user(self.env, "mcp_portal", groups="base.group_user", password="mcp_portal_pw")
        self.authenticate("mcp_portal", "mcp_portal_pw")
        self.assertEqual(self._get().status_code, 403)

    def test_claude_code_loopback(self):
        uri = "http://localhost:53124/callback"
        code = self._code(redirect_uri=uri)
        self.assertEqual(self._exchange(code, redirect_uri=uri).status_code, 200)

    # -- tokens ---------------------------------------------------------
    def test_code_checks(self):
        for changes in (
            {"code_verifier": "x" * 43}, {"code_verifier": ""}, {"client_id": "https://claude.ai/otro"},
            {"redirect_uri": "http://localhost/callback"}, {"code": "inventado"},
        ):
            response = self._exchange(**dict({"code": self._code()}, **changes))
            self.assertEqual((response.status_code, response.json()["error"]), (400, "invalid_grant"), changes)

    def test_code_is_single_use(self):
        code = self._code()
        access = self._exchange(code).json()["access_token"]
        self.assertEqual(self._rpc(access, "ping").status_code, 200)
        self.assertEqual(self._exchange(code).json()["error"], "invalid_grant")
        self.assertEqual(self._rpc(access, "ping").status_code, 401)

    def test_refresh_rotates_and_detects_reuse(self):
        first = self._connect()
        data = {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}
        second = self._token(**data).json()
        self.assertNotEqual(first["refresh_token"], second["refresh_token"])
        self.assertEqual(self._token(**data).status_code, 200, "reintento dentro del margen")
        self.env["lqa.mcp.token"].search([("used_at", "!=", False)]).write(
            {"used_at": fields.Datetime.now() - timedelta(minutes=5)}
        )
        self.assertEqual(self._token(**data).json()["error"], "invalid_grant")
        self.assertEqual(self._rpc(second["access_token"], "ping").status_code, 401)

    def test_secrets_are_hashed(self):
        tokens = self._connect()
        stored = self.env["lqa.mcp.token"].search([]).mapped("token_hash")
        self.assertNotIn(tokens["access_token"], stored)
        self.assertNotIn(tokens["refresh_token"], stored)

    def test_access_ends(self):
        token = self._connect()["access_token"]
        refresh = self._connect()
        self.assertEqual(self._rpc(refresh["refresh_token"], "ping").status_code, 401)
        self.env["lqa.mcp.token"].search([("kind", "=", "access")]).write(
            {"expires_at": fields.Datetime.now() - timedelta(seconds=1)}
        )
        self.assertEqual(self._rpc(token, "ping").status_code, 401)
        token = self._connect()["access_token"]
        self.user.active = False
        self.assertEqual(self._rpc(token, "ping").status_code, 401)
        self.user.active = True
        self.assertEqual(self._rpc(token, "ping").status_code, 200)
        group = self.env.ref("lqa_admin_panel.group_lqa_commercial_user")
        self.user.groups_id = [(3, group.id)]
        self.assertEqual(self._rpc(token, "ping").status_code, 401, "sin permiso del panel")
        self.user.groups_id = [(4, group.id)]
        self.env["lqa.mcp.grant"].with_user(self.user).search([]).action_revoke()
        self.assertEqual(self._rpc(token, "ping").status_code, 401)

    def test_users_only_see_their_connections(self):
        self._connect()
        other = new_test_user(self.env, "mcp_other", groups="base.group_user,lqa_admin_panel.group_lqa_commercial_user")
        self.assertFalse(self.env["lqa.mcp.grant"].with_user(other).search([]))

    def test_sessions_screen(self):
        grants = self.env["lqa.mcp.grant"]
        self._connect()
        mine = grants.with_user(self.user)
        data = mine.get_sessions()
        self.assertEqual((data["isAdmin"], data["url"]), (False, BASE + "/mcp"))
        self.assertEqual([(row["state"], row["mine"]) for row in data["items"]], [("active", True)])

        other = new_test_user(self.env, "mcp_other", groups="base.group_user,lqa_admin_panel.group_lqa_commercial_user")
        self.assertEqual(grants.with_user(other).get_sessions()["items"], [])
        grant = grants.browse(data["items"][0]["id"])
        with self.assertRaises(AccessError):
            grant.with_user(other).action_revoke()
        self.assertFalse(grant.revoked_at)

        # El administrador ve la de otro y la puede cortar.
        admin = grants.with_user(self.admin)
        row = [one for one in admin.get_sessions()["items"] if one["id"] == grant.id][0]
        self.assertEqual((row["state"], row["mine"], row["userLogin"]), ("active", False, "mcp_user"))
        admin.browse(grant.id).action_revoke()
        self.assertEqual(mine.get_sessions()["items"][0]["state"], "revoked")

    def test_session_without_live_tokens_is_expired(self):
        self._code()
        mine = self.env["lqa.mcp.grant"].with_user(self.user)
        self.assertEqual(mine.get_sessions()["items"][0]["state"], "expired", "login sin terminar")

    # -- protocolo ------------------------------------------------------
    def test_protocol(self):
        token = self._connect()["access_token"]
        result = self._rpc(token, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        result = self._rpc(token, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-11-25")
        self.assertEqual(self._rpc(token, "nada").json()["error"]["code"], -32601)
        note = self.url_open("/mcp", data=json.dumps(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}
        ), headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        self.assertEqual((note.status_code, note.text), (202, ""))
        # Un cliente nuevo tiene que caer a initialize: 400 sin error "moderno".
        response = self._rpc(token, "tools/list", headers={"MCP-Protocol-Version": "2026-07-28"})
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (400, -32600))
        self.assertEqual(self._rpc(token, "ping", headers={"Origin": "https://evil.test"}).status_code, 403)
        self.assertEqual(self.url_open("/mcp").status_code, 405)

    def test_cookie_is_not_enough(self):
        self.authenticate("admin", "admin")
        self.assertEqual(self._rpc("inventado", "tools/list").status_code, 401)

    # -- herramientas ---------------------------------------------------
    def test_tools_list(self):
        token = self._connect()["access_token"]
        tools = {tool["name"]: tool for tool in self._rpc(token, "tools/list").json()["result"]["tools"]}
        self.assertEqual(set(tools), set(TOOLS) - ADMIN_ONLY)
        for name, tool in tools.items():
            self.assertTrue(hasattr(self.env["lqa.mcp.tools"], "_tool_" + name))
            self.assertEqual(tool["annotations"]["readOnlyHint"], TOOLS[name][0] == READ)
            self.assertEqual(tool["annotations"]["destructiveHint"], name.endswith("_emitir"))
        admin = self._connect("mcp_admin")["access_token"]
        self.assertEqual(
            {tool["name"] for tool in self._rpc(admin, "tools/list").json()["result"]["tools"]}, set(TOOLS)
        )

    def test_unknown_tools_cannot_be_called(self):
        token = self._connect()["access_token"]
        for name in ("create_invoice_from_tlqv", "_mcp_list", "unlink", None, ["venta_consultar"], "notas_credito_emitir"):
            response = self._rpc(token, "tools/call", {"name": name}).json()
            self.assertEqual(response["error"]["code"], -32602, name)

    def test_arguments(self):
        token = self._connect()["access_token"]
        for name, arguments in (
            ("comprobantes_buscar", {"limite": 500}), ("comprobantes_buscar", {"limite": "20"}),
            ("comprobantes_buscar", {"otra": 1}), ("comprobantes_buscar", {"tipo": "X"}),
            ("facturas_simular", {"tlqvs": "TLQV-1"}), ("facturas_simular", {"tlqvs": []}),
            ("facturas_simular", {"tlqvs": ["hola"]}), ("facturas_simular", {"tlqvs": ["TLQV-1"], "fecha": "2020-01-01"}),
            ("facturas_simular", {"tlqvs": ["TLQV-1"], "fecha": "2999-01-01"}), ("venta_consultar", {}),
        ):
            self._tool(token, name, error=True, **arguments)
        self.assertEqual(self.api.emitted, [])

    def test_reads(self):
        token = self._connect()["access_token"]
        self._tool(token, "administracion_resumen")
        self._tool(token, "comprobantes_buscar", tlqv="22281")
        self._tool(token, "ventas_frenadas")
        self._tool(token, "facturas_historial")
        self._tool(token, "lotes_listar")
        self._tool(token, "lotes_listar", tipo="entrega_en_el_dia")
        self._tool(token, "lotes_listar", tipo="notas_credito")
        self._tool(token, "clientes_con_problemas")
        self._tool(token, "venta_consultar", tlqv="TLQV-22281")

    # -- simular y emitir -------------------------------------------------
    def test_single_invoice(self):
        token = self._connect()["access_token"]
        preview = self._tool(token, "facturas_simular", tlqvs=["TLQV-1"])
        self.assertEqual((preview["estado"], preview["importe_total"]), ("lista", 1500.5))
        self.assertEqual(self.api.emitted, [], "simular no emite")
        # Otra venta, otro codigo u otra herramienta: no.
        self._tool(token, "facturas_emitir", error=True, codigo=preview["codigo"], tlqvs=["TLQV-2"])
        self._tool(token, "facturas_emitir", error=True, codigo="inventado", tlqvs=["TLQV-1"])
        self._tool(token, "entrega_en_el_dia_emitir", error=True, codigo=preview["codigo"], tlqvs=["TLQV-1"])
        other = self._connect("mcp_admin")["access_token"]
        self._tool(other, "facturas_emitir", error=True, codigo=preview["codigo"], tlqvs=["TLQV-1"])
        self.assertEqual(self.api.emitted, [])

        result = self._tool(token, "facturas_emitir", codigo=preview["codigo"], tlqvs=["TLQV-1"])
        self.assertEqual(result["ventas"][0]["numero"], "B-1-TLQV-1")
        self.assertIn("ya se usó", self._tool(
            token, "facturas_emitir", error=True, codigo=preview["codigo"], tlqvs=["TLQV-1"]
        ))
        self.assertEqual(len(self.api.emitted), 1)
        job = self.env["lqa.accounting.invoice.creation.job"].search([("dry_run", "=", False)], limit=1)
        self.assertEqual(job.user_id, self.user, "queda a nombre de quien lo pidio")

    def test_blocked_sale_cannot_be_emitted(self):
        token = self._connect()["access_token"]
        preview = self._tool(token, "facturas_simular", tlqvs=["TLQV-9"])
        self.assertEqual((preview["estado"], preview["ventas"][0]["motivo"]), ("nada_para_emitir", "Ya tiene factura."))
        self._tool(token, "facturas_emitir", error=True, codigo=preview["codigo"], tlqvs=["TLQV-9"])
        self.assertEqual(self.api.emitted, [])

    def test_simulation_expires(self):
        token = self._connect()["access_token"]
        code = self._tool(token, "facturas_simular", tlqvs=["TLQV-1"])["codigo"]
        self.env["lqa.mcp.operation"].search([("code", "=", code)]).ready_at -= timedelta(minutes=31)
        self.assertIn("venció", self._tool(token, "facturas_emitir", error=True, codigo=code, tlqvs=["TLQV-1"]))
        self.assertEqual(self.api.emitted, [])

    def _batch_flow(self, login, simulate, emit):
        token = self._connect(login)["access_token"]
        self.api.pending = True
        code = self._tool(token, simulate, tlqvs=["TLQV-1", "TLQV-2", "TLQV-9"])["codigo"]
        self.assertEqual(self._tool(token, "operacion_ver", codigo=code)["estado"], "en_curso")
        self._tool(token, emit, error=True, codigo=code, tlqvs=["TLQV-1"])
        self.api.pending = False
        # Aunque ya termino, hay que haberla mirado antes de emitir.
        self._tool(token, emit, error=True, codigo=code, tlqvs=["TLQV-1"])
        preview = self._tool(token, "operacion_ver", codigo=code)
        self.assertEqual(preview["totales"], {"lista": 2, "frenada": 1})
        self._tool(token, emit, error=True, codigo=code, tlqvs=["TLQV-1", "TLQV-9"])
        self.assertEqual(self.api.emitted, [])
        # Se puede aprobar solo una parte.
        self._tool(token, emit, codigo=code, tlqvs=["TLQV-2"])
        result = self._tool(token, "operacion_ver", codigo=code)
        self.assertEqual((result["estado"], result["totales"]), ("terminada", {"emitida": 1}))
        self.assertEqual([codes for _path, codes in self.api.emitted], [["TLQV-2"]])

    def test_invoice_batch(self):
        self._batch_flow("mcp_user", "facturas_simular", "facturas_emitir")

    def test_credit_note_batch(self):
        self._batch_flow("mcp_admin", "notas_credito_simular", "notas_credito_emitir")

    def test_same_day_batch(self):
        self._batch_flow("mcp_user", "entrega_en_el_dia_simular", "entrega_en_el_dia_emitir")

    def test_single_credit_note(self):
        token = self._connect("mcp_admin")["access_token"]
        preview = self._tool(token, "notas_credito_simular", tlqvs=["TLQV-1"])
        self.assertEqual(preview["ventas"][0]["anula_factura"], "B-1")
        result = self._tool(token, "notas_credito_emitir", codigo=preview["codigo"], tlqvs=["TLQV-1"])
        self.assertEqual(result["ventas"][0]["numero"], "NC-1")

    def test_unknown_outcome_is_held(self):
        token = self._connect()["access_token"]
        for codes in (["TLQV-1"], ["TLQV-3", "TLQV-4"]):
            code = self._tool(token, "facturas_simular", tlqvs=codes)["codigo"]
            self._tool(token, "operacion_ver", codigo=code)
            self.api.fail = "timeout"
            result = self._tool(token, "facturas_emitir", codigo=code, tlqvs=codes)
            self.assertEqual(result["estado"], "revisar_en_xubio")
            self.assertTrue(all(line["no_reintentar"] for line in result["ventas"]))
            self.api.fail = None
            self.assertIn("Buscá el comprobante en Xubio", self._tool(token, "facturas_simular", error=True, tlqvs=codes))
            self._tool(token, "entrega_en_el_dia_simular", error=True, tlqvs=codes)
        self.assertEqual(len(self.api.emitted), 2)
        # Las demas ventas siguen andando.
        self._tool(token, "facturas_simular", tlqvs=["TLQV-5"])

    def test_interrupted_emission_is_unknown(self):
        token = self._connect()["access_token"]
        code = self._tool(token, "facturas_simular", tlqvs=["TLQV-1"])["codigo"]
        operation = self.env["lqa.mcp.operation"].search([("code", "=", code)])
        operation.write({
            "state": "emitting", "emitted_at": fields.Datetime.now(),
            "emission_json": json.dumps([{"tlqv": "TLQV-1", "resultado": "pendiente"}]),
        })
        self.assertEqual(self._tool(token, "operacion_ver", codigo=code)["estado"], "en_curso")
        self._tool(token, "facturas_simular", error=True, tlqvs=["TLQV-1"])
        operation.emitted_at -= timedelta(minutes=11)
        self.assertEqual(self._tool(token, "operacion_ver", codigo=code)["estado"], "revisar_en_xubio")
        self._tool(token, "facturas_simular", error=True, tlqvs=["TLQV-1"])

    def test_screen_follows_emissions_not_simulations(self):
        token = self._connect()["access_token"]
        self.api.pending = True
        code = self._tool(token, "facturas_simular", tlqvs=["TLQV-1", "TLQV-2"])["codigo"]
        self.api.pending = False
        operations = self.env["lqa.mcp.operation"].with_user(self.admin)
        self.assertEqual(operations.get_operations()[0]["state"], "simulating")
        self._tool(token, "operacion_ver", codigo=code)
        self._tool(token, "facturas_emitir", codigo=code, tlqvs=["TLQV-1", "TLQV-2"])
        self.assertEqual(operations.get_operations()[0]["state"], "done")

    def test_operations_screen(self):
        token = self._connect()["access_token"]
        self._tool(token, "facturas_simular", tlqvs=["TLQV-1"])
        operations = self.env["lqa.mcp.operation"]
        rows = operations.with_user(self.user).get_operations()
        self.assertEqual([(row["state"], row["total"], row["amount"]) for row in rows], [("ready", 1, 1500.5)])
        self.assertEqual(len(operations.with_user(self.admin).get_operations()), 1)
        other = new_test_user(self.env, "mcp_third", groups="base.group_user,lqa_admin_panel.group_lqa_commercial_user")
        self.assertEqual(operations.with_user(other).get_operations(), [])
