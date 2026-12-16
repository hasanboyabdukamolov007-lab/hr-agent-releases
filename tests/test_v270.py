"""2.7.0 (3.0 yo'lidagi 1-faza): istalgan AI provayder kaliti, eng arzon modelni o'zi tanlash, vazifa narxi chegarasi,
kalitlarni shifrlash. Tarmoqqa chiqmaydi (httpx.MockTransport va soxta mijozlar).

Ishga tushirish:  python -m pytest tests/test_v270.py -q
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from recruiter import pricing, providers, store  # noqa: E402
from recruiter.llm import CAP_REACHED_NOTE, LLM, LLMError, LLMSetupError, SchemaError, valid_model  # noqa: E402
from recruiter.providers import catalog, select  # noqa: E402
from recruiter.providers.anthropic_backend import AnthropicBackend  # noqa: E402
from recruiter.providers.anthropic_backend import check_key as anthropic_check  # noqa: E402
from recruiter.providers.openai_compat import OpenAICompatBackend  # noqa: E402
from recruiter.providers.openai_compat import check_key as openai_check  # noqa: E402

KEY = "sk-test-" + "x" * 30


class Ans(BaseModel):
    ok: bool
    note: str = ""


def run(coro):
    return asyncio.run(coro)


async def no_sleep(_s: float) -> None:
    return None


# ------------------------------------------------------------------ katalog va narxlar
def test_split_model_and_catalog():
    assert catalog.split_model("gemini-3.8-flash") == ("gemini", "gemini-3.8-flash")
    assert catalog.split_model("openai:gpt-6-luna") == ("openai", "gpt-6-luna")
    assert catalog.split_model("groq:openai/gpt-oss-20b") == ("groq", "openai/gpt-oss-20b")
    assert catalog.model_info("anthropic:claude-haiku-5-5").tier == "lite"
    for p in catalog.PROVIDERS.values():
        assert p.key_setting.endswith("_api_key") and store.is_secret(p.key_setting)
        assert p.key_url.startswith("https://") or p.id == "custom"


def test_valid_model_names():
    for ok in ("auto", "gemini-3.8-flash", "openai:gpt-6-luna", "anthropic:claude-haiku-5-5", "custom:llama-3",
               "openrouter:meta-llama/llama-4-scout"):
        assert valid_model(ok), ok
    for bad in ("gpt-4", "nope:model", "", "openai:"):
        assert not valid_model(bad), bad



def test_panel_accepts_typed_provider_model():
    from recruiter.web.app import valid_chat_model
    assert valid_chat_model("openrouter:meta-llama/llama-4-scout")
    assert valid_chat_model("custom:qwen3:32b")
    for bad in ("gemini:gemini-3.8-flash", "openrouter:", "openrouter:a b", "__type:openrouter"):
        assert not valid_chat_model(bad), bad


def test_official_prices_are_confirmed():
    for mid in ("openai:gpt-6-luna", "anthropic:claude-haiku-5-5", "anthropic:claude-sonnet-5-5",
                "deepseek:deepseek-flash", "mistral:mistral-large-4-0"):
        p = pricing.price(mid)
        assert p is not None and p.confirmed, mid
    assert pricing.price("anthropic:claude-opus-5-5").text_in == 4.0
    assert pricing.price("anthropic:claude-opus-5-5").out == 20.0
    # xarajat: 1 mln kirish + 1 mln chiqish
    assert pricing.cost("anthropic:claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)


# ------------------------------------------------------------------ eng arzon model
def test_cheapest_respects_role_tier_and_needs():
    assert select.cheapest(["anthropic"], "fast").id == "anthropic:claude-haiku-5-5"
    assert select.cheapest(["anthropic"], "main").id == "anthropic:claude-sonnet-5-5"   # main — kamida standard
    assert select.cheapest(["openai", "anthropic"], "fast").id in ("openai:gpt-6-luna", "anthropic:claude-haiku-5-5")
    assert select.cheapest(["deepseek"], "main", {"vision"}) is None                   # DeepSeek rasm o'qimaydi
    assert select.cheapest([], "main") is None
    # tekshirilmagan (verified=False) modellar avtomatik tanlanmaydi
    assert select.cheapest(["xai", "groq"], "main") is None


def test_gemini_only_still_works_in_auto():
    assert select.cheapest(["gemini"], "main") is not None
    assert select.cheapest(["gemini"], "fast") is not None


def test_escalate_goes_one_tier_up():
    assert select.escalate("anthropic:claude-haiku-5-5", ["anthropic"]) == "anthropic:claude-sonnet-5-5"
    assert select.escalate("anthropic:claude-sonnet-5-5", ["anthropic"]) == "anthropic:claude-opus-5-5"
    assert select.escalate("anthropic:claude-opus-5-5", ["anthropic"]) is None


def test_estimate_and_within_cap():
    msgs = [{"role": "user", "content": "salom " * 4000}]
    big = select.estimate_usd("anthropic:claude-opus-5-5", "", msgs, 8000)
    small = select.estimate_usd("anthropic:claude-haiku-5-5", "", msgs, 8000)
    assert big > small > 0
    m = select.within_cap(["anthropic"], "fast", set(), "", msgs, 8000, small * 1.01)
    assert m.id == "anthropic:claude-haiku-5-5"
    assert select.within_cap(["anthropic"], "fast", set(), "", msgs, 8000, small / 10) is None


# ------------------------------------------------------------------ OpenAI'ga mos backend
def openai_transport(replies: list, seen: list):
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content or b"{}")
        seen.append((str(req.url), req.headers.get("authorization"), body))
        status, payload = replies.pop(0)
        return httpx.Response(status, json=payload)
    return httpx.MockTransport(handler)


def completion(content: str = "", tool_calls: list | None = None, usage: dict | None = None) -> dict:
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg, "finish_reason": "stop"}],
            "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20}}


def test_openai_parse_records_cost_and_downgrades_json_mode():
    seen: list = []
    rec: list = []
    replies = [(400, {"error": {"message": "response_format json_schema is not supported"}}),
               (200, completion('{"ok": true, "note": "a"}'))]
    be = OpenAICompatBackend(providers.PROVIDERS["openai"], KEY, transport=openai_transport(replies, seen),
                             record=lambda *a: rec.append(a), sleep=no_sleep)
    out = run(be.parse(model="gpt-6-luna", system="s", messages=[{"role": "user", "content": "q"}],
                       schema=Ans, purpose="t"))
    assert out.ok and out.note == "a"
    assert seen[0][2]["response_format"]["type"] == "json_schema"
    assert seen[1][2]["response_format"]["type"] == "json_object"              # rejim pasaytirildi
    assert seen[1][1] == f"Bearer {KEY}" and seen[1][0] == "https://api.openai.com/v1/chat/completions"
    assert rec == [("openai:gpt-6-luna", "t", 100, 20, 0)]


def test_deepseek_starts_with_json_object_and_uses_max_tokens():
    seen: list = []
    be = OpenAICompatBackend(providers.PROVIDERS["deepseek"], KEY,
                             transport=openai_transport([(200, completion('{"ok": false}'))], seen), sleep=no_sleep)
    assert not run(be.parse(model="deepseek-flash", system="s", messages=[{"role": "user", "content": "q"}],
                            schema=Ans, purpose="t")).ok
    body = seen[0][2]
    assert body["response_format"] == {"type": "json_object"} and "max_tokens" in body
    assert "reasoning_effort" not in body and seen[0][0] == "https://api.deepseek.com/chat/completions"


def test_openai_bad_json_raises_schema_error():
    replies = [(200, completion("bu json emas"))]
    be = OpenAICompatBackend(providers.PROVIDERS["openai"], KEY, transport=openai_transport(replies, []),
                             sleep=no_sleep)
    with pytest.raises(SchemaError):
        run(be.parse(model="gpt-6-luna", system="s", messages=[{"role": "user", "content": "q"}],
                     schema=Ans, purpose="t"))


def test_openai_tools_loop_and_reasoning_none():
    seen: list = []
    call = {"id": "c1", "type": "function", "function": {"name": "kim", "arguments": '{"x": 1}'}}
    replies = [(200, completion("", [call])), (200, completion("tayyor"))]
    be = OpenAICompatBackend(providers.PROVIDERS["openai"], KEY, transport=openai_transport(replies, seen),
                             sleep=no_sleep)
    got: list = []

    async def handler(name, args):
        got.append((name, args))
        return "natija"

    out = run(be.run_tools(model="gpt-6-luna", system="s", messages=[{"role": "user", "content": "q"}],
                           tools=[{"name": "kim", "description": "d", "input_schema": {"type": "object"}}],
                           handler=handler, purpose="t"))
    assert out == "tayyor" and got == [("kim", {"x": 1})]
    assert seen[0][2]["reasoning_effort"] == "none" and "max_completion_tokens" in seen[0][2]
    assert seen[1][2]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "natija"}


def test_openai_errors_are_classified():
    be = OpenAICompatBackend(providers.PROVIDERS["mistral"], KEY,
                             transport=openai_transport([(401, {"error": {"message": "bad key"}})], []),
                             sleep=no_sleep)
    with pytest.raises(LLMSetupError):
        run(be.text(model="mistral-large-4-0", system="", messages=[{"role": "user", "content": "q"}], purpose="t"))
    be = OpenAICompatBackend(providers.PROVIDERS["deepseek"], KEY,
                             transport=openai_transport([(402, {"error": {"message": "Insufficient Balance"}})], []),
                             sleep=no_sleep)
    from recruiter.llm import LLMQuotaError
    with pytest.raises(LLMQuotaError):
        run(be.text(model="deepseek-flash", system="", messages=[{"role": "user", "content": "q"}], purpose="t"))


def test_openai_check_key():
    seen: list = []
    t = openai_transport([(200, {"data": [{"id": "b"}, {"id": "a"}]})], seen)
    r = run(openai_check(providers.PROVIDERS["openai"], KEY, transport=t))
    assert r["ok"] and r["models"] == ["a", "b"] and seen[0][0] == "https://api.openai.com/v1/models"
    t = openai_transport([(401, {"error": {"message": "Incorrect API key"}})], [])
    assert run(openai_check(providers.PROVIDERS["openai"], KEY, transport=t))["code"] == "invalid_key"
    assert run(openai_check(providers.PROVIDERS["custom"], KEY))["code"] == "no_url"


# ------------------------------------------------------------------ Anthropic backend (soxta SDK mijozi)
class FakeMessages:
    def __init__(self, replies: list, seen: list):
        self.replies, self.seen = replies, seen

    async def create(self, **kw):
        self.seen.append(kw)
        return self.replies.pop(0)


def fake_resp(text: str, model: str = "claude-haiku-5-5", stop: str = "end_turn"):
    usage = SimpleNamespace(input_tokens=50, output_tokens=10, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0)
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop, model=model,
                           usage=usage)


def fake_client(replies: list, seen: list):
    msgs = FakeMessages(replies, seen)
    return SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs),
                           models=SimpleNamespace(list=lambda **kw: _models()))


async def _models():
    return SimpleNamespace(data=[SimpleNamespace(id="claude-haiku-5-5"), SimpleNamespace(id="claude-opus-5-5")])


def test_anthropic_parse_uses_structured_output_and_records():
    seen: list = []
    rec: list = []
    be = AnthropicBackend(KEY, record=lambda *a: rec.append(a),
                          client_factory=lambda k: fake_client([fake_resp('{"ok": true}')], seen))
    out = run(be.parse(model="claude-haiku-5-5", system="s", messages=[{"role": "user", "content": "q"}],
                       schema=Ans, purpose="t", effort="low"))
    assert out.ok
    assert seen[0]["output_config"]["format"]["type"] == "json_schema"
    assert seen[0]["output_config"]["effort"] == "low" and "thinking" not in seen[0]
    assert rec == [("anthropic:claude-haiku-5-5", "t", 50, 10, 0)]


def test_anthropic_opus_uses_server_fallback_and_refusal_is_error():
    seen: list = []
    be = AnthropicBackend(KEY, client_factory=lambda k: fake_client(
        [fake_resp("", model="claude-opus-5-5", stop="refusal")], seen))
    with pytest.raises(LLMError):
        run(be.text(model="claude-opus-5-5", system="s", messages=[{"role": "user", "content": "q"}], purpose="t"))
    assert seen[0]["fallbacks"] == "default" and seen[0]["betas"] == ["server-side-fallback-2026-07-01"]


def test_anthropic_check_key():
    r = run(anthropic_check(KEY, client_factory=lambda k: fake_client([], [])))
    assert r["ok"] and "claude-haiku-5-5" in r["models"]
    assert run(anthropic_check("  "))["code"] == "no_key"


# ------------------------------------------------------------------ LLM: yo'naltirish, chegara, eskalatsiya
class FakeBackend:
    def __init__(self, name: str, fail_schema: bool = False):
        self.name, self.fail_schema, self.calls = name, fail_schema, []

    def has_key(self):
        return True

    async def parse(self, *, model, schema, **kw):
        self.calls.append(("parse", model, kw.get("fallback")))
        if self.fail_schema and model.endswith("haiku-5-5"):
            raise SchemaError("yomon json")
        return schema(ok=True, note=model)

    async def text(self, *, model, **kw):
        self.calls.append(("text", model, kw.get("fallback")))
        return model

    async def run_tools(self, *, model, handler, **kw):
        self.calls.append(("tools", model, None))
        first = await handler("a", {})
        return first


def llm_with(model: str, fast: str, keys: dict, **kw) -> LLM:
    return LLM(model, fast, gemini_key=keys.get("gemini"), key_lookup=lambda pid: keys.get(pid), **kw)


def test_auto_routes_to_cheapest_provider_with_key():
    llm = llm_with("auto", "auto", {"anthropic": KEY})
    fake = FakeBackend("anthropic")
    llm._backends["anthropic"] = fake
    out = run(llm.parse(system="s", messages=[{"role": "user", "content": "q"}], schema=Ans, purpose="t"))
    assert out.note == "claude-sonnet-5-5"
    assert run(llm.text(system="s", messages=[{"role": "user", "content": "q"}], purpose="t", fast=True)) \
        == "claude-haiku-5-5"
    assert llm.status()["ok"] and llm.provider == "anthropic"


def test_auto_without_any_key_is_setup_error():
    llm = llm_with("auto", "auto", {})
    st = llm.status()
    assert not st["ok"] and st["kind"] == "setup"
    with pytest.raises(LLMSetupError):
        run(llm.text(system="s", messages=[{"role": "user", "content": "q"}], purpose="t"))


def test_manual_model_missing_key_status():
    llm = llm_with("openai:gpt-6-luna", "openai:gpt-6-luna", {})
    st = llm.status()
    assert st["kind"] == "setup" and "OpenAI" in st["reason"]


def test_schema_error_escalates_only_in_auto():
    llm = llm_with("auto", "auto", {"anthropic": KEY})
    fake = FakeBackend("anthropic", fail_schema=True)
    llm._backends["anthropic"] = fake
    out = run(llm.parse(system="s", messages=[{"role": "user", "content": "q"}], schema=Ans, purpose="t",
                        fast=True))
    assert out.note == "claude-sonnet-5-5"
    assert [c[1] for c in fake.calls] == ["claude-haiku-5-5", "claude-sonnet-5-5"]

    manual = llm_with("anthropic:claude-haiku-5-5", "anthropic:claude-haiku-5-5", {"anthropic": KEY})
    manual._backends["anthropic"] = FakeBackend("anthropic", fail_schema=True)
    with pytest.raises(SchemaError):
        run(manual.parse(system="s", messages=[{"role": "user", "content": "q"}], schema=Ans, purpose="t"))


def test_task_cap_blocks_expensive_request_before_sending():
    msgs = [{"role": "user", "content": "salom " * 4000}]
    sonnet = select.estimate_usd("anthropic:claude-sonnet-5-5", "s", msgs, 4000)
    manual = llm_with("anthropic:claude-opus-5-5", "anthropic:claude-opus-5-5", {"anthropic": KEY},
                      max_task_usd=sonnet * 1.2)
    fake = FakeBackend("anthropic")
    manual._backends["anthropic"] = fake
    with pytest.raises(LLMError) as e:
        run(manual.text(system="s", messages=msgs, purpose="t"))
    assert "chegara" in str(e.value) and fake.calls == []                       # so'rov yuborilmadi

    auto = llm_with("auto", "auto", {"anthropic": KEY}, max_task_usd=sonnet * 1.2)
    fake = FakeBackend("anthropic")
    auto._backends["anthropic"] = fake
    assert run(auto.text(system="s", messages=msgs, purpose="t")) == "claude-sonnet-5-5"    # chegaraga sig'adi
    tiny = llm_with("auto", "auto", {"anthropic": KEY}, max_task_usd=sonnet / 10)
    tiny._backends["anthropic"] = FakeBackend("anthropic")
    with pytest.raises(LLMError):
        run(tiny.text(system="s", messages=msgs, purpose="t"))


def test_within_cap_can_pick_model_cheaper_for_this_request():
    """Kirishi juda katta so'rov: aralash narxi past model emas, shu so'rov uchun arzoni tanlanadi."""
    msgs = [{"role": "user", "content": "salom " * 60000}]
    est = {m.id: select.estimate_usd(m.id, "", msgs, 100) for m in select.candidates(["openai", "anthropic"], "fast")}
    best = min(est, key=est.get)
    assert select.within_cap(["openai", "anthropic"], "fast", set(), "", msgs, 100, est[best] * 1.0001).id == best


def test_run_tools_stops_calling_tools_when_cap_spent():
    llm = llm_with("anthropic:claude-haiku-5-5", "anthropic:claude-haiku-5-5", {"anthropic": KEY}, max_task_usd=0.01)
    calls: list = []

    class Spender(FakeBackend):
        async def run_tools(self, *, model, handler, **kw):
            llm._record("anthropic:claude-haiku-5-5", "t", 10_000_000, 1_000_000, 0)   # ~$1.50
            return await handler("a", {})

    llm._backends["anthropic"] = Spender("anthropic")

    async def handler(name, args):
        calls.append(name)
        return "bajarildi"

    out = run(llm.run_tools(system="s", messages=[{"role": "user", "content": "q"}],
                            tools=[{"name": "a", "input_schema": {"type": "object"}}], handler=handler, purpose="t"))
    assert out == CAP_REACHED_NOTE and calls == []


def test_fallback_only_within_same_provider():
    llm = llm_with("anthropic:claude-sonnet-5-5", "gemini-3.5-flash-lite", {"anthropic": KEY, "gemini": "A" * 39})
    fake = FakeBackend("anthropic")
    llm._backends["anthropic"] = fake
    run(llm.text(system="s", messages=[{"role": "user", "content": "q"}], purpose="t", effort="low"))
    assert fake.calls == [("text", "claude-sonnet-5-5", None)]                  # Gemini zaxira bo'lmaydi


def test_pause_blocks_every_provider():
    db = SimpleNamespace(ai_paused=True, add_usage=lambda *a, **k: None)
    llm = LLM("auto", "auto", db, key_lookup=lambda pid: KEY if pid == "anthropic" else None)
    fake = FakeBackend("anthropic")
    llm._backends["anthropic"] = fake
    with pytest.raises(LLMError):
        run(llm.text(system="s", messages=[{"role": "user", "content": "q"}], purpose="t"))
    assert fake.calls == []                                                     # pauzada hech narsa yuborilmaydi


# ------------------------------------------------------------------ kalitlarni shifrlash
def test_aes_seal_roundtrip_and_tamper():
    key = os.urandom(32)
    sealed = store.seal("maxfiy-kalit", key)
    assert sealed.startswith(("aes:", "dpapi:")) and "maxfiy" not in sealed
    assert store.unseal(sealed, key) == "maxfiy-kalit"
    if sealed.startswith("aes:"):
        assert store.unseal(sealed, os.urandom(32)) == ""                       # boshqa kalit — ochilmaydi


def test_store_migrates_old_b64_secrets(tmp_path):
    import base64
    import sqlite3
    db = tmp_path / "app.db"
    s = store.AppStore(db)
    s.set("_global", "openai_api_key", KEY)
    raw = json.loads(sqlite3.connect(db).execute(
        "SELECT value FROM settings WHERE key='openai_api_key'").fetchone()[0])
    assert raw.startswith(("aes:", "dpapi:")) and KEY not in raw
    if os.name != "nt":
        assert (tmp_path / "app.db.key").stat().st_mode & 0o777 == 0o600
    # 2.x dagi kabi b64 qiymat → qayta ochilganda shifrlanadi
    old = "b64:" + base64.b64encode(b"AIzaOLD" + b"k" * 32).decode()
    sqlite3.connect(db, isolation_level=None).execute(
        "UPDATE settings SET value=? WHERE key='openai_api_key'", (json.dumps(old),))
    s2 = store.AppStore(db)
    assert s2.get("_global", "openai_api_key") == "AIzaOLD" + "k" * 32
    raw = json.loads(sqlite3.connect(db).execute(
        "SELECT value FROM settings WHERE key='openai_api_key'").fetchone()[0])
    assert not raw.startswith("b64:")


def test_is_secret():
    for k in ("gemini_api_key", "anthropic_api_key", "elevenlabs_api_key", "meta_app_secret", "wa_access_token",
              "tg_session", "tg_api_hash"):
        assert store.is_secret(k), k
    for k in ("model", "company_name", "max_task_usd"):
        assert not store.is_secret(k), k


# ------------------------------------------------------------------ sozlamalar va panel
def test_read_provider_key_store_then_env(monkeypatch):
    monkeypatch.setenv("HR_AGENT_DATA", tempfile.mkdtemp())
    from recruiter import settings
    from recruiter.web.app import get_store
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert settings.read_provider_key("deepseek") is None
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-" + "k" * 20)
    assert settings.read_provider_key("deepseek") == "env-" + "k" * 20
    get_store().set("_global", "deepseek_api_key", KEY)
    assert settings.read_provider_key("deepseek") == KEY


def test_panel_provider_keys_are_saved_masked_and_never_returned(monkeypatch):
    from test_panel import fresh_client
    client, app = fresh_client()
    r = client.get("/api/settings/providers").json()
    ids = [p["id"] for p in r["providers"]]
    assert ids[:3] == ["gemini", "openai", "anthropic"] and "custom" in ids
    assert all(not p["has_key"] for p in r["providers"] if p["id"] != "gemini")
    assert client.post("/api/settings/providers/anthropic", json={"api_key": "bad key"}).status_code == 400
    assert client.post("/api/settings/providers/nope", json={"api_key": KEY}).status_code == 404
    assert client.post("/api/settings/providers/anthropic", json={"api_key": KEY}).status_code == 200
    r = client.get("/api/settings/providers")
    a = next(p for p in r.json()["providers"] if p["id"] == "anthropic")
    assert a["has_key"] and a["masked"] == "••••" + KEY[-4:] and KEY not in r.text
    assert KEY not in client.get("/api/settings").text
    assert r.json()["auto"]["fast"] == "anthropic:claude-haiku-5-5"
    haiku = next(m for m in a["models"] if m["id"] == "anthropic:claude-haiku-5-5")
    assert haiku["confirmed"] and haiku["in"] == 0.10
    # o'chirish
    assert client.post("/api/settings/providers/anthropic", json={"api_key": ""}).status_code == 200
    a = next(p for p in client.get("/api/settings/providers").json()["providers"] if p["id"] == "anthropic")
    assert not a["has_key"]


def test_panel_custom_base_url_validation():
    from test_panel import fresh_client
    client, _ = fresh_client()
    for bad in ("ftp://x", "http://example.com/v1", "javascript:alert(1)"):
        assert client.post("/api/settings/providers/custom", json={"base_url": bad}).status_code == 400, bad
    for good in ("https://llm.example.uz/v1", "http://localhost:11434/v1", "http://127.0.0.1:8000"):
        assert client.post("/api/settings/providers/custom", json={"base_url": good}).status_code == 200, good
    assert client.post("/api/settings/providers/openai", json={"base_url": "https://x.uz"}).status_code == 400
    c = next(p for p in client.get("/api/settings/providers").json()["providers"] if p["id"] == "custom")
    assert c["base_url"] == "http://127.0.0.1:8000"


def test_panel_provider_test_uses_typed_then_saved_key(monkeypatch):
    from test_panel import fresh_client
    client, _ = fresh_client()
    seen: list = []

    async def fake_check(pid, key, *, base_url=None):
        seen.append((pid, key, base_url))
        return {"ok": True, "code": "ok", "detail": "", "models": ["m1"]}

    monkeypatch.setattr(providers, "check_key", fake_check)
    assert client.post("/api/settings/providers/openai/test", json={}).json()["code"] == "no_key"
    r = client.post("/api/settings/providers/openai/test", json={"api_key": KEY}).json()
    assert r["ok"] and r["source"] == "typed" and seen[-1] == ("openai", KEY, "https://api.openai.com/v1")
    a = next(p for p in client.get("/api/settings/providers").json()["providers"] if p["id"] == "openai")
    assert not a["has_key"]                                                     # tekshiruv saqlamaydi
    client.post("/api/settings/providers/openai", json={"api_key": KEY})
    r = client.post("/api/settings/providers/openai/test", json={}).json()
    assert r["source"] == "saved" and seen[-1][1] == KEY
    n = len(seen)                                                              # saqlangan kalit begona manzilga ketmaydi
    assert client.post("/api/settings/providers/openai/test", json={"base_url": "https://evil.example/v1"}).status_code == 400
    assert len(seen) == n


def test_panel_accepts_auto_and_provider_models_and_task_cap():
    from test_panel import fresh_client
    client, _ = fresh_client()
    for body in ({"model": "auto"}, {"chat_model": "anthropic:claude-haiku-5-5"}, {"model": "gemini-3.8-flash"},
                 {"max_task_usd": 0.5}):
        assert client.post("/api/settings/ai", json=body).status_code == 200, body
    for bad in ({"model": "gpt-4"}, {"model": "nope:x"}, {"tts_model": "openai:tts-1"}, {"chat_model": "auto; rm"}):
        assert client.post("/api/settings/ai", json=bad).status_code == 400, bad
    s = client.get("/api/settings").json()["ai"]
    assert s["max_task_usd"] == 0.5
