"""2.9.0: shablon natijalari va AI'siz suhbat.

`SkillRuns` — shablon bo'yicha har bir ishning yozuvi (javoblar, holat, tayyor fayl, AI ilovasi uchun prompt).
`TemplateDialog` — rol suhbatida shablon savollarini birma-bir beradi:

- AI ishlamayotganda (kalit yo'q yoki limit tugagan) rolga ulangan mijoz shablonlari bo'lsa, agent jim qolmaydi:
  bitta shablon bo'lsa — darhol boshlaydi, bir nechta bo'lsa — ro'yxat beradi va tanlatadi.
- `use_in_chat: always` shablon AI yoniq bo'lsa ham suhbat boshida ishga tushadi.
- Oxirida hujjat yaratiladi, rol yozuvi qo'shiladi, rahbarga fayl bilan xabar boradi.
  AI ishlamasa suhbat rahbarga uzatiladi (davomini xodim olib boradi).

Mijoz xabaridagi buyruqlar: «bekor» (to'xtatish), «orqaga» (oldingi savol).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..textutil import detect_lang, to_latin
from . import Skill
from .template import (Invalid, Template, active_questions, build_prompt, load_template, next_question,
                       possible_total, question_text, render, summary, tr, validate)

if TYPE_CHECKING:
    from ..core import Recruiter
    from ..db import DB
    from ..roles import Role

log = logging.getLogger(__name__)

RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    skill       TEXT NOT NULL,
    role        TEXT,
    chat_id     INTEGER,
    lang        TEXT NOT NULL DEFAULT 'uz',
    answers     TEXT NOT NULL DEFAULT '{}',
    status      TEXT NOT NULL DEFAULT 'active',     -- menu | active | done | cancelled
    errors      INTEGER NOT NULL DEFAULT 0,
    title       TEXT NOT NULL DEFAULT '',
    output      TEXT,
    prompt      TEXT,
    external    TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_runs_chat ON skill_runs(chat_id, status);
"""
MENU = "*menu*"
MAX_ERRORS = 3
CANCEL = {"bekor", "bekor qilish", "toxtat", "stop", "cancel", "отмена", "otmena", "стоп"}
BACK = {"orqaga", "ortga", "back", "назад", "nazad"}


class SkillRuns:
    def __init__(self, db: "DB", workspace_dir: Path):
        self.db = db
        self.out_dir = Path(workspace_dir) / "skill-output"
        with db.lock:
            db.conn.executescript(RUNS_SCHEMA)

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["answers"] = json.loads(d.get("answers") or "{}")
        return d

    def create(self, skill: str, *, lang: str = "uz", role: str | None = None, chat_id: int | None = None,
               answers: dict | None = None, status: str = "active", title: str = "") -> dict:
        from ..db import now_iso
        now = now_iso()
        rid = self.db._x("INSERT INTO skill_runs (skill, role, chat_id, lang, answers, status, title, created_at, "
                         "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (skill, role, chat_id, lang, json.dumps(answers or {}, ensure_ascii=False), status,
                          title[:200], now, now))
        return self.get(rid)  # type: ignore[return-value]

    def get(self, run_id: int) -> dict | None:
        rows = self.db._q("SELECT * FROM skill_runs WHERE id=?", (run_id,))
        return self._row(rows[0]) if rows else None

    def update(self, run_id: int, **f: Any) -> dict | None:
        from ..db import now_iso
        allowed = {"answers", "status", "errors", "lang", "title", "output", "prompt", "external", "skill"}
        f = {k: (json.dumps(v, ensure_ascii=False) if k == "answers" else v) for k, v in f.items() if k in allowed}
        if f:
            sets = ", ".join(f"{k}=?" for k in f)
            self.db._x(f"UPDATE skill_runs SET {sets}, updated_at=? WHERE id=?", (*f.values(), now_iso(), run_id))
        return self.get(run_id)

    def open_for_chat(self, chat_id: int) -> dict | None:
        rows = self.db._q("SELECT * FROM skill_runs WHERE chat_id=? AND status IN ('menu', 'active') "
                          "ORDER BY id DESC LIMIT 1", (chat_id,))
        return self._row(rows[0]) if rows else None

    def ran_in_chat(self, chat_id: int, skill: str) -> bool:
        return bool(self.db._q("SELECT 1 FROM skill_runs WHERE chat_id=? AND skill=? LIMIT 1", (chat_id, skill)))

    def list(self, *, skill: str | None = None, status: str | None = None, limit: int = 200) -> list[dict]:
        where, params = ["skill != ?"], [MENU]
        if skill:
            where.append("skill=?")
            params.append(skill)
        if status:
            where.append("status=?")
            params.append(status)
        sql = "SELECT * FROM skill_runs WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT ?"
        return [self._row(r) for r in self.db._q(sql, (*params, limit))]

    def output_path(self, run: dict) -> Path | None:
        if not run.get("output"):
            return None
        p = (self.out_dir / run["output"]).resolve()
        return p if p.is_file() and self.out_dir.resolve() in p.parents else None

    def finish(self, run: dict, t: Template, *, company: str = "") -> dict:
        """Hujjatni yaratadi va saqlaydi → yangilangan yozuv."""
        fn, data, _ = render(t, run["answers"], run["lang"], company=company)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        name = f"{run['id']}-{fn}"
        (self.out_dir / name).write_bytes(data)
        prompt = build_prompt(t, run["answers"], run["lang"], company=company)
        return self.update(run["id"], status="done", output=name, prompt=prompt,
                           title=tr(t.title, "uz"))  # type: ignore[return-value]

    def delete(self, run_id: int) -> bool:
        run = self.get(run_id)
        if not run:
            return False
        p = self.output_path(run)
        if p:
            p.unlink(missing_ok=True)
        self.db._x("DELETE FROM skill_runs WHERE id=?", (run_id,))
        return True

    def delete_for_chat(self, chat_id: int) -> None:
        """Suhbat o'chirilganda (shaxsiy ma'lumotni o'chirish so'rovi) — undagi shablon natijalari ham."""
        for r in self.db._q("SELECT id FROM skill_runs WHERE chat_id=?", (chat_id,)):
            self.delete(r["id"])


def _norm(text: str) -> str:
    return to_latin(text or "").strip(" .!?").replace("'", "").replace("ʻ", "").replace("’", "")


class TemplateDialog:
    """Rol suhbatida shablonni olib boradi. `step()` — javob berildimi (True) yoki AI davom etsinmi (False)."""

    def __init__(self, rec: "Recruiter"):
        self.rec = rec

    # ------------------------------------------------------------------ yordamchi
    def templates(self, role: "Role") -> list[tuple[Skill, Template]]:
        out = []
        for sk in self.rec.skillpacks.for_role(role.slug):
            if sk.mode != "template":
                continue
            try:
                t = load_template(sk.path)
            except Exception:  # noqa: BLE001 — buzilgan shablon boshqalarini to'xtatmasin
                log.warning("Shablon o'qilmadi: %s", sk.slug, exc_info=True)
                continue
            if t and t.in_chat():
                out.append((sk, t))
        return out

    def ai_ok(self) -> bool:
        llm = self.rec.llm
        try:
            return bool(llm.available()) and not llm.blocked()
        except Exception:  # noqa: BLE001
            return False

    async def _say(self, chat: dict, text: str) -> bool:
        rc = self.rec.role_chats
        if not await self.rec.role_agent.send(chat, text):
            rc.update(chat["id"], fails=chat["fails"] + 1)
            return False
        rc.add_message(chat["id"], "out", text)
        fresh = rc.get(chat["id"]) or chat
        rc.update(chat["id"], turns=fresh["turns"] + 1, fails=0)
        return True

    def _last_in(self, chat_id: int) -> str:
        for m in reversed(self.rec.role_chats.messages(chat_id, limit=5)):
            if m["direction"] == "in":
                return m["text"] or ""
        return ""

    def _lang(self, chat_id: int) -> str:
        texts = [m["text"] for m in self.rec.role_chats.messages(chat_id, limit=10) if m["direction"] == "in"]
        return detect_lang(" ".join(texts[-3:]), default="uz")

    @staticmethod
    def _menu_text(items: list[tuple[Skill, Template]], lang: str) -> str:
        head = {"ru": "Чем могу помочь? Напишите номер:", "en": "How can I help? Type a number:"}.get(
            lang, tr("Qanday yordam kerak? Raqamini yozing:", lang))
        return "\n".join([head] + [f"{i}. {tr(t.title, lang)}" for i, (_, t) in enumerate(items, 1)])

    @staticmethod
    def _ask(t: Template, answers: dict, lang: str) -> str:
        q = next_question(t, answers)
        if q is None:
            return ""
        n = sum(1 for x in active_questions(t, answers) if x.id in answers) + 1
        return question_text(q, lang, n, max(n, possible_total(t, answers)))

    # ------------------------------------------------------------------ asosiy qadam
    async def step(self, chat: dict, role: "Role") -> bool:
        runs = self.rec.skillpacks_runs
        run = runs.open_for_chat(chat["id"])
        ai_ok = self.ai_ok()
        items = self.templates(role)
        if run is None:
            starter = None
            if ai_ok:
                starter = next(((sk, t) for sk, t in items if t.use_in_chat == "always"
                                and not runs.ran_in_chat(chat["id"], sk.slug)), None) if chat["turns"] == 0 else None
            elif items:
                fresh = [(sk, t) for sk, t in items if not runs.ran_in_chat(chat["id"], sk.slug)]
                if len(fresh) == 1:
                    starter = fresh[0]
                elif fresh:
                    lang = self._lang(chat["id"])
                    runs.create(MENU, lang=lang, role=role.slug, chat_id=chat["id"], status="menu")
                    await self._say(chat, self._menu_text(fresh, lang))
                    return True
            if starter is None:
                return False
            sk, t = starter
            lang = self._lang(chat["id"])
            run = runs.create(sk.slug, lang=lang, role=role.slug, chat_id=chat["id"], title=tr(t.title, "uz"))
            intro = tr(t.intro, lang)
            await self._say(chat, "\n\n".join(x for x in (intro, self._ask(t, {}, lang)) if x))
            return True
        text = self._last_in(chat["id"])
        low = _norm(text)
        lang = run["lang"]
        if low in CANCEL:
            runs.update(run["id"], status="cancelled")
            await self._say(chat, {"ru": "Хорошо, остановил. Если нужно, наш сотрудник поможет.",
                                   "en": "Okay, I've stopped. A member of our team can help if you need."}.get(
                lang, tr("Mayli, to'xtatdim. Kerak bo'lsa, xodimimiz yordam beradi.", lang)))
            if not ai_ok:
                await self.rec.role_agent._handoff(chat, role, "Mijoz shablonni to'xtatdi, AI ishlamayapti")
            return True
        if run["status"] == "menu":
            fresh = [(sk, t) for sk, t in items if not runs.ran_in_chat(chat["id"], sk.slug)]
            pick = None
            if low.isdigit() and 1 <= int(low) <= len(fresh):
                pick = fresh[int(low) - 1]
            else:
                hits = [x for x in fresh if low and low in _norm(tr(x[1].title, lang))]
                pick = hits[0] if len(hits) == 1 else None
            if pick is None:
                return await self._wrong(chat, role, run, self._menu_text(fresh, lang) if fresh else "")
            sk, t = pick
            runs.update(run["id"], skill=sk.slug, status="active", errors=0, title=tr(t.title, "uz"))
            run = runs.get(run["id"])
            await self._say(chat, "\n\n".join(x for x in (tr(t.intro, lang), self._ask(t, {}, lang)) if x))
            return True
        sk = self.rec.skillpacks.get(run["skill"])
        t = load_template(sk.path) if sk and sk.enabled else None
        if t is None:
            runs.update(run["id"], status="cancelled")
            return False
        answers = dict(run["answers"])
        if low in BACK:
            done = [q.id for q in active_questions(t, answers) if q.id in answers]
            if done:
                answers.pop(done[-1])
                runs.update(run["id"], answers=answers, errors=0)
            await self._say(chat, self._ask(t, answers, lang))
            return True
        q = next_question(t, answers)
        if q is None:   # bo'lishi kerak emas — yakunlaymiz
            await self._finish(chat, role, runs.get(run["id"]), t, ai_ok)
            return True
        try:
            answers[q.id] = validate(q, text, lang, country_code=self.rec.cfg.company.phone_country_code)
        except Invalid as e:
            return await self._wrong(chat, role, run, f"{e.text(lang)}\n\n{question_text(q, lang)}")
        # shartli savollar o'zgargan bo'lsa, endi keraksiz javoblarni olib tashlaymiz
        keep = {x.id for x in active_questions(t, answers)}
        answers = {k: v for k, v in answers.items() if k in keep}
        run = runs.update(run["id"], answers=answers, errors=0)
        if next_question(t, answers) is None:
            await self._finish(chat, role, run, t, ai_ok)
        else:
            await self._say(chat, self._ask(t, answers, lang))
        return True

    async def _wrong(self, chat: dict, role: "Role", run: dict, again: str) -> bool:
        runs = self.rec.skillpacks_runs
        errors = run["errors"] + 1
        if errors >= MAX_ERRORS or not again:
            runs.update(run["id"], status="cancelled", errors=errors)
            lang = run["lang"]
            await self._say(chat, {"ru": "Передаю ваш вопрос сотруднику, он скоро ответит.",
                                   "en": "I'm passing this to a member of our team, who will reply soon."}.get(
                lang, tr("Savolingizni xodimga uzatdim, u tez orada javob beradi.", lang)))
            await self.rec.role_agent._handoff(chat, role, "Shablon savoliga mos javob olinmadi")
            return True
        runs.update(run["id"], errors=errors)
        await self._say(chat, again)
        return True

    async def _finish(self, chat: dict, role: "Role", run: dict, t: Template, ai_ok: bool) -> None:
        runs = self.rec.skillpacks_runs
        company = self.rec.view.company.name or ""
        lang = run["lang"]
        try:
            run = runs.finish(run, t, company=company)
        except Exception:  # noqa: BLE001
            log.exception("Shablon hujjati yaratilmadi (run %s)", run["id"])
            runs.update(run["id"], status="done")
        text = summary(t, run["answers"], lang, company=company)
        outro = tr(t.outro, lang) or {"ru": "Спасибо! Всё записал.", "en": "Thank you! I've noted everything."}.get(
            lang, tr("Rahmat! Hammasini yozib oldim.", lang))
        await self._say(chat, f"{text}\n\n{outro}" if text else outro)
        title = tr(t.title, "uz")
        details = summary(t, run["answers"], "uz", company=company)
        contact = next((str(run["answers"][q.id]) for q in t.questions if q.type == "phone"
                        and run["answers"].get(q.id)), "")
        kind = t.record if t.record in role.records else (role.records[0] if role.records else t.record)
        self.rec.role_chats.add_item(chat_id=chat["id"], role=role.slug, kind=kind, title=title,
                                     details=details, contact=contact)
        who = self.rec.role_agent._who(chat)
        path = runs.output_path(run)
        await self.rec.notify(f"🧩 {role.title()}: «{title}» shablon to'ldirildi\n{details}\n"
                              f"Suhbatdosh: {who} · Panel: Skillar → Natijalar",
                              files=[path] if path else None)
        if not ai_ok:
            await self.rec.role_agent._handoff(chat, role, f"«{title}» shablon to'ldirildi, AI ishlamayapti — "
                                                           "davomini o'zingiz olib boring")
