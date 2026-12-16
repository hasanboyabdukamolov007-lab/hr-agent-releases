"""Nomzod qidirish: Telegram kanal/guruh postlaridan ish qidiruvchilarni topish."""
from __future__ import annotations

import hashlib
import logging
import re
from collections import OrderedDict

from . import prompts
from .config import AppConfig
from .db import DB
from .llm import LLM, LLMError
from .schemas import PostCheck
from .textutil import contains_any, normalize_phone

log = logging.getLogger("recruiter.sourcer")
PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{7,17}\d")
USER_RE = re.compile(r"(?<![\w@])@([A-Za-z][A-Za-z0-9_]{4,31})")
SEEN_TEXTS = 5000       # bir xil post (bir nechta guruhga tarqatilgan) AI'ga bir martagina yuboriladi


class Sourcer:
    def __init__(self, cfg: AppConfig, db: DB, llm: LLM):
        self.cfg = cfg
        self.db = db
        self.llm = llm
        self.system = prompts.post_classifier_system(cfg)
        self._seen_texts: OrderedDict[str, None] = OrderedDict()

    def _repeat(self, text: str) -> bool:
        """Shu matn (bo'shliq va registrdan qat'i nazar) yaqinda tekshirilganmi."""
        key = hashlib.sha1(" ".join(text.lower().split()).encode()).hexdigest()
        if key in self._seen_texts:
            self._seen_texts.move_to_end(key)
            return True
        self._seen_texts[key] = None
        while len(self._seen_texts) > SEEN_TEXTS:
            self._seen_texts.popitem(last=False)
        return False

    def known_author(self, author_id: int | None, author_username: str | None) -> bool:
        """Muallif allaqachon bazada (nomzod) — postini AI bilan qayta tahlil qilish shart emas."""
        if author_id and self.db.find_candidate("telegram", str(author_id)):
            return True
        u = (author_username or "").lstrip("@").lower()
        return bool(u) and self.db.find_candidate("telegram", f"@{u}") is not None

    def prefilter(self, text: str) -> bool:
        if len(text or "") < 30:
            return False
        kws = self.cfg.sources.keywords
        return contains_any(text, kws) if kws else True

    async def check_post(self, *, chat_title: str, chat_id: str | int, msg_id: int, text: str,
                         author_id: int | None = None, author_username: str | None = None,
                         author_name: str | None = None) -> dict | None:
        """Postni tekshiradi; mos ish qidiruvchi bo'lsa 'Topilgan' (lead) nomzodni yaratadi."""
        if not self.db.mark_post_seen(chat_id, msg_id) or not self.prefilter(text):
            return None
        if self.known_author(author_id, author_username) or self._repeat(text):
            return None         # API tejash: tanish muallif yoki boshqa guruhda tekshirilgan xuddi shu post
        try:
            out = await self.llm.parse(
                system=self.system,
                messages=[{"role": "user", "content": f"Manba: {chat_title}\nMuallif: {author_name or '—'}\n\nPost:\n{text}"}],
                schema=PostCheck, purpose="sourcing", effort="low", max_tokens=2000, fast=True)
        except LLMError:
            log.exception("Post tahlil qilinmadi")
            return None
        if not out.is_job_seeker or out.best_vacancy not in self.cfg.vacancies:
            return None
        if out.match_score < self.cfg.sources.min_match_score:
            self.db.log(None, "lead_skipped", f"{chat_title}#{msg_id}: {out.best_vacancy} {out.match_score}")
            return None

        username = (out.contact_username or "").lstrip("@").strip()
        if not username:
            m = USER_RE.search(text)
            username = m.group(1) if m else (author_username or "")
        cc = self.cfg.company.phone_country_code
        m_phone = PHONE_RE.search(text)
        phone = normalize_phone(out.contact_phone, cc) or (normalize_phone(m_phone.group(0), cc) if m_phone else "")
        if author_id:
            external = str(author_id)
        elif username:
            external = f"@{username.lower()}"
        elif phone and self.cfg.sources.allow_phone_outreach:
            external = f"tel:{phone}"
        else:
            self.db.log(None, "lead_no_contact", f"{chat_title}#{msg_id}")
            return None
        if self.db.find_candidate("telegram", external) or (
                username and self.db.find_candidate("telegram", f"@{username.lower()}")):
            return None
        cand = self.db.create_candidate(
            "telegram", external, username=username or None, full_name=out.person_name or author_name,
            phone=phone or None, source=f"kanal:{chat_title}", source_text=text[:3000],
            vacancy=out.best_vacancy, stage="lead", outreach_approved=self.cfg.sources.auto_outreach,
            progress={"lead_score": out.match_score, "lead_summary": out.summary, "lead_reasons": out.reasons})
        self.db.log(cand["id"], "lead", f"{chat_title}: {out.best_vacancy} ({out.match_score})")
        return cand

    def outreach_queue(self, limit: int) -> list[dict]:
        leads = self.db.list_candidates(stages=["lead"], limit=500, order="updated")
        ready = [c for c in leads if c["outreach_approved"] and not c["opted_out"]]
        ready.sort(key=lambda c: -(c.get("progress") or {}).get("lead_score", 0))
        return ready[:limit]
