"""2.12.0: telefon qo'ng'iroqlari — ElevenLabs Agents orqali haqiqiy telefon raqamida.

Qanday ishlaydi:
1. Rahbar Sozlamalar → Qo'ng'iroqlar'da o'z ElevenLabs kalitini kiritadi (kalit tekshiriladi va shifrlanadi).
2. Panel ElevenLabs'da agent yaratadi: kompaniya faktlari + tanlangan rol + majburiy «AI va yozib olish»
   ogohlantirishi. Panelda biror narsa o'zgarsa, agent ~10 daqiqada o'zi yangilanadi.
3. Rahbar raqamini ulaydi (Twilio yoki SIP trunk — Zadarma, Telnyx, mahalliy operator). Kiruvchi qo'ng'iroqlarga
   agent javob beradi; chiquvchi qo'ng'iroqni rahbar panel tugmasi bilan boshlaydi.
4. Qo'ng'iroq tugagach yozuv, qisqa xulosa va natija panelga keladi (ElevenLabs'dan har 3 daqiqada o'qiladi yoki
   webhook bilan darhol), nomzod bo'lsa — uning kartasiga yoziladi, rahbarga xabar boradi.

Pauza («0» tugmasi): agent raqamdan uziladi (kiruvchi qo'ng'iroqqa AI javob bermaydi), chiquvchi qo'ng'iroq va
ElevenLabs ovozi to'xtaydi; pauza olinganda qayta ulanadi.

Chiquvchi qo'ng'iroq faqat: ish vaqtida, kunlik limit ichida va faqat roziligi bor odamga — nomzod (o'zi raqamini
qoldirgan), avval o'zi qo'ng'iroq qilgan yoki rahbar panelda rozilik belgilagan raqam; «qo'ng'iroq qilmang»
ro'yxatidagilarga hech qachon.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import httpx

from ..llm_errors import owner_paused
from ..roles import HR_SLUG, Role
from ..textutil import local_tz, normalize_phone, within_hours
from .book import PhoneBook, clean_number, now_iso
from .. import pronounce
from .eleven import ElevenClient, PhoneError
from .prompt import agent_lang, first_message, voice_prompt

if TYPE_CHECKING:
    from ..core import Recruiter

log = logging.getLogger(__name__)

SYNC_EVERY = 600         # agentni panel bilan solishtirish (soniya)
POLL_EVERY = 180         # yakunlangan qo'ng'iroqlarni o'qish
CLEAN_EVERY = 86400      # eski yozuvlarni o'chirish
WEBHOOK_TOLERANCE = 1800
MAX_FETCH = 20           # bitta o'qishda ko'pi bilan nechta suhbat tafsiloti
DNC_PHRASES = ("qo'ng'iroq qilmang", "qongiroq qilmang", "qo‘ng‘iroq qilmang", "boshqa qo'ng'iroq",
               "қўнғироқ қилманг", "не звоните", "больше не звоните", "не надо звонить",
               "don't call", "do not call", "stop calling")
VOICE_SAMPLE = {
    "uz": "Assalomu alaykum! Men kompaniyaning ovozli yordamchisiman. Sizga qanday yordam bera olaman?",
    "ru": "Здравствуйте! Я голосовой помощник компании. Чем могу помочь?",
    "en": "Hello! I'm the company's voice assistant. How can I help you?",
}


def _mmss(sec: int) -> str:
    return f"{sec // 60}:{sec % 60:02d}"


class PhoneService:
    def __init__(self, rec: "Recruiter", transport: httpx.AsyncBaseTransport | None = None):
        self.rec = rec
        self.book = PhoneBook(rec.db, rec.settings.workspace_dir)
        self.transport = transport
        self._lock = asyncio.Lock()
        # -inf: birinchi tick har doim ishlaydi (monotonic soat kompyuter yoqilganidan sanaladi —
        # yangi yoqilgan kompyuterda 0 bilan boshlansa, birinchi daqiqalarda qo'ng'iroqlar o'qilmasdi)
        self._last_sync = float("-inf")
        self._last_poll = float("-inf")
        self._last_clean = float("-inf")

    # ------------------------------------------------------------------ yordamchilar
    def client(self, key: str = "") -> ElevenClient:
        return ElevenClient(key or self.book.api_key(), transport=self.transport)

    @property
    def paused(self) -> bool:
        return bool(getattr(self.rec, "paused", False)) or owner_paused(self.rec.db)

    def lang(self) -> str:
        return self.book.settings().get("lang") or getattr(self.rec.view.company, "language", "uz") or "uz"

    def role(self) -> Role | None:
        roles = getattr(self.rec, "roles", None)
        if roles is None:
            return None
        slug = self.book.settings().get("role") or HR_SLUG
        enabled = set(roles.enabled_slugs())
        if slug in enabled and roles.get(slug):
            return roles.get(slug)
        if HR_SLUG in enabled and roles.get(HR_SLUG):
            return roles.get(HR_SLUG)
        first = next(iter(roles.enabled()), None)
        return first or roles.get(HR_SLUG)

    def agent_payload(self) -> dict:
        cfg = self.rec.view
        s = self.book.settings()
        role = self.role()
        if role is None:
            raise PhoneError("no_role", "")
        lang = self.lang()
        company = cfg.company.name or ""
        agent: dict[str, Any] = {
            "first_message": first_message(company, lang, s.get("greeting_extra", "")),
            "language": agent_lang(lang),
            "prompt": {"prompt": voice_prompt(cfg, role) + pronounce.hint(pronounce.items(self.rec.settings.workspace))},
            "dynamic_variables": {"dynamic_variable_placeholders": {"call_purpose": "", "contact_name": "",
                                                                  "greeting_text": ""}},
        }
        tts: dict[str, Any] = {"model_id": s.get("tts_model")}
        if s.get("voice_id"):
            tts["voice_id"] = s["voice_id"]
        return {"name": (f"{company} — telefon" if company else "HR-Agent — telefon")[:100],
                "tags": ["hr-agent"], "conversation_config": {"agent": agent, "tts": tts}}

    @staticmethod
    def _hash(payload: dict) -> str:
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def _fail(self, e: PhoneError) -> None:
        self.book.set_state(last_error=f"{e.code}: {e.detail}"[:240], last_error_at=now_iso())

    # ------------------------------------------------------------------ kalit
    async def check_key(self, key: str) -> tuple[dict, list[str]]:
        """3.10.1: hisob + kalitda yoqilmagan ruxsatlar ro'yxati (bo'sh — hammasi joyida)."""
        return await self.client(key.strip()).check_permissions()

    async def save_key(self, key: str) -> dict:
        key = key.strip()
        if len(key) < 20 or len(key) > 200 or any(c.isspace() for c in key):
            raise PhoneError("bad_key", "")
        account, missing = await self.check_key(key)
        old = self.book.api_key()
        self.book.set_secret(api_key=key)
        if old and old != key:
            # boshqa hisob bo'lishi mumkin — eski agent va raqam yangi kalit bilan ko'rinmaydi
            self.book.set_state(agent_id="", synced_hash="", attached=False, number={})
        self.book.set_state(account=account, missing_perms=missing, last_error="")
        return account

    def forget_key(self) -> None:
        self.book.forget_key()

    # ------------------------------------------------------------------ agent
    async def sync_agent(self, force: bool = False) -> str:
        payload = self.agent_payload()
        h = self._hash(payload)
        st = self.book.state()
        cli = self.client()
        aid = st.get("agent_id") or ""
        if aid and not force and st.get("synced_hash") == h:
            return aid
        if aid:
            try:
                await cli.update_agent(aid, payload)
            except PhoneError as e:
                if e.code != "not_found":
                    raise
                aid = ""             # ElevenLabs'da qo'lda o'chirilgan — qaytadan yaratamiz
        if not aid:
            aid = await cli.create_agent(payload)
            self.book.set_state(attached=False)
        self.book.set_state(agent_id=aid, synced_hash=h, synced_at=now_iso(), last_error="")
        self.rec.db.log(None, "phone_agent_sync", aid)
        return aid

    # ------------------------------------------------------------------ raqam
    async def connect_number(self, fields: dict) -> dict:
        num = clean_number(fields)
        cli = self.client()
        aid = await self.sync_agent()
        if num["provider"] == "twilio":
            token = str(fields.get("twilio_token") or "").strip()
            payload: dict[str, Any] = {"provider": "twilio", "label": num["label"], "phone_number": num["number"],
                                       "sid": num["twilio_sid"], "token": token}
            secrets = {"twilio_token": token}
        else:
            pw = str(fields.get("sip_password") or "")
            creds = ({"username": num["sip_username"], "password": pw} if num["sip_username"] and pw else None)
            out: dict[str, Any] = {"address": num["sip_address"], "transport": num["sip_transport"],
                                   "media_encryption": num["sip_encryption"]}
            inbound: dict[str, Any] = {"media_encryption": num["sip_encryption"]}
            if creds:
                out["credentials"] = creds
                inbound["credentials"] = creds
            payload = {"provider": "sip_trunk", "label": num["label"], "phone_number": num["number"],
                       "outbound_trunk_config": out, "inbound_trunk_config": inbound}
            secrets = {"sip_password": pw}
        attach = self._want_attached(aid, True)
        if attach:
            payload["agent_id"] = aid
        pid = await cli.import_number(payload)
        old = (self.book.state().get("number") or {}).get("phone_number_id")
        if old and old != pid:
            try:
                await cli.delete_number(old)
            except PhoneError as e:
                if e.code != "not_found":
                    log.warning("Eski raqam o'chirilmadi: %s", e)
        public = {k: v for k, v in num.items() if k not in ("twilio_token", "sip_password")}
        self.book.set_secret(**secrets)
        self.book.set_state(number={**public, "phone_number_id": pid, "connected_at": now_iso()},
                            attached=attach, last_error="")
        self.rec.db.log(None, "phone_number_connect", f"{num['provider']} {num['number']}")
        return self.book.state()["number"]

    async def disconnect_number(self) -> None:
        num = self.book.state().get("number") or {}
        pid = num.get("phone_number_id")
        if pid and self.book.api_key():
            try:
                await self.client().delete_number(pid)
            except PhoneError as e:
                if e.code != "not_found":
                    raise
        self.book.set_state(number={}, attached=False)
        self.book.set_secret(twilio_token="", sip_password="")
        self.rec.db.log(None, "phone_number_disconnect", num.get("number", ""))

    def _want_attached(self, agent_id: str = "", has_number: bool | None = None) -> bool:
        st = self.book.state()
        if has_number is None:
            has_number = bool((st.get("number") or {}).get("phone_number_id"))
        return bool(self.book.settings().get("inbound") and not self.paused
                    and (agent_id or st.get("agent_id")) and has_number)

    async def reconcile(self) -> bool:
        """Raqam agentga ulangan holatini (pauza, «kiruvchi qo'ng'iroqlar» sozlamasi) ElevenLabs bilan tenglaydi."""
        if not self.book.api_key():
            return False
        st = self.book.state()
        pid = (st.get("number") or {}).get("phone_number_id")
        if not pid:
            return False
        want = self._want_attached()
        if bool(st.get("attached")) == want:
            return want
        await self.client().update_number(pid, {"agent_id": st.get("agent_id") if want else None})
        self.book.set_state(attached=want)
        self.rec.db.log(None, "phone_attach", "on" if want else "off")
        return want

    # ------------------------------------------------------------------ chiquvchi qo'ng'iroq
    def _local_day_start(self) -> datetime:
        tz = local_tz(self.rec.view.company.utc_offset_hours)
        now = datetime.now(timezone.utc).astimezone(tz)
        return now.replace(hour=0, minute=0, second=0, microsecond=0)

    def today_outbound(self) -> int:
        return self.book.outbound_since(self._local_day_start())

    def can_call(self, number: str) -> tuple[bool, str]:
        """Bu raqamga qo'ng'iroq qilish mumkinmi (rozilik nuqtai nazaridan) → (ha/yo'q, sabab kodi)."""
        consent = self.book.consent(number)
        if consent is False:
            return False, "do_not_call"
        if consent is True:
            return True, "consent"
        if self.rec.db.find_by_phone(number):
            return True, "candidate"
        if self.book.had_inbound(number):
            return True, "called_us"
        return False, "no_consent"

    async def call(self, to: str, purpose: str = "", name: str = "", by: str = "", *,
                   greeting: str = "", hours: tuple[str, str] | None = None, allow_new: bool = False) -> dict:
        """greeting — tabrik qo'ng'irog'i (3.9.0): agent shu matnni so'zma-so'z aytadi. hours — kompaniya ish vaqti
        o'rniga ishlatiladigan qo'ng'iroq oynasi (masalan tabriklar uchun 09:00–21:00). allow_new — rahbar tasdiqlagan
        tabrik buyurtmasi: oldin aloqa bo'lmagan raqamga ham mumkin («qo'ng'iroq qilinmasin» ro'yxati baribir to'sadi)."""
        cfg = self.rec.view.company
        number = normalize_phone(to, cfg.phone_country_code)
        if not number:
            raise PhoneError("bad_number", str(to)[:20])
        if self.paused:
            raise PhoneError("paused", "")
        s = self.book.settings()
        if not s.get("outbound"):
            raise PhoneError("outbound_off", "")
        st = self.book.state()
        num = st.get("number") or {}
        if not self.book.api_key():
            raise PhoneError("no_key", "")
        if not num.get("phone_number_id"):
            raise PhoneError("no_number", "")
        start, end = hours or (cfg.working_hours.start, cfg.working_hours.end)
        if not within_hours(cfg.utc_offset_hours, start, end):
            raise PhoneError("off_hours", f"{start}–{end}")
        ok, why = self.can_call(number)
        if not ok and not (allow_new and why == "no_consent"):
            raise PhoneError(why, number)
        async with self._lock:
            if self.today_outbound() >= int(s.get("daily_limit") or 20):
                raise PhoneError("daily_limit", str(s.get("daily_limit")))
            aid = await self.sync_agent()
            purpose = " ".join((purpose or "").split())[:300]
            name = " ".join((name or "").split())[:80]
            dyn = {"call_purpose": purpose, "contact_name": name}
            greeting = " ".join((greeting or "").split())[:900]
            if greeting:
                dyn["greeting_text"] = greeting
            res = await self.client().outbound(num.get("provider", "twilio"), {
                "agent_id": aid, "agent_phone_number_id": num["phone_number_id"], "to_number": number,
                "conversation_initiation_client_data": {"dynamic_variables": dyn}})
            conv = res.get("conversation_id") or f"local:{res.get('call_id') or int(time.time() * 1000)}"
            cands = self.rec.db.find_by_phone(number)
            cid = int(cands[0]["id"]) if cands else None
            rec = self.book.add_outbound(conv, number, cid, purpose, by)
        self.rec.db.log(cid, "phone_call_out", f"{number} {conv}")
        return rec

    # ------------------------------------------------------------------ natijalar
    async def poll(self) -> int:
        """ElevenLabs'dan yangi va yakunlangan qo'ng'iroqlarni o'qiydi → nechta qo'ng'iroq qayta ishlandi."""
        st = self.book.state()
        aid = st.get("agent_id")
        if not aid or not self.book.api_key():
            return 0
        cli = self.client()
        now = int(time.time())
        after = max(int(st.get("last_poll_unix") or 0) - 600, now - 2 * 86400)
        want: list[str] = []
        cursor = ""
        for _ in range(3):
            page = await cli.list_conversations(aid, after_unix=after, cursor=cursor)
            for it in page["items"]:
                cid = str(it.get("conversation_id") or "")
                old = self.book.call(cid) if cid else None
                if cid and not (old and old.get("processed")):
                    want.append(cid)
            if not page["has_more"] or not page["cursor"]:
                break
            cursor = page["cursor"]
        for cid in self.book.open_calls():
            if cid not in want:
                want.append(cid)
        done = 0
        for cid in want[:MAX_FETCH]:
            try:
                conv = await cli.get_conversation(cid)
            except PhoneError as e:
                if e.code == "not_found":
                    self.book.mark(cid, status="failed", processed=1)
                    continue
                raise
            if conv.get("agent_id") and conv.get("agent_id") != aid:
                continue
            rec = self.book.upsert_from_api(conv)
            if rec.get("status") in ("done", "failed") and not rec.get("processed"):
                await self.process(rec)
                done += 1
        for rec in self.book.unprocessed():
            await self.process(rec)
            done += 1
        self.book.set_state(last_poll_unix=now, last_poll_at=now_iso(), last_error="")
        return done

    def _wants_no_calls(self, rec: dict) -> bool:
        said = " ".join(t["text"].lower() for t in rec.get("transcript") or [] if t.get("role") == "user")
        said = said.replace("’", "'").replace("ʻ", "'").replace("ʼ", "'")
        return any(p in said for p in DNC_PHRASES)

    async def process(self, rec: dict) -> None:
        """Yakunlangan qo'ng'iroq: nomzod kartasiga yozish, «qo'ng'iroq qilmang» so'rovi, rahbarga xabar."""
        conv = rec["conversation_id"]
        if rec.get("direction") not in ("inbound", "outbound"):
            self.book.mark(conv, processed=1)      # ElevenLabs saytidagi sinov suhbati — telefon emas
            return
        number = rec.get("number") or ""
        cid = rec.get("candidate_id")
        if not cid and number:
            cands = self.rec.db.find_by_phone(number)
            cid = int(cands[0]["id"]) if cands else None
        inbound = rec.get("direction") == "inbound"
        head = ("📞 Kiruvchi qo'ng'iroq" if inbound else "📞 Chiquvchi qo'ng'iroq") + (f" {number}" if number else "")
        lines = [head, f"Davomiyligi: {_mmss(int(rec.get('duration') or 0))}"]
        if rec.get("purpose"):
            lines.append(f"Maqsad: {rec['purpose']}")
        if rec.get("title"):
            lines.append(f"Mavzu: {rec['title']}")
        if rec.get("summary"):
            lines.append(f"Xulosa: {rec['summary'][:1500]}")
        if rec.get("status") == "failed" or rec.get("result") in ("failed", "busy", "no_answer"):
            lines.append("Natija: ulanmadi yoki javob berilmadi")
        if number and self._wants_no_calls(rec):
            self.book.set_consent(number, False, "suhbatda «qo'ng'iroq qilmang» dedi")
            lines.append("⚠️ Suhbatdosh boshqa qo'ng'iroq qilmaslikni so'radi — raqam «qo'ng'iroq qilmang» "
                         "ro'yxatiga qo'shildi.")
        text = "\n".join(lines)
        if cid:
            self.rec.db.add_message(cid, "note", text, kind="call", ext_id=conv)
            self.rec.db.log(cid, "phone_call", conv)
        self.book.mark(conv, candidate_id=cid, processed=1)
        if self.book.settings().get("notify") and rec.get("status") == "done":
            try:
                await self.rec.notify(text + "\n\nTo'liq yozuv: panel → Qo'ng'iroqlar")
            except Exception:  # noqa: BLE001
                log.exception("Qo'ng'iroq xabari yuborilmadi")

    async def handle_webhook(self, raw: bytes, signature: str) -> str:
        """ElevenLabs post-call webhook (ixtiyoriy — tezroq natija uchun). Imzo HMAC-SHA256 bilan tekshiriladi."""
        secret = self.book.webhook_secret()
        if not secret:
            raise PhoneError("webhook_off", "")
        parts = dict(p.split("=", 1) for p in (signature or "").split(",") if "=" in p)
        try:
            ts = int(parts.get("t", ""))
        except ValueError:
            raise PhoneError("bad_signature", "") from None
        if abs(time.time() - ts) > WEBHOOK_TOLERANCE:
            raise PhoneError("bad_signature", "old")
        expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, parts.get("v0", "")):
            raise PhoneError("bad_signature", "")
        try:
            body = json.loads(raw)
        except ValueError:
            raise PhoneError("invalid", "json") from None
        kind = str(body.get("type") or "")
        data = body.get("data") or {}
        aid = self.book.state().get("agent_id")
        if not isinstance(data, dict) or (data.get("agent_id") and aid and data.get("agent_id") != aid):
            return "ignored"
        cid = str(data.get("conversation_id") or "")
        if kind == "post_call_transcription" and cid:
            rec = self.book.upsert_from_api(data)
            if rec.get("status") in ("done", "failed") and not rec.get("processed") and not self.paused:
                await self.process(rec)
        elif kind == "call_initiation_failure" and cid:
            if self.book.call(cid) is None:
                self.book.upsert_from_api({"conversation_id": cid, "status": "failed"})
            self.book.mark(cid, status="failed", result="failed")
        return kind or "unknown"

    # ------------------------------------------------------------------ ovoz
    async def voice_preview(self, voice_id: str, lang: str = "") -> bytes:
        """Tanlangan ovozda qisqa namuna (WAV). ElevenLabs hisobidan ~100 belgi sarflanadi."""
        if self.paused:
            raise PhoneError("paused", "")
        from ..media import pcm_to_wav
        lang = lang or self.lang()
        text = VOICE_SAMPLE.get("uz" if lang in ("uz", "uz_cyrl") else lang, VOICE_SAMPLE["uz"])
        if lang == "uz_cyrl":
            from ..textutil import to_cyrillic
            text = to_cyrillic(text)
        pcm = await self.client().tts(voice_id, pronounce.apply(text, pronounce.items(self.rec.settings.workspace)))
        return pcm_to_wav(pcm, 24000)

    # ------------------------------------------------------------------ fon ishi
    async def tick(self) -> None:
        """Rejalashtiruvchi har daqiqada chaqiradi. Kalit yo'q bo'lsa — hech qanday tarmoq so'rovi yo'q."""
        if not self.book.api_key():
            return
        mono = time.monotonic()
        try:
            await self.reconcile()
            if self.paused:
                return
            st = self.book.state()
            if st.get("agent_id") and mono - self._last_sync >= SYNC_EVERY:
                self._last_sync = mono
                await self.sync_agent()
            if mono - self._last_poll >= POLL_EVERY:
                self._last_poll = mono
                await self.poll()
            if mono - self._last_clean >= CLEAN_EVERY:
                self._last_clean = mono
                self.book.prune(int(self.book.settings().get("keep_days") or 90))
        except PhoneError as e:
            log.warning("Telefon: %s %s", e.code, e.detail)
            self._fail(e)

    # ------------------------------------------------------------------ panel uchun
    def status(self) -> dict:
        st = self.book.state()
        s = self.book.settings()
        role = self.role()
        num = st.get("number") or {}
        return {
            "key": self.book.secret_info()["api_key"],
            "account": st.get("account") or {},
            "missing_perms": list(st.get("missing_perms") or []) if self.book.api_key() else [],
            "agent_id": st.get("agent_id") or "",
            "synced_at": st.get("synced_at") or "",
            "number": {k: num.get(k, "") for k in ("provider", "number", "label", "connected_at", "sip_address",
                                                    "sip_transport", "sip_encryption", "sip_username")},
            "attached": bool(st.get("attached")),
            "paused": self.paused,
            "settings": s,
            "role": role.slug if role else "",
            "lang": self.lang(),
            "today": self.today_outbound(),
            "webhook": self.book.secret_info()["webhook_secret"]["set"],
            "last_error": st.get("last_error") or "",
            "last_error_at": st.get("last_error_at") or "",
            "last_poll_at": st.get("last_poll_at") or "",
            "first_message": first_message(self.rec.view.company.name or "", self.lang(),
                                           s.get("greeting_extra", "")),
        }

