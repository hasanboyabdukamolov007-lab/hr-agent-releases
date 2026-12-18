"""3.3.0: yangi panel dizayni (bo'lim ranglari), bosh sahifadagi agentlar jamoasi, jonli ovozli suhbat va avatar.

Ishga tushirish:  python -m pytest tests/test_v330.py -q
"""
from __future__ import annotations

import json
import re
import subprocess
import shutil
from pathlib import Path

import pytest

from tests.test_panel_chat import _setup, _wav

STATIC = Path(__file__).resolve().parent.parent / "recruiter" / "web" / "static"


def test_live_flag_forces_voice_even_in_never_mode(monkeypatch):
    client, rec, seen = _setup(monkeypatch)
    rec.cfg.company.voice.owner = "never"              # API orqali o'zgartirsak, sozlama qayta yuklanib, soxta handle yo'qoladi
    d = client.post("/api/chat/voice", content=_wav(), headers={"Content-Type": "audio/wav"}).json()
    assert d["agent"]["audio"] is None                                   # oddiy ovozli xabar — sozlamaga bo'ysunadi
    d = client.post("/api/chat/voice?live=1", content=_wav(), headers={"Content-Type": "audio/wav"}).json()
    assert d["agent"]["audio"] and seen["spoken"][-1] == "3 ta yangi nomzod bor."   # jonli suhbat — har doim ovoz
    assert client.get(d["agent"]["audio"]).status_code == 200


def test_live_respects_pause(monkeypatch):
    client, rec, _seen = _setup(monkeypatch)
    assert client.post("/api/pause", json={"value": True}).status_code == 200
    r = client.post("/api/chat/voice?live=1", content=_wav(), headers={"Content-Type": "audio/wav"})
    assert r.status_code >= 400 or r.json()["agent"]["audio"] is None    # pauzada ovoz yaratilmaydi


def test_panel_has_live_avatar_and_grouped_nav():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for name in ("function liveOpen", "function liveClose", "class LiveRig", "function loadA3D",
                 "function teamStrip", "function bindTeam", "const NAV_GROUPS", "function navHtml"):
        assert name in js, name
    assert '"/api/chat/voice?live=1"' in js
    groups = re.search(r"const NAV_GROUPS = (\[.*?\]\]);", js, re.S).group(1)
    pages = set(re.findall(r'\["(\w+)", "\w+", "nav\.\w+"\]', js))
    in_groups = set(re.findall(r'"(\w+)"', groups)) - {"ish", "odam", "sozla", "yordam"}
    assert pages == in_groups, pages ^ in_groups                         # har bir sahifa biror guruhda
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    for sec in ("ish", "odam", "sozla", "yordam"):
        assert f':root[data-sec="{sec}"]' in css and f':root.dark[data-sec="{sec}"]' in css
    assert ".live{" in css and "@media (max-width:640px)" in css


def test_new_keys_in_all_languages():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    keys = ["navg.ish", "navg.odam", "navg.sozla", "navg.yordam", "tm.title", "tm.sub", "tm.chat", "tm.live",
            "lv.title", "lv.end", "lv.mute", "lv.hint", "lv.s_listen", "lv.s_think", "lv.s_speak", "lv.s_muted"]
    for k in keys:
        assert src.count(json.dumps(k) + ":") == 3, k


def test_mood_face_math_with_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node yo'q")
    # 3.5.0: kayfiyat endi 3D agentda (avatar3d.js moodTone) — tabassum, jahl va xafalik
    probe = ("import {moodTone as f} from %s;" % json.dumps((STATIC / "avatar3d.js").as_uri())
             + "console.log(JSON.stringify([f({quvnoq:100}),f({jahldor:100}),f({gamgin:100}),f({})]))")
    out = subprocess.run([node, "--input-type=module", "-e", probe], capture_output=True, text=True, check=True).stdout
    happy, angry, sad, plain = json.loads(out)
    assert happy["smile"] > plain["smile"] > sad["smile"]
    assert angry["anger"] > plain["anger"] == 0 and sad["sad"] > 0 == plain["sad"]
    assert all(-1 <= f["smile"] <= 1 for f in (happy, angry, sad, plain))
