"""3.8.2: jonli suhbatda «Tugma bilan» rejimi (bosib turib gapirish)."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
JS = (STATIC / "app.js").read_text(encoding="utf-8")
I18N = (STATIC / "i18n.js").read_text(encoding="utf-8")


def _fn(name):
    i = JS.index(f"function {name}(")
    return JS[i:JS.index("\nfunction ", i + 10)]


def test_ptt_hold_and_release():
    hold = _fn("liveHold")
    assert "LIVE.rec = true" in hold and 'liveSet("listen")' in hold      # bosilganda tinglaydi
    assert "liveSend()" in hold                                            # qo'yib yuborilganda yuboradi -> o'ylaydi
    assert "liveStopAudio()" in hold                                       # agent gapirayotgan bo'lsa to'xtaydi


def test_ptt_no_auto_listen():
    frame = _fn("liveFrame")
    i = frame.index("if (LIVE.ptt)")
    block = frame[i:frame.index("return;", i)]
    assert "LIVE.holding && LIVE.rec" in block                             # faqat bosib turilganda yoziladi
    assert frame.index("if (LIVE.ptt)") < frame.index("LIVE.voiceMs")        # ovozni avtomatik aniqlashdan oldin
    assert 'LIVE.ptt ? "hold"' in JS                                       # javobdan keyin tinglash yoqilmaydi
    assert "liveSet(LIVE.muted ? \"muted\" : \"listen\")" not in JS


def test_ptt_keys_and_mode_saved():
    assert 'localStorage.getItem("hr.live_key") || "0"' in JS               # standart tugma — 0
    assert '"hr.live_mode"' in JS
    assert "liveHold(true)" in JS and "liveHold(false)" in JS
    assert re.search(r'addEventListener\("keyup".*\n.*liveKeyIs\(e\)\).*liveHold\(false\)', JS)
    assert "pointerdown" in JS and "pointerup" in JS


def test_i18n_parity():
    keys = set(re.findall(r't\("(lv\.[a-z_]*[a-z])"', JS)) | {"lv.s_hold", "lv.s_listen", "lv.s_think", "lv.s_speak", "lv.s_muted"}
    for k in keys:
        assert I18N.count(f'"{k}":') == 3, k
