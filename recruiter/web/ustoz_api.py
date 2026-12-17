"""3.0.0: «Ustoz» — birinchi ishga tushirishda 5 qadamli yo'riqchi.

Qadamlar: kompaniya → rollar → AI kaliti → kanal → sinov xabari. Har qadamning holati ma'lumotdan hisoblanadi
(qo'lda belgilanmaydi): masalan, AI qadami kalit haqiqatan saqlanganda, kanal qadami Telegram yoki boshqa kanal
yoqilganda bajarilgan hisoblanadi. Faqat ikkitasi alohida belgi bilan saqlanadi:
- `ustoz_roles_ok` — admin rollar ro'yxatini ko'rib «Davom etish»ni bosgan (yangi o'rnatishda HR rolida o'zi yoqilgan);
- `ustoz_test_ok` — sinov xabariga AI haqiqatan javob bergan.

Hammasi faqat admin uchun. Xatolar `us_<kod>` ko'rinishida qaytadi.
"""
from __future__ import annotations

import logging
import uuid
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

log = logging.getLogger("recruiter.web.ustoz")

STEPS = ("company", "roles", "ai", "channel", "test")
K_DISMISSED = "ustoz_dismissed"
K_ROLES_OK = "ustoz_roles_ok"
K_TEST_OK = "ustoz_test_ok"


class UstozIn(BaseModel):
    dismissed: bool | None = None
    roles_ok: bool | None = None


class UstozTestIn(BaseModel):
    slug: str = Field(default="", max_length=64)
    text: str = Field(min_length=1, max_length=1000)


def compute(agent, store) -> dict:
    """Qadamlar holati. Har biri: {id, done}; `next` — birinchi bajarilmagan qadam."""
    rec = agent.rec
    ws = agent.workspace
    co = rec.cfg.company
    company = all((getattr(co, f, "") or "").strip() for f in ("name", "industry", "address"))
    enabled = rec.roles.enabled_slugs()
    roles = bool(enabled) and (bool(store.get(ws, K_ROLES_OK, inherit=False)) or len(enabled) > 1)
    st = agent.status()
    ai = bool(st.get("ai"))
    book = getattr(getattr(agent, "hub", None), "book", None)
    kinds = list(book.enabled_kinds()) if book is not None else list(st.get("channels") or [])
    channel = st.get("telegram") == "on" or bool(kinds)
    test = bool(store.get(ws, K_TEST_OK, inherit=False))
    done = {"company": company, "roles": roles, "ai": ai, "channel": channel, "test": test}
    nxt = next((s for s in STEPS if not done[s]), None)
    return {"steps": [{"id": s, "done": done[s]} for s in STEPS], "next": nxt,
            "done_count": sum(done.values()), "total": len(STEPS), "complete": nxt is None,
            "dismissed": bool(store.get(ws, K_DISMISSED, inherit=False)),
            "enabled_roles": enabled, "channels": kinds, "telegram": st.get("telegram") or "off"}


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable) -> None:
    from ..settings import get_store
    store = get_store()

    @app.get("/api/ustoz")
    def ustoz_get(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        return compute(agent, store)

    @app.post("/api/ustoz")
    def ustoz_set(body: UstozIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        if body.dismissed is not None:
            store.set(agent.workspace, K_DISMISSED, True if body.dismissed else None)
        if body.roles_ok is not None:
            if body.roles_ok and not agent.rec.roles.enabled_slugs():
                raise HTTPException(400, "us_no_roles")
            store.set(agent.workspace, K_ROLES_OK, True if body.roles_ok else None)
        return compute(agent, store)

    @app.post("/api/ustoz/test")
    async def ustoz_test(body: UstozTestIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        """Sinov xabari. Oddiy rol — saqlanmaydigan sinov suhbati; HR roli — simulyator nomzodi (kontaktlarda ko'rinmaydi)."""
        rec = agent.rec
        if not agent.status().get("ai"):
            raise HTTPException(400, "us_no_ai")
        if rec.paused:
            raise HTTPException(409, "chat_paused")
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "us_empty")
        enabled = rec.roles.enabled_slugs()
        slug = body.slug if body.slug in enabled else (enabled[0] if enabled else "")
        role = rec.roles.get(slug) if slug else None
        if role is None:
            raise HTTPException(400, "us_no_roles")
        from ..llm import LLMError
        try:
            if role.hr:
                if not rec.has_config():
                    raise HTTPException(409, "no_config")
                c = rec.db.create_candidate("simulator", f"ustoz-{uuid.uuid4().hex[:10]}", full_name="Ustoz",
                                            stage="new", source="simulyator")
                rec.ingest("simulator", c["external_id"], text)
                reply = await rec.process(c["id"])
            else:
                turn = await rec.role_agent.preview(role, [{"direction": "in", "text": text}])
                reply = turn.reply
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        if not (reply or "").strip():
            reason = rec.llm.status().get("reason") or ""
            raise HTTPException(502, f"us_no_reply: {reason}" if reason else "us_no_reply")
        store.set(agent.workspace, K_TEST_OK, True)
        return {"reply": reply, "role": slug, "state": compute(agent, store)}
