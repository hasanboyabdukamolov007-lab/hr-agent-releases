"""2.6.3: e'lon havolasidagi kod (#P<id>) har doim e'londagi vakansiyani tanlaydi; noma'lum kodda vakansiya so'raladi."""
from __future__ import annotations

from types import SimpleNamespace

from test_v260 import local, rec, run, turn  # noqa: F401  (rec — fixture)
from test_v262 import _agent

from recruiter import hiring

SALES, PRINT = "savdo_agenti", "pechatnik"


def _post(rec, slug=PRINT):
    p = rec.db.add_post(slug, "E'lon", ["@ishbor"])
    rec.db.update_post(p["id"], status="sent", result={"@ishbor": "ok"})
    return rec.db.get_post(p["id"])


def _old(rec, stage="rejected", **prog):
    c = rec.db.create_candidate("telegram", 501, full_name="Ali", vacancy=SALES, stage=stage)
    base = {"agent_turns": 9, "test_asked": ["t1"], "test_answers": {"t1": "javob"}, "vacancy_confirmed": True}
    return rec.db.update_candidate(c["id"], progress={**base, **prog})


def test_new_candidate_gets_vacancy_and_source_from_code(rec):
    p = _post(rec)
    c = rec.ingest("telegram", 500, "Salom")
    c = run(rec.apply_ref(c, p["id"]))
    assert c["vacancy"] == PRINT and c["source"] == "post:@ishbor"
    assert c["progress"]["vacancy_ref"] == PRINT and c["progress"]["vacancy_confirmed"]
    assert rec.interviewer.plan(c).vacancy.slug == PRINT
    assert "e'loni havolasi orqali yozdi" in rec.interviewer.state_message(c, rec.interviewer.plan(c))


def test_existing_candidate_of_other_vacancy_switches_to_ad_vacancy(rec):
    p = _post(rec)
    c = run(rec.apply_ref(_old(rec), p["id"]))
    assert c["vacancy"] == PRINT and c["stage"] == "screening"
    prog = c["progress"]
    assert prog["test_asked"] == [] and prog["test_answers"] == {} and prog["agent_turns"] == 0
    assert rec.interviewer.plan(c).phase != "after"


def test_candidate_at_interview_is_not_moved(rec):
    p = _post(rec)
    c = run(rec.apply_ref(_old(rec, stage="interview"), p["id"]))
    assert c["vacancy"] == SALES and c["stage"] == "interview" and "vacancy_ref" not in c["progress"]


def test_unknown_code_asks_instead_of_guessing_and_tells_owner_once(rec):
    c = rec.ingest("telegram", 502, "Salom")
    c = run(rec.apply_ref(c, 99))
    assert c["vacancy"] is None and c["progress"]["vacancy_ask"] == "#P99"
    plan = rec.interviewer.plan(c)
    assert plan.phase == "identify"
    assert "TAXMIN QILMA" in rec.interviewer.state_message(c, plan)
    run(rec.apply_ref(c, 99))
    assert len(rec.notes) == 1 and "#P99" in rec.notes[0] and "bazada yo'q" in rec.notes[0]


def test_code_of_post_with_missing_vacancy_asks_old_candidate_too(rec):
    p = rec.db.add_post("mobilograf", "E'lon", ["@ishbor"])        # vakansiya sozlamalarda yo'q
    c = run(rec.apply_ref(_old(rec, stage="screening"), p["id"]))
    assert c["vacancy"] == SALES and rec.interviewer.plan(c).phase == "identify"   # eski vakansiya bilan davom etmaydi
    assert '"mobilograf" vakansiyasiga' in rec.notes[0]
    # nomzod vakansiyani aytdi, AI belgiladi — so'rov yopiladi
    rec.interviewer.apply(c, rec.interviewer.plan(c), turn(vacancy=PRINT))
    c = rec.db.get_candidate(c["id"])
    assert c["vacancy"] == PRINT and "vacancy_ask" not in c["progress"]


def test_no_keyword_guess_while_asking(rec):
    c = rec.ingest("telegram", 503, "sotuv")              # kalit so'z bor, lekin kod noma'lum
    c = run(rec.apply_ref(c, 99))

    async def fake_parse(**kw):
        return turn(reply="Qaysi vakansiya qiziqtiradi?")
    rec.llm.parse = fake_parse
    run(rec.interviewer.respond(c))
    assert rec.db.get_candidate(c["id"])["vacancy"] is None


def test_ai_cannot_switch_vacancy_from_code_unless_candidate_names_it(rec):
    p = _post(rec)
    c = run(rec.apply_ref(rec.ingest("telegram", 504, "Salom"), p["id"]))
    rec.interviewer.apply(c, rec.interviewer.plan(c), turn(vacancy=SALES))
    c = rec.db.get_candidate(c["id"])
    assert c["vacancy"] == PRINT
    rec.ingest("telegram", 504, "Menga sotuv bo'yicha ish kerak")
    c = rec.db.get_candidate(c["id"])
    rec.interviewer.apply(c, rec.interviewer.plan(c), turn(vacancy=SALES))
    c = rec.db.get_candidate(c["id"])
    assert c["vacancy"] == SALES and "vacancy_ref" not in c["progress"]


def test_paused_ad_vacancy_card_is_given_to_ai(rec):
    rec.cfg.vacancies[PRINT].status = rec.interviewer.cfg.vacancies[PRINT].status = "paused"
    p = _post(rec)
    c = run(rec.apply_ref(rec.ingest("telegram", 505, "Salom"), p["id"]))
    state = rec.interviewer.state_message(c, rec.interviewer.plan(c))
    assert "Vakansiya tavsifi (holati: paused)" in state and "Pechatnik" in state


def test_telegram_strips_code_and_applies_it_for_existing_candidate(rec, monkeypatch):
    p = _post(rec)
    old = _old(rec)
    a = _agent(rec)

    async def extract(event, sender, mode="digest"):
        return f"#P{p['id']} Salom", "text", []

    async def new_chat(event):
        return True
    monkeypatch.setattr(a, "_extract", extract)
    monkeypatch.setattr(a, "_is_new_chat", new_chat)
    monkeypatch.setattr(a, "_schedule", lambda cid, chat: None)
    ev = SimpleNamespace(id=1, chat_id=501, message=SimpleNamespace(contact=None))
    run(a._on_candidate(ev, SimpleNamespace(id=501, username=None, first_name="Ali", last_name=None)))
    c = rec.db.get_candidate(old["id"])
    assert c["vacancy"] == PRINT
    assert rec.db.get_messages(c["id"])[-1]["text"] == "Salom"


def test_draft_post_link_carries_own_id(rec):
    async def text(_slug):
        return "Matn"
    rec.generate_vacancy_post = text
    p = run(hiring.draft_post(rec, PRINT, None, "https://t.me/a?text=%23P0%20Salom"))
    assert p["text"].endswith(f"%23P{p['id']}%20Salom") and p["vacancy"] == PRINT
