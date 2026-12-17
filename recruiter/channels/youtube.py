"""YouTube: kanalingizdagi videolarga yozilgan izohlarni kuzatadi va ishga qiziqqanlarni shaxsiy kanalga taklif qiladi.

XAVFSIZ REJIM (3.0): izohlar ochiq — shuning uchun AI u yerda suhbat ham, nomzodni baholash ham qilmaydi.
Agent faqat siz yozgan tayyor matn bilan javob beradi («batafsil — Telegram/WhatsApp'da yozing»):
  • faqat savol yoki ish haqidagi so'z bor izohlarga; bitta odamga 24 soatda bir marta;
  • kuniga eng ko'pi bilan `reply_cap` ta javob; YouTube kunlik kvotasi (10 000 birlik) tejaladi;
  • standart holatda har bir javob panelda tasdiqlanadi (mode=approve); xohlasangiz — avtomatik (mode=auto).
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx

from .base import ChannelError, DailyCap, SendError, clip

if TYPE_CHECKING:
    from .hub import ChannelHub

log = logging.getLogger("recruiter.channels.youtube")
API = "https://www.googleapis.com/youtube/v3"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
UNITS = {"list": 1, "insert": 50, "channels": 1}
UNITS_STOP = 9000                       # 10 000 kunlik kvotadan zaxira qoladi
DEFAULT_KEYWORDS = ("?", "ish", "vakans", "maosh", "oylik", "ariza", "qanday", "qayer", "rezyume", "работ", "ваканс",
                    "зарплат", "резюме", "как ", "где ", "job", "hiring", "apply", "salary", "иш", "вакан", "маош")
QUEUE_MAX = 50
RECENT_MAX = 30


def default_reply(hub: "ChannelHub") -> str:
    bot = hub.book.config("tgbot").get("bot_username") if hub.book.enabled("tgbot") else ""
    where = f" Telegram'da yozing: https://t.me/{bot}" if bot else " Bizga shaxsiy xabar yozing."
    return "Rahmat! Batafsil ma'lumot va ariza uchun —" + where


class YouTube:
    kind = "youtube"

    def __init__(self, hub: "ChannelHub"):
        self.hub = hub
        self._task: asyncio.Task | None = None
        self._access: tuple[str, datetime] | None = None

    # ------------------------------------------------------------------ sozlamalar va kvota
    @property
    def cfg(self) -> dict:
        return self.hub.book.config("youtube")

    @property
    def db(self):
        return self.hub.rec.db

    def _kv_json(self, key: str, default):
        try:
            v = json.loads(self.db.kv_get(key) or "")
        except ValueError:
            return default
        return v if isinstance(v, type(default)) else default

    def units_today(self) -> int:
        return int(self.db.kv_get(f"youtube_units:{date.today().isoformat()}") or 0)

    def _spend(self, op: str) -> None:
        cost = UNITS[op]
        if self.units_today() + cost > UNITS_STOP:
            raise DailyCap("YouTube kvotasi")
        key = f"youtube_units:{date.today().isoformat()}"
        self.db.kv_set(key, str(self.units_today() + cost))

    def replies_today(self) -> int:
        return int(self.db.kv_get(f"youtube_replies:{date.today().isoformat()}") or 0)

    # ------------------------------------------------------------------ OAuth
    def auth_url(self, redirect_uri: str, state: str) -> str:
        cid = str(self.cfg.get("client_id") or "")
        if not cid:
            raise ChannelError("missing_fields", "client_id")
        return AUTH_URL + "?" + urlencode({
            "client_id": cid, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent", "state": state, "include_granted_scopes": "true"})

    async def exchange(self, code: str, redirect_uri: str) -> dict:
        sec = self.hub.book.secret("youtube")
        try:
            r = await self.hub.http.post(TOKEN_URL, data={
                "code": code, "client_id": self.cfg.get("client_id"), "client_secret": sec.get("client_secret"),
                "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
        except httpx.HTTPError as e:
            raise ChannelError("network", type(e).__name__) from None
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not data.get("refresh_token"):
            raise ChannelError("oauth_failed", str(data.get("error_description") or data.get("error") or r.status_code))
        self.hub.book.set_secret("youtube", refresh_token=data["refresh_token"])
        self._access = (data["access_token"], datetime.now(timezone.utc) + timedelta(seconds=int(data.get("expires_in")
                                                                                                    or 3000) - 120))
        return await self.check()

    async def access_token(self) -> str:
        if self._access and self._access[1] > datetime.now(timezone.utc):
            return self._access[0]
        sec = self.hub.book.secret("youtube")
        if not sec.get("refresh_token"):
            raise ChannelError("missing_fields", "oauth")
        try:
            r = await self.hub.http.post(TOKEN_URL, data={
                "client_id": self.cfg.get("client_id"), "client_secret": sec.get("client_secret"),
                "refresh_token": sec["refresh_token"], "grant_type": "refresh_token"})
        except httpx.HTTPError as e:
            raise ChannelError("network", type(e).__name__) from None
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not data.get("access_token"):
            # invalid_grant: ruxsat bekor qilingan yoki "Testing" rejimidagi token 7 kunda eskirgan
            raise ChannelError("oauth_expired", str(data.get("error") or r.status_code))
        self._access = (data["access_token"],
                        datetime.now(timezone.utc) + timedelta(seconds=int(data.get("expires_in") or 3000) - 120))
        return self._access[0]

    async def _api(self, method: str, path: str, op: str, *, params: dict | None = None,
                   body: dict | None = None) -> dict:
        self._spend(op)
        tok = await self.access_token()
        try:
            r = await self.hub.http.request(method, f"{API}/{path}", params=params, json=body,
                                            headers={"Authorization": f"Bearer {tok}"})
        except httpx.HTTPError as e:
            raise SendError(f"tarmoq: {type(e).__name__}") from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            err = data.get("error") or {}
            reason = str(((err.get("errors") or [{}])[0]).get("reason") or "")
            if reason in ("quotaExceeded", "dailyLimitExceeded"):
                self.db.kv_set(f"youtube_units:{date.today().isoformat()}", str(UNITS_STOP))
                raise DailyCap("YouTube kvotasi")
            if r.status_code in (401, 403):
                raise ChannelError("no_permission", reason or str(err.get("message") or r.status_code)[:200])
            raise SendError(f"{r.status_code} {reason}".strip())
        return data

    async def check(self) -> dict:
        d = await self._api("GET", "channels", "channels", params={"part": "snippet", "mine": "true"})
        items = d.get("items") or []
        if not items:
            raise ChannelError("youtube_no_channel")
        ch = items[0]
        self.hub.book.set_config("youtube", channel_id=ch["id"], channel_title=str(ch["snippet"].get("title") or ""))
        return {"channel_id": ch["id"], "channel_title": ch["snippet"].get("title")}

    # ------------------------------------------------------------------ sikl
    async def start(self) -> None:
        await self.check()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.poll_once()
                self.hub.book.set_status("youtube", "on")
            except asyncio.CancelledError:
                raise
            except DailyCap:
                pass                                   # ertaga davom etadi
            except ChannelError as e:
                self.hub.book.set_status("youtube", "error", str(e))
            except Exception as e:  # noqa: BLE001
                log.exception("YouTube sikli")
                self.hub.book.set_status("youtube", "error", type(e).__name__)
            await asyncio.sleep(60 * int(self.cfg.get("poll_minutes") or 10))

    def matches(self, text: str) -> bool:
        words = [w.strip().lower() for w in str(self.cfg.get("keywords") or "").split(",") if w.strip()] \
            or list(DEFAULT_KEYWORDS)
        low = (text or "").lower()
        return any(w in low for w in words)

    async def poll_once(self) -> int:
        """Yangi izohlarni o'qiydi. → navbatga qo'yilgan / javob berilgan izohlar soni."""
        cfg = self.cfg
        own = str(cfg.get("channel_id") or "")
        if not own:
            await self.check()
            own = str(self.cfg.get("channel_id") or "")
        since = self.db.kv_get("youtube_since")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not since:                       # birinchi ishga tushish: eski izohlarga javob berilmaydi
            self.db.kv_set("youtube_since", now)
            return 0
        d = await self._api("GET", "commentThreads", "list", params={
            "part": "snippet", "allThreadsRelatedToChannelId": own, "order": "time", "maxResults": 50,
            "textFormat": "plainText"})
        newest = since
        count = 0
        for th in d.get("items") or []:
            top = ((th.get("snippet") or {}).get("topLevelComment") or {})
            sn = top.get("snippet") or {}
            published = str(sn.get("publishedAt") or "")
            if not published or published <= since:
                continue
            newest = max(newest, published)
            author = str((sn.get("authorChannelId") or {}).get("value") or "")
            if not author or author == own:
                continue
            text = str(sn.get("textOriginal") or sn.get("textDisplay") or "")
            item = {"id": top.get("id"), "author_id": author, "author": str(sn.get("authorDisplayName") or "")[:80],
                    "text": clip(text, 300), "video_id": str(sn.get("videoId") or th["snippet"].get("videoId") or ""),
                    "at": published, "status": "skipped"}
            if not self.matches(text):
                item["reason"] = "no_match"
            elif not self._author_free(author):
                item["reason"] = "recent"
            else:
                item["status"] = "pending"
                count += 1
            self._remember(item)
            if item["status"] == "pending" and cfg.get("mode") == "auto":
                try:
                    await self.reply(item["id"])
                except DailyCap:
                    break
        self.db.kv_set("youtube_since", newest)
        return count

    def _author_free(self, author: str) -> bool:
        c = self.hub.book.contact("youtube", author)
        if not c or not c.get("last_out_at"):
            return True
        try:
            last = datetime.fromisoformat(c["last_out_at"])
        except ValueError:
            return True
        return datetime.now(timezone.utc) - last > timedelta(hours=24)

    def _remember(self, item: dict) -> None:
        items = [i for i in self.recent() if i.get("id") != item.get("id")]
        items.insert(0, item)
        pending = [i for i in items if i["status"] == "pending"][:QUEUE_MAX]
        rest = [i for i in items if i["status"] != "pending"][:RECENT_MAX]
        self.db.kv_set("youtube_recent", json.dumps(sorted(pending + rest, key=lambda i: i.get("at", ""),
                                                           reverse=True), ensure_ascii=False))

    def recent(self) -> list[dict]:
        return self._kv_json("youtube_recent", [])

    def reply_text(self) -> str:
        return clip(str(self.cfg.get("reply_text") or "").strip() or default_reply(self.hub), 500)

    async def reply(self, comment_id: str) -> dict:
        """Panelda «Javob berish» yoki avtomatik rejim: tayyor matn bilan javob."""
        items = self.recent()
        item = next((i for i in items if i.get("id") == comment_id), None)
        if item is None or item["status"] != "pending":
            raise ChannelError("not_found")
        cap = int(self.cfg.get("reply_cap") if self.cfg.get("reply_cap") is not None else 30)
        if self.replies_today() >= cap:
            raise DailyCap(f"{cap}/kun")
        await self._api("POST", "comments", "insert", params={"part": "snippet"},
                        body={"snippet": {"parentId": comment_id, "textOriginal": self.reply_text()}})
        self.db.kv_set(f"youtube_replies:{date.today().isoformat()}", str(self.replies_today() + 1))
        self.hub.book.touch_out("youtube", item["author_id"])
        item["status"] = "replied"
        self._remember(item)
        return item

    def dismiss(self, comment_id: str) -> dict:
        item = next((i for i in self.recent() if i.get("id") == comment_id), None)
        if item is None:
            raise ChannelError("not_found")
        item["status"] = "dismissed"
        self._remember(item)
        return item

    async def send(self, external_id: str, text: str, contact: dict) -> str:
        raise ChannelError("not_supported", "youtube")


def new_state() -> str:
    return secrets.token_urlsafe(24)


__all__ = ["YouTube", "new_state", "DEFAULT_KEYWORDS"]
