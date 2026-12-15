"""Rahbar topshiriqlari reja asosida: tushunish → bosqichma-bosqich reja → (kerak bo'lsa) tasdiq → bajarish → hisobot.

Oqim:
1. Rahbar (Telegram matn/ovoz, panel buyruq qatori yoki jonli qo'ng'iroq) ko'p bosqichli HR topshirig'ini beradi.
2. create_plan(): AI topshiriqni o'z so'zlari bilan qayta aytadi va faqat agentda HAQIQATAN bor vositalar bilan
   reja tuzadi. Agent qila olmaydigan qadam (yuzma-yuz suhbat, shartnoma imzolash) "manual" — rahbar ishi deb belgilanadi.
   Muhim ma'lumot yetishmasa — savollar (needs_info), reja bajarilmaydi.
3. Odamlarga yetib boradigan qadam (nomzodga xabar, qo'ng'iroq, rad javobi, suhbatga taklif, topilganlarga yozish)
   bo'lsa — reja rahbar tasdig'ini kutadi. Aks holda darhol bajariladi.
   Kanalga e'lon chiqarish va notanish odamga birinchi xabar odatdagidek panel tasdig'idan o'tadi (bu yerda faqat qoralama).
4. tick() (Scheduler har daqiqada): har bir faol rejaning navbatdagi qadamini AI shu qadamga ruxsat berilgan vositalar
   bilan bajaradi; natija step_done / step_wait / step_failed bilan qaytadi. Xato — qayta urinish (5, 20, 60 daqiqa),
   3 martadan keyin reja to'xtaydi va rahbarga sababi yoziladi. Hammasi tugasa — rahbarga natijalar hisoboti.
Rejalar bazada saqlanadi: dastur qayta ishga tushsa ham davom etadi.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Callable, Literal

from pydantic import BaseModel, Field

from . import reports
from .db import now_iso, parse_iso
from .llm import LLMError
from .textutil import within_hours

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger("recruiter.planner")

MAX_STEPS = 12
MAX_ATTEMPTS = 3
RETRY_MINUTES = (5, 20, 60)
MAX_WAITS = 200                 # kutish qadami ko'pi bilan shuncha marta qayta tekshiriladi
MAX_SENDS_PER_STEP = 15         # bitta qadamda odamlarga ko'pi bilan shuncha xabar/qo'ng'iroq
STEPS_PER_TICK = 4              # bir daqiqada jami ko'pi bilan shuncha qadam (AI xarajati va tezlik uchun)

# Agent vositalari (admin.TOOLS) — reja qadamlarida ishlatilishi mumkin bo'lganlar.
READ_TOOLS = {"pipeline_overview", "list_candidates", "candidate_details", "candidate_conversation",
              "list_hiring_tasks", "list_scheduled_calls", "shortlist_report"}
INTERNAL_TOOLS = {"create_hiring_task", "set_stage", "set_ai_paused", "reevaluate", "vacancy_post",
                  "draft_vacancy_post", "cancel_scheduled_call", "propose_config_change", "notify_lead"}
# Odamlarga yetib boradigan amallar — reja rahbar tasdig'idan keyingina bajaradi
REACH_TOOLS = {"message_candidate", "invite_to_interview", "reject_candidate", "approve_outreach", "schedule_call"}
PLAN_TOOLS = READ_TOOLS | INTERNAL_TOOLS | REACH_TOOLS
TOOL_HELP = {
    "pipeline_overview": "umumiy holat: bosqichlar, vakansiyalar bo'yicha sonlar",
    "list_candidates": "nomzodlar ro'yxati (vakansiya/bosqich/ism bo'yicha filtr)",
    "candidate_details": "bitta nomzod: profil, baholash, so'nggi yozishma",
    "candidate_conversation": "nomzod bilan to'liq yozishma",
    "list_hiring_tasks": "HR topshiriqlari va ularning jarayoni",
    "list_scheduled_calls": "rejalashtirilgan qo'ng'iroqlar",
    "shortlist_report": "vakansiya bo'yicha eng mos nomzodlar (Excel/Word fayl bilan)",
    "create_hiring_task": "N ta xodim, dedlayn bilan qidiruv topshirig'i (agent nomzod qidiradi, suhbatlashadi, saralaydi)",
    "set_stage": "nomzod bosqichini o'zgartirish",
    "set_ai_paused": "nomzod bilan AI suhbatini to'xtatish/yoqish",
    "reevaluate": "nomzodni qayta baholash",
    "vacancy_post": "e'lon matnini tayyorlash (faqat matn)",
    "draft_vacancy_post": "e'lon qoralamasini panel «Tasdiqlar» navbatiga qo'yish (kanalga panelda tasdiqlangach chiqadi)",
    "cancel_scheduled_call": "rejalashtirilgan qo'ng'iroqni bekor qilish",
    "propose_config_change": "vakansiya/sozlama o'zgarishi taklifini tayyorlash (saqlamaydi, rahbar tasdiqlaydi)",
    "notify_lead": "rahbarga Telegramda oraliq xabar yoki xulosa yuborish",
    "message_candidate": "tizimdagi nomzodga HR nomidan xabar yuborish",
    "invite_to_interview": "nomzodni yuzma-yuz suhbatga taklif qilish (xabar yuboriladi)",
    "reject_candidate": "nomzodni rad etish (muloyim javob yuboriladi)",
    "approve_outreach": "kanallardan topilgan nomzodlarga yozishni tasdiqlash",
    "schedule_call": "agent Telegram orqali ovozli qo'ng'iroq qilishini rejalashtirish (nomzod yoki @username/telefon)",
}
STATUS_LABEL = {"needs_info": "aniqlik kerak", "awaiting_approval": "tasdiq kutilmoqda", "running": "bajarilmoqda",
                "paused": "pauza", "blocked": "to'xtadi — sizning qaroringiz kerak", "done": "bajarildi",
                "cancelled": "bekor qilindi"}
STEP_ICON = {"pending": "○", "running": "◐", "waiting": "⏳", "done": "✓", "failed": "✗", "manual": "👤",
             "skipped": "–"}
ACTIVE = ("needs_info", "awaiting_approval", "running", "paused", "blocked")


# ================================================================ AI sxemasi
class PlanStepOut(BaseModel):
    title: str = Field(description="qadam nomi, qisqa, rahbar tilida (masalan: 'Pechatnik uchun qidiruv topshirig'i')")
    detail: str = Field(description="aniq nima qilinadi va qadam qachon bajarilgan hisoblanadi; vakansiya, son, "
                                    "sana, nomzod raqamlari kabi aniq qiymatlar bilan")
    tools: list[str] = Field(description="shu qadamda ishlatiladigan vosita nomlari (faqat ro'yxatdagilar); "
                                         "manual qadam uchun bo'sh")
    kind: Literal["auto", "wait", "manual"] = Field(
        description="auto — agent hozir bajaradi; wait — shart bajarilishini vaqti-vaqti bilan tekshirib kutadi "
                    "(masalan, 9 ta saralangan nomzod to'planishi); manual — buni faqat rahbar/odam qila oladi")


class PlanOut(BaseModel):
    understood: str = Field(description="topshiriqni qanday tushunganing: 1–3 gap, rahbar tilida, aniq raqam va "
                                        "sanalar bilan")
    questions: list[str] = Field(description="topshiriqni bajarish uchun ALBATTA kerak, lekin aytilmagan narsalar "
                                             "bo'yicha savollar (bo'lmasa bo'sh ro'yxat). Taxmin qilib bo'ladigan "
                                             "narsani so'rama")
    steps: list[PlanStepOut] = Field(description="bajarish tartibidagi qadamlar (12 tadan oshmasin)")
    success: str = Field(description="topshiriq qachon bajarilgan hisoblanadi — bitta gap")


PLANNER_RULES = """
# SEN HOZIR REJA TUZYAPSAN
Rahbar senga HR topshirig'ini berdi. Uni bajarish uchun aniq, bosqichma-bosqich reja tuz.
- Faqat quyidagi vositalardan foydalan (boshqa imkoniyating yo'q, hech narsani va'da qilma):
{tools}
- Har bir qadam bitta aniq natija beradi. Qadamlar tartibi bajarilish tartibida bo'lsin.
- Agent qila olmaydigan ishni (yuzma-yuz suhbat o'tkazish, shartnoma, ishga qabul hujjatlari, pul to'lash va h.k.)
  kind="manual" qadam qilib yoz — bu rahbar yoki HR mutaxassisining ishi.
- Natija vaqt o'tib to'planadigan bo'lsa (nomzodlar javob berishi, saralanishi) — kind="wait" qadam qo'sh:
  detail ga nimani tekshirish kerakligini aniq yoz (masalan: "pechatnik bo'yicha kamida 6 ta saralangan nomzod").
- Odamlarga yozish yoki qo'ng'iroq qilish faqat topshiriq buni talab qilsa. Kimga ekanini aniq yoz.
- Kanal/guruhga e'lon: draft_vacancy_post (e'lon panelda tasdiqlangach chiqadi — buni detail da ayt).
- Vakansiya hali yo'q bo'lsa — birinchi qadam propose_config_change (taklif), keyingi qadam "manual": rahbar
  taklifni tasdiqlaydi.
- Oxirgi qadam odatda: natijani rahbarga yetkazish (shortlist_report va/yoki notify_lead).
- Bugungi sana va vakansiyalar yuqorida. Sanalarni YYYY-MM-DD ko'rinishida yoz.
"""

EXECUTOR_RULES = """
# SEN HOZIR REJANING BITTA QADAMINI BAJARYAPSAN (rahbar bilan gaplashmayapsan)
- Faqat ko'rsatilgan joriy qadamni bajar, keyingi qadamlarga o'tma. Faqat berilgan vositalardan foydalan.
- Avvalgi qadamlar natijalaridan foydalan (nomzod raqamlari, topshiriq raqami va h.k.).
- Rejada yozilmagan odamga yozma va qo'ng'iroq qilma. Bir xil odamga bir xil xabarni ikki marta yuborma.
- Hech narsani o'ylab topma: raqamlar faqat vositalar qaytargan ma'lumotdan.
- Qadam tugagach step_done ni chaqir: summary — rahbar uchun 1–3 qator natija (kim, nechta, qaysi raqamlar).
- Kutish qadamida shart hali bajarilmagan bo'lsa — step_wait (recheck_minutes: 30–1440, reason: hozirgi holat).
- Qadamni bajarib bo'lmasa (vakansiya yo'q, nomzod topilmadi, ruxsat yo'q) — step_failed (reason).
"""

CONTROL_TOOLS = [
    {"name": "step_done", "description": "Joriy qadam bajarildi.", "strict": True,
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"],
                      "additionalProperties": False}},
    {"name": "step_wait", "description": "Kutish qadami: shart hali bajarilmagan, keyinroq qayta tekshiriladi.",
     "strict": True,
     "input_schema": {"type": "object", "properties": {"recheck_minutes": {"type": "integer"},
                                                       "reason": {"type": "string"}},
                      "required": ["recheck_minutes", "reason"], "additionalProperties": False}},
    {"name": "step_failed", "description": "Qadamni bajarib bo'lmadi — sababi.", "strict": True,
     "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"],
                      "additionalProperties": False}},
]
EXTRA_TOOLS = [
    {"name": "draft_vacancy_post", "description": "Vakansiya e'loni qoralamasini panel «Tasdiqlar» navbatiga qo'yadi. "
     "Kanalga FAQAT panelda tasdiqlangach chiqadi.", "strict": True,
     "input_schema": {"type": "object", "properties": {"vacancy": {"type": "string"}}, "required": ["vacancy"],
                      "additionalProperties": False}},
    {"name": "notify_lead", "description": "Rahbarga Telegramda xabar yuborish (oraliq natija yoki xulosa).",
     "strict": True,
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
                      "additionalProperties": False}},
]


# ================================================================ yordamchilar
def _now() -> datetime:
    return datetime.now(timezone.utc)


def owner_key(plan: dict) -> str:
    """Rejani bergan rahbar: Telegram ID ("123"), panel ("panel:1") yoki qo'ng'iroq ("call:123" → "123")."""
    who = str(plan.get("created_by") or "")
    return who.split(":", 1)[1] if who.startswith("call:") else who


def step_needs_approval(step: dict) -> bool:
    return any(t in REACH_TOOLS for t in step.get("tools") or [])


def normalize_steps(raw: list) -> list[dict]:
    """AI qadamlarini tekshiradi: noma'lum vositalar olib tashlanadi; vositasiz auto/wait qadam — manual."""
    steps = []
    for i, s in enumerate(raw[:MAX_STEPS], 1):
        s = s.model_dump() if isinstance(s, BaseModel) else dict(s)
        tools = [t for t in dict.fromkeys(s.get("tools") or []) if t in PLAN_TOOLS]
        dropped = [t for t in (s.get("tools") or []) if t not in PLAN_TOOLS]
        kind = s.get("kind") if s.get("kind") in ("auto", "wait", "manual") else "auto"
        note = ""
        if kind == "manual":
            tools = []
        elif not tools:
            kind, note = "manual", "Agentda bu qadam uchun vosita yo'q — buni odam bajaradi."
        if dropped:
            log.info("Reja qadamidan noma'lum vositalar olib tashlandi: %s", dropped)
        step = {"n": i, "title": str(s.get("title") or f"Qadam {i}")[:200], "detail": str(s.get("detail") or "")[:1500],
                "tools": tools, "kind": kind, "status": "pending", "result": note, "attempts": 0, "waits": 0,
                "wait_until": None, "started_at": None, "finished_at": None}
        step["needs_approval"] = step_needs_approval(step)
        steps.append(step)
    return steps


def format_plan(plan: dict, *, with_results: bool = False) -> str:
    st = plan["status"]
    lines = [f"📋 **Reja #{plan['id']}** — {STATUS_LABEL.get(st, st)}", "",
             f"**Tushunganim:** {plan.get('understood') or plan['instruction']}"]
    if plan.get("questions") and st == "needs_info":
        lines += ["", "**Boshlashdan oldin aniqlab bering:**"] + [f"{i}. {q}" for i, q in
                                                                    enumerate(plan["questions"], 1)]
    if plan.get("steps"):
        lines += ["", "**Qadamlar:**"]
        for s in plan["steps"]:
            mark = STEP_ICON.get(s["status"], "○")
            extra = " 🔒" if s.get("needs_approval") else (" (siz bajarasiz)" if s["kind"] == "manual" else
                                                           (" (kutish)" if s["kind"] == "wait" else ""))
            lines.append(f"{mark} {s['n']}. {s['title']}{extra}")
            if with_results and s.get("result"):
                lines.append(f"    → {s['result'][:600]}")
    if plan.get("success"):
        lines += ["", f"**Natija:** {plan['success']}"]
    if st == "awaiting_approval":
        lines += ["", "🔒 belgili qadamlar odamlarga yozadi yoki qo'ng'iroq qiladi, shuning uchun reja tasdig'ingizni "
                      f"kutadi. Boshlash: /reja_ok {plan['id']} yoki «ha» deb yozing. Bekor: /reja_bekor {plan['id']}."]
    elif st == "needs_info":
        lines += ["", "Javobingizni yozing — rejani yangilab yuboraman."]
    elif st == "blocked" and plan.get("result"):
        lines += ["", f"⚠️ {plan['result']}", f"Qayta urinish: /reja_davom {plan['id']} · bekor: /reja_bekor {plan['id']}"]
    return "\n".join(lines)


def plan_json(plan: dict) -> dict:
    """Panel uchun."""
    steps = plan.get("steps") or []
    done = sum(1 for s in steps if s["status"] in ("done", "manual", "skipped"))
    return {**plan, "status_label": STATUS_LABEL.get(plan["status"], plan["status"]),
            "progress": {"done": done, "total": len(steps)}}


def _tools_text() -> str:
    return "\n".join(f"  - {k}: {v}" for k, v in TOOL_HELP.items())


# ================================================================ reja tuzish
async def build(rec: "Recruiter", instruction: str, context: str = "") -> PlanOut:
    from . import prompts
    system = prompts.admin_system(rec.cfg, rec.settings.report_lang) + "\n" + PLANNER_RULES.format(tools=_tools_text())
    text = f"Rahbar topshirig'i:\n{instruction.strip()}"
    if context:
        text += f"\n\nQo'shimcha (rahbar javoblari va oldingi reja):\n{context.strip()}"
    try:
        text += f"\n\nHozirgi holat:\n{reports.pipeline_text(rec.cfg, rec.db)}"
    except Exception:  # noqa: BLE001
        pass
    return await rec.llm.parse(system=system, messages=[{"role": "user", "content": text}], schema=PlanOut,
                               purpose="plan", effort="high", max_tokens=8000)


def _initial_status(steps: list[dict], questions: list[str]) -> tuple[str, bool]:
    needs = any(s["needs_approval"] for s in steps)
    if questions or not steps:
        return "needs_info", needs
    return ("awaiting_approval" if needs else "running"), needs


async def create_plan(rec: "Recruiter", instruction: str, *, source: str = "telegram",
                      created_by: str | None = None) -> dict:
    out = await build(rec, instruction)
    steps = normalize_steps(out.steps)
    questions = [q for q in out.questions if q.strip()][:5]
    if not steps and not questions:
        questions = ["Topshiriqni biroz batafsilroq yozing: nima kerak, nechta, qachongacha?"]
    status, needs = _initial_status(steps, questions)
    plan = rec.db.add_plan(instruction.strip(), understood=out.understood.strip(), success=out.success.strip(),
                           questions=questions, steps=steps, status=status, needs_approval=needs, source=source,
                           created_by=created_by)
    if status == "running":
        plan = rec.db.update_plan(plan["id"], approved_at=now_iso())   # type: ignore[assignment]
    log.info("Reja #%s tuzildi: %s qadam, holat %s", plan["id"], len(steps), status)  # type: ignore[index]
    return plan  # type: ignore[return-value]


async def revise_plan(rec: "Recruiter", pid: int, extra: str) -> dict:
    """Rahbar savollarga javob berdi yoki rejani o'zgartirdi — reja qaytadan tuziladi (bajarilganlar saqlanadi)."""
    plan = rec.db.get_plan(pid)
    if not plan:
        raise ValueError(f"Reja #{pid} topilmadi")
    if plan["status"] in ("done", "cancelled"):
        raise ValueError(f"Reja #{pid} yopilgan ({STATUS_LABEL[plan['status']]}). Yangi topshiriq bering.")
    done = [s for s in plan["steps"] if s["status"] == "done"]
    ctx = f"Rahbar qo'shimchasi: {extra.strip()}"
    if plan.get("questions"):
        ctx += "\nOldingi savollar: " + "; ".join(plan["questions"])
    if done:
        ctx += "\nAllaqachon bajarilgan qadamlar (qaytarma):\n" + "\n".join(
            f"- {s['title']}: {s.get('result') or ''}" for s in done)
    out = await build(rec, plan["instruction"], ctx)
    steps = done + normalize_steps(out.steps)
    for i, s in enumerate(steps, 1):
        s["n"] = i
    questions = [q for q in out.questions if q.strip()][:5]
    status, needs = _initial_status(steps, questions)
    if status == "running" and not any(s["status"] != "done" for s in steps):
        status = "done"
    return rec.db.update_plan(pid, instruction=f"{plan['instruction']}\n+ {extra.strip()}"[:4000],
                              understood=out.understood.strip(), success=out.success.strip(), questions=questions,
                              steps=steps, status=status, needs_approval=needs, result="",
                              approved_at=now_iso() if status == "running" else None)  # type: ignore[return-value]


def approve(rec: "Recruiter", pid: int) -> dict:
    plan = rec.db.get_plan(pid)
    if not plan:
        raise ValueError(f"Reja #{pid} topilmadi")
    if plan["status"] == "needs_info":
        raise ValueError(f"Reja #{pid} uchun avval savollarga javob bering.")
    if plan["status"] not in ("awaiting_approval", "paused"):
        raise ValueError(f"Reja #{pid} holati: {STATUS_LABEL.get(plan['status'], plan['status'])}.")
    return rec.db.update_plan(pid, status="running", approved_at=plan.get("approved_at") or now_iso())  # type: ignore[return-value]


def cancel(rec: "Recruiter", pid: int) -> dict:
    plan = rec.db.get_plan(pid)
    if not plan:
        raise ValueError(f"Reja #{pid} topilmadi")
    if plan["status"] in ("done", "cancelled"):
        raise ValueError(f"Reja #{pid} allaqachon yopilgan.")
    return rec.db.update_plan(pid, status="cancelled", result="Rahbar bekor qildi")  # type: ignore[return-value]


def pause(rec: "Recruiter", pid: int) -> dict:
    plan = rec.db.get_plan(pid)
    if not plan or plan["status"] != "running":
        raise ValueError(f"Reja #{pid} bajarilmayapti.")
    return rec.db.update_plan(pid, status="paused")  # type: ignore[return-value]


def resume(rec: "Recruiter", pid: int) -> dict:
    """To'xtagan (blocked) yoki pauzadagi rejani davom ettirish: xato qadam qayta uriniladi."""
    plan = rec.db.get_plan(pid)
    if not plan:
        raise ValueError(f"Reja #{pid} topilmadi")
    if plan["status"] not in ("blocked", "paused"):
        raise ValueError(f"Reja #{pid} holati: {STATUS_LABEL.get(plan['status'], plan['status'])}.")
    if plan["needs_approval"] and not plan.get("approved_at"):
        raise ValueError(f"Reja #{pid} hali tasdiqlanmagan: /reja_ok {pid}")
    steps = plan["steps"]
    for s in steps:
        if s["status"] in ("failed", "running"):
            s.update(status="pending", attempts=0, wait_until=None)
    return rec.db.update_plan(pid, status="running", steps=steps, result="")  # type: ignore[return-value]


def recover(rec: "Recruiter") -> int:
    """Dastur qadam bajarilayotganda yopilgan bo'lsa — 'running' qadamlar qayta navbatga qo'yiladi."""
    n = 0
    for plan in rec.db.list_plans(("running",)):
        steps = plan["steps"]
        changed = False
        for s in steps:
            if s["status"] == "running":
                s["status"], changed = "pending", True
                n += 1
        if changed:
            rec.db.update_plan(plan["id"], steps=steps)
    return n


# ================================================================ bajarish
class _StepOutcome:
    def __init__(self) -> None:
        self.kind = ""          # done | wait | failed
        self.text = ""
        self.minutes = 0


async def execute_step(rec: "Recruiter", plan: dict, step: dict, *, apply_link: Callable | None = None) -> _StepOutcome:
    """Bitta qadam: AI faqat shu qadam vositalari + boshqaruv vositalari bilan ishlaydi."""
    from . import admin as admin_mod
    from . import hiring, prompts
    out = _StepOutcome()
    agent = admin_mod.AdminAgent(rec)       # alohida nusxa: rahbar bilan parallel suhbatga xalaqit bermaydi
    agent._owner = owner_key(plan)
    allowed = set(step["tools"])
    approved = bool(plan.get("approved_at"))
    sends = 0
    admin_tools = {t["name"]: t for t in admin_mod.TOOLS}
    extra = {t["name"]: t for t in EXTRA_TOOLS}
    tools = [admin_tools.get(n) or extra[n] for n in step["tools"] if n in admin_tools or n in extra] + CONTROL_TOOLS

    async def handler(name: str, args: dict) -> str:
        nonlocal sends
        if name == "step_done":
            out.kind, out.text = "done", str(args.get("summary") or "")[:1500]
            return "Qabul qilindi. Endi to'xta, boshqa vosita chaqirma."
        if name == "step_wait":
            out.kind, out.text = "wait", str(args.get("reason") or "")[:600]
            out.minutes = int(args.get("recheck_minutes") or 60)
            return "Qabul qilindi. Endi to'xta."
        if name == "step_failed":
            out.kind, out.text = "failed", str(args.get("reason") or "")[:600]
            return "Qabul qilindi. Endi to'xta."
        if name not in allowed:
            return f"Bu qadamda '{name}' vositasi yo'q. Ruxsat etilganlar: {', '.join(sorted(allowed)) or '—'}."
        if name in REACH_TOOLS:
            if not approved:
                return "Ruxsat yo'q: reja rahbar tomonidan tasdiqlanmagan."
            if name == "schedule_call" and args.get("target") == "owner":
                pass
            else:
                sends += 1
                if sends > MAX_SENDS_PER_STEP:
                    return f"Bir qadamda {MAX_SENDS_PER_STEP} tadan ortiq xabar/qo'ng'iroq mumkin emas. step_done chaqir."
        if name == "draft_vacancy_post":
            slug = str(args.get("vacancy") or "")
            if slug not in rec.cfg.vacancies:
                return f"Vakansiya topilmadi. Mavjud: {', '.join(rec.cfg.vacancies) or 'yo`q'}"
            post = await hiring.draft_post(rec, slug, None, apply_link(0) if apply_link else "")
            return f"E'lon qoralamasi #{post['id']} panel «Tasdiqlar» bo'limida — kanalga tasdiqlangach chiqadi."
        if name == "notify_lead":
            await rec.notify(f"📋 Reja #{plan['id']}: {str(args.get('text') or '')[:3500]}")
            return "Rahbarga yuborildi."
        res, files = await agent._run_tool(name, args)
        if files:
            await rec.notify(f"📋 Reja #{plan['id']} — {step['title']}: fayllar", files)
            res += f"\n({len(files)} ta fayl rahbarga yuborildi)"
        return res

    done_lines = [f"{s['n']}. {s['title']} — {s['status']}: {s.get('result') or ''}" for s in plan["steps"]
                  if s["n"] < step["n"]]
    user = (f"Rahbar topshirig'i: {plan['instruction']}\nTushunilgan maqsad: {plan.get('understood')}\n"
            f"Natija mezoni: {plan.get('success')}\n\nAvvalgi qadamlar:\n" + ("\n".join(done_lines) or "—") +
            f"\n\nJORIY QADAM #{step['n']} ({step['kind']}): {step['title']}\n{step['detail']}\n"
            f"Ruxsat etilgan vositalar: {', '.join(step['tools'])}")
    if step["kind"] == "wait":
        user += f"\nBu kutish qadami (oldin {step.get('waits', 0)} marta tekshirilgan). Shartni tekshir."
    system = prompts.admin_system(rec.cfg, rec.settings.report_lang) + "\n" + EXECUTOR_RULES
    text = await rec.llm.run_tools(system=system, messages=[{"role": "user", "content": user}], tools=tools,
                                   handler=handler, purpose="plan_step", effort="medium", max_iterations=12)
    if not out.kind:   # AI boshqaruv vositasini chaqirmadi — matnini natija deb olamiz
        out.kind, out.text = "done", (text or "Bajarildi.")[:1500]
    return out


def _reaches_people(step: dict) -> bool:
    return any(t in REACH_TOOLS for t in step["tools"])


def _final_report(plan: dict) -> str:
    lines = [f"✅ **Reja #{plan['id']} bajarildi**", f"{plan.get('understood') or plan['instruction']}", ""]
    for s in plan["steps"]:
        lines.append(f"{STEP_ICON.get(s['status'], '•')} {s['n']}. {s['title']}")
        if s.get("result"):
            lines.append(f"    → {s['result'][:700]}")
    manual = [s for s in plan["steps"] if s["status"] == "manual"]
    if manual:
        lines += ["", "👤 Sizning qadamlaringiz: " + "; ".join(s["title"] for s in manual)]
    return "\n".join(lines)


async def run_plan_step(rec: "Recruiter", plan: dict, *, apply_link: Callable | None = None,
                        now: datetime | None = None) -> bool:
    """Rejaning navbatdagi qadami. Qadam bajarilgan bo'lsa True (kutish/vaqt kelmagan bo'lsa False)."""
    now = now or _now()
    steps = plan["steps"]
    step = next((s for s in steps if s["status"] in ("pending", "waiting", "running")), None)
    if step is None:
        plan = rec.db.update_plan(plan["id"], status="done", result="Barcha qadamlar bajarildi")  # type: ignore[assignment]
        await rec.notify(_final_report(plan))  # type: ignore[arg-type]
        return True
    due = parse_iso(step.get("wait_until"))
    if due and due > now:
        return False
    if step["kind"] == "manual":
        step.update(status="manual", finished_at=now_iso(), result=step.get("result") or "Rahbar/HR bajaradi")
        rec.db.update_plan(plan["id"], steps=steps)
        await rec.notify(f"👤 Reja #{plan['id']}, {step['n']}-qadam sizniki: {step['title']}\n{step['detail']}")
        return True
    if _reaches_people(step):
        c = rec.cfg.company
        if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end, now):
            return False            # odamlarga faqat ish vaqtida yozamiz/qo'ng'iroq qilamiz
    step.update(status="running", attempts=int(step.get("attempts", 0)) + 1, started_at=step.get("started_at") or now_iso())
    rec.db.update_plan(plan["id"], steps=steps)
    try:
        out = await execute_step(rec, plan, step, apply_link=apply_link)
    except Exception as e:  # noqa: BLE001 — AI limiti, tarmoq va h.k.: keyinroq qayta urinamiz
        attempts = step["attempts"]
        log.warning("Reja #%s qadam %s xatosi (%s-urinish): %s", plan["id"], step["n"], attempts, e)
        if attempts >= MAX_ATTEMPTS:
            reason = f"{step['n']}-qadam ({step['title']}) {attempts} marta bajarilmadi: {str(e)[:300]}"
            step.update(status="failed", result=reason)
            rec.db.update_plan(plan["id"], steps=steps, status="blocked", result=reason)
            await rec.notify(f"⚠️ Reja #{plan['id']} to'xtadi. {reason}\nQayta urinish: /reja_davom {plan['id']}")
        else:
            wait = RETRY_MINUTES[min(attempts - 1, len(RETRY_MINUTES) - 1)]
            step.update(status="pending", wait_until=(now + timedelta(minutes=wait)).isoformat(timespec="seconds"),
                        result=f"Xato, {wait} daqiqadan keyin qayta uriniladi: {str(e)[:200]}")
            rec.db.update_plan(plan["id"], steps=steps)
        if isinstance(e, LLMError) and rec.llm.blocked():
            raise
        return True
    latest = rec.db.get_plan(plan["id"])
    if latest and latest["status"] != "running":     # bajarilayotganda bekor/pauza qilindi
        step["status"] = "pending" if latest["status"] == "paused" else step["status"]
        rec.db.update_plan(plan["id"], steps=steps)
        return True
    if out.kind == "done":
        step.update(status="done", result=out.text, finished_at=now_iso(), wait_until=None)
    elif out.kind == "wait":
        step["waits"] = int(step.get("waits", 0)) + 1
        if step["waits"] > MAX_WAITS:
            reason = f"{step['n']}-qadam juda uzoq kutildi: {out.text}"
            step.update(status="failed", result=reason)
            rec.db.update_plan(plan["id"], steps=steps, status="blocked", result=reason)
            await rec.notify(f"⚠️ Reja #{plan['id']} to'xtadi. {reason}")
            return True
        minutes = max(30, min(1440, out.minutes or 60))
        step.update(status="waiting", attempts=0, result=f"Kutilmoqda: {out.text}",
                    wait_until=(now + timedelta(minutes=minutes)).isoformat(timespec="seconds"))
    else:
        reason = f"{step['n']}-qadam ({step['title']}) bajarilmadi: {out.text}"
        step.update(status="failed", result=reason)
        rec.db.update_plan(plan["id"], steps=steps, status="blocked", result=reason)
        await rec.notify(f"⚠️ Reja #{plan['id']} to'xtadi. {reason}\nNima qilay? Rejani o'zgartirish uchun yozing "
                         f"yoki qayta urinish: /reja_davom {plan['id']}")
        return True
    rec.db.update_plan(plan["id"], steps=steps)
    if out.kind == "done" and not any(s["status"] in ("pending", "waiting", "running") for s in steps):
        plan = rec.db.update_plan(plan["id"], status="done", result="Barcha qadamlar bajarildi")  # type: ignore[assignment]
        await rec.notify(_final_report(plan))  # type: ignore[arg-type]
    return True


async def tick(rec: "Recruiter", apply_link: Callable | None = None, now: datetime | None = None) -> int:
    """Scheduler chaqiradi: faol rejalar bo'yicha bir nechta qadam. Bajarilgan qadamlar soni."""
    if rec.paused or rec.llm.blocked():
        return 0
    n = 0
    for plan in sorted(rec.db.list_plans(("running",)), key=lambda p: p["id"]):
        while n < STEPS_PER_TICK and plan and plan["status"] == "running":   # ketma-ket qadamlar kutmasdan
            try:
                if not await run_plan_step(rec, plan, apply_link=apply_link, now=now):
                    break
            except LLMError:
                return n
            except Exception:  # noqa: BLE001
                log.exception("Reja #%s bajarilishida xato", plan["id"])
                break
            n += 1
            plan = rec.db.get_plan(plan["id"])
        if n >= STEPS_PER_TICK:
            break
    return n


def summary_json(rec: "Recruiter", statuses: tuple[str, ...] | None = ACTIVE, limit: int = 20) -> str:
    rows = rec.db.list_plans(statuses, limit=limit)
    return json.dumps([{"id": p["id"], "holat": STATUS_LABEL.get(p["status"], p["status"]), "topshiriq": p["instruction"][:300],
                        "qadamlar": [f"{s['n']}. {s['title']} — {s['status']}" for s in p["steps"]]} for p in rows],
                      ensure_ascii=False) if rows else "Faol rejalar yo'q."
