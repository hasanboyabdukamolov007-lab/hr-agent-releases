"""3.10.1: ElevenLabs kalitida ruxsat yetishmasa «kalit noto'g'ri» emas, qaysi ruxsat yoqilmaganini aniq aytadi."""
import asyncio
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from recruiter.phone.eleven import NEEDED, PERMISSIONS, ElevenClient, PhoneError

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
KEY = "sk_" + "a" * 40


def run(coro):
    return asyncio.run(coro)


def fake(off=(), named=True, bad_key=False):
    """ElevenLabs'ga o'xshash javoblar: `off` dagi ruxsatlar uchun 401 missing_permissions."""
    seen = []

    def perm_of(m, path):
        if path.startswith("/v1/text-to-speech"):
            return "text_to_speech"
        if path.startswith("/v2/voices"):
            return "voices_read"
        if path.startswith("/v1/convai"):
            return "convai_write" if m != "GET" else "convai_read"
        if path.startswith("/v1/user"):
            return "user_read"
        return "models_read"

    def handler(req):
        path, m = urlsplit(str(req.url)).path, req.method
        seen.append((m, path))
        if bad_key:
            return httpx.Response(401, json={"detail": {"status": "invalid_api_key", "message": "Invalid API key"}})
        p = perm_of(m, path)
        if p in off:
            msg = f"The API key you used is missing the permission {p} to execute this operation." if named \
                else "The API key you used is missing a required permission."
            return httpx.Response(401, json={"detail": {"status": "missing_permissions", "message": msg}})
        if path == "/v1/user/subscription":
            return httpx.Response(200, json={"tier": "creator", "status": "active", "character_count": 1,
                                             "character_limit": 100})
        if path == "/v2/voices":
            return httpx.Response(200, json={"voices": []})
        if path == "/v1/models":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={"detail": {"status": "not_found", "message": "not found"}})

    return httpx.MockTransport(handler), seen


def test_missing_permission_is_not_bad_key():
    t, _ = fake(off={"voices_read"})
    with pytest.raises(PhoneError) as e:
        run(ElevenClient(KEY, transport=t).voices("ali"))
    assert e.value.code == "no_permission" and e.value.detail == "Voices — Read"


def test_missing_permission_without_name_uses_path():
    t, _ = fake(off={"text_to_speech"}, named=False)
    with pytest.raises(PhoneError) as e:
        run(ElevenClient(KEY, transport=t).tts("v1", "salom"))
    assert e.value.code == "no_permission" and e.value.detail == "Text to Speech — Access"


def test_invalid_key_still_bad_key():
    t, _ = fake(bad_key=True)
    with pytest.raises(PhoneError) as e:
        run(ElevenClient(KEY, transport=t).voices())
    assert e.value.code == "bad_key"
    with pytest.raises(PhoneError) as e:
        run(ElevenClient(KEY, transport=t).check_permissions())
    assert e.value.code == "bad_key"


def test_check_lists_missing_permissions_and_creates_nothing():
    t, seen = fake(off={"voices_read", "convai_write"})
    account, missing = run(ElevenClient(KEY, transport=t).check_permissions())
    assert account["tier"] == "creator"
    assert missing == ["Voices — Read", "ElevenAgents — Write"]
    assert ("POST", "/v1/convai/agents/create") not in seen               # sinov hech narsa yaratmaydi
    assert {p for _, p in seen} >= {"/v1/user/subscription", "/v2/voices", "/v1/models"}


def test_check_all_permissions_on():
    t, _ = fake()
    account, missing = run(ElevenClient(KEY, transport=t).check_permissions())
    assert missing == [] and account["character_limit"] == 100


def test_check_without_user_permission_keeps_key():
    t, _ = fake(off={"user_read"})
    account, missing = run(ElevenClient(KEY, transport=t).check_permissions())
    assert account == {} and missing == ["User — Read"]


def test_needed_labels_known():
    assert set(NEEDED) <= set(PERMISSIONS)


def test_panel_shows_permission_names():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert 'code === "no_permission"' in js and "err.ph_no_permission_n" in js
    assert js.count("${phPermNote(D)}") == 2
    for k in ("err.ph_no_permission_n", "ph.perm_missing"):
        assert i18n.count(f'"{k}":') == 3, k
    assert len(re.findall(r'"ph\.perm_missing": "[^"]*\{p\}', i18n)) == 3
