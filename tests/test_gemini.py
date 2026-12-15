"""Gemini qatlami — soxta (mock) Google server javoblari bilan, API kalitsiz va bepul.

Ishga tushirish:  python tests/test_gemini.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from recruiter.gemini import GeminiBackend, to_contents, to_gemini_schema  # noqa: E402
from recruiter.llm import LLM, LLMError, LLMQuotaError  # noqa: E402
from recruiter.schemas import EvaluationOut, IntakePlan, InterviewTurn, PersonaSet, VacancyD  # noqa: E402

TURN = {"reply": "Assalomu alaykum!", "language": "uz_latn", "vacancy": None, "facts": [], "covered": [],
        "test_asked": [], "test_answers": [], "status": "continue", "hr_note": ""}


def ok(text: str = "", parts: list | None = None, finish: str = "STOP") -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": parts or [{"text": text}]},
                                                     "finishReason": finish}],
                                     "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20}})


def err429(quota_id: str, delay: str = "3s") -> httpx.Response:
    return httpx.Response(429, json={"error": {"code": 429, "message": "Resource exhausted", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}})


class Server:
    """Navbatdagi javoblarni qaytaradi va kelgan so'rovlarni saqlaydi."""

    def __init__(self, *responses: httpx.Response):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.headers: list = []
        self.urls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        self.headers.append(request.headers)
        self.urls.append(str(request.url))
        resp = self.responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp


def make_llm(server: Server, sleeps: list | None = None) -> LLM:
    llm = LLM("gemini-flash-latest", "gemini-flash-latest")

    async def fake_sleep(s: float) -> None:
        if sleeps is not None:
            sleeps.append(s)
    llm.gemini = GeminiBackend("TEST-KEY", rpm=6000, record=llm._record,
                               transport=httpx.MockTransport(server), sleep=fake_sleep)
    return llm


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------- sxema
ALLOWED = {"type", "properties", "required", "propertyOrdering", "items", "enum", "description", "nullable", "anyOf"}
TYPES = {"STRING", "INTEGER", "NUMBER", "BOOLEAN", "ARRAY", "OBJECT"}


def _walk(node: dict, path: str) -> None:
    extra = set(node) - ALLOWED
    assert not extra, f"{path}: ruxsat etilmagan kalitlar {extra}"
    if "type" in node:
        assert node["type"] in TYPES, f"{path}: tur {node['type']}"
    for name, child in (node.get("properties") or {}).items():
        _walk(child, f"{path}.{name}")
    if "items" in node:
        _walk(node["items"], f"{path}[]")
    for i, alt in enumerate(node.get("anyOf") or []):
        _walk(alt, f"{path}|{i}")


def test_schema_conversion_is_gemini_compatible():
    for model in (InterviewTurn, VacancyD, IntakePlan, EvaluationOut, PersonaSet):
        s = to_gemini_schema(model.model_json_schema())
        _walk(s, model.__name__)
        assert s["type"] == "OBJECT" and set(s["required"]) == set(s["properties"])
    s = to_gemini_schema(InterviewTurn.model_json_schema())
    assert s["properties"]["vacancy"] == {"type": "STRING", "nullable": True, "description": s["properties"]["vacancy"]["description"]}
    assert s["properties"]["language"]["enum"] == ["uz_latn", "uz_cyrl", "ru", "en", "other"]
    assert s["properties"]["facts"]["items"]["type"] == "OBJECT"
    plan = to_gemini_schema(IntakePlan.model_json_schema())
    assert plan["properties"]["company"]["nullable"] is True and plan["properties"]["company"]["type"] == "OBJECT"


def test_contents_conversion():
    msgs = [{"role": "assistant", "content": "Salom (biz boshladik)"},
            {"role": "user", "content": "salom"}, {"role": "user", "content": "haydovchi"},
            {"role": "user", "content": [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "UEQ="}},
                                         {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVB="}},
                                         {"type": "text", "text": "rezyume"}]}]
    c = to_contents(msgs)
    assert [x["role"] for x in c] == ["user", "model", "user"]          # birinchisi user bo'lishi shart
    assert c[2]["parts"][0] == {"text": "salom"} and c[2]["parts"][1] == {"text": "haydovchi"}
    assert {"inlineData": {"mimeType": "application/pdf", "data": "UEQ="}} in c[2]["parts"]
    assert {"inlineData": {"mimeType": "image/png", "data": "iVB="}} in c[2]["parts"]


# ------------------------------------------------------------------- parse
def test_parse_request_and_response():
    srv = Server(ok(json.dumps(TURN)))
    llm = make_llm(srv)
    msgs = llm.add_system_note([{"role": "user", "content": "salom"}], "[HOLAT] keyingi qadam")
    out = run(llm.parse(system="SEN HR", messages=msgs, schema=InterviewTurn, purpose="interview"))
    assert isinstance(out, InterviewTurn) and out.reply == "Assalomu alaykum!"
    body = srv.requests[0]
    assert srv.headers[0]["x-goog-api-key"] == "TEST-KEY"
    assert body["systemInstruction"]["parts"][0]["text"] == "SEN HR"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseSchema"]["type"] == "OBJECT"
    # Gemini'da suhbat o'rtasidagi tizim xabari yo'q — holat nomzod xabariga teg bilan qo'shiladi
    assert "<tizim_holati>" in json.dumps(body["contents"][-1], ensure_ascii=False)


def test_minute_limit_waits_and_retries():
    sleeps: list[float] = []
    srv = Server(err429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "3s"), ok("salom"))
    llm = make_llm(srv, sleeps)
    assert run(llm.text(system="s", messages=[{"role": "user", "content": "x"}], purpose="t")) == "salom"
    assert len(srv.requests) == 2 and any(3 <= s <= 5 for s in sleeps)
    assert not llm.blocked()


def test_daily_limit_blocks_agent():
    srv = Server(err429("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "30s"))
    llm = make_llm(srv)
    try:
        run(llm.text(system="s", messages=[{"role": "user", "content": "x"}], purpose="t"))
    except LLMQuotaError as e:
        assert "kunlik" in str(e)
    else:
        raise AssertionError("LLMQuotaError kutilgan edi")
    assert llm.blocked()


def test_safety_block_and_bad_key():
    llm = make_llm(Server(ok("", parts=[{"text": ""}], finish="SAFETY")))
    try:
        run(llm.text(system="s", messages=[{"role": "user", "content": "x"}], purpose="t"))
    except LLMError as e:
        assert "SAFETY" in str(e)
    else:
        raise AssertionError("SAFETY xatosi kutilgan edi")
    llm = make_llm(Server(httpx.Response(400, json={"error": {"message": "API key not valid"}})))
    try:
        run(llm.text(system="s", messages=[{"role": "user", "content": "x"}], purpose="t"))
    except LLMError as e:
        assert "API key not valid" in str(e)


def test_thought_parts_are_hidden():
    srv = Server(ok(parts=[{"text": "ichki fikr", "thought": True}, {"text": "Javob"}]))
    assert run(make_llm(srv).text(system="s", messages=[{"role": "user", "content": "x"}], purpose="t")) == "Javob"


# ------------------------------------------------------------------- tools
def test_tool_loop_preserves_signatures():
    call = {"functionCall": {"name": "candidate_details", "args": {"candidate_id": 7}}, "thoughtSignature": "SIG123"}
    srv = Server(ok(parts=[call]), ok("Nomzod #7: Otabek, 86 ball."))
    llm = make_llm(srv)
    seen = []

    async def handler(name, args):
        seen.append((name, args))
        return '{"ism": "Otabek"}'
    tools = [{"name": "candidate_details", "description": "d", "input_schema": {
        "type": "object", "properties": {"candidate_id": {"type": "integer"}}, "required": ["candidate_id"]}},
             {"name": "pipeline_overview", "description": "d", "input_schema": {"type": "object", "properties": {}}}]
    out = run(llm.run_tools(system="s", messages=[{"role": "user", "content": "7-nomzod"}], tools=tools,
                            handler=handler, purpose="admin"))
    assert out == "Nomzod #7: Otabek, 86 ball." and seen == [("candidate_details", {"candidate_id": 7})]
    decl = srv.requests[0]["tools"][0]["functionDeclarations"]
    assert "parameters" in decl[0] and "parameters" not in decl[1]      # parametrsiz vosita
    second = srv.requests[1]["contents"]
    assert second[-2]["parts"][0]["thoughtSignature"] == "SIG123"        # imzo o'zgarishsiz qaytarildi
    assert second[-1]["parts"][0]["functionResponse"]["name"] == "candidate_details"


# ------------------------------------------------------- limit tugaganda agent
def test_agent_waits_on_daily_quota():
    from recruiter.core import Recruiter
    from recruiter.settings import create_workspace, load_settings

    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    create_workspace("gift-master", template="gift-master")
    s = replace(load_settings("gift-master"), data_dir=Path(tempfile.mkdtemp()), model="gemini-3.8-flash",
                fast_model="gemini-3.5-flash-lite")
    rec = Recruiter.create(s)
    srv = Server(err429("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    rec.llm.gemini = GeminiBackend("K", rpm=6000, transport=httpx.MockTransport(srv), sleep=lambda s: asyncio.sleep(0))
    notes: list[str] = []

    async def notifier(text, files):
        notes.append(text)
    rec.notifiers.append(notifier)
    cand = rec.ingest("simulator", "q1", "Assalomu alaykum, haydovchi ishi bormi?")
    assert run(rec.process(cand["id"])) is None
    c = rec.db.get_candidate(cand["id"])
    assert not c["ai_paused"] and not (c["progress"] or {}).get("fails")   # nomzod "xato" hisoblanmadi
    assert rec.has_unanswered(cand["id"])                                    # xabar javobsiz kutmoqda
    assert len(notes) == 1 and "kunlik" in notes[0]
    assert run(rec.process(cand["id"])) is None and len(srv.requests) == 1   # limit tugagan — API chaqirilmaydi
    assert len(notes) == 1                                                   # rahbarga kuniga bir marta


def _two_model_llm(server: Server, sleeps: list) -> LLM:
    llm = LLM("gemini-flash-latest", "gemini-flash-lite-latest")

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
    llm.gemini = GeminiBackend("TEST-KEY", rpm=6000, record=llm._record,
                               transport=httpx.MockTransport(server), sleep=fake_sleep)
    return llm


def busy() -> httpx.Response:
    return httpx.Response(503, json={"error": {"code": 503, "message": "This model is currently experiencing high demand."}})


def test_overloaded_model_falls_back_fast_for_interview():
    """Asosiy model band (503) — nomzod kutib qolmasligi uchun darhol tezkor modelga o'tiladi."""
    server, sleeps = Server(busy(), ok(json.dumps(TURN))), []
    llm = _two_model_llm(server, sleeps)
    out = run(llm.parse(system="s", messages=[{"role": "user", "content": "salom"}], schema=InterviewTurn,
                        purpose="interview", effort="medium"))
    assert out.reply == "Assalomu alaykum!"
    assert "gemini-flash-latest:" in server.urls[0] and "gemini-flash-lite-latest:" in server.urls[1]
    assert not [s for s in sleeps if s >= 1], "zaxira modelga kutmasdan o'tish kerak"


def test_slow_main_model_hedges_to_fast_model():
    """Asosiy model HEDGE_SECONDS ichida javob bermasa — tezkor model javob beradi."""
    server, sleeps = Server(httpx.ReadTimeout("sekin"), ok(json.dumps(TURN))), []
    llm = _two_model_llm(server, sleeps)
    out = run(llm.parse(system="s", messages=[{"role": "user", "content": "salom"}], schema=InterviewTurn,
                        purpose="interview", effort="medium"))
    assert out.reply == "Assalomu alaykum!" and "gemini-flash-lite-latest:" in server.urls[1]


def test_evaluation_waits_for_main_model():
    """Baholash (effort=high) sifat uchun zaxira modelga o'tmaydi — asosiy modelni qayta urinadi."""
    server, sleeps = Server(busy(), ok(json.dumps(TURN))), []
    llm = _two_model_llm(server, sleeps)
    run(llm.parse(system="s", messages=[{"role": "user", "content": "x"}], schema=InterviewTurn,
                  purpose="evaluate", effort="high"))
    assert all("gemini-flash-latest:" in u for u in server.urls)
    assert any(s >= 3 for s in sleeps)


def test_thinking_level_by_effort_and_rejection_fallback():
    server, sleeps = Server(ok(json.dumps(TURN)), ok(json.dumps(TURN)),
                            httpx.Response(400, json={"error": {"code": 400, "message": "Request contains an invalid argument."}}),
                            ok(json.dumps(TURN)), ok(json.dumps(TURN))), []
    llm = _two_model_llm(server, sleeps)
    msgs = [{"role": "user", "content": "x"}]
    run(llm.parse(system="s", messages=msgs, schema=InterviewTurn, purpose="evaluate", effort="high"))
    assert "thinkingConfig" not in server.requests[0]["generationConfig"]           # to'liq fikrlash — standart
    run(llm.parse(system="s", messages=msgs, schema=InterviewTurn, purpose="interview", effort="low"))
    assert server.requests[1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    # Model sozlamani qabul qilmasa — usiz qayta so'raladi va bu eslab qolinadi
    run(llm.parse(system="s", messages=msgs, schema=InterviewTurn, purpose="sourcing", effort="low", fast=True))
    assert "thinkingConfig" in server.requests[2]["generationConfig"]
    assert "thinkingConfig" not in server.requests[3]["generationConfig"]
    run(llm.parse(system="s", messages=msgs, schema=InterviewTurn, purpose="sourcing", effort="low", fast=True))
    assert "thinkingConfig" not in server.requests[4]["generationConfig"]


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"✔ {name}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                import traceback
                print(f"✘ {name}: {type(e).__name__}: {e}")
                traceback.print_exc()
    sys.exit(1 if failed else 0)
