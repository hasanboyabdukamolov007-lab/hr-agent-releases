"""2.10.0: masofaviy MCP serverlar uchun kichik mijoz (Streamable HTTP, JSON-RPC 2.0).

Faqat kerakli qismi: `initialize` → `notifications/initialized` → `tools/list` (sahifalab) → `tools/call`.
Server javobni oddiy JSON yoki SSE oqimi (`text/event-stream`) ko'rinishida qaytarishi mumkin — ikkalasini ham o'qiymiz.
Mahalliy (stdio) serverlar ataylab yo'q: ular kompyuterda begona dastur ishga tushiradi.

Xavfsizlik: faqat https; javob hajmi cheklangan; token xato matniga hech qachon tushmaydi.
"""
from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "HR-Agent", "version": "3"}
MAX_RESPONSE_BYTES = 2_000_000
MAX_TOOLS = 300
TIMEOUT = 30.0


class MCPError(Exception):
    """Server bilan ishlashdagi xato. `code` — panel tarjimasi uchun qisqa kalit."""

    def __init__(self, code: str, detail: str = "", status: int = 0):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.status = status


class AuthRequired(MCPError):
    """401 — token yo'q, eskirgan yoki server OAuth talab qiladi."""

    def __init__(self, detail: str = "", resource_metadata: str = ""):
        super().__init__("auth_required", detail, 401)
        self.resource_metadata = resource_metadata


def check_url(url: str) -> str:
    """Konnektor manzilini tekshiradi: https, xost bor, login/parol yo'q, mahalliy tarmoq emas."""
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise MCPError("bad_url", "faqat https:// manzil")
    if parts.username or parts.password:
        raise MCPError("bad_url", "manzil ichida login/parol bo'lmasin")
    host = parts.hostname.lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise MCPError("bad_url", "mahalliy manzil")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        raise MCPError("bad_url", "mahalliy tarmoq manzili")
    return url


def _www_auth_metadata(header: str) -> str:
    """`WWW-Authenticate: Bearer resource_metadata="…"` dan manzilni oladi (RFC 9728)."""
    for part in header.replace("Bearer", "", 1).split(","):
        k, _, v = part.strip().partition("=")
        if k.strip().lower() == "resource_metadata":
            return v.strip().strip('"')
    return ""


def _sse_messages(text: str) -> list[dict]:
    out, data = [], []
    for line in text.splitlines() + [""]:
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line.strip() and data:
            try:
                msg = json.loads("\n".join(data))
            except ValueError:
                msg = None
            if isinstance(msg, dict):
                out.append(msg)
            elif isinstance(msg, list):
                out += [m for m in msg if isinstance(m, dict)]
            data = []
    return out


@dataclass
class ToolResult:
    text: str
    is_error: bool = False


def result_text(result: dict) -> ToolResult:
    """`tools/call` natijasini oddiy matnga aylantiradi (rasm/fayl — faqat belgisi)."""
    parts: list[str] = []
    for item in result.get("content") or []:
        kind = item.get("type")
        if kind == "text":
            parts.append(str(item.get("text", "")))
        elif kind == "resource":
            res = item.get("resource") or {}
            parts.append(str(res.get("text") or f"[fayl: {res.get('uri', '')}]"))
        elif kind == "resource_link":
            parts.append(f"[havola: {item.get('name') or ''} {item.get('uri', '')}]".strip())
        elif kind in ("image", "audio"):
            parts.append(f"[{kind}]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return ToolResult("\n".join(p for p in parts if p).strip(), bool(result.get("isError")))


class MCPClient:
    """Bitta seans: `async with MCPClient(...) as c: await c.list_tools()`."""

    def __init__(self, url: str, *, headers: dict[str, str] | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = TIMEOUT):
        self.url = check_url(url)
        self.headers = dict(headers or {})
        self._transport = transport
        self._timeout = timeout
        self._http: httpx.AsyncClient | None = None
        self._session: str = ""
        self._next = 0
        self.server_info: dict = {}
        self.protocol = PROTOCOL_VERSION

    async def __aenter__(self) -> "MCPClient":
        self._http = httpx.AsyncClient(transport=self._transport, timeout=self._timeout, follow_redirects=False)
        try:
            await self.initialize()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def close(self) -> None:
        if self._http is None:
            return
        if self._session:
            try:   # seansni yopish — majburiy emas, xato bo'lsa ham indamaymiz
                await self._http.delete(self.url, headers=self._headers())
            except httpx.HTTPError:
                pass
        await self._http.aclose()
        self._http = None

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
             **self.headers}
        if self._session:
            h["Mcp-Session-Id"] = self._session
            h["MCP-Protocol-Version"] = self.protocol
        return h

    async def _post(self, payload: dict) -> httpx.Response:
        assert self._http is not None
        try:
            async with self._http.stream("POST", self.url, headers=self._headers(), json=payload) as r:
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise MCPError("too_large", "server javobi juda katta")
                r._content = body   # noqa: SLF001 — stream'dan keyin .text/.json ishlashi uchun
                return r
        except httpx.TimeoutException as e:
            raise MCPError("timeout", "server javob bermadi") from e
        except httpx.HTTPError as e:
            raise MCPError("network", type(e).__name__) from e

    def _check(self, r: httpx.Response) -> None:
        if r.status_code == 401:
            raise AuthRequired("token kerak yoki eskirgan", _www_auth_metadata(r.headers.get("www-authenticate", "")))
        if r.status_code == 403:
            raise MCPError("forbidden", "server ruxsat bermadi", 403)
        if r.status_code == 404 and self._session:
            raise MCPError("session_expired", "seans tugagan", 404)
        if r.status_code in (301, 302, 303, 307, 308):
            raise MCPError("redirect", "server boshqa manzilga yo'naltirdi — to'g'ri manzilni kiriting", r.status_code)
        if r.status_code >= 400:
            raise MCPError("http", f"HTTP {r.status_code}", r.status_code)

    async def request(self, method: str, params: dict | None = None) -> dict:
        self._next += 1
        rid = self._next
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            payload["params"] = params
        r = await self._post(payload)
        self._check(r)
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype == "text/event-stream":
            msgs = _sse_messages(r.text)
        else:
            try:
                data = r.json()
            except ValueError as e:
                raise MCPError("bad_response", "JSON emas") from e
            msgs = data if isinstance(data, list) else [data]
        for m in msgs:
            if isinstance(m, dict) and m.get("id") == rid:
                if "error" in m:
                    err = m["error"] or {}
                    raise MCPError("rpc", str(err.get("message", "xato"))[:300])
                res = m.get("result")
                return res if isinstance(res, dict) else {}
        raise MCPError("bad_response", "javobda so'rov raqami yo'q")

    async def notify(self, method: str, params: dict | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        r = await self._post(payload)
        if r.status_code >= 400 and r.status_code != 405:
            self._check(r)

    async def initialize(self) -> dict:
        self._next += 1
        rid = self._next
        r = await self._post({"jsonrpc": "2.0", "id": rid, "method": "initialize", "params": {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO}})
        self._check(r)
        self._session = r.headers.get("mcp-session-id", "")
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        msgs = _sse_messages(r.text) if ctype == "text/event-stream" else [r.json()] if r.content else []
        res = next((m.get("result") for m in msgs if isinstance(m, dict) and m.get("id") == rid), None)
        if not isinstance(res, dict):
            err = next((m.get("error") for m in msgs if isinstance(m, dict) and m.get("error")), None)
            raise MCPError("rpc" if err else "bad_response", str((err or {}).get("message", "initialize"))[:300])
        self.server_info = res.get("serverInfo") or {}
        self.protocol = str(res.get("protocolVersion") or PROTOCOL_VERSION)
        await self.notify("notifications/initialized")
        return res

    async def list_tools(self) -> list[dict]:
        tools: list[dict] = []
        cursor = None
        for _ in range(20):
            res = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            for t in res.get("tools") or []:
                if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"]:
                    tools.append({"name": t["name"][:128], "title": str(t.get("title") or "")[:200],
                                  "description": str(t.get("description") or "")[:2000],
                                  "input_schema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {},
                                  "annotations": t.get("annotations") if isinstance(t.get("annotations"), dict) else {}})
            cursor = res.get("nextCursor")
            if not cursor or len(tools) >= MAX_TOOLS:
                break
        return tools[:MAX_TOOLS]

    async def call_tool(self, name: str, arguments: dict) -> ToolResult:
        return result_text(await self.request("tools/call", {"name": name, "arguments": arguments}))
