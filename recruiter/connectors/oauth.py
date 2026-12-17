"""2.10.0: MCP serverlar uchun OAuth 2.1 (PKCE S256) — panel brauzerda kirish oynasini ochadi.

Ketma-ketlik (MCP avtorizatsiya spetsifikatsiyasi):
1. Himoyalangan resurs metama'lumoti (RFC 9728): `WWW-Authenticate` dagi manzil yoki `/.well-known/oauth-protected-resource`.
2. Avtorizatsiya serveri metama'lumoti (RFC 8414 yoki OpenID): authorization/token/registration endpointlari.
3. Mijozni dinamik ro'yxatdan o'tkazish (RFC 7591) — server qo'llasa. Qo'llamasa, rahbar client_id/secret kiritadi
   (masalan Google: o'z Google Cloud loyihasidagi OAuth mijozi).
4. Brauzer → foydalanuvchi kiradi → panelga `code` qaytadi → token almashtiriladi. Muddati o'tsa refresh_token bilan yangilanadi.

Barcha endpointlar https bo'lishi shart. Tokenlar faqat shifrlangan holda saqlanadi (ConnectorBook).
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from .mcp import MCPError, check_url

TIMEOUT = 20.0


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _https(url: str, what: str) -> str:
    try:
        return check_url(url)
    except MCPError as e:
        raise MCPError("oauth_bad_server", f"{what}: {e.detail}") from e


def _origin(url: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, "", "", ""))


@dataclass
class OAuthServer:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str = ""
    scopes_supported: list[str] = field(default_factory=list)
    resource: str = ""


async def _get_json(http: httpx.AsyncClient, url: str) -> dict | None:
    try:
        r = await http.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def discover(mcp_url: str, *, resource_metadata: str = "",
                   transport: httpx.AsyncBaseTransport | None = None) -> OAuthServer:
    """MCP manzilidan OAuth serverini topadi."""
    mcp_url = check_url(mcp_url)
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT, follow_redirects=False) as http:
        prm_urls = [resource_metadata] if resource_metadata else []
        p = urlsplit(mcp_url)
        path = p.path.rstrip("/")
        prm_urls += [f"{_origin(mcp_url)}/.well-known/oauth-protected-resource{path}",
                     f"{_origin(mcp_url)}/.well-known/oauth-protected-resource",
                     f"{mcp_url.rstrip('/')}/.well-known/oauth-protected-resource"]
        prm = None
        for u in dict.fromkeys(prm_urls):
            prm = await _get_json(http, _https(u, "resurs"))
            if prm:
                break
        auth_servers = (prm or {}).get("authorization_servers") or [_origin(mcp_url)]
        issuer = _https(str(auth_servers[0]), "avtorizatsiya serveri")
        ip = urlsplit(issuer)
        ipath = ip.path.rstrip("/")
        meta = None
        for u in (f"{_origin(issuer)}/.well-known/oauth-authorization-server{ipath}",
                  f"{_origin(issuer)}/.well-known/openid-configuration{ipath}",
                  f"{issuer.rstrip('/')}/.well-known/openid-configuration"):
            meta = await _get_json(http, u)
            if meta:
                break
        if not meta or not meta.get("authorization_endpoint") or not meta.get("token_endpoint"):
            raise MCPError("oauth_no_metadata", "server OAuth ma'lumotini bermadi")
        return OAuthServer(
            issuer=issuer,
            authorization_endpoint=_https(str(meta["authorization_endpoint"]), "kirish sahifasi"),
            token_endpoint=_https(str(meta["token_endpoint"]), "token"),
            registration_endpoint=_https(str(meta["registration_endpoint"]), "ro'yxat")
            if meta.get("registration_endpoint") else "",
            scopes_supported=[str(s) for s in ((prm or {}).get("scopes_supported") or meta.get("scopes_supported") or [])][:50],
            resource=str((prm or {}).get("resource") or mcp_url))


async def register_client(server: OAuthServer, redirect_uri: str, *,
                          transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """RFC 7591: {client_id, client_secret?}. Server qo'llamasa — MCPError('oauth_need_client')."""
    if not server.registration_endpoint:
        raise MCPError("oauth_need_client", "server avtomatik ro'yxatni qo'llamaydi — client_id kiriting")
    body = {"client_name": "HR-Agent", "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT, follow_redirects=False) as http:
        try:
            r = await http.post(server.registration_endpoint, json=body)
        except httpx.HTTPError as e:
            raise MCPError("network", type(e).__name__) from e
    if r.status_code not in (200, 201):
        raise MCPError("oauth_register_failed", f"HTTP {r.status_code}")
    data = r.json()
    if not data.get("client_id"):
        raise MCPError("oauth_register_failed", "client_id yo'q")
    return {"client_id": str(data["client_id"]), "client_secret": str(data.get("client_secret") or "")}


def authorize_url(server: OAuthServer, *, client_id: str, redirect_uri: str, state: str, challenge: str,
                  scopes: list[str], extra: dict[str, str] | None = None) -> str:
    """Kirish sahifasi manzili. `resource` (RFC 8707) faqat server.resource bo'lsa qo'shiladi."""
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
         "code_challenge": challenge, "code_challenge_method": "S256"}
    if server.resource:
        q["resource"] = server.resource
    if scopes:
        q["scope"] = " ".join(scopes)
    q.update(extra or {})
    sep = "&" if "?" in server.authorization_endpoint else "?"
    return server.authorization_endpoint + sep + urlencode(q)


async def _token(token_endpoint: str, form: dict, client_secret: str,
                 transport: httpx.AsyncBaseTransport | None) -> dict:
    form = {k: v for k, v in form.items() if v}      # bo'sh resource/secret yuborilmaydi
    if client_secret:
        form["client_secret"] = client_secret
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT, follow_redirects=False) as http:
        try:
            r = await http.post(_https(token_endpoint, "token"), data=form, headers={"Accept": "application/json"})
        except httpx.HTTPError as e:
            raise MCPError("network", type(e).__name__) from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code != 200 or not data.get("access_token"):
        code = str(data.get("error") or f"HTTP {r.status_code}")[:60]
        raise MCPError("oauth_reauth" if code == "invalid_grant" else "oauth_token_failed", code)
    return tokens_from(data)


def tokens_from(data: dict, old_refresh: str = "") -> dict:
    exp = data.get("expires_in")
    return {"access_token": str(data["access_token"]),
            "refresh_token": str(data.get("refresh_token") or old_refresh),
            "expires_at": int(time.time() + int(exp)) if isinstance(exp, (int, float, str)) and str(exp).isdigit() else 0}


async def exchange_code(token_endpoint: str, *, code: str, verifier: str, client_id: str, client_secret: str,
                        redirect_uri: str, resource: str, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    return await _token(token_endpoint, {"grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                                         "client_id": client_id, "redirect_uri": redirect_uri, "resource": resource},
                        client_secret, transport)


async def refresh(token_endpoint: str, *, refresh_token: str, client_id: str, client_secret: str, resource: str,
                  transport: httpx.AsyncBaseTransport | None = None) -> dict:
    t = await _token(token_endpoint, {"grant_type": "refresh_token", "refresh_token": refresh_token,
                                      "client_id": client_id, "resource": resource}, client_secret, transport)
    t["refresh_token"] = t["refresh_token"] or refresh_token
    return t
