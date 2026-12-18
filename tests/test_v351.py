"""3.5.1: jonli suhbat paytida panelning ovoz tugmasi (probel) ikkinchi yozuvni boshlamasligi."""
import re
import subprocess
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
JS = (STATIC / "app.js").read_text(encoding="utf-8")


def _block(start, end):
    i = JS.index(start)
    return JS[i:JS.index(end, i)]


def test_global_hotkeys_stop_while_live_is_open():
    body = _block('document.addEventListener("keydown", (e) => {\n  if (e.key === "Escape")', "function moveSel")
    live = body.index("if (LIVE.on)")
    # jonli suhbat tekshiruvi ovoz tugmasidan (pttDown) oldin turadi
    assert live < body.index("pttDown(e, true)") and live < body.index("pttDown(e, false)")
    assert '$("#lv-mute", LIVE.root)' in body[live:live + 900]


def test_panel_recording_refuses_during_live():
    assert re.search(r"async function recStart\(\) \{\r?\n  if \(CHAT\.busy \|\| CHAT\.rec \|\| LIVE\.on\) return;", JS)


def test_live_open_resets_push_to_talk_and_guards_space():
    body = _block("async function liveOpen()", "function liveSet(")
    assert "clearTimeout(PTT.timer)" in body and "key: null" in body
    assert 'root.addEventListener("keyup"' in body
    assert 'lv.hint_key' in _block("function liveHint()", "async function liveOpen()")   # 3.8.2: izoh liveHint'da


def test_hint_key_translated():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert src.count('"lv.hint_key"') == 3


def test_js_syntax():
    for f in ("app.js", "i18n.js"):
        subprocess.run(["node", "--check", str(STATIC / f)], check=True)
