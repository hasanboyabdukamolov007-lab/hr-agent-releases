"""3.5.0: odamga o'xshagan avatar o'rniga tanlanadigan va sozlanadigan 3D agent modellari (three.js, oflayn),
o'z .glb modelini yuklash, hamda panelda o'chirilgan AI kaliti haqiqatan o'chishi.

Ishga tushirish:  python -m pytest tests/test_v350.py -q
"""
from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from recruiter import looks
from recruiter.config import Persona
from tests.test_v320 import panel  # noqa: F401  (fixture)

STATIC = Path(__file__).resolve().parent.parent / "recruiter" / "web" / "static"
NODE = shutil.which("node")


def _glb(extra: bytes = b"") -> bytes:
    js = json.dumps({"asset": {"version": "2.0"}}).encode()
    js += b" " * (-len(js) % 4)
    chunk = struct.pack("<I4s", len(js), b"JSON") + js + extra
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunk)) + chunk


# ================================================================== ko'rinish tekshiruvi
def test_clean_look_clamps_and_rejects_junk():
    assert looks.clean(None) == {} and looks.clean({}) == {} and looks.clean("robot") == {}
    lk = looks.clean({"model": "odam", "style": "x", "extras": ["toj", "toj", "halo", "antenna", "quloqchin", "bomba"],
                      "body": "red", "accent": "#ABCDEF", "size": 900, "shine": -4, "eye": "40", "custom_v": "7"})
    assert lk["model"] == "yadro" and lk["style"] == "yaltiroq"
    assert lk["extras"] == ["toj", "halo", "antenna"]                      # takror yo'q, ko'pi bilan 3 ta
    assert lk["body"] == looks.COLORS["body"] and lk["accent"] == "#abcdef"
    assert lk["size"] == 100 and lk["shine"] == 0 and lk["eye"] == 40 and lk["custom_v"] == 7
    assert set(looks.SLIDERS) & set(looks.COLORS) == set()                # nur kuchi rangni bosmaydi
    cat = looks.catalog()
    assert len(cat["models"]) >= 8 and len(cat["styles"]) >= 7 and "custom" in cat["models"]


def test_check_glb():
    assert looks.check_glb(_glb()) is None
    assert looks.check_glb(b"PK\x03\x04" + b"0" * 40) == "bad_glb"
    bad = bytearray(_glb()); bad[8:12] = struct.pack("<I", 9999)
    assert looks.check_glb(bytes(bad)) == "bad_glb"                         # uzunlik mos emas
    assert looks.check_glb(b"glTF" + b"\0" * (looks.MAX_MODEL_BYTES + 1)) == "too_big"


def test_persona_keeps_look():
    p = Persona(name="Nova", look={"model": "robot", "extras": ["antenna"]})
    assert p.look["model"] == "robot" and p.look["extras"] == ["antenna"]
    assert Persona().look == {}


# ================================================================== API
def test_look_roundtrip_and_own_model(panel):  # noqa: F811
    client, app, ws = panel
    r = client.put(f"/api/agents/{ws}", json={"look": {"model": "mushuk", "style": "neon", "extras": ["toj"]}})
    assert r.status_code == 200, r.text
    card = next(a for a in r.json()["agents"] if a["workspace"] == ws)
    assert card["look"]["model"] == "mushuk" and card["look"]["style"] == "neon"
    assert "looks" in r.json() and r.json()["looks"]["max_extras"] == 3
    assert app.state.runtime.agents[ws].rec.cfg.company.persona.look["model"] == "mushuk"

    # o'z modeli hali yo'q — tanlab bo'lmaydi
    assert client.put(f"/api/agents/{ws}", json={"look": {"model": "custom"}}).json().get("detail") == "no_model"
    assert client.get(f"/api/agents/{ws}/model").status_code == 404
    bad = client.post(f"/api/agents/{ws}/model", content=b"not a model at all, sorry",
                      headers={"Content-Type": "model/gltf-binary"})
    assert bad.status_code == 400 and bad.json()["detail"] == "bad_glb"

    r = client.post(f"/api/agents/{ws}/model", content=_glb(), headers={"Content-Type": "model/gltf-binary"})
    assert r.status_code == 200, r.text
    look = next(a for a in r.json()["agents"] if a["workspace"] == ws)["look"]
    assert look["model"] == "custom" and look["custom_v"] > 0 and look["style"] == "neon"   # qolgani saqlanadi
    g = client.get(f"/api/agents/{ws}/model")
    assert g.status_code == 200 and g.content == _glb() and g.headers["content-type"].startswith("model/gltf-binary")

    r = client.delete(f"/api/agents/{ws}/model")
    look = next(a for a in r.json()["agents"] if a["workspace"] == ws)["look"]
    assert look["model"] == "yadro" and look["custom_v"] == 0
    assert client.get(f"/api/agents/{ws}/model").status_code == 404


def test_new_agent_cannot_start_custom(panel):  # noqa: F811
    client, app, ws = panel
    r = client.post("/api/agents", json={"name": "Nova", "role": "dizayner-yordamchisi", "look": {"model": "custom"}})
    assert r.status_code == 200, r.text
    new = r.json()["active"]
    assert next(a for a in r.json()["agents"] if a["workspace"] == new)["look"]["model"] == "yadro"


def test_removed_key_stays_removed_even_from_env(panel, monkeypatch):  # noqa: F811
    client, app, ws = panel
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "x" * 40 + "ZAAA")
    pv = lambda: next(p for p in client.get("/api/settings/providers").json()["providers"] if p["id"] == "anthropic")  # noqa: E731
    assert pv()["has_key"] and pv()["source"] == "env" and pv()["masked"].endswith("ZAAA")
    r = client.post("/api/settings/providers/anthropic", json={"api_key": ""})
    assert r.status_code == 200, r.text
    assert not pv()["has_key"]                                              # avval «o'chirildi» deb, qolib ketardi
    from recruiter.settings import read_provider_key
    assert read_provider_key("anthropic", ws) is None
    # yangi kalit kiritilsa — yana ishlaydi
    r = client.post("/api/settings/providers/anthropic", json={"api_key": "sk-ant-api03-" + "y" * 40 + "QQAA"})
    assert r.status_code == 200 and pv()["has_key"] and pv()["source"] == "agent" and pv()["masked"].endswith("QQAA")


def test_removed_key_from_shared_settings(panel):  # noqa: F811
    client, app, ws = panel
    from recruiter.settings import get_store, read_provider_key
    get_store().set("_global", "openai_api_key", "sk-umumiy-" + "z" * 30)
    assert read_provider_key("openai", ws)
    src = next(p for p in client.get("/api/settings/providers").json()["providers"] if p["id"] == "openai")["source"]
    assert src == "global"
    assert client.post("/api/settings/providers/openai", json={"api_key": ""}).status_code == 200
    assert read_provider_key("openai", ws) is None
    assert get_store().get("_global", "openai_api_key", inherit=False)        # boshqa agentlarniki tegilmaydi


# ================================================================== panel fayllari
def test_vendor_bundle_and_license():
    b = STATIC / "vendor" / "three-bundle.min.js"
    head = b.read_text(encoding="utf-8")[:300]
    assert b.stat().st_size > 300_000 and "three.js r" in head and "MIT" in head
    assert "MIT License" in (STATIC / "vendor" / "THREE-LICENSE.txt").read_text(encoding="utf-8")
    src = (STATIC / "avatar3d.js").read_text(encoding="utf-8")
    assert 'from "./vendor/three-bundle.min.js"' in src and "http" not in re.sub(r"//.*", "", src)   # oflayn


def test_panel_uses_3d_agent_not_human_avatar():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for gone in ("avatarSvg", "AvatarRig", "moodFace", "avHair", "avSkin"):
        assert gone not in js, gone
    for name in ("function loadA3D", "class LiveRig", "function lookEditor", "function hydrateAvatars", "MODAL_3D"):
        assert name in js, name
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".av3d" not in css and ".lk-card" in css and '.a3d[data-bg="yulduzlar"]' in css


def test_new_keys_in_all_languages():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8") + (STATIC / "avatar3d.js").read_text(encoding="utf-8")
    keys = {"a3d.tab_look", "a3d.drag", "a3d.custom_hint", "pv.src_env", "err.bad_glb", "err.key_not_removed"}
    cat = looks.catalog()
    for group, pre in (("models", "m_"), ("styles", "s_"), ("eyes", "e_"), ("mouths", "mo_"), ("extras", "x_"), ("backgrounds", "bg_")):
        keys |= {f"a3d.{pre}{x}" for x in cat[group]}
    keys |= {f"a3d.sl_{x}" for x in looks.SLIDERS}
    keys |= set(re.findall(r'"(a3d\.[a-z_]*[a-z])"', js))
    for k in sorted(keys):
        assert src.count(json.dumps(k) + ":") == 3, k


@pytest.mark.skipif(not NODE, reason="node yo'q")
def test_js_syntax_and_catalogs_match():
    for f in ("app.js", "i18n.js"):
        subprocess.run([NODE, "--check", str(STATIC / f)], check=True)
    probe = ("import * as A from %s;" % json.dumps((STATIC / "avatar3d.js").as_uri()) +
             "console.log(JSON.stringify({c: A.CATALOG, p: A.PRESETS.length, d: A.defaultLook(200)}));")
    out = subprocess.run([NODE, "--input-type=module", "-e", probe], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    d = json.loads(out.stdout)
    cat = looks.catalog()
    for g in ("styles", "eyes", "mouths", "extras", "backgrounds"):
        assert d["c"][g] == cat[g], g                                         # server va panel bir xil ro'yxat
    assert d["c"]["models"] == [m for m in cat["models"] if m != "custom"]
    assert d["c"]["sliders"] == looks.SLIDERS and d["p"] >= 10
    assert re.fullmatch(r"#[0-9a-f]{6}", d["d"]["glow"])                       # nur rangi son bilan almashmaydi


@pytest.mark.skipif(not NODE, reason="node yo'q")
def test_every_model_style_builds():
    js = """
import * as A from %s;
let n = 0;
for (const model of A.CATALOG.models) for (const style of A.CATALOG.styles) for (const eyes of A.CATALOG.eyes) {
  const av = new A.Avatar({...A.defaultLook(120), model, style, eyes, mouth: A.CATALOG.mouths[n %% 4],
    extras: A.CATALOG.extras.slice(n %% 4, n %% 4 + 3)}, {hue: 120, moods: {quvnoq: 60, jahldor: n %% 50}});
  for (const s of ["idle", "listen", "think", "speak"]) { av.setState(s); av.setLevel(0.6); av.update(0.05); }
  av.root.updateMatrixWorld(true);
  av.root.traverse((o) => { if (!o.matrixWorld.elements.every(Number.isFinite)) throw new Error(model + "/" + style); });
  av.dispose(); n++;
}
console.log(n);
""" % json.dumps((STATIC / "avatar3d.js").as_uri())
    out = subprocess.run([NODE, "--input-type=module", "-e", js], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-2000:]
    assert int(out.stdout.strip()) == 8 * 7 * 6
