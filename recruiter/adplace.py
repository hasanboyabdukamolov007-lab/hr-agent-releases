"""2.6.0: e'lon joylash — faol kanal/guruhlarni topish, admin bilan kelishish, to'lovni HR'dan so'rash, samaradorlik.

Tartib (har bir odamga yozishdan oldin rahbar tasdig'i):
1. Kuniga bir marta (ish vaqtida) Telegram qidiruvi: vakansiyalarga mos ommaviy kanal/guruhlar. Har biri uchun a'zolar
   soni, kuniga nechta post, postlarning qanchasi ish e'loni va tavsifdagi admin kontakti — hammasi AI'siz hisoblanadi.
   Eng yaxshilari rahbarga ro'yxat bo'lib boradi: /kanal_ok <id> — adminga yozishga ruxsat.
2. Ruxsat berilgan kanal adminiga shablon xabar (kuniga limit bilan): narx va shartlar so'raladi.
3. Admin javobi — bitta tezkor AI so'rovi: narx, shartlar, rad etdimi, joyladimi + adminga qisqa javob.
4. Narx kelsa — bosh HR'ga (yoki rahbarga) to'lov so'rovi: nima uchun, qancha, kanal ko'rsatkichlari. Agent o'zi
   to'lamaydi. HR to'lagach: /tolandi <id> → adminga e'lon matni (ariza havolasi bilan) yuboriladi.
5. Ariza havolasidagi kod orqali kelgan nomzodlar shu kanalga yoziladi → narx/nomzod/saralangan bo'yicha samaradorlik
   va rahbarga haftalik tavsiya (AI'siz).
"""
from __future__ import annotations

import logging
import math
import re
from difflib import SequenceMatcher
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from .db import parse_iso
from .textutil import local_now, short, within_hours

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger("recruiter.adplace")

ACTIVE = ("contacted", "offer", "paid")            # admin bilan muzokara davom etayotgan holatlar
CLOSED = ("posted", "declined", "skipped")          # 2.6.2: muzokara tugagan — admin yozsa ham nomzod emas, AI yo'q
HOLD_REPLY = ("Rahmat! Ma'lumotlarni HR menejerimizga yetkazdim, ko'rib chiqyapti. Qaror bo'lishi bilan o'zim "
              "yozaman.")
CARD_RE = re.compile(r"(?<![\d+])(?:\d[ \-]?){15,18}\d(?!\d)")
HOLDER_RE = re.compile(r"(?:egasi|qabul\s*qiluvchi|oluvchi|получател\w*|владел\w*|ф\.?\s?и\.?\s?о|f\.?\s?i\.?\s?o|"
                       r"holder|name)\s*[:\-–]?\s*\n?[^\w\n]*([^\W\d_][^\d\n:]{2,58})", re.I)
RECEIPT_RE = re.compile(r"\bchek|skrinshot|screen\s?shot|квитанц|\bчек", re.I)
JOB_RE = re.compile(r"vakansi|вакансi|ish\s*(?:o'?rni|kerak|bor|e'?lon)|ishga\s+(?:taklif|olamiz|kerak)|ish\s+haqi|"
                    r"maosh|oylik|ish\s+vaqti|работ|зарплат|оклад|требует|ищем|hiring|salary|резюме|rezyume", re.I)
HANDLE_RE = re.compile(r"(?:@|t\.me/|telegram\.me/)([A-Za-z][A-Za-z0-9_]{3,31})\b")
NOT_ADMIN = re.compile(r"bot$|channel$|kanal$|chat$|group$|news$", re.I)
MAX_ADMIN_TURNS = 8          # bitta kanal admini bilan AI javoblari chegarasi (API tejash)
DISCOVER_INFO_LIMIT = 15     # kuniga ko'pi bilan shuncha kanal batafsil tekshiriladi
CONTACT_GAP = timedelta(minutes=10)
WEEKDAY_REPORT = 0           # dushanba — haftalik tavsiya
STATUS_UZ = {"found": "topildi", "approved": "ruxsat berildi", "contacted": "adminga yozildi",
             "offer": "narx keldi, to'lov kutilmoqda", "paid": "to'landi, e'lon kutilmoqda", "posted": "e'lon chiqdi",
             "declined": "admin rad etdi", "skipped": "o'tkazib yuborildi", "no_admin": "admin kontakti yo'q"}
USAGE = ("E'lon kanallari:\n/kanallar — ro'yxat va holat\n/kanal_qidir — hozir qidirish\n"
         "/kanal_ok <id> [vakansiya] — adminga yozishga ruxsat · /kanal_yoq <id> — kerak emas\n"
         "/tolandi <id> — to'lov qilindi (adminga e'lon matni yuboriladi) · /tolamaymiz <id> — to'lamaymiz\n"
         "/reklama — kanallar samaradorligi va tavsiyalar")


def enabled(rec: "Recruiter") -> bool:
    return bool(rec.cfg.sources.ad_placement)


# ------------------------------------------------------------------ tahlil (AI'siz)
def analyse(ref: str, info: dict, now: datetime | None = None) -> dict:
    """chat_info natijasi → faollik, ish e'lonlari ulushi, admin kontakti va ball."""
    n = now or datetime.now(timezone.utc)
    texts = [t for t in info.get("texts") or [] if t]
    dates = sorted(d for d in info.get("dates") or [] if d)
    ppd = 0.0
    if len(dates) >= 2:
        span_days = max((n - dates[0]).total_seconds() / 86400, 0.5)
        ppd = round(len(dates) / span_days, 1)
        if n - dates[-1] > timedelta(days=14):     # oxirgi post 2 haftadan eski — faol emas
            ppd = 0.0
    job = round(sum(1 for t in texts if JOB_RE.search(t)) / len(texts), 2) if texts else 0.0
    own = ref.lstrip("@").lower()
    handles = []
    for h in HANDLE_RE.findall(info.get("about") or ""):
        if h.lower() != own and not NOT_ADMIN.search(h) and f"@{h}" not in handles:
            handles.append(f"@{h}")
    for a in info.get("admins") or []:
        if a and a not in handles:
            handles.append(a)
    members = int(info.get("members") or 0)
    score = round(min(ppd, 30) * (0.3 + job) * math.log10(max(members, 10)), 1)
    return {"members": members, "posts_per_day": ppd, "job_share": job, "admin": handles[0] if handles else "",
            "score": score}


def queries(rec: "Recruiter") -> list[str]:
    q = [x.strip() for x in rec.cfg.sources.ad_queries if x.strip()]
    if q:
        return q[:8]
    out = ["ish e'lonlari", "vakansiya", "ish bor", "работа вакансии"]
    for v in rec.cfg.open_vacancies()[:4]:
        out.insert(0, f"{v.title} ish")
    return out[:8]


async def discover(rec: "Recruiter", tg: Any, *, force: bool = False, now: datetime | None = None) -> list[dict]:
    """Yangi faol kanal/guruhlarni topadi va bazaga yozadi (kuniga bir marta). → yangi topilganlar."""
    n = now or datetime.now(timezone.utc)
    day = local_now(rec.cfg.company.utc_offset_hours).date().isoformat()
    if not force and rec.db.kv_get("ad_discover_day") == day:
        return []
    rec.db.kv_set("ad_discover_day", day)
    seen: dict[str, dict] = {}
    for q in queries(rec):
        try:
            for r in await tg.search_chats(q, limit=20):
                if r.get("username") and r["username"].lower() not in seen:
                    seen[r["username"].lower()] = r
        except Exception:  # noqa: BLE001
            log.warning("Kanal qidiruvi xatosi: %s", q, exc_info=True)
    fresh = [r for r in seen.values() if r.get("members", 0) >= rec.cfg.sources.ad_min_members
             and rec.db.find_ad_channel(r["username"]) is None
             and r["username"] not in {str(c) for c in rec.cfg.sources.post_chats}]
    fresh.sort(key=lambda r: -r.get("members", 0))
    added = []
    for r in fresh[:DISCOVER_INFO_LIMIT]:
        try:
            info = await tg.chat_info(r["username"])
        except Exception as e:  # noqa: BLE001
            log.info("Kanal ma'lumoti olinmadi %s: %s", r["username"], e)
            continue
        a = analyse(r["username"], info, n)
        if a["posts_per_day"] < 0.3:                 # jim kanal — tavsiya qilinmaydi
            continue
        ch = rec.db.add_ad_channel(r["username"], title=r.get("title", "")[:120], kind=r.get("kind", "channel"),
                                   status="found", **a)
        added.append(ch)
    if added:
        rec.db.log(None, "ad_found", ", ".join(c["ref"] for c in added)[:400])
    return added


def channel_line(c: dict) -> str:
    adm = c["admin"] or "admin kontakti yo'q"
    return (f"#{c['id']} {c['title'] or c['ref']} ({c['ref']}, {'guruh' if c['kind'] == 'group' else 'kanal'}) — "
            f"{c['members']} a'zo, kuniga ~{c['posts_per_day']:g} post, {round(c['job_share'] * 100)}% ish e'lonlari, "
            f"{adm}")


def found_text(chs: list[dict]) -> str:
    lines = [channel_line(c) for c in chs[:10]]
    return ("🔎 Vakansiyalar uchun faol e'lon kanallari topildi:\n" + "\n".join(lines) +
            "\n\nAdminiga yozib narx va shartlarni so'rashim uchun: /kanal_ok <id> (masalan /kanal_ok "
            f"{chs[0]['id']}). Kerak emas: /kanal_yoq <id>. To'lovni men qilmayman — narx kelsa, HR menejeridan "
            "so'rayman.")


# ------------------------------------------------------------------ adminga yozish
def _vacancy_title(rec: "Recruiter", ch: dict) -> str:
    v = rec.cfg.vacancy(ch.get("vacancy")) or next(iter(rec.cfg.open_vacancies()), None)
    return v.title if v else "ish e'loni"


def first_message(rec: "Recruiter", ch: dict) -> str:
    where = "guruhingizda" if ch["kind"] == "group" else "kanalingizda"
    return (f"Assalomu alaykum! Men {rec.cfg.company.name} kompaniyasining HR yordamchisiman. «{ch['title'] or ch['ref']}» "
            f"{where} ish e'loni ({_vacancy_title(rec, ch)}) joylashtirmoqchimiz. Narxi va shartlari qanday "
            "(qancha vaqt turadi, tepaga qo'yiladimi, to'lov qanday qilinadi)? Rahmat!")


async def contact_step(rec: "Recruiter", tg: Any, now: datetime | None = None) -> dict | None:
    """Ruxsat berilgan bitta kanal adminiga birinchi xabar (ish vaqtida, kunlik limit va oraliq bilan)."""
    n = now or datetime.now(timezone.utc)
    c = rec.cfg.company
    if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end, now=n):
        return None
    paused = parse_iso(rec.db.kv_get("outreach_paused_until"))
    if paused and paused > n:
        return None
    last = parse_iso(rec.db.kv_get("ad_last_contact"))
    if last and n - last < CONTACT_GAP:
        return None
    day_start = local_now(c.utc_offset_hours).replace(hour=0, minute=0, second=0, microsecond=0)
    if rec.db.count_events_since("ad_contacted", day_start) >= rec.cfg.sources.ad_daily_contacts:
        return None
    queue = rec.db.list_ad_channels(("approved",), limit=1)
    if not queue:
        return None
    ch = queue[0]
    if not ch["admin"]:
        ch = rec.db.update_ad_channel(ch["id"], status="no_admin")
        await rec.notify(f"ℹ️ {ch['title'] or ch['ref']} ({ch['ref']}) tavsifida admin kontakti yo'q — yozib "
                         "bo'lmadi. Kanalda «reklama» kontakti bo'lsa, menga yozing.")
        return ch
    rec.db.kv_set("ad_last_contact", n.isoformat(timespec="seconds"))
    text = first_message(rec, ch)
    try:
        uid = await tg.send_admin(ch["admin"], text)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "PeerFloodError":
            rec.db.kv_set("outreach_paused_until", (n + timedelta(hours=24)).isoformat())
            await rec.notify("⛔ Telegram notanish odamlarga yozishni vaqtincha chekladi. Adminlarga yozish 24 soatga "
                             "to'xtatildi.")
            return None
        log.error("Kanal adminiga yozilmadi %s: %s", ch["admin"], e)
        return rec.db.update_ad_channel(ch["id"], status="no_admin", meta={**ch["meta"], "error": str(e)[:200]})
    meta = {**ch["meta"], "history": [{"role": "agent", "text": text, "at": n.isoformat(timespec="seconds")}]}
    rec.db.log(None, "ad_contacted", ch["ref"])
    return rec.db.update_ad_channel(ch["id"], status="contacted", admin_id=uid, meta=meta)


# ------------------------------------------------------------------ to'lov rekvizitlari (AI'siz)
def payment_details(text: str) -> dict:
    """Admin xabaridagi to'lov ma'lumotlari: karta raqami, karta egasi, chek so'ralganmi."""
    out: dict = {}
    for m in CARD_RE.finditer(text or ""):
        digits = re.sub(r"\D", "", m.group(0))
        if 16 <= len(digits) <= 19:
            out["card"] = " ".join(digits[i:i + 4] for i in range(0, len(digits), 4))
            break
    h = HOLDER_RE.search(text or "")
    if h:
        name = re.sub(r"\s+", " ", h.group(1)).strip(" .,-–*")
        if len(name) >= 3:
            out["holder"] = name[:60]
    if RECEIPT_RE.search(text or ""):
        out["receipt"] = True
    return out


def payment_lines(ch: dict) -> str:
    pay = (ch.get("meta") or {}).get("payment") or {}
    if not pay.get("card") and not pay.get("holder"):
        return "To'lov rekvizitlari: admin hali yubormadi — yuborsa, darhol yetkazaman."
    lines = ["To'lov rekvizitlari (admin yubordi):"]
    if pay.get("card"):
        lines.append(f"Karta: {pay['card']}")
    if pay.get("holder"):
        lines.append(f"Karta egasi: {pay['holder']}")
    if pay.get("receipt"):
        lines.append(f"Admin to'lovdan keyin chekni (skrinshot) {ch['admin'] or 'adminga'} ga yuborishni so'radi.")
    return "\n".join(lines)


def _same_reply(reply: str, hist: list[dict]) -> bool:
    """Agent shu mazmunni oxirgi javoblarida allaqachon aytganmi (takror yozmaslik uchun)."""
    def norm(t: str) -> str:
        return re.sub(r"[\W_]+", " ", t.lower()).strip()
    r = norm(reply)
    return any(SequenceMatcher(None, r, norm(h["text"])).ratio() > 0.8
               for h in [h for h in hist if h["role"] == "agent"][-3:])


# ------------------------------------------------------------------ admin javobi
def admin_system(rec: "Recruiter", ch: dict) -> str:
    return (f"Sen {rec.cfg.company.name} kompaniyasining HR yordamchisisan va «{ch['title'] or ch['ref']}» ({ch['ref']}) "
            f"Telegram {('guruhi' if ch['kind'] == 'group' else 'kanali')} admini bilan ish e'loni "
            f"({_vacancy_title(rec, ch)}) joylashtirish haqida yozishyapsan. Holat: {STATUS_UZ.get(ch['status'])}.\n"
            "Qoidalar: qisqa va xushmuomala yoz, admin tilida. Narx va shartlarni (muddat, pin, takror, to'lov usuli) "
            "aniqlashtir. To'lovni HR menejeri qiladi — o'zing to'lov va'da qilma, to'langanini aytma, karta yoki parol "
            "so'rama va berma, karta raqamini qayta yozma, savdolashib bahslashma. Narx aytilsa: «Rahmat, HR menejerimizga yetkazaman, to'lovdan "
            "keyin e'lon matnini yuboraman» degan mazmunda javob ber. Kompaniya haqidagi maxfiy ma'lumotni aytma. "
            "Faqat JSON maydonlarini to'ldir.")


def payment_request(rec: "Recruiter", ch: dict, last_text: str) -> str:
    return (f"💳 To'lov so'rovi #{ch['id']} — iltimos, ko'rib chiqing.\n"
            f"Nima uchun: «{_vacancy_title(rec, ch)}» vakansiyasi e'lonini «{ch['title'] or ch['ref']}» ({ch['ref']}) "
            f"{'guruhiga' if ch['kind'] == 'group' else 'kanaliga'} joylash — nomzodlar oqimini oshirish uchun.\n"
            f"Kanal: {ch['members']} a'zo, kuniga ~{ch['posts_per_day']:g} post, {round(ch['job_share'] * 100)}% ish "
            f"e'lonlari.\nNarx: {ch['price'] or '—'}" + (f"\nShartlar: {ch['terms']}" if ch["terms"] else "") +
            f"\nAdmin: {ch['admin']}\nAdmin xabari: «{short(last_text, 600)}»\n" + payment_lines(ch) + "\n"
            "⚠️ To'lashdan oldin bu odam haqiqatan kanal admini ekanini (kanal tavsifidagi kontakt) tekshiring.\n"
            f"To'lagach: /tolandi {ch['id']} — adminga e'lon matnini yuboraman. Kerak emas: /tolamaymiz {ch['id']}")


async def on_admin_message(rec: "Recruiter", tg: Any, ch: dict, text: str,
                           now: datetime | None = None) -> str | None:
    """Kanal admini yozdi. → adminga yuboriladigan javob (yoki None)."""
    from .llm import LLMError
    from .schemas import AdReply
    n = now or datetime.now(timezone.utc)
    meta = dict(ch["meta"])
    hist = list(meta.get("history") or [])[-10:]
    hist.append({"role": "admin", "text": text[:2000], "at": n.isoformat(timespec="seconds")})
    meta["history"] = hist[-12:]
    pay_old = dict(meta.get("payment") or {})
    pay_new = {**pay_old, **payment_details(text)}
    meta["payment"] = pay_new
    if ch["status"] in CLOSED:      # qaror allaqachon aytilgan — javob yo'q, nomzod sifatida ham qabul qilinmaydi
        rec.db.update_ad_channel(ch["id"], meta=meta)
        return None
    if ch["status"] == "offer":     # to'lov so'rovi HR'da — qaror bo'lguncha AI yo'q, adminga bir marta kutish javobi
        reply = None if meta.get("hold_sent") else HOLD_REPLY
        if reply:
            meta["hold_sent"] = True
            hist.append({"role": "agent", "text": reply, "at": n.isoformat(timespec="seconds")})
            meta["history"] = hist[-12:]
        ch = rec.db.update_ad_channel(ch["id"], meta=meta)  # type: ignore[assignment]
        if pay_new != pay_old and (pay_new.get("card") or pay_new.get("holder")):
            await rec.notify_head_hr(f"💳 To'lov so'rovi #{ch['id']} ({ch['ref']}) — admin rekvizit yubordi.\n"
                                     + payment_lines(ch) +
                                     "\n⚠️ To'lashdan oldin bu odam haqiqatan kanal admini ekanini tekshiring.\n"
                                     f"To'lagach: /tolandi {ch['id']} · Kerak emas: /tolamaymiz {ch['id']}")
        return reply
    meta["turns"] = int(meta.get("turns", 0)) + 1
    ch = rec.db.update_ad_channel(ch["id"], meta=meta)  # type: ignore[assignment]
    if meta["turns"] > MAX_ADMIN_TURNS or rec.llm.blocked():
        if meta["turns"] == MAX_ADMIN_TURNS + 1:
            await rec.notify(f"💬 {ch['ref']} admini bilan yozishma uzaydi — davomini o'zingiz ko'ring. Oxirgi xabar: "
                             f"«{short(text, 400)}»")
        return None
    convo = "\n".join(f"{'Biz' if h['role'] == 'agent' else 'Admin'}: {h['text']}" for h in hist)
    try:
        out = await rec.llm.parse(system=admin_system(rec, ch), messages=[{"role": "user", "content": convo}],
                                  schema=AdReply, purpose="ad_admin", effort="low", max_tokens=1500, fast=True)
    except LLMError as e:
        log.error("Admin javobi tahlil qilinmadi %s: %s", ch["ref"], e)
        await rec.notify(f"💬 {ch['ref']} admini yozdi (AI tahlil qila olmadi): «{short(text, 500)}»")
        return None
    upd: dict = {}
    if out.price.strip():
        upd.update(price=out.price.strip()[:200], amount=max(0.0, float(out.amount or 0)),
                   currency=out.currency.strip()[:8])
    if out.terms.strip():
        upd["terms"] = out.terms.strip()[:300]
    if out.declined:
        upd["status"] = "declined"
    elif ch["status"] == "paid" and (out.published or out.post_link.strip()):
        upd["status"] = "posted"
        meta["posted_at"], meta["link"] = n.isoformat(timespec="seconds"), out.post_link.strip()[:200]
        upd["meta"] = meta
    elif ch["status"] == "contacted" and upd.get("price"):
        upd["status"] = "offer"
    ch = rec.db.update_ad_channel(ch["id"], **upd) if upd else ch  # type: ignore[assignment]
    if upd.get("status") == "offer":
        rec.db.log(None, "ad_offer", f"{ch['ref']}: {ch['price']}")
        await rec.notify_head_hr(payment_request(rec, ch, text))
    elif upd.get("status") == "declined":
        await rec.notify(f"ℹ️ {ch['ref']} admini reklama qabul qilmadi: «{short(text, 300)}»")
    elif upd.get("status") == "posted":
        rec.db.log(None, "ad_posted", ch["ref"])
        if ch.get("post_id"):
            rec.db.update_post(ch["post_id"], status="sent", result={ch["ref"]: "ok"}, sent_at=meta["posted_at"])
        await rec.notify_head_hr(f"📢 E'lon chiqdi: {ch['title'] or ch['ref']} ({ch['ref']})"
                                 + (f" — {meta['link']}" if meta.get("link") else "")
                                 + ". Shu kanaldan kelgan nomzodlar alohida hisoblanadi (/reklama).")
    reply = out.reply.strip()
    if reply and _same_reply(reply, hist):
        reply = ""                  # 2.6.2: bir xil javobni qayta yozmaymiz
    if reply and upd.get("status") == "offer":
        meta["hold_sent"] = True    # "HR'ga yetkazaman" allaqachon aytildi
    if reply:
        hist.append({"role": "agent", "text": reply, "at": n.isoformat(timespec="seconds")})
        meta["history"] = hist[-12:]
    rec.db.update_ad_channel(ch["id"], meta={**ch["meta"], **{k: meta[k] for k in ("history", "hold_sent")
                                                              if k in meta}})
    return reply or None


# ------------------------------------------------------------------ to'lov va e'lon matni
async def paid(rec: "Recruiter", tg: Any, aid: int, by: str = "") -> str:
    ch = rec.db.get_ad_channel(aid)
    if not ch:
        return f"#{aid} kanal topilmadi."
    if ch["status"] not in ("offer", "contacted"):
        return f"#{aid} holati: {STATUS_UZ.get(ch['status'], ch['status'])} — to'lov belgilanmadi."
    v = rec.cfg.vacancy(ch.get("vacancy")) or next(iter(rec.cfg.open_vacancies()), None)
    if v is None:
        return "Ochiq vakansiya yo'q — e'lon matnini tayyorlab bo'lmadi."
    prev = next((p for p in rec.db.list_posts(vacancy=v.slug, limit=10) if p["status"] in ("draft", "sent")), None)
    try:
        body = prev["text"] if prev else (await rec.generate_vacancy_post(v.slug)).strip()
    except Exception as e:  # noqa: BLE001
        return f"E'lon matni tayyorlanmadi: {e}"
    body = re.sub(r"\n*👉 Ariza: \S+\s*$", "", body).strip()
    post = rec.db.add_post(v.slug, body, [ch["ref"]])
    link = tg.apply_link(post["id"]) if tg is not None and hasattr(tg, "apply_link") else ""
    if link:
        body = f"{body}\n\n👉 Ariza: {link}"
        rec.db.update_post(post["id"], text=body, status="sending")
    meta = {**ch["meta"], "paid_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "paid_by": by}
    ch = rec.db.update_ad_channel(aid, status="paid", post_id=post["id"], vacancy=v.slug, meta=meta)  # type: ignore
    msg = ("To'lov amalga oshirildi, rahmat! E'lon matni quyida. Joylagach, post havolasini yuborsangiz "
           "minnatdor bo'lardik.\n\n" + body)
    sent = False
    if tg is not None and ch["admin"]:
        try:
            await tg.send_admin(ch["admin_id"] or ch["admin"], msg)
            sent = True
        except Exception as e:  # noqa: BLE001
            log.error("Adminga e'lon matni yuborilmadi %s: %s", ch["ref"], e)
    rec.db.log(None, "ad_paid", f"{ch['ref']} {ch['price']}")
    return (f"✅ #{aid} {ch['ref']}: to'lov belgilandi. " +
            ("Adminga e'lon matni yuborildi, joylagach xabar beraman." if sent else
             "Adminga e'lon matni yuborilmadi — uni o'zingiz yuboring:\n\n" + body))


async def skip(rec: "Recruiter", tg: Any, aid: int, *, notify_admin: bool, by: str = "") -> str:
    ch = rec.db.get_ad_channel(aid)
    if not ch:
        return f"#{aid} kanal topilmadi."
    rec.db.update_ad_channel(aid, status="skipped", meta={**ch["meta"], "skipped_by": by,
                                                           "skipped_at": datetime.now(timezone.utc).isoformat(
                                                               timespec="seconds")})
    if notify_admin and tg is not None and ch["status"] in ACTIVE and ch["admin"]:
        try:
            await tg.send_admin(ch["admin_id"] or ch["admin"], "Rahmat, javobingiz uchun! Hozircha shu kanalda e'lon "
                                                                "bermaymiz. Kerak bo'lsa yana yozamiz.")
        except Exception:  # noqa: BLE001
            log.warning("Adminga rad javobi yuborilmadi %s", ch["ref"], exc_info=True)
    return f"#{aid} {ch['ref']} — o'tkazib yuborildi."


# ------------------------------------------------------------------ samaradorlik va tavsiyalar
def effectiveness(rec: "Recruiter") -> list[dict]:
    """Pullik kanallar: narx, nomzodlar, saralanganlar, 1 nomzod/saralangan narxi."""
    stats = rec.db.source_stats()
    rows = []
    for ch in rec.db.list_ad_channels(("paid", "posted"), limit=500):
        s = stats.get(ch["ref"], {"candidates": 0, "shortlisted": 0})
        amt = ch["amount"] or 0
        rows.append({**ch, "candidates": s["candidates"], "shortlisted": s["shortlisted"],
                     "per_candidate": round(amt / s["candidates"]) if amt and s["candidates"] else None,
                     "per_shortlisted": round(amt / s["shortlisted"]) if amt and s["shortlisted"] else None})
    rows.sort(key=lambda r: (-r["shortlisted"], r["per_shortlisted"] or 1e18, -r["candidates"]))
    return rows


def recommendations(rec: "Recruiter", now: datetime | None = None) -> str:
    n = now or datetime.now(timezone.utc)
    from .hiring import channel_ranking
    rows = effectiveness(rec)
    out = ["📊 E'lon kanallari samaradorligi va tavsiyalar"]
    if rows:
        out.append("Pullik e'lonlar:")
        for r in rows[:10]:
            cost = f", 1 saralangan ≈ {r['per_shortlisted']} {r['currency']}" if r["per_shortlisted"] else ""
            out.append(f"• {r['title'] or r['ref']} ({r['ref']}): {r['price'] or '—'} → {r['candidates']} nomzod, "
                       f"{r['shortlisted']} saralangan{cost}")
    good = [r for r in rows if r["shortlisted"] > 0]
    tips = []
    if good:
        tips.append(f"Eng samaralisi: {good[0]['ref']} — keyingi e'lonni ham shu yerga berish tavsiya etiladi.")
    for r in rows:
        at = parse_iso((r["meta"] or {}).get("posted_at") or (r["meta"] or {}).get("paid_at"))
        if at and n - at > timedelta(days=5) and r["candidates"] == 0:
            tips.append(f"{r['ref']}: 5 kundan beri birorta nomzod kelmadi — qayta to'lamaslik tavsiya etiladi.")
    free = [r for r in channel_ranking(rec) if r["shortlisted"] > 0 and r["chat"] not in {x["ref"] for x in rows}]
    if free:
        tips.append("Bepul manbalardan eng yaxshisi: " + ", ".join(f"{r['chat']} ({r['shortlisted']} saralangan)"
                                                                 for r in free[:3]) + ".")
    untried = rec.db.list_ad_channels(("found",), limit=3)
    if untried:
        tips.append("Hali sinalmagan faol kanallar: " + ", ".join(f"#{c['id']} {c['ref']}" for c in untried) +
                    " — sinash uchun /kanal_ok <id>.")
    if not tips and not rows:
        return "E'lon kanallari bo'yicha hali ma'lumot yo'q. /kanal_qidir — faol kanallarni topish."
    if tips:
        out.append("Tavsiyalar:")
        out += [f"• {t}" for t in tips]
    return "\n".join(out)


def list_text(rec: "Recruiter") -> str:
    chs = rec.db.list_ad_channels(limit=30)
    if not chs:
        return "Hali e'lon kanallari topilmagan. /kanal_qidir — hozir qidirish.\n\n" + USAGE
    order = ["offer", "paid", "contacted", "approved", "found", "posted", "no_admin", "declined", "skipped"]
    chs.sort(key=lambda c: (order.index(c["status"]) if c["status"] in order else 99, -c["score"]))
    lines = [f"{channel_line(c)} · {STATUS_UZ.get(c['status'], c['status'])}"
             + (f" · narx: {c['price']}" if c["price"] else "") for c in chs[:20]]
    return "E'lon kanallari:\n" + "\n".join(lines) + "\n\n" + USAGE


OWNER_ONLY = ("/kanal_qidir", "/kanal_ok", "/kanal_yoq")
COMMANDS = ("/kanallar", "/kanal_qidir", "/kanal_ok", "/kanal_yoq", "/tolandi", "/tolamaymiz", "/reklama")


async def command(rec: "Recruiter", text: str, *, by: str = "owner") -> str | None:
    """E'lon kanallari buyruqlari (AI'siz). Boshqa matn — None."""
    t = (text or "").strip()
    cmd, _, arg = t.partition(" ")
    cmd = cmd.lower().split("@")[0]
    if cmd not in COMMANDS:
        return None
    if cmd in OWNER_ONLY and by != "owner":
        return "Bu buyruq faqat rahbar uchun."
    tg = getattr(rec, "ad_tg", None)
    if cmd == "/kanallar":
        return list_text(rec)
    if cmd == "/reklama":
        return recommendations(rec)
    if cmd == "/kanal_qidir":
        if tg is None:
            return "Telegram ulanmagan — qidirib bo'lmaydi."
        found = await discover(rec, tg, force=True)
        return found_text(found) if found else "Yangi faol kanal topilmadi (oldin topilganlar: /kanallar)."
    parts = arg.split()
    if not parts or not parts[0].lstrip("#").isdigit():
        return USAGE
    aid = int(parts[0].lstrip("#"))
    ch = rec.db.get_ad_channel(aid)
    if not ch:
        return f"#{aid} kanal topilmadi."
    if cmd == "/kanal_ok":
        slug = parts[1] if len(parts) > 1 else ch.get("vacancy") or ""
        if slug and slug not in rec.cfg.vacancies:
            return f"Vakansiya topilmadi. Mavjud: {', '.join(rec.cfg.vacancies)}"
        if ch["status"] not in ("found", "skipped", "no_admin", "declined"):
            return f"#{aid} holati: {STATUS_UZ.get(ch['status'])}."
        rec.db.update_ad_channel(aid, status="approved", vacancy=slug)
        return (f"✅ #{aid} {ch['ref']}: adminiga ish vaqtida yozib, narx va shartlarni so'rayman. Narx kelsa, "
                "to'lovni HR menejeridan so'rayman.")
    if cmd == "/kanal_yoq":
        return await skip(rec, tg, aid, notify_admin=False, by=by)
    if cmd == "/tolandi":
        return await paid(rec, tg, aid, by=by)
    return await skip(rec, tg, aid, notify_admin=True, by=by)   # /tolamaymiz


# ------------------------------------------------------------------ fon vazifasi
async def tick(rec: "Recruiter", tg: Any, now: datetime | None = None) -> None:
    """Scheduler (ish vaqtida): kuniga bir qidiruv, adminlarga navbatdagi xabar, haftalik tavsiya."""
    if not enabled(rec) or tg is None:
        return
    n = now or datetime.now(timezone.utc)
    try:
        found = await discover(rec, tg, now=n)
        if found:
            await rec.notify(found_text(found))
    except Exception:  # noqa: BLE001
        log.exception("Kanal qidiruvi xatosi")
    try:
        await contact_step(rec, tg, n)
    except Exception:  # noqa: BLE001
        log.exception("Kanal adminiga yozishda xato")
    loc = local_now(rec.cfg.company.utc_offset_hours)
    week = f"{loc.isocalendar()[0]}-{loc.isocalendar()[1]}"
    if loc.weekday() == WEEKDAY_REPORT and rec.db.kv_get("ad_report_week") != week:
        rec.db.kv_set("ad_report_week", week)
        if rec.db.list_ad_channels(limit=1):
            await rec.notify(recommendations(rec, n))
