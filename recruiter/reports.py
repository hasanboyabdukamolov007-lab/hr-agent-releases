"""Hisobotlar: Telegram matni, Excel (XLSX) va Word (DOCX)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import address, pricing
from .config import AppConfig, Vacancy
from .db import DB
from .stages import IN_PROGRESS, ORDER, label
from .textutil import fmt_local, local_now, sheet_title, short

KO_MARK = {"pass": "✔", "fail": "✘", "unknown": "?"}
VERDICT_UZ = {"shortlisted": "Saralangan", "reserve": "Zaxira", "rejected": "Rad etilgan"}


_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
_URL = re.compile(r"https?://\S+|t\.me/\S+")
VOICE_LIMIT = 1500   # rahbarga ovozli xabar: ~1,5–2 daqiqa; uzunroq matn — ovozda qisqa, to'liq matni ostida


def speakable(text: str, limit: int = VOICE_LIMIT) -> str:
    """Rahbarga ovozli xabar uchun matn: emoji, markdown, havolalarsiz; uzun bo'lsa — gap chegarasida qisqartiriladi."""
    t = _URL.sub("havola", text or "")
    t = _EMOJI.sub("", t).replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"^[ \t]*[-•·✓✔✘👤]+[ \t]*", "", t, flags=re.M)
    t = re.sub(r"[ \t]+", " ", t)
    t = "\n".join(ln.strip() for ln in t.split("\n") if ln.strip())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind(".\n"), cut.rfind("\n"), cut.rfind("! "), cut.rfind("? "))
    cut = cut[:end + 1] if end > limit // 2 else cut[:cut.rfind(" ")]
    return cut.rstrip() + "\nQolgani matnda yozilgan."


def split_message(text: str, limit: int = 3900) -> list[str]:
    """Telegram 4096 belgi chegarasi uchun matnni bo'laklarga ajratadi (qatorlar bo'yicha)."""
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            parts.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            parts.append(cur.rstrip())
            cur = ""
        cur += line + "\n"
    if cur.strip():
        parts.append(cur.rstrip())
    return parts or [""]


# 2.6.1: buyruq shablonlari Telegram'da monospace — bosilganda nusxalanadi (/kanal_ok 1, /suhbat 12 ertaga 15:00)
_CMD_ARG = (r"(?:<[^<>\n]{1,40}>|\[[^\[\]\n]{1,40}\]|\d{1,2}[.:]\d{2}(?:[.:]\d{2,4})?|\d+"
            r"|ertaga|bugun|indinga|dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba)")
_CMD_RE = re.compile(r"(?<![\w/:.@`])/[a-z][a-z0-9_]*(?:[ \t]+" + _CMD_ARG + r"(?![\w]))*", re.I)
_TICKS_RE = re.compile(r"`[^`\n]*`")


def command_spans(text: str) -> list[tuple[int, int]]:
    """Matndagi buyruq shablonlari (argumentlari bilan) → [(boshi, oxiri)]. `...` ichidagilar tashlab ketiladi."""
    ticked = [m.span() for m in _TICKS_RE.finditer(text)]
    return [m.span() for m in _CMD_RE.finditer(text)
            if not any(a <= m.start() < b for a, b in ticked)]


def md_commands(text: str) -> str:
    """Markdown (parse_mode="md") uchun: buyruqlar `...` ichiga olinadi."""
    out, last = [], 0
    for a, b in command_spans(text):
        out += [text[last:a], "`", text[a:b], "`"]
        last = b
    return "".join(out) + text[last:]


def code_entities(text: str) -> list[tuple[int, int]]:
    """Oddiy matn uchun: buyruqlarning Telegram (UTF-16) offset va uzunliklari — MessageEntityCode uchun."""
    def u16(s: str) -> int:
        return len(s.encode("utf-16-le")) // 2
    return [(u16(text[:a]), u16(text[a:b])) for a, b in command_spans(text)]


def contact_line(c: dict) -> str:
    bits = []
    if c.get("phone"):
        bits.append(f"📞 {c['phone']}")
    if c.get("username"):
        bits.append(f"@{c['username']}")
    bits.append(f"#{c['id']}")
    return " · ".join(bits)


def display_name(c: dict) -> str:
    return c.get("full_name") or (f"@{c['username']}" if c.get("username") else f"Nomzod #{c['id']}")


# ======================================================================= matn
def candidate_card(cfg: AppConfig, c: dict, ev: dict | None, rank: int | None = None, full: bool = True) -> str:
    head = f"{rank}) " if rank else ""
    if not ev:
        return f"{head}{display_name(c)} — baholanmagan ({label(c['stage'])})\n   {contact_line(c)}"
    d = ev["data"]
    lines = [f"{head}{display_name(c)} — {ev['total']:.0f}/100 · {VERDICT_UZ.get(ev['verdict'], ev['verdict'])}",
             f"   {contact_line(c)}"]
    exp = d.get("experience_summary") or ""
    sal = d.get("salary_expectation") or ""
    if exp or sal:
        lines.append("   " + " · ".join(x for x in (f"Tajriba: {exp}" if exp else "",
                                                       f"Kutilma: {sal}" if sal else "") if x))
    kos = d.get("knockouts") or []
    if kos:
        lines.append("   Majburiy: " + " · ".join(f"{KO_MARK.get(k['status'], '?')} {short(k['text'], 40)}"
                                                 for k in kos))
    crit = d.get("criteria") or []
    if crit:
        lines.append("   Mezonlar: " + " · ".join(
            f"{x['title']} {x['score'] if x['score'] is not None else '—'}/5" for x in crit))
    if ev.get("test_score") is not None:
        lines.append(f"   Amaliy test: {ev['test_score']:.0f}%")
    # 2.6.0: intizom (muddatlar) va halollik
    from . import discipline
    badge = discipline.badge(c.get("progress") or {})
    integ = {"doubtful": "⚠️ halollik shubhali", "dishonest": "⛔ halollik buzilgan"}.get(d.get("integrity") or "", "")
    if badge or integ:
        lines.append("   Intizom/halollik: " + " · ".join(x for x in (badge, integ) if x)
                     + (f" — {short(d.get('integrity_notes') or '', 120)}" if integ and d.get("integrity_notes") else ""))
    if full:
        for s in (d.get("strengths") or [])[:3]:
            lines.append(f"   ➕ {s}")
        for r in (d.get("risks") or [])[:3]:
            lines.append(f"   ⚠️ {r}")
        for r in d.get("reasons") or []:
            lines.append(f"   ℹ️ {r}")
        qs = d.get("interview_questions") or []
        if qs:
            lines.append("   Suhbatda so'rang: " + " | ".join(qs[:3]))
    return "\n".join(lines)


def ranked(db: DB, vacancy: str, verdicts: tuple[str, ...] = ("shortlisted", "reserve")) -> list[tuple[dict, dict]]:
    out = []
    for c in db.list_candidates(vacancy=vacancy, limit=1000):
        ev = db.latest_evaluation(c["id"])
        if ev and ev["vacancy"] == vacancy and ev["verdict"] in verdicts and c["stage"] not in ("declined", "not_candidate"):
            out.append((c, ev))
    out.sort(key=lambda x: x[1]["total"], reverse=True)
    return out


def shortlist_text(cfg: AppConfig, db: DB, vacancy: str, top_n: int = 5) -> str:
    v = cfg.vacancy(vacancy)
    if v is None:
        return f"'{vacancy}' vakansiyasi topilmadi. Mavjud: {', '.join(cfg.vacancies)}"
    rows = ranked(db, vacancy)
    short_n = sum(1 for _, e in rows if e["verdict"] == "shortlisted")
    reserve_n = len(rows) - short_n
    head = [f"✅ {v.title} — eng mos nomzodlar",
            f"Byudjet: {v.salary.text()} · Saralangan: {short_n} · Zaxira: {reserve_n}",
            "Moslik bali = mezonlar (dalil bilan, 0–5) va amaliy test; majburiy talablar alohida tekshiriladi.", ""]
    if not rows:
        in_prog = len(db.list_candidates(vacancy=vacancy, stages=IN_PROGRESS))
        return "\n".join(head[:2]) + f"\n\nHozircha baholangan mos nomzod yo'q. Jarayonda: {in_prog} ta."
    body = [candidate_card(cfg, c, ev, i) for i, (c, ev) in enumerate(rows[:top_n], 1)]
    tail = []
    if len(rows) > top_n:
        tail = ["", f"Yana {len(rows) - top_n} ta mos/zaxira nomzod bor — to'liq ro'yxat Excel faylda."]
    return "\n".join(head) + "\n\n".join(body) + "\n".join(tail)


def pipeline_text(cfg: AppConfig, db: DB) -> str:
    counts = db.stage_counts()
    total_by_stage: dict[str, int] = {}
    for st in counts.values():
        for k, n in st.items():
            total_by_stage[k] = total_by_stage.get(k, 0) + n
    total = sum(total_by_stage.values()) - total_by_stage.get("lead", 0) - total_by_stage.get("not_candidate", 0)
    active = sum(total_by_stage.get(s, 0) for s in ("new", "screening", "testing", "shortlisted", "interview", "reserve"))
    now = local_now(cfg.company.utc_offset_hours)
    lines = [f"📊 Rekruting holati — {now:%d.%m.%Y %H:%M}",
             f"Jami nomzodlar: {total} · Faol: {active} · Rad etilgan: {total_by_stage.get('rejected', 0)}"
             f" · Ishga olindi: {total_by_stage.get('hired', 0)}"]
    stage_bits = [f"{label(s)} {total_by_stage[s]}" for s in ORDER if total_by_stage.get(s)]
    if stage_bits:
        lines.append("Bosqichlar: " + " · ".join(stage_bits))
    lines.append("")
    lines.append("Vakansiyalar:" if cfg.vacancies else "Vakansiyalar hali sozlanmagan.")
    for v in cfg.vacancies.values():
        st = counts.get(v.slug, {})
        n = sum(st.values())
        prog = sum(st.get(s, 0) for s in IN_PROGRESS)
        status = "" if v.status == "open" else f" [{v.status}]"
        lines.append(f"• {v.title}{status} ({v.salary.text()}): jami {n} · jarayonda {prog} · "
                     f"saralangan {st.get('shortlisted', 0)} · suhbat {st.get('interview', 0)} · "
                     f"zaxira {st.get('reserve', 0)} · rad {st.get('rejected', 0)}")
    if counts.get(""):
        lines.append(f"• Vakansiyasi aniqlanmagan: {sum(counts[''].values())}")
    attention = [c for c in db.list_candidates(limit=1000) if c.get("needs_human") and c["ai_paused"]]
    if attention:
        lines.append("")
        lines.append("🔔 E'tibor talab qiladi: " + ", ".join(f"#{c['id']} {display_name(c)} ({short(c['needs_human'], 50)})"
                                                         for c in attention[:8]))
    leads = total_by_stage.get("lead", 0)
    if leads:
        lines.append(f"🔎 Kanallardan topilgan, hali yozilmagan: {leads}")
    cost = today_cost(db)
    if cost:
        lines.append(f"💸 AI xarajati (bugun, taxminan): ${cost:.2f}")
    return "\n".join(lines)


REACHED_SCREENING = ("screening", "testing", "shortlisted", "interview", "reserve", "rejected", "hired",
                     "declined", "unresponsive")
GOOD_STAGES = ("shortlisted", "interview", "hired")


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def metrics(db: DB, days: int = 30) -> dict:
    """2.5.0: samaradorlik — voronka (kelgan → suhbatlashgan → baholangan → saralangan → ishga olingan), agentning
    o'rtacha (mediana) javob vaqti, baholashgacha vaqt va eng yaxshi manbalar. AI chaqirilmaydi — faqat bazadan."""
    raw = db.metrics_raw(datetime.now(timezone.utc) - timedelta(days=days))
    st = raw["stages"]
    came = sum(n for k, n in st.items() if k not in ("lead", "not_candidate"))
    talked = sum(st.get(k, 0) for k in REACHED_SCREENING)
    good = sum(st.get(k, 0) for k in GOOD_STAGES)
    evaluated = len(raw["eval_hours"])
    reply = _median(raw["reply_seconds"])
    to_eval = _median(raw["eval_hours"])
    return {
        "days": days,
        "funnel": {"came": came, "talked": talked, "evaluated": evaluated, "shortlisted": good,
                   "hired": st.get("hired", 0)},
        "shortlist_rate": round(100 * good / came, 1) if came else None,
        "reply_median_sec": None if reply is None else round(reply),
        "eval_median_hours": None if to_eval is None else round(to_eval, 1),
        "sources": [{"source": r["source"], "count": int(r["n"]), "good": int(r["good"] or 0)}
                    for r in raw["sources"][:5]],
    }


def _dur(sec: float | None) -> str:
    if sec is None:
        return "—"
    if sec < 90:
        return f"{sec:.0f} soniya"
    if sec < 5400:
        return f"{sec / 60:.0f} daqiqa"
    return f"{sec / 3600:.1f} soat"


def metrics_text(db: DB, days: int = 7) -> str:
    m = metrics(db, days)
    f = m["funnel"]
    if not f["came"]:
        return ""
    lines = [f"📈 Samaradorlik ({days} kun): kelgan {f['came']} → suhbatlashgan {f['talked']} → baholangan "
             f"{f['evaluated']} → saralangan {f['shortlisted']} → ishga olingan {f['hired']}"]
    bits = [f"agent javobi (mediana) {_dur(m['reply_median_sec'])}"]
    if m["eval_median_hours"] is not None:
        bits.append(f"baholashgacha {_dur(m['eval_median_hours'] * 3600)}")
    lines.append("⏱ " + " · ".join(bits))
    best = [s for s in m["sources"] if s["good"]]
    if best:
        lines.append("🎯 Yaxshi manbalar: " + ", ".join(f"{s['source']} ({s['good']}/{s['count']})" for s in best[:3]))
    return "\n".join(lines)


def today_cost(db: DB) -> float:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return sum(pricing.row_cost(u) for u in db.usage_since(1) if u["day"] == day)


def cost_summary(db: DB, days: int = 30, budget: float = 0.0) -> dict:
    """Panel: bugun, shu oy, oy oxirigacha prognoz, turlari (yozishma / ovoz / qo'ng'iroq), qo'ng'iroq daqiqalari,
    maqsadlar bo'yicha (nima ko'p sarflayapti) va kunlik chegara (budget, USD; 0 — yo'q)."""
    today = datetime.now(timezone.utc).date()
    rows = db.usage_since(max(days, 31))
    s = pricing.summary(rows, today=today, month_start=today.replace(day=1))
    s.update(days=days, usd=s["last30"], today_usd=s["today"],
             calls=sum(r["calls"] for r in rows if r["day"] >= (today - timedelta(days=days - 1)).isoformat()),
             budget=round(float(budget or 0), 2), over_budget=bool(budget) and s["today"] >= float(budget))
    return s


# ====================================================================== Excel
FONT = "Arial"
VERDICT_FILL = {"shortlisted": "D9F2E3", "reserve": "FFF4CC", "rejected": "F8D7DA"}


def _q(sheet: str) -> str:
    """Formulada varaq nomi: bo'sh joy/belgilar uchun tirnoqqa olinadi, ichidagi ' ikkilanadi."""
    return "'" + sheet.replace("'", "''") + "'"


def export_xlsx(cfg: AppConfig, db: DB, out_dir: Path, vacancy: str | None = None) -> Path:
    """Professional Excel: Xulosa (formulalar bilan) → har vakansiya bo'yicha nomzodlar → Metodika."""
    from openpyxl import Workbook
    from openpyxl.formatting.rule import DataBarRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    cfg = address.render(cfg)  # {address} -> joriy manzil (rubrikalar HR hisobotida)
    wb = Workbook()
    summary = wb.active
    summary.title = "Xulosa"
    vacs = [cfg.vacancies[vacancy]] if vacancy else list(cfg.vacancies.values())
    head_fill = PatternFill("solid", fgColor="1F3A5F")
    thin = Side(style="thin", color="D0D7E2")
    base_font = Font(name=FONT, size=10)
    head_font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
    off = cfg.company.utc_offset_hours
    used: set[str] = {"xulosa", "metodika"}

    def style_header(ws, row: int = 1) -> None:
        for cell in ws[row]:
            cell.font = head_font
            cell.fill = head_fill
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        ws.row_dimensions[row].height = 30

    sheet_names: list[tuple[Vacancy, str, int]] = []
    for v in vacs:
        title = sheet_title(v.title, used)
        ws = wb.create_sheet(title)
        crit = list(v.criteria)
        headers = ["№", "ID", "Ism", "Telefon", "Telegram", "Bosqich", "Ball", "Mezonlar %", "Test %", "Qaror",
                   "Majburiy talablar", *[f"{c.title} (0–5)" for c in crit], "Kutilma maosh", "Tajriba", "Xulosa",
                   "Kuchli tomonlar", "Xavflar", "Suhbatda so'rang", "Manba", "Yangilangan"]
        ws.append(headers)
        style_header(ws)
        cands = [c for c in db.list_candidates(vacancy=v.slug, limit=5000) if c["stage"] != "not_candidate"]
        for i, c in enumerate(cands, 1):
            ev = db.latest_evaluation(c["id"])
            d = ev["data"] if ev and ev["vacancy"] == v.slug else {}
            ev = ev if d else None
            scores = {x["id"]: x["score"] for x in d.get("criteria", [])}
            kos = "; ".join(f"{KO_MARK.get(k['status'], '?')} {k['text']}" for k in d.get("knockouts", []))
            ws.append([i, c["id"], display_name(c), c.get("phone") or "",
                       f"@{c['username']}" if c.get("username") else "", label(c["stage"]),
                       ev["total"] if ev else None, ev["criteria_score"] if ev else None,
                       ev["test_score"] if ev else None, VERDICT_UZ.get(ev["verdict"], "") if ev else "", kos,
                       *[scores.get(x.id) for x in crit], d.get("salary_expectation", ""),
                       d.get("experience_summary", ""), d.get("summary", ""), "\n".join(d.get("strengths", [])),
                       "\n".join(d.get("risks", [])), "\n".join(d.get("interview_questions", [])),
                       c.get("source") or "", fmt_local(c.get("updated_at"), off)])
            r = ws.max_row
            for cell in ws[r]:
                cell.font = base_font
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                cell.border = Border(bottom=thin)
            if ev and ev["verdict"] in VERDICT_FILL:
                ws.cell(r, 10).fill = PatternFill("solid", fgColor=VERDICT_FILL[ev["verdict"]])
            for col in (7, 8, 9):
                ws.cell(r, col).number_format = "0.0"
            if c.get("username"):
                cell = ws.cell(r, 5)
                cell.hyperlink = f"https://t.me/{c['username']}"
                cell.font = Font(name=FONT, size=10, color="1F5FBF", underline="single")
        last = max(ws.max_row, 2)
        # Ball ustunida bir rangli data-bar (miqdor — bitta rang, och → to'q)
        ws.conditional_formatting.add(f"G2:G{last}", DataBarRule(start_type="num", start_value=0, end_type="num",
                                                                 end_value=100, color="2A78D6", showValue=True))
        widths = [5, 6, 22, 16, 16, 14, 8, 10, 8, 12, 40, *[11] * len(crit), 14, 28, 45, 35, 35, 40, 18, 16]
        for idx, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(idx)].width = w
        ws.freeze_panes = "D2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last}"
        sheet_names.append((v, title, last))

    # ------------------------------------------------------------- Xulosa
    summary.append([f"{cfg.company.name} — nomzodlar hisoboti", None, None, None, None, None, None])
    summary["A1"].font = Font(name=FONT, size=14, bold=True)
    summary.append([f"Tuzilgan: {local_now(off):%d.%m.%Y %H:%M} · AI-Recruiter · Yakuniy qaror — HR mutaxassisida"])
    summary["A2"].font = Font(name=FONT, size=9, color="666666")
    summary.append([])
    summary.append(["Vakansiya", "Byudjet", "Nomzodlar", "Saralangan", "Zaxira", "Rad etilgan", "O'rtacha ball"])
    style_header(summary, 4)
    for v, title, last in sheet_names:
        s = _q(title)
        rng = f"{s}!$J$2:$J${last}"
        summary.append([v.title, v.salary.text(),
                        f"=COUNTA({s}!$B$2:$B${last})",
                        f'=COUNTIF({rng},"Saralangan")', f'=COUNTIF({rng},"Zaxira")', f'=COUNTIF({rng},"Rad etilgan")',
                        f'=IFERROR(AVERAGE({s}!$G$2:$G${last}),"-")'])
        r = summary.max_row
        for cell in summary[r]:
            cell.font = base_font
            cell.border = Border(bottom=thin)
        summary.cell(r, 7).number_format = "0.0"
    if sheet_names:
        first, last_row = 5, summary.max_row
        summary.append(["Jami", None, *[f"=SUM({get_column_letter(c)}{first}:{get_column_letter(c)}{last_row})"
                                        for c in range(3, 7)], None])
        for cell in summary[summary.max_row]:
            cell.font = Font(name=FONT, size=10, bold=True)
    summary.append([])
    summary.append(["Izoh: \"Ball\" = (1 − test ulushi) × mezonlar % + test ulushi × test %. Mezonlar 0–5 ball bilan, "
                    "nomzodning o'z so'zlaridan dalil asosida baholangan. Batafsil — \"Metodika\" varag'ida."])
    summary.cell(summary.max_row, 1).font = Font(name=FONT, size=9, italic=True, color="666666")
    for col, w in zip("ABCDEFG", (34, 26, 12, 12, 10, 12, 14)):
        summary.column_dimensions[col].width = w
    summary.freeze_panes = "A5"

    # ------------------------------------------------------------- Metodika
    m = wb.create_sheet("Metodika")
    m.append(["Vakansiya", "Mezon", "Vazn", "Rubrika (0–5)"])
    style_header(m)
    for v in vacs:
        for c in v.criteria:
            m.append([v.title, c.title, c.weight, c.rubric])
        m.append([v.title, "Majburiy talablar", None, "; ".join(x.text for x in cfg.must_haves(v))])
        m.append([v.title, "Test ulushi / chegaralar", v.test_weight,
                  f"Saralangan ≥ {v.thresholds.shortlist:g}; zaxira ≥ {v.thresholds.reserve:g}; "
                  "majburiy talab bajarilmasa — rad"])
        m.cell(m.max_row, 3).number_format = "0%"
    for row in m.iter_rows(min_row=2):
        for cell in row:
            cell.font = base_font
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for col, w in zip("ABCD", (30, 32, 8, 90)):
        m.column_dimensions[col].width = w
    m.freeze_panes = "A2"

    stamp = local_now(off).strftime("%Y-%m-%d_%H%M")
    path = out_dir / f"nomzodlar_{vacancy or 'barchasi'}_{stamp}.xlsx"
    wb.save(path)
    return path


# ======================================================================= Word
def _shade(cell, hex_fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")       # "solid" emas — ba'zi dasturlarda qora bo'lib qoladi
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    cell._tc.get_or_add_tcPr().append(shd)


def _field(paragraph, instr: str) -> None:
    """Sahifa raqami kabi Word maydoni (PAGE, NUMPAGES)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), instr)
    run = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "1"
    run.append(t)
    fld.append(run)
    paragraph._p.append(fld)


def _table(doc, headers: list[str], rows: list[list], widths_cm: list[float], header_fill: str = "DCE6F2"):
    from docx.shared import Cm, Pt
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.autofit = False

    def fill(cells, values, bold=False):
        for i, (cell, val) in enumerate(zip(cells, values)):
            cell.width = Cm(widths_cm[i])
            parts = val if isinstance(val, list) else [str(val if val is not None else "")]
            cell.text = ""
            p = cell.paragraphs[0]
            for j, part in enumerate(parts):
                if j:
                    p = cell.add_paragraph()   # \n o'rniga alohida paragraflar
                run = p.add_run(part)
                run.bold = bold
                run.font.size = Pt(9)
    fill(t.rows[0].cells, headers, bold=True)
    for c in t.rows[0].cells:
        _shade(c, header_fill)
    for row in rows:
        fill(t.add_row().cells, row)
    return t


def export_docx(cfg: AppConfig, db: DB, out_dir: Path, vacancy: str, top_n: int = 10) -> Path:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor

    cfg = address.render(cfg)  # {address} -> joriy manzil, bo'sh ish joyi -> manzil
    v: Vacancy = cfg.vacancies[vacancy]
    rows = ranked(db, vacancy)[:top_n]
    now = local_now(cfg.company.utc_offset_hours)
    doc = Document()

    # --- Uslublar: har sarlavha darajasi uchun shrift, o'lcham, oraliq va keep_with_next aniq beriladi
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Arial", Pt(11)   # docx skill: asosiy matn 11–12 pt
    normal.paragraph_format.space_after = Pt(4)
    for name, size, before, after in (("Title", 22, 0, 6), ("Heading 1", 15, 14, 6), ("Heading 2", 12.5, 12, 4)):
        st = doc.styles[name]
        st.font.name, st.font.size, st.font.bold = "Arial", Pt(size), True
        st.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(before), Pt(after)
        st.paragraph_format.keep_with_next = True
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(2.0)
    sec.top_margin = sec.bottom_margin = Cm(2.0)
    hp = sec.header.paragraphs[0]
    hp.text = f"{cfg.company.name} · Nomzodlar hisoboti · MAXFIY — faqat ichki foydalanish uchun"
    hp.runs[0].font.size, hp.runs[0].font.color.rgb = Pt(8), RGBColor(0x88, 0x88, 0x88)
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fp.add_run("Sahifa ").font.size = Pt(8)
    _field(fp, "PAGE")
    fp.add_run(" / ").font.size = Pt(8)
    _field(fp, "NUMPAGES")

    doc.add_paragraph(f"Nomzodlar hisoboti: {v.title}", style="Title")
    meta = doc.add_paragraph(f"{cfg.company.name} · {now:%d.%m.%Y %H:%M} · tayyorladi: AI-Recruiter")
    meta.runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # --- Asosiy xulosa (executive summary)
    doc.add_heading("Asosiy xulosa", level=1)
    shortlisted = [x for x in rows if x[1]["verdict"] == "shortlisted"]
    if not rows:
        doc.add_paragraph("Hozircha baholangan mos nomzod yo'q. Agent suhbatlarni davom ettirmoqda.")
    else:
        doc.add_paragraph(f"Baholangan mos nomzodlar: {len(rows)} ta, shundan suhbatga tavsiya etiladi: "
                          f"{len(shortlisted)} ta. Quyida eng yuqori natijalar:")
        for c, ev in rows[:3]:
            d = ev["data"]
            p = doc.add_paragraph(style="List Bullet")
            p.add_run(f"{display_name(c)} — {ev['total']:.0f}/100 ({VERDICT_UZ.get(ev['verdict'])}). ").bold = True
            p.add_run(d.get("summary", ""))

    doc.add_heading("Vakansiya va baholash usuli", level=1)
    for line in (f"Maosh: {v.salary.text()}", f"Grafik: {v.schedule or '—'}", f"Ish joyi: {v.location or '—'}"):
        doc.add_paragraph(line)
    doc.add_paragraph(
        "Agent har bir nomzod bilan suhbat o'tkazdi va amaliy savollar berdi. Har bir mezon 0–5 ball bilan, "
        "nomzodning o'z so'zlaridan dalil asosida baholandi. Majburiy talablardan biri bajarilmasa — nomzod rad "
        f"etiladi. Yakuniy ball = {100 * (1 - v.test_weight):.0f}% mezonlar + {100 * v.test_weight:.0f}% amaliy test. "
        f"Saralangan: ≥ {v.thresholds.shortlist:g}, zaxira: ≥ {v.thresholds.reserve:g}. Yakuniy qaror — HR mutaxassisida.")
    _table(doc, ["Mezon", "Vazn", "Rubrika"], [[c.title, f"{c.weight:g}", c.rubric] for c in v.criteria], [4.5, 1.5, 11.0])
    musts = cfg.must_haves(v)
    if musts:
        doc.add_paragraph("Majburiy talablar:")
        for mh in musts:
            doc.add_paragraph(mh.text, style="List Bullet")

    doc.add_heading(f"Reyting (top {len(rows)})", level=1)
    if rows:
        _table(doc, ["№", "Nomzod", "Ball", "Qaror", "Tajriba", "Kutilma"],
               [[str(i), [display_name(c), contact_line(c)], f"{ev['total']:.0f}", VERDICT_UZ.get(ev["verdict"], ""),
                 ev["data"].get("experience_summary", ""), ev["data"].get("salary_expectation", "")]
                for i, (c, ev) in enumerate(rows, 1)], [0.8, 4.2, 1.3, 2.2, 5.2, 3.3])
    else:
        doc.add_paragraph("—")

    for i, (c, ev) in enumerate(rows, 1):
        d = ev["data"]
        doc.add_heading(f"{i}. {display_name(c)} — {ev['total']:.0f}/100 · {VERDICT_UZ.get(ev['verdict'])}", level=2)
        doc.add_paragraph(contact_line(c))
        if d.get("summary"):
            doc.add_paragraph(d["summary"])
        for r in d.get("reasons") or []:
            doc.add_paragraph(r).runs[0].font.color.rgb = RGBColor(0x9A, 0x6B, 0x00)
        _table(doc, ["Majburiy talab", "Holat", "Dalil"],
               [[k["text"], {"pass": "✔ bajariladi", "fail": "✘ bajarilmaydi", "unknown": "? aniqlanmagan"}
                 .get(k["status"], "?"), k.get("evidence", "")] for k in d.get("knockouts", [])], [6.0, 3.0, 8.0])
        doc.add_paragraph()
        _table(doc, ["Mezon (vazn)", "Ball", "Dalil — nomzod so'zlari", "Izoh"],
               [[f"{x['title']} ({x['weight']:g})", f"{x['score']}/5" if x["score"] is not None else "—",
                 x.get("evidence", ""), x.get("comment", "")] for x in d.get("criteria", [])], [4.0, 1.3, 6.4, 5.3])
        if d.get("tests"):
            doc.add_paragraph(f"Amaliy test: {ev['test_score']:.0f}%" if ev.get("test_score") is not None
                              else "Amaliy test").runs[0].bold = True
            for x in d["tests"]:
                doc.add_paragraph(f"{x['id']}: {x['score'] if x['score'] is not None else '—'}/5 — {x.get('comment', '')}",
                                  style="List Bullet")
        for title, key in (("Kuchli tomonlar", "strengths"), ("Xavflar", "risks"),
                           ("Aniqlanmagan", "missing_info"), ("Suhbatda so'rang", "interview_questions")):
            items = d.get(key) or []
            if items:
                doc.add_paragraph(title + ":").runs[0].bold = True
                for it in items:
                    doc.add_paragraph(it, style="List Bullet")
    path = out_dir / f"hisobot_{vacancy}_{now:%Y-%m-%d_%H%M}.docx"
    doc.save(path)
    return path


def recent_window(hours: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)
