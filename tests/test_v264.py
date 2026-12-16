"""2.6.4: eslatma (follow-up) bazada yo'q voqeani aytmaydi — matn faqat saqlangan holatdan quriladi."""
from __future__ import annotations

from test_v260 import rec, run, turn  # noqa: F401  (rec — fixture)

SALES = "savdo_agenti"
INVENTED = ("Assalomu alaykum! Suhbatimizni davom ettirishga qiziqasizmi? Sotuv menejeri vakansiyasi bo'yicha "
            "anketa yuborgan edingiz, agar tayyor bo'lsa, qisqa savollarimizga o'tsak bo'ladi.")


def _cand(rec, ext="c1", **prog):
    c = rec.db.create_candidate("telegram", ext, full_name="Ali", vacancy=SALES, stage="screening")
    return rec.db.update_candidate(c["id"], progress={"flow2": True, "agent_turns": 2, **prog})


def _ai(rec, monkeypatch, reply):
    calls = []

    async def parse(**kw):
        calls.append(kw)
        return turn(reply=reply)
    monkeypatch.setattr(rec.llm, "parse", parse)
    monkeypatch.setattr(rec.llm, "blocked", lambda: False)
    return calls


def _call_only(rec, c):
    """Skrinshotdagi holat: faqat telefon qo'ng'iroqlari, yozma savol ham, anketa ham yo'q."""
    rec.db.add_message(c["id"], "agent", "Assalomu alaykum, men kompaniya yordamchisiman.", kind="call")
    rec.db.add_message(c["id"], "candidate", "Ha, eshitaman.", kind="call")
    rec.db.add_message(c["id"], "agent", "[Telefon qo'ng'irog'i yakunlandi — 2:09]", kind="call")


def test_invented_form_in_followup_is_replaced_by_template(rec, monkeypatch):
    c = _cand(rec)
    _call_only(rec, c)
    _ai(rec, monkeypatch, INVENTED)
    res = run(rec.interviewer.followup(rec.db.get_candidate(c["id"])))
    title = rec.cfg.vacancy(SALES).title
    assert res.reply == f"Assalomu alaykum! {title} vakansiyasi bo'yicha suhbatimizni davom ettiramizmi?"
    assert "anketa" not in res.reply and res.attach is None
    c = rec.db.get_candidate(c["id"])
    assert c["progress"].get("form") is None


def test_state_lists_only_recorded_events(rec, monkeypatch):
    c = _cand(rec)
    _call_only(rec, c)
    calls = _ai(rec, monkeypatch, "Suhbatni davom ettiramizmi?")
    res = run(rec.interviewer.followup(rec.db.get_candidate(c["id"])))
    assert res.reply == "Suhbatni davom ettiramizmi?"                      # to'g'ri matn o'zgarmaydi
    state = str(calls[0]["messages"])
    assert "anketa yuborilmagan" in state and "telefonda 1 marta gaplashilgan" in state
    assert "nomzod fayl yubormagan" in state and "onlayn testlar hali so'ralmagan" in state
    assert "Oldingi savol yoki voqeani tilga olma" in state
    assert "O'tgan voqealarni to'qima" in rec.interviewer.system


def test_followup_reminds_real_last_question(rec, monkeypatch):
    c = _cand(rec)
    rec.db.add_message(c["id"], "agent", "Rahmat. Qaysi tumanda yashaysiz?")
    calls = _ai(rec, monkeypatch, "Anketa haqida...")                      # anketa yuborilmagan — shablon
    res = run(rec.interviewer.followup(rec.db.get_candidate(c["id"])))
    assert 'Oxirgi berilgan savolni qisqa eslat: "Qaysi tumanda yashaysiz?"' in str(calls[0]["messages"])
    assert res.reply.endswith("Oxirgi savolimiz: Qaysi tumanda yashaysiz?")


def test_form_mention_is_kept_when_form_was_really_sent(rec, monkeypatch):
    c = _cand(rec, form="sent")
    text = "Yuborgan anketamizni to'ldirishga ulgurdingizmi?"
    _ai(rec, monkeypatch, text)
    assert run(rec.interviewer.followup(rec.db.get_candidate(c["id"]))).reply == text


def test_followup_does_not_send_form_or_ask_tests(rec, monkeypatch, tmp_path):
    form = tmp_path / "anketa.docx"
    form.write_bytes(b"x")
    rec.interviewer.form_file = form
    c = _cand(rec, covered=[m.id for m in rec.cfg.must_haves(rec.cfg.vacancy(SALES))]
              + [t.id for t in rec.cfg.topics(rec.cfg.vacancy(SALES))])
    _ai(rec, monkeypatch, "Suhbatni davom ettiramizmi?")
    res = run(rec.interviewer.followup(rec.db.get_candidate(c["id"])))
    prog = rec.db.get_candidate(c["id"])["progress"]
    assert res.attach is None and prog.get("form") is None and not prog.get("ext_asked")


def test_no_ai_uses_template(rec, monkeypatch):
    c = _cand(rec)
    rec.db.update_candidate(c["id"], language="ru")

    async def parse(**kw):
        raise AssertionError("AI chaqirilmasligi kerak")
    monkeypatch.setattr(rec.llm, "parse", parse)
    monkeypatch.setattr(rec.llm, "blocked", lambda: True)
    res = run(rec.interviewer.followup(rec.db.get_candidate(c["id"])))
    assert res.reply.startswith("Здравствуйте! Продолжим разговор по вакансии")


def test_unsupported_claims(rec):
    c = _cand(rec)
    iv = rec.interviewer
    assert iv.unsupported_claims(c, INVENTED) == ["anketa", "nomzod yuborgan"]
    assert iv.unsupported_claims(c, "Telefonda gaplashganimizdek, testni topshirasizmi?") == ["test", "qo'ng'iroq"]
    assert iv.unsupported_claims(c, "Анкету вы отправили?") == ["anketa", "nomzod yuborgan"]
    assert iv.unsupported_claims(c, "Suhbatni davom ettiramizmi?") == []

