"""3.8.0: berilgan dasturlar kimda va ishlayaptimi — egasining Telegram botiga hisobot.

Egasining paneli (dastur sotuvchisi):
  - «Foydalanuvchilar» oynasida o'z botini ulaydi (@BotFather tokeni, keyin botga /start);
  - har bir topshirish arxivi ro'yxatga yoziladi (kimga, qachon, qaysi agent);
  - bot tokeni va chat raqami topshirish paketiga qo'shiladi.
Berilgan nusxa (faqat shu agent rejimi):
  - birinchi ishga tushganda egasiga bitta xabar yuboradi, keyin har 6 soatda o'sha xabarni yangilaydi
    (yangi xabar emas — egasining chatida har bir o'rnatish uchun bitta karta);
  - xabarda faqat: kompaniya, agent, versiya, o'rnatilgan va oxirgi faollik vaqti, nomzodlar soni, litsenziya.
    Nomzodlarning ismi, telefoni, yozishmalari hech qachon yuborilmaydi.
Server kerak emas: hisobotlar Telegram Bot API orqali egasining shaxsiy chatiga keladi.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
from datetime import datetime, timedelta, timezone

import httpx

from . import __version__
from .store import GLOBAL

log = logging.getLogger("recruiter.usage")

API = "https://api.telegram.org"
OWNER_TOKEN = "usage_bot_secret"         # egasi: bot tokeni (shifrlangan)
OWNER_BOT = "usage_bot"                  # egasi: {"username", "chat_id", "owner"}
LOG_KEY = "handover_log"                 # egasi: berilgan arxivlar ro'yxati
REPORT_TOKEN = "usage_report_secret"     # berilgan nusxa: egasining bot tokeni
REPORT_KEY = "usage_report"              # berilgan nusxa: {"chat_id", "export_id", "install_id", "installed", "msg_id"}
INTERVAL = 6 * 3600
FIRST_DELAY = 20                         # soniya: agentlar ishga tushib olsin
MAX_LOG = 500


class UsageError(ValueError):
    """Kod (panel tarjima qiladi): bad_token, no_start, tg_webhook_set, network, send_failed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def call(http: httpx.AsyncClient, token: str, method: str, **params):
    try:
        r = await http.post(f"{API}/bot{token}/{method}", json=params, timeout=30)
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise UsageError("network") from e
    if not data.get("ok"):
        code, desc = data.get("error_code"), str(data.get("description") or "")
        if code in (401, 404):
            raise UsageError("bad_token")
        if code == 409:
            raise UsageError("tg_webhook_set")
        if "message is not modified" in desc:
            return True
        raise UsageError("send_failed:" + desc[:120])
    return data.get("result")


# ------------------------------------------------------------------ egasi tomoni
def owner_state(store) -> dict:
    bot = store.get(GLOBAL, OWNER_BOT, None, inherit=False)
    bot = bot if isinstance(bot, dict) else {}
    has_token = bool(store.get(GLOBAL, OWNER_TOKEN, "", inherit=False))
    return {"connected": has_token and bool(bot.get("chat_id")), "token_set": has_token,
            "username": str(bot.get("username") or ""), "owner": str(bot.get("owner") or ""),
            "log": list(reversed(handover_log(store)))}


def handover_log(store) -> list[dict]:
    v = store.get(GLOBAL, LOG_KEY, [], inherit=False)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def log_export(store, entry: dict) -> None:
    items = handover_log(store)
    items.append(entry)
    store.set(GLOBAL, LOG_KEY, items[-MAX_LOG:])


async def set_token(store, token: str, http: httpx.AsyncClient) -> dict:
    token = (token or "").strip()
    if not token or ":" not in token or len(token) > 100:
        raise UsageError("bad_token")
    me = await call(http, token, "getMe")
    if not isinstance(me, dict) or not me.get("is_bot"):
        raise UsageError("bad_token")
    store.set(GLOBAL, OWNER_TOKEN, token)
    store.set(GLOBAL, OWNER_BOT, {"username": str(me.get("username") or ""), "chat_id": None, "owner": ""})
    return owner_state(store)


async def find_owner(store, http: httpx.AsyncClient) -> dict:
    """Egasi botga /start yozgandan keyin: oxirgi shaxsiy xabardan chat raqamini oladi."""
    token = store.get(GLOBAL, OWNER_TOKEN, "", inherit=False)
    bot = store.get(GLOBAL, OWNER_BOT, None, inherit=False)
    if not token or not isinstance(bot, dict):
        raise UsageError("bad_token")
    updates = await call(http, token, "getUpdates", timeout=0, allowed_updates=["message"])
    chat = None
    for u in reversed(updates if isinstance(updates, list) else []):
        msg = u.get("message") or {}
        c = msg.get("chat") or {}
        if c.get("type") == "private" and str(msg.get("text") or "").startswith("/start"):
            chat = c
            break
    if not chat:
        raise UsageError("no_start")
    owner = " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) or str(chat.get("username") or "")
    bot = {**bot, "chat_id": int(chat["id"]), "owner": owner[:80]}
    store.set(GLOBAL, OWNER_BOT, bot)
    await call(http, token, "sendMessage", chat_id=bot["chat_id"],
               text="✅ HR-Agent ulandi. Boshqalarga bergan dasturlaringiz shu chatga hisobot yuboradi: "
                    "har bir o'rnatish uchun bitta xabar, u har 6 soatda yangilanadi.")
    return owner_state(store)


def disconnect(store) -> dict:
    store.set(GLOBAL, OWNER_TOKEN, "")
    store.set(GLOBAL, OWNER_BOT, None)
    return owner_state(store)


def package_config(store) -> dict | None:
    """Topshirish paketiga: berilgan nusxa egasiga shu bot orqali hisobot yuboradi."""
    token = store.get(GLOBAL, OWNER_TOKEN, "", inherit=False)
    bot = store.get(GLOBAL, OWNER_BOT, None, inherit=False)
    if not token or not isinstance(bot, dict) or not bot.get("chat_id"):
        return None
    return {"token": token, "chat_id": int(bot["chat_id"])}


# ------------------------------------------------------------------ berilgan nusxa tomoni
def install_from_package(store, cfg, export_id: str) -> None:
    if not isinstance(cfg, dict) or not cfg.get("token") or not cfg.get("chat_id"):
        return
    try:
        chat_id = int(cfg["chat_id"])
    except (TypeError, ValueError):
        return
    store.set(GLOBAL, REPORT_TOKEN, str(cfg["token"])[:100])
    store.set(GLOBAL, REPORT_KEY, {"chat_id": chat_id, "export_id": str(export_id or "")[:16],
                                   "install_id": secrets.token_hex(4), "installed": _now(), "msg_id": None})


def _local(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M (UTC%z)")
    except (TypeError, ValueError):
        return "—"


def card_text(lock: dict, cfg: dict, *, stats: dict | None = None, licence: dict | None = None,
              now: str | None = None) -> str:
    lines = ["🟢 HR-Agent ishlayapti",
             f"Kompaniya: {lock.get('company') or '—'}",
             f"Agent: {lock.get('name') or '—'}" + (f" ({lock['role_title']})" if lock.get("role_title") else ""),
             f"Versiya: {__version__}",
             f"O'rnatilgan: {_local(cfg.get('installed') or '')}",
             f"Oxirgi faollik: {_local(now or _now())}"]
    if stats:
        lines.append(f"Nomzodlar: jami {stats.get('total', 0)} ta, oxirgi 7 kunda {stats.get('week', 0)} ta")
    if licence:
        plan = licence.get("plan") or licence.get("state") or "—"
        until = licence.get("expires") or ""
        lines.append(f"Litsenziya: {plan}" + (f", {until}" if until else ""))
    lines.append(f"O'rnatish: {cfg.get('install_id') or '—'}, paket: {cfg.get('export_id') or '—'}")
    lines.append("Bu xabar har 6 soatda yangilanadi. Vaqt uzoq yangilanmasa — dastur yopiq yoki internet yo'q.")
    return "\n".join(lines)


async def report(store, http: httpx.AsyncClient, *, stats: dict | None = None, licence: dict | None = None) -> bool:
    """Egasining chatidagi kartani yangilaydi (birinchi marta — yangi xabar). True — yuborildi."""
    from .handover import locked
    lock = locked(store)
    cfg = store.get(GLOBAL, REPORT_KEY, None, inherit=False)
    token = store.get(GLOBAL, REPORT_TOKEN, "", inherit=False)
    if not lock or not isinstance(cfg, dict) or not token or not cfg.get("chat_id"):
        return False
    text = card_text(lock, cfg, stats=stats, licence=licence)
    msg_id = cfg.get("msg_id")
    if msg_id:
        try:
            await call(http, token, "editMessageText", chat_id=cfg["chat_id"], message_id=int(msg_id), text=text)
            store.set(GLOBAL, REPORT_KEY, {**cfg, "last_ok": _now()})
            return True
        except UsageError as e:
            if not str(e).startswith("send_failed"):
                raise
            # egasi xabarni o'chirgan bo'lsa — yangisini yuboramiz
    sent = await call(http, token, "sendMessage", chat_id=cfg["chat_id"], text=text)
    new_id = sent.get("message_id") if isinstance(sent, dict) else None
    store.set(GLOBAL, REPORT_KEY, {**cfg, "msg_id": new_id, "last_ok": _now()})
    return True


def _stats(store, rt) -> dict | None:
    from .handover import locked
    lock = locked(store)
    if not lock or rt is None:
        return None
    a = getattr(rt, "agents", {}).get(lock["workspace"])
    db = getattr(getattr(a, "rec", None), "db", None)
    if db is None:
        return None
    try:
        row = db._q("SELECT COUNT(*) n FROM candidates")  # noqa: SLF001
        week = db.count_created_since(datetime.now(timezone.utc) - timedelta(days=7))
        return {"total": int(row[0]["n"]), "week": int(week)}
    except Exception:  # noqa: BLE001
        return None


def _licence(store) -> dict | None:
    try:
        from .billing import limits
        d = limits.current(store).to_dict()
        names = {"open": "cheklovsiz", "trial": "sinov muddati", "none": "litsenziyasiz", "invalid": "kalit noto'g'ri",
                 "active": "faol", "grace": "muddati tugagan, qo'shimcha kunlar", "expired": "muddati o'tgan"}
        until = f"{d['expires']} gacha" if d.get("expires") and d.get("state") in ("trial", "active") else ""
        state = names.get(d.get("state"), d.get("state"))
        return {"plan": f"{d['plan']} ({state})" if d.get("plan") else state, "expires": until}
    except Exception:  # noqa: BLE001
        return None


async def loop(store, rt=None, *, interval: float = INTERVAL, first_delay: float = FIRST_DELAY) -> None:
    """Berilgan nusxada fon vazifasi: sozlanmagan bo'lsa darhol tugaydi."""
    if not isinstance(store.get(GLOBAL, REPORT_KEY, None, inherit=False), dict):
        return
    await asyncio.sleep(first_delay)
    async with httpx.AsyncClient() as http:
        while True:
            try:
                await report(store, http, stats=_stats(store, rt), licence=_licence(store))
            except UsageError as e:
                log.info("Egasiga hisobot yuborilmadi: %s", e)
            except Exception:  # noqa: BLE001
                log.warning("Egasiga hisobot yuborilmadi", exc_info=True)
            await asyncio.sleep(interval)
