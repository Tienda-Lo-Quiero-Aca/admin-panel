import hashlib
import secrets
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError


def _digest(value):
    return hashlib.sha256((value or "").encode()).hexdigest()


class LqaMcpGrant(models.Model):
    """Una conexion autorizada: este usuario, desde este cliente."""

    _name = "lqa.mcp.grant"
    _description = "Conexion de Claude al panel"
    _order = "id desc"
    _rec_name = "client_name"

    user_id = fields.Many2one("res.users", string="Usuario", required=True, ondelete="cascade", index=True)
    client_id = fields.Char(required=True)
    client_name = fields.Char(string="Cliente")
    scope = fields.Char(string="Permisos", required=True)
    resource = fields.Char(required=True)
    last_used_at = fields.Datetime(string="Último uso")
    revoked_at = fields.Datetime(string="Revocada")
    token_ids = fields.One2many("lqa.mcp.token", "grant_id")

    def _revoke(self):
        self.token_ids.unlink()
        self.filtered(lambda grant: not grant.revoked_at).write({"revoked_at": fields.Datetime.now()})

    def action_revoke(self):
        # Cada uno corta las suyas; el administrador, cualquiera.
        self.check_access("read")
        if not self.env.user.has_group("lqa_admin_panel.group_lqa_admin") and any(
            grant.user_id != self.env.user for grant in self
        ):
            raise AccessError(_("Solo podés revocar tus propias conexiones."))
        self.sudo()._revoke()
        return True

    # ------------------------------------------------------------------
    # Pantalla de conexiones
    # ------------------------------------------------------------------
    SESSIONS_LIMIT = 300

    @api.model
    def get_sessions(self):
        """Las conexiones que este usuario puede ver: las suyas o, si es
        administrador, todas. El filtro lo pone la regla de acceso, no esto."""
        grants = self.search([], limit=self.SESSIONS_LIMIT)
        live = self.env["lqa.mcp.token"].sudo().search([
            ("grant_id", "in", grants.ids),
            ("kind", "in", ["access", "refresh"]),
            ("used_at", "=", False),
            ("expires_at", ">", fields.Datetime.now()),
        ]).grant_id
        items = []
        for grant in grants.sudo():
            if grant.revoked_at:
                state = "revoked"
            elif grant in live and grant._usable():
                state = "active"
            else:
                # 30 dias sin uso, un login sin terminar o un usuario dado
                # de baja: no se revoco, pero ya no entra.
                state = "expired"
            items.append({
                "id": grant.id,
                "client": grant.client_name or "Claude",
                "userId": grant.user_id.id,
                "userName": grant.user_id.name or "",
                "userLogin": grant.user_id.login or "",
                "mine": grant.user_id == self.env.user,
                "state": state,
                "createdAt": fields.Datetime.to_string(grant.create_date),
                "lastUsedAt": fields.Datetime.to_string(grant.last_used_at) or "",
                "revokedAt": fields.Datetime.to_string(grant.revoked_at) or "",
            })
        base_url = self.env["ir.config_parameter"].sudo().get_param("lqa_admin_panel.mcp_base_url", "")
        return {
            "items": items,
            "isAdmin": self.env.user.has_group("lqa_admin_panel.group_lqa_admin"),
            "url": base_url.rstrip("/") + "/mcp",
        }

    def _usable(self):
        """La conexion sirve mientras el usuario siga activo y con acceso al
        panel: sacarle el permiso la corta en la llamada siguiente."""
        self.ensure_one()
        return (
            not self.revoked_at
            and self.user_id.active
            and self.user_id.has_group("lqa_admin_panel.group_lqa_commercial_user")
        )


class LqaMcpToken(models.Model):
    """Codigos y tokens. Se guarda solo el hash: con la base no alcanza
    para entrar."""

    _name = "lqa.mcp.token"
    _description = "Token MCP"

    CODE_TTL = timedelta(minutes=2)
    ACCESS_TTL = timedelta(hours=1)
    REFRESH_TTL = timedelta(days=30)
    # Si la respuesta del refresh se pierde, Claude reintenta con el mismo
    # token. Pasado este margen, un refresh repetido se trata como robado.
    REFRESH_GRACE = timedelta(seconds=60)

    grant_id = fields.Many2one("lqa.mcp.grant", required=True, ondelete="cascade", index=True)
    kind = fields.Selection(
        [("code", "Código"), ("access", "Acceso"), ("refresh", "Renovación")], required=True
    )
    token_hash = fields.Char(required=True, index=True)
    expires_at = fields.Datetime(required=True, index=True)
    used_at = fields.Datetime()
    redirect_uri = fields.Char()
    code_challenge = fields.Char()

    _sql_constraints = [("token_hash_unique", "unique(token_hash)", "Token repetido.")]

    @api.model
    def _issue(self, grant, kind, **values):
        raw = secrets.token_urlsafe(32)
        ttl = {"code": self.CODE_TTL, "access": self.ACCESS_TTL, "refresh": self.REFRESH_TTL}[kind]
        self.create(
            dict(
                values,
                grant_id=grant.id,
                kind=kind,
                token_hash=_digest(raw),
                expires_at=fields.Datetime.now() + ttl,
            )
        )
        return raw

    @api.model
    def _find(self, raw, kind, lock=False):
        token = self.search([("token_hash", "=", _digest(raw)), ("kind", "=", kind)], limit=1)
        if token and lock:
            # Dos canjes simultaneos del mismo codigo: el segundo espera y,
            # al reintentar, ya lo ve usado.
            self.env.cr.execute("SELECT id FROM lqa_mcp_token WHERE id = %s FOR UPDATE", [token.id])
            token.invalidate_recordset()
        return token

    @api.autovacuum
    def _gc_expired(self):
        self.sudo().search([("expires_at", "<", fields.Datetime.now() - timedelta(days=1))]).unlink()
