"""2.10.0: konnektorlar — tashqi xizmatlar (Notion, HubSpot, Google Sheets/Drive, Bitrix24 …) MCP orqali.

Rahbar panelda konnektor qo'shadi → ulaydi (OAuth yoki token) → «Asboblar» ro'yxatini oladi → har bir asbob uchun:
yoqilganmi, qaysi rollar ishlatadi, rahbar tasdig'i kerakmi. Yangi asboblar doim O'CHIQ keladi.

Xavfsizlik qoidalari (sozlab o'chirib bo'lmaydi):
- Ma'lumotni o'zgartiradigan / yuboradigan asbob (yozish) HAR DOIM rahbar tasdig'idan keyin bajariladi.
  O'qish asbobini ham tasdiqli qilish mumkin. Asbob turi nomidan va server belgisidan aniqlanadi; shubha bo'lsa — yozish.
- Tasdiq kutayotgan amal 24 soatdan keyin eskiradi va bajarilmaydi.
- Token/parollar faqat shifrlangan holda saqlanadi va API'dan hech qachon qaytmaydi (faqat oxirgi 4 belgisi).
- Asbob natijasi AI'ga «ishonchsiz ma'lumot» deb beriladi — uning ichidagi buyruqlarga amal qilinmaydi.
- Faqat masofaviy https serverlar; begona stdio serverlar yo'q. Yagona istisno — o'rnatilgan «Kompyuter»
  konnektori (3.4.0, local://computer): u faqat HR-Agent'ning o'z kodini ishlatadi, yozish asboblari tasdiqli.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from ..store import _load_key, seal, unseal
from . import oauth
from .catalog import BY_SLUG
from .mcp import AuthRequired, MCPClient, MCPError, ToolResult, check_url
from .. import computer as _computer

if TYPE_CHECKING:
    from ..db import DB

log = logging.getLogger(__name__)

AUTHS = ("oauth", "oauth_client", "token", "header", "none")
MAX_CONNECTORS = 50
MAX_ARGS_CHARS = 20_000
MAX_RESULT_CHARS = 20_000
PENDING_TTL = timedelta(hours=24)
OAUTH_STATE_TTL = 600
REFRESH_EARLY = 120          # token tugashidan shuncha soniya oldin yangilanadi

SCHEMA = """
CREATE TABLE IF NOT EXISTS connectors (          -- 2.10.0: MCP konnektorlar
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    template    TEXT NOT NULL DEFAULT 'custom',
    url         TEXT NOT NULL,
    auth        TEXT NOT NULL DEFAULT 'token',     -- oauth | oauth_client | token | header | none
    header_name TEXT NOT NULL DEFAULT '',
    secret      TEXT NOT NULL DEFAULT '',          -- shifrlangan JSON (token, client_id, refresh_token …)
    enabled     INTEGER NOT NULL DEFAULT 1,
    tools       TEXT NOT NULL DEFAULT '[]',        -- JSON: serverdagi asboblar (oxirgi yangilash)
    rules       TEXT NOT NULL DEFAULT '{}',        -- JSON: {asbob: {on, roles, approval}}
    last_sync   TEXT,
    last_error  TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS connector_calls (     -- asbob chaqiruvlari va rahbar tasdig'i navbati
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    connector_id INTEGER NOT NULL,
    tool         TEXT NOT NULL,
    args         TEXT NOT NULL DEFAULT '{}',
    role         TEXT NOT NULL DEFAULT '',
    chat_id      INTEGER,
    status       TEXT NOT NULL,                    -- pending | done | failed | denied | expired
    result       TEXT NOT NULL DEFAULT '',
    error        TEXT NOT NULL DEFAULT '',
    requested_at TEXT NOT NULL,
    decided_at   TEXT,
    decided_by   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_connector_calls_status ON connector_calls(status, requested_at);
"""

# --------------------------------------------------------------------------- asbob turi
READ_WORDS = {"get", "list", "search", "find", "fetch", "read", "query", "describe", "lookup", "retrieve", "view",
              "show", "count", "check", "export", "download", "preview", "status", "info", "browse"}
WRITE_WORDS = {"send", "delete", "remove", "create", "update", "write", "post", "pay", "transfer", "charge", "refund",
               "cancel", "archive", "move", "add", "set", "edit", "insert", "upload", "publish", "invite", "share",
               "merge", "close", "complete", "assign", "mark", "reply", "comment", "book", "order", "patch", "put",
               "upsert", "import", "execute", "run", "trigger", "duplicate", "copy", "rename", "approve", "reject",
               "submit", "sign", "schedule", "start", "stop", "enable", "disable", "grant", "revoke", "batch", "append",
               "clear", "restore", "convert", "replace", "modify", "save", "register", "subscribe", "unsubscribe",
               "notify", "message", "email", "sms", "call", "invoke", "deploy", "purge", "drop", "reset"}


def _tokens(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name or "")
    return [t for t in re.split(r"[^a-z0-9]+", name.lower()) if t]


def is_write(tool: dict) -> bool:
    """True — asbob ma'lumotni o'zgartirishi yoki tashqariga yuborishi mumkin. Shubha bo'lsa ham True."""
    words = set(_tokens(tool.get("name", "")))
    if words & WRITE_WORDS:
        return True
    ann = tool.get("annotations") or {}
    if ann.get("destructiveHint") is True:
        return True
    if ann.get("readOnlyHint") is True:
        return False
    return not (words & READ_WORDS)


class ConnectorError(ValueError):
    """Panelga qaytadigan xato: `code` — tarjima kaliti."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _loads(s: str, default: Any) -> Any:
    try:
        v = json.loads(s or "")
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[:n] + f"\n… (yana {len(text) - n} belgi qisqartirildi)"


class ConnectorBook:
    def __init__(self, db: "DB", workspace_dir: Path, *, transport: httpx.AsyncBaseTransport | None = None):
        self.db = db
        self.key_path = Path(workspace_dir) / "connectors.key"
        self.workspace_dir = Path(workspace_dir)
        self.computer_factory = lambda: _computer.Computer(self.workspace_dir)   # testlarda almashtiriladi
        self.transport = transport               # testlar uchun (httpx.MockTransport)
        self._oauth: dict[str, dict] = {}        # state → kutilayotgan OAuth kirishi
        with db.lock:
            db.conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ maxfiy qism
    def _seal(self, data: dict) -> str:
        data = {k: v for k, v in data.items() if v not in ("", None)}
        if not data:
            return ""
        return seal(json.dumps(data), lambda: _load_key(self.key_path, create=True))

    def _secret(self, row: dict) -> dict:
        if not row.get("secret"):
            return {}
        return _loads(unseal(row["secret"], _load_key(self.key_path, create=False)), {})

    def _save_secret(self, cid: int, data: dict) -> None:
        self.db._x("UPDATE connectors SET secret=?, updated_at=? WHERE id=?", (self._seal(data), _now(), cid))

    # ------------------------------------------------------------------ o'qish
    def _row(self, cid: int) -> dict:
        rows = self.db._q("SELECT * FROM connectors WHERE id=?", (cid,))
        if not rows:
            raise ConnectorError("not_found")
        return dict(rows[0])

    def get(self, cid: int) -> dict:
        return self.public(self._row(cid))

    def list(self) -> list[dict]:
        return [self.public(dict(r)) for r in self.db._q("SELECT * FROM connectors ORDER BY id")]

    def public(self, row: dict) -> dict:
        """Panelga ko'rsatiladigan shakl — maxfiy qiymatlarsiz."""
        sec = self._secret(row)
        tools = _loads(row["tools"], [])
        rules = _loads(row["rules"], {})
        out_tools = []
        for t in tools:
            r = rules.get(t["name"], {})
            write = is_write(t)
            out_tools.append({"name": t["name"], "title": t.get("title", ""), "description": t.get("description", "")[:600],
                              "write": write, "on": bool(r.get("on")), "roles": list(r.get("roles") or []),
                              "approval": True if write else bool(r.get("approval"))})
        value = sec.get("token") or sec.get("header_value") or ""
        return {
            "id": row["id"], "name": row["name"], "template": row["template"], "url": row["url"], "auth": row["auth"],
            "header_name": row["header_name"], "enabled": bool(row["enabled"]),
            "secret": {"set": bool(value), "last4": value[-4:] if len(value) >= 12 else ""},
            "client": {"set": bool(sec.get("client_id")), "own": bool(sec.get("client_id")) and not sec.get("dcr")},
            "connected": bool(sec.get("access_token") or value or row["auth"] == "none"),
            "expires_at": int(sec.get("expires_at") or 0),
            "tools": out_tools, "last_sync": row["last_sync"], "last_error": row["last_error"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------ yozish
    def create(self, *, name: str, url: str, auth: str, template: str = "custom", header_name: str = "",
               secret: str = "", client_id: str = "", client_secret: str = "") -> dict:
        if len(self.db._q("SELECT id FROM connectors")) >= MAX_CONNECTORS:
            raise ConnectorError("too_many")
        name, url, auth, header_name = self._clean(name, url, auth, header_name, template)
        now = _now()
        cid = self.db._x("INSERT INTO connectors (name, template, url, auth, header_name, created_at, updated_at) "
                         "VALUES (?,?,?,?,?,?,?)", (name, template if template in BY_SLUG else "custom", url, auth,
                                                    header_name, now, now))
        self._save_secret(cid, self._secret_fields(auth, secret, client_id, client_secret, {}))
        return self.get(cid)

    def update(self, cid: int, **fields: Any) -> dict:
        row = self._row(cid)
        name, url, auth, header_name = self._clean(fields.get("name", row["name"]), fields.get("url", row["url"]),
                                                   fields.get("auth", row["auth"]),
                                                   fields.get("header_name", row["header_name"]), row["template"])
        sec = self._secret(row)
        if url != row["url"] or auth != row["auth"]:
            # boshqa server yoki boshqa kirish usuli — eski tokenlar boshqa joyga yuborilmasin
            sec = {k: v for k, v in sec.items() if k in ("client_id", "client_secret") and auth == row["auth"]
                   and url == row["url"]}
        sec = self._secret_fields(auth, fields.get("secret", ""), fields.get("client_id", ""),
                                  fields.get("client_secret", ""), sec)
        enabled = int(bool(fields.get("enabled", row["enabled"])))
        self.db._x("UPDATE connectors SET name=?, url=?, auth=?, header_name=?, enabled=?, updated_at=? WHERE id=?",
                   (name, url, auth, header_name, enabled, _now(), cid))
        self._save_secret(cid, sec)
        return self.get(cid)

    def disconnect(self, cid: int) -> dict:
        """Tokenlarni o'chiradi (o'z client_id/secret saqlanadi)."""
        row = self._row(cid)
        sec = self._secret(row)
        keep = {k: sec[k] for k in ("client_id", "client_secret") if k in sec and not sec.get("dcr")}
        self._save_secret(cid, keep)
        return self.get(cid)

    def delete(self, cid: int) -> None:
        self._row(cid)
        self.db._x("DELETE FROM connectors WHERE id=?", (cid,))
        self.db._x("UPDATE connector_calls SET status='expired', decided_at=? WHERE connector_id=? AND status='pending'",
                   (_now(), cid))

    @staticmethod
    def _clean(name: str, url: str, auth: str, header_name: str, template: str) -> tuple[str, str, str, str]:
        name = " ".join(str(name or "").split())[:80] or (BY_SLUG.get(template, {}).get("name") or "")
        if not name:
            raise ConnectorError("name_required")
        if template == _computer.TEMPLATE:      # 3.4.0: o'rnatilgan mahalliy konnektor — manzil va kirish qat'iy
            if str(url or "") != _computer.LOCAL_URL or auth != "none":
                raise ConnectorError("bad_url", _computer.LOCAL_URL)
            return name, _computer.LOCAL_URL, "none", ""
        try:
            url = check_url(str(url or ""))
        except MCPError as e:
            raise ConnectorError("bad_url", e.detail) from e
        if auth not in AUTHS:
            raise ConnectorError("bad_auth")
        header_name = str(header_name or "").strip()
        if auth == "header":
            if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", header_name) or header_name.lower() in (
                    "host", "content-type", "content-length", "accept", "mcp-session-id", "mcp-protocol-version"):
                raise ConnectorError("bad_header")
        else:
            header_name = ""
        return name, url, auth, header_name

    @staticmethod
    def _secret_fields(auth: str, secret: str, client_id: str, client_secret: str, sec: dict) -> dict:
        sec = dict(sec)
        secret, client_id, client_secret = (str(x or "").strip() for x in (secret, client_id, client_secret))
        if any(len(x) > 8000 or "\n" in x for x in (secret, client_id, client_secret)):
            raise ConnectorError("bad_secret")
        if auth == "token" and secret:
            sec["token"] = secret
        elif auth == "header" and secret:
            sec["header_value"] = secret
        if auth in ("oauth", "oauth_client") and client_id:
            if client_id != sec.get("client_id"):   # boshqa mijoz — eski tokenlar yaroqsiz
                sec = {}
            sec.update(client_id=client_id, dcr=False)
            if client_secret:
                sec["client_secret"] = client_secret
        return sec

    # ------------------------------------------------------------------ ulanish
    async def _auth_headers(self, row: dict, *, force_refresh: bool = False) -> dict[str, str]:
        sec = self._secret(row)
        auth = row["auth"]
        if auth == "token":
            if not sec.get("token"):
                raise ConnectorError("not_connected")
            return {"Authorization": f"Bearer {sec['token']}"}
        if auth == "header":
            if not sec.get("header_value"):
                raise ConnectorError("not_connected")
            return {row["header_name"]: sec["header_value"]}
        if auth == "none":
            return {}
        if not sec.get("access_token"):
            raise ConnectorError("not_connected")
        exp = int(sec.get("expires_at") or 0)
        if force_refresh or (exp and exp - REFRESH_EARLY < time.time()):
            if not sec.get("refresh_token") or not sec.get("token_endpoint"):
                raise ConnectorError("reauth")
            try:
                tok = await oauth.refresh(sec["token_endpoint"], refresh_token=sec["refresh_token"],
                                          client_id=sec.get("client_id", ""), client_secret=sec.get("client_secret", ""),
                                          resource=sec.get("resource", ""), transport=self.transport)
            except MCPError as e:
                if e.code == "oauth_reauth":
                    self._save_secret(row["id"], {k: v for k, v in sec.items()
                                                  if k not in ("access_token", "refresh_token", "expires_at")})
                    raise ConnectorError("reauth") from e
                raise ConnectorError(e.code, e.detail) from e
            sec.update(tok)
            self._save_secret(row["id"], sec)
        return {"Authorization": f"Bearer {sec['access_token']}"}

    async def _session(self, row: dict, fn):
        """Seans ochib fn(client) ni bajaradi; 401 bo'lsa OAuth tokenni bir marta yangilab qayta urinadi."""
        if row["template"] == _computer.TEMPLATE and row["url"] == _computer.LOCAL_URL:
            async with self.computer_factory() as c:
                return await fn(c)
        for attempt in (0, 1):
            headers = await self._auth_headers(row, force_refresh=attempt == 1)
            try:
                async with MCPClient(row["url"], headers=headers, transport=self.transport) as c:
                    return await fn(c)
            except AuthRequired as e:
                if attempt == 0 and row["auth"] in ("oauth", "oauth_client") and self._secret(row).get("refresh_token"):
                    continue
                raise ConnectorError("reauth" if row["auth"] in ("oauth", "oauth_client") else "auth_failed") from e
        raise ConnectorError("auth_failed")   # pragma: no cover

    async def sync(self, cid: int) -> dict:
        """Serverdan asboblar ro'yxatini oladi. Eski qoidalar saqlanadi, yangi asboblar o'chiq."""
        row = self._row(cid)
        try:
            tools = await self._session(row, lambda c: c.list_tools())
        except (ConnectorError, MCPError) as e:
            code = e.code
            self.db._x("UPDATE connectors SET last_error=?, updated_at=? WHERE id=?", (code, _now(), cid))
            raise ConnectorError(code, getattr(e, "detail", "")) from e
        names = {t["name"] for t in tools}
        rules = {k: v for k, v in _loads(row["rules"], {}).items() if k in names}
        self.db._x("UPDATE connectors SET tools=?, rules=?, last_sync=?, last_error='', updated_at=? WHERE id=?",
                   (json.dumps(tools, ensure_ascii=False), json.dumps(rules), _now(), _now(), cid))
        return self.get(cid)

    def set_rules(self, cid: int, rules: dict, role_slugs: set[str]) -> dict:
        row = self._row(cid)
        tools = {t["name"]: t for t in _loads(row["tools"], [])}
        clean: dict[str, dict] = {}
        for name, r in (rules or {}).items():
            if name not in tools or not isinstance(r, dict):
                continue
            roles = [s for s in (r.get("roles") or []) if isinstance(s, str) and (s == "*" or s in role_slugs)]
            clean[name] = {"on": bool(r.get("on")), "roles": sorted(set(roles))[:100],
                           "approval": True if is_write(tools[name]) else bool(r.get("approval"))}
        self.db._x("UPDATE connectors SET rules=?, updated_at=? WHERE id=?", (json.dumps(clean), _now(), cid))
        return self.get(cid)

    # ------------------------------------------------------------------ OAuth
    async def oauth_start(self, cid: int, redirect_uri: str) -> tuple[str, str]:
        """(brauzerda ochiladigan kirish manzili, state). redirect_uri — panelning /api/connectors/oauth/callback."""
        row = self._row(cid)
        if row["auth"] not in ("oauth", "oauth_client"):
            raise ConnectorError("bad_auth")
        tpl = BY_SLUG.get(row["template"], {})
        sec = self._secret(row)
        try:
            server = await oauth.discover(row["url"], transport=self.transport)
        except MCPError as e:
            fb = tpl.get("oauth_fallback")
            if not fb:
                raise ConnectorError(e.code, e.detail) from e
            server = oauth.OAuthServer(**fb, resource=row["url"])
        if tpl.get("send_resource") is False:
            server.resource = ""
        if not sec.get("client_id") or (sec.get("dcr") and sec.get("redirect_uri") != redirect_uri):
            if row["auth"] == "oauth_client":
                raise ConnectorError("need_client")
            try:
                reg = await oauth.register_client(server, redirect_uri, transport=self.transport)
            except MCPError as e:
                raise ConnectorError("need_client" if e.code == "oauth_need_client" else e.code, e.detail) from e
            sec = {**reg, "dcr": True, "redirect_uri": redirect_uri}
            self._save_secret(cid, sec)
        verifier, challenge = oauth.pkce_pair()
        state = secrets.token_urlsafe(24)
        now = time.time()
        self._oauth = {k: v for k, v in self._oauth.items() if v["exp"] > now}
        self._oauth[state] = {"cid": cid, "verifier": verifier, "redirect_uri": redirect_uri, "exp": now + OAUTH_STATE_TTL,
                              "token_endpoint": server.token_endpoint, "resource": server.resource}
        url = oauth.authorize_url(server, client_id=sec["client_id"], redirect_uri=redirect_uri, state=state,
                                  challenge=challenge, scopes=list(tpl.get("scopes") or []),
                                  extra=tpl.get("auth_extra"))
        return url, state

    def oauth_cancel(self, state: str) -> None:
        self._oauth.pop(state, None)

    async def oauth_finish(self, state: str, code: str) -> dict:
        pend = self._oauth.pop(state, None)
        if not pend or pend["exp"] < time.time():
            raise ConnectorError("oauth_state")
        row = self._row(pend["cid"])
        sec = self._secret(row)
        try:
            tok = await oauth.exchange_code(pend["token_endpoint"], code=code, verifier=pend["verifier"],
                                            client_id=sec.get("client_id", ""),
                                            client_secret=sec.get("client_secret", ""),
                                            redirect_uri=pend["redirect_uri"], resource=pend["resource"],
                                            transport=self.transport)
        except MCPError as e:
            raise ConnectorError(e.code, e.detail) from e
        sec.update(tok, token_endpoint=pend["token_endpoint"], resource=pend["resource"])
        self._save_secret(row["id"], sec)
        try:
            return await self.sync(row["id"])
        except ConnectorError:
            return self.get(row["id"])

    # ------------------------------------------------------------------ rollar uchun
    def tools_for_role(self, role: str) -> list[dict]:
        """Rol ishlata oladigan asboblar (AI ko'rsatmasi uchun). key: «c<id>.<asbob>»."""
        out = []
        for r in self.db._q("SELECT * FROM connectors WHERE enabled=1 ORDER BY id"):
            rules = _loads(r["rules"], {})
            for t in _loads(r["tools"], []):
                rule = rules.get(t["name"]) or {}
                roles = rule.get("roles") or []
                if not rule.get("on") or not ("*" in roles or role in roles):
                    continue
                write = is_write(t)
                out.append({"key": f"c{r['id']}.{t['name']}", "connector": r["name"], "name": t["name"],
                            "description": t.get("description", ""), "input_schema": t.get("input_schema") or {},
                            "write": write, "approval": write or bool(rule.get("approval"))})
        return out

    async def request(self, key: str, args: Any, *, role: str, chat_id: int | None) -> dict:
        """AI chaqiruvi. Qaytadi: {status: done|failed|pending|denied, text, call_id}.
        Ruxsat har safar qayta tekshiriladi (AI ko'rsatmasidagi ro'yxatga ishonilmaydi)."""
        allowed = {t["key"]: t for t in self.tools_for_role(role)}
        tool = allowed.get(key)
        if tool is None:
            return {"status": "denied", "text": "Bu asbob shu rol uchun yoqilmagan.", "call_id": None}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except ValueError:
                return {"status": "failed", "text": "arguments JSON obyekt bo'lishi kerak.", "call_id": None}
        if not isinstance(args, dict):
            return {"status": "failed", "text": "arguments JSON obyekt bo'lishi kerak.", "call_id": None}
        raw = json.dumps(args, ensure_ascii=False)
        if len(raw) > MAX_ARGS_CHARS:
            return {"status": "failed", "text": "arguments juda katta.", "call_id": None}
        cid = int(key[1:].split(".", 1)[0])
        status = "pending" if tool["approval"] else "running"
        call_id = self.db._x("INSERT INTO connector_calls (connector_id, tool, args, role, chat_id, status, requested_at) "
                             "VALUES (?,?,?,?,?,?,?)", (cid, tool["name"], raw, role, chat_id, status, _now()))
        if status == "pending":
            return {"status": "pending", "call_id": call_id,
                    "text": "Bu amal rahbar tasdig'ini kutmoqda — hali bajarilmadi."}
        return await self._execute(call_id)

    async def _execute(self, call_id: int) -> dict:
        call = dict(self.db._q("SELECT * FROM connector_calls WHERE id=?", (call_id,))[0])
        try:
            row = self._row(call["connector_id"])
            if not row["enabled"]:
                raise ConnectorError("disabled")
            args = _loads(call["args"], {})
            res: ToolResult = await self._session(row, lambda c: c.call_tool(call["tool"], args))
        except (ConnectorError, MCPError) as e:
            err = e.code + (f": {e.detail}" if getattr(e, "detail", "") else "")
            self.db._x("UPDATE connector_calls SET status='failed', error=? WHERE id=?", (err[:500], call_id))
            return {"status": "failed", "call_id": call_id, "text": f"Asbob ishlamadi ({e.code})."}
        text = _clip(res.text, MAX_RESULT_CHARS)
        status = "failed" if res.is_error else "done"
        self.db._x("UPDATE connector_calls SET status=?, result=?, error=? WHERE id=?",
                   (status, text, "tool_error" if res.is_error else "", call_id))
        return {"status": status, "call_id": call_id, "text": text}

    # ------------------------------------------------------------------ tasdiq navbati
    def calls(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        self._expire()
        sql = ("SELECT k.*, c.name AS connector FROM connector_calls k LEFT JOIN connectors c ON c.id=k.connector_id")
        params: tuple = ()
        if status:
            sql += " WHERE k.status=?"
            params = (status,)
        rows = self.db._q(sql + " ORDER BY k.id DESC LIMIT ?", (*params, max(1, min(limit, 500))))
        return [{**dict(r), "args": _loads(r["args"], {}), "result": (r["result"] or "")[:4000]} for r in rows]

    def _expire(self) -> None:
        limit = (datetime.now(timezone.utc) - PENDING_TTL).isoformat(timespec="seconds")
        self.db._x("UPDATE connector_calls SET status='expired', decided_at=? WHERE status='pending' AND requested_at<?",
                   (_now(), limit))

    def _pending(self, call_id: int) -> dict:
        self._expire()
        rows = self.db._q("SELECT * FROM connector_calls WHERE id=?", (call_id,))
        if not rows:
            raise ConnectorError("not_found")
        call = dict(rows[0])
        if call["status"] != "pending":
            raise ConnectorError("not_pending", call["status"])
        return call

    async def approve(self, call_id: int, by: str) -> dict:
        call = self._pending(call_id)
        # avval «decided» deb belgilaymiz — ikki marta bosilsa ikki marta bajarilmasin
        with self.db.lock:   # _x() UPDATE'da rowcount emas, oxirgi INSERT id'sini qaytaradi
            n = self.db.conn.execute("UPDATE connector_calls SET status='running', decided_at=?, decided_by=? "
                                     "WHERE id=? AND status='pending'", (_now(), by[:80], call_id)).rowcount
        if not n:
            raise ConnectorError("not_pending")
        res = await self._execute(call["id"])
        return {**res, "chat_id": call["chat_id"], "role": call["role"], "tool": call["tool"]}

    def deny(self, call_id: int, by: str) -> dict:
        call = self._pending(call_id)
        self.db._x("UPDATE connector_calls SET status='denied', decided_at=?, decided_by=? WHERE id=?",
                   (_now(), by[:80], call_id))
        return {"status": "denied", "call_id": call_id, "chat_id": call["chat_id"], "role": call["role"],
                "tool": call["tool"]}
