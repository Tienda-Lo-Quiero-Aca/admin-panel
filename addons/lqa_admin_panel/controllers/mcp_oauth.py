"""Servidor OAuth 2.1 minimo para que Claude entre con el usuario del panel.

Solo habla con Claude. El client_id es la URL de un documento publicado en
claude.ai (Client ID Metadata Document) y el codigo solo vuelve a las
direcciones que Claude documenta. Como estan fijas aca, no hay registro
abierto de clientes ni hace falta bajar una URL que mande un desconocido.
https://claude.com/docs/connectors/building/authentication
"""
import base64
import hashlib
import hmac
import logging
import re
from urllib.parse import urlencode, urlsplit

from odoo import fields, http
from odoo.http import request

_logger = logging.getLogger(__name__)

SCOPE = "administracion"
CLAUDE_HOST = "claude.ai"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1")
AUTHORIZE_PARAMS = (
    "response_type", "client_id", "redirect_uri", "state", "scope",
    "code_challenge", "code_challenge_method", "resource",
)


def base_url():
    return request.env["ir.config_parameter"].sudo().get_param("lqa_admin_panel.mcp_base_url", "").rstrip("/")


def resource_url():
    return base_url() + "/mcp"


def client_allowed(client_id):
    try:
        url = urlsplit(client_id or "")
        return url.scheme == "https" and url.netloc == CLAUDE_HOST and len(url.path) > 1
    except ValueError:
        return False


def redirect_kind(uri):
    """"web", "local" o None si no es una direccion de Claude."""
    if uri == CLAUDE_CALLBACK:
        return "web"
    # Claude Code escucha en un puerto al azar de la propia maquina.
    if re.fullmatch(r"http://(localhost|127\.0\.0\.1)(:\d{1,5})?/callback", uri or ""):
        return "local"
    return None


class LqaMcpOAuth(http.Controller):
    # ------------------------------------------------------------------
    # Descubrimiento
    # ------------------------------------------------------------------
    @http.route(
        ["/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"],
        type="http", auth="public", methods=["GET"], csrf=False, save_session=False,
    )
    def protected_resource(self, **_params):
        return request.make_json_response({
            "resource": resource_url(),
            "resource_name": "Panel Lo Quiero Acá",
            "authorization_servers": [base_url()],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
        })

    @http.route(
        "/.well-known/oauth-authorization-server",
        type="http", auth="public", methods=["GET"], csrf=False, save_session=False,
    )
    def authorization_server(self, **_params):
        base = base_url()
        return request.make_json_response({
            "issuer": base,
            "authorization_endpoint": base + "/mcp/oauth/authorize",
            "token_endpoint": base + "/mcp/oauth/token",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": [SCOPE],
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
        })

    # ------------------------------------------------------------------
    # Autorizacion
    # ------------------------------------------------------------------
    def _page(self, template, values, status=200):
        response = request.render(template, values, status=status)
        # Sin esto otra web podria meter el boton Autorizar en un iframe.
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def _back(self, params, **values):
        values["iss"] = base_url()
        if params.get("state"):
            values["state"] = params["state"]
        return request.redirect("%s?%s" % (params["redirect_uri"], urlencode(values)), local=False)

    # csrf=True es el default: aplica al POST del formulario.
    @http.route("/mcp/oauth/authorize", type="http", auth="user", methods=["GET", "POST"])
    def authorize(self, decision=None, **kwargs):
        params = {key: kwargs[key] for key in AUTHORIZE_PARAMS if kwargs.get(key)}
        kind = redirect_kind(params.get("redirect_uri"))
        # Con el cliente o el retorno mal no se redirige a ningun lado.
        if not client_allowed(params.get("client_id")) or not kind:
            return self._page("lqa_admin_panel.mcp_oauth_error", {
                "message": "El pedido no viene de Claude. Volvé a conectar desde Claude.",
            }, status=400)
        if not request.env.user.has_group("lqa_admin_panel.group_lqa_commercial_user"):
            return self._page("lqa_admin_panel.mcp_oauth_error", {
                "message": "Tu usuario no tiene permiso de Administración en el panel.",
            }, status=403)

        if params.get("response_type") != "code":
            return self._back(params, error="unsupported_response_type")
        if params.get("code_challenge_method") != "S256" or not re.fullmatch(
            r"[A-Za-z0-9_-]{43}", params.get("code_challenge") or ""
        ):
            return self._back(params, error="invalid_request", error_description="PKCE S256 required")
        if params.get("resource", resource_url()) != resource_url():
            return self._back(params, error="invalid_target")

        client_name = "Claude Code" if kind == "local" else "Claude"
        if request.httprequest.method != "POST":
            here = "/mcp/oauth/authorize?" + urlencode(params)
            return self._page("lqa_admin_panel.mcp_oauth_consent", {
                "client_name": client_name,
                "user_name": "%s (%s)" % (request.env.user.name, request.env.user.login),
                "redirect_label": "Claude Code, en esta computadora" if kind == "local" else CLAUDE_HOST,
                "params": params,
                "can_credit_notes": request.env.user.has_group("lqa_admin_panel.group_lqa_admin"),
                "switch_url": "/web/session/logout?" + urlencode({"redirect": here}),
            })

        if decision != "allow":
            return self._back(params, error="access_denied")

        grant = request.env["lqa.mcp.grant"].sudo().create({
            "user_id": request.env.user.id,
            "client_id": params["client_id"],
            "client_name": client_name,
            "scope": SCOPE,
            "resource": resource_url(),
        })
        code = request.env["lqa.mcp.token"].sudo()._issue(
            grant, "code",
            redirect_uri=params["redirect_uri"],
            code_challenge=params["code_challenge"],
        )
        _logger.info("MCP: %s autorizo a %s", request.env.user.login, client_name)
        return self._back(params, code=code)

    # ------------------------------------------------------------------
    # Tokens
    # ------------------------------------------------------------------
    def _token_error(self, error, description=""):
        return request.make_json_response(
            {"error": error, "error_description": description},
            headers={"Cache-Control": "no-store"}, status=400,
        )

    @http.route(
        "/mcp/oauth/token", type="http", auth="public", methods=["POST"], csrf=False, save_session=False,
    )
    def token(self, **params):
        grant_type = params.get("grant_type")
        if grant_type not in ("authorization_code", "refresh_token"):
            return self._token_error("unsupported_grant_type")
        if params.get("resource", resource_url()) != resource_url():
            return self._token_error("invalid_target")

        tokens = request.env["lqa.mcp.token"].sudo()
        is_code = grant_type == "authorization_code"
        raw = params.get("code" if is_code else "refresh_token")
        token = tokens._find(raw, "code" if is_code else "refresh", lock=True) if raw else tokens
        now = fields.Datetime.now()
        if not token or token.grant_id.client_id != params.get("client_id"):
            return self._token_error("invalid_grant")
        grant = token.grant_id

        if token.used_at and (is_code or now - token.used_at > tokens.REFRESH_GRACE):
            _logger.warning("MCP: token reusado, se revoca la conexion %s", grant.id)
            grant._revoke()
            return self._token_error("invalid_grant")
        if token.expires_at < now or not grant._usable():
            return self._token_error("invalid_grant")

        if is_code:
            verifier = params.get("code_verifier") or ""
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode()).digest()
            ).rstrip(b"=").decode()
            if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier) or not hmac.compare_digest(
                challenge, token.code_challenge or ""
            ):
                return self._token_error("invalid_grant", "PKCE verification failed")
            if params.get("redirect_uri") != token.redirect_uri:
                return self._token_error("invalid_grant", "redirect_uri mismatch")

        if not token.used_at:
            token.used_at = now
        return request.make_json_response({
            "access_token": tokens._issue(grant, "access"),
            "token_type": "Bearer",
            "expires_in": int(tokens.ACCESS_TTL.total_seconds()),
            "refresh_token": tokens._issue(grant, "refresh"),
            "scope": grant.scope,
        }, headers={"Cache-Control": "no-store"})
