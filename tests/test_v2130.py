"""2.13.0 (3.0 yo'lidagi 6-faza): «Qo'llanma» markazi — matn, ovoz va video yo'riqnomalar (uz / uz_cyrl / ru / en).
Ro'yxat to'liqligi, ovoz uchun matn tozalash, narx taxmini, kesh va versiyalar, video slaydlari va subtitr,
panel API (huquqlar, fayl nomi tekshiruvi), panel tarjimalari va «?» tugmalari.
Tarmoqqa chiqmaydi: ovoz o'rniga sukunat beriladi, hech qanday kredit sarflanmaydi.

Ishga tushirish:  python -m pytest tests/test_v2130.py -q
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_v260 import rec, run  # noqa: F401  (rec — fixture)

from recruiter.help import center, content, narrate

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"
CYR = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")


def silence(seconds: float = 0.4, rate: int = 24000) -> bytes:
    return b"\x00\x00" * int(rate * seconds)


@pytest.fixture()
def quiet(monkeypatch):
    """Ovoz manbai bor (Gemini) deb ko'rsatamiz, lekin haqiqiy TTS o'rniga sukunat qaytaramiz."""
    calls = []

    async def say(settings, db, text, lang, eng):
        calls.append((lang, text))
        return silence(), 24000
    monkeypatch.setattr(narrate, "engine", lambda settings, db: {"engine": "gemini", "voice": "Kore"})
    monkeypatch.setattr(narrate, "_say", say)
    return calls


# ------------------------------------------------------------------ ro'yxat
def test_every_guide_in_every_language():
    slugs = center.slugs()
    assert len(slugs) == len(set(slugs)) >= 30
    for must in ("ai-gemini", "ai-openai", "ai-custom", "ai-models", "telegram-account", "tgbot", "whatsapp",
                 "instagram", "messenger", "youtube", "email", "webchat", "tunnel", "elevenlabs", "phone-twilio",
                 "phone-zadarma", "phone-telnyx", "phone-webhook", "phone-legal", "roles", "skills",
                 "video-skill", "plugins", "connectors", "backup"):
        assert must in slugs, must
    groups = {g["id"] for g in center.groups("uz")}
    for lang in center.LANGS:
        items = center.list_guides(lang)
        assert [g["slug"] for g in items] == slugs
        for item in items:
            g = center.get(item["slug"], lang)
            assert g["group"] in groups and g["route"].startswith("#/")
            assert g["title"].strip() and g["summary"].strip() and g["checked"]
            assert len(g["steps"]) == item["steps"] >= 2, (lang, item["slug"])
            assert all(s.strip() for s in g["steps"])
            for link in g["links"]:
                assert link["url"].startswith("https://") and link["title"]
            text = " ".join([g["title"], g["summary"], g["note"], g["price"], *g["steps"]])
            if lang == "en":
                assert not CYR.search(text), (lang, item["slug"])
            if lang in ("uz_cyrl", "ru"):
                assert CYR.search(g["title"] + g["summary"]), (lang, item["slug"])
    assert center.get("yoq", "uz") is None


def test_cyrillic_keeps_names_and_links():
    g = center.get("ai-openai", "uz_cyrl")
    assert "OpenAI" in g["title"] and all(x["url"].startswith("https://") for x in g["links"])
    lat = center.get("ai-openai", "uz")
    assert [x["url"] for x in g["links"]] == [x["url"] for x in lat["links"]]


def test_guide_labels_match_panel():
    """Yo'riqnomadagi «tugma nomlari» panel tarjimalarida bor (eskirgan nomlar qolmasin)."""
    ru = json.dumps([center.get(s, "ru") for s in ("ai-openai", "ai-models", "roles", "skills")], ensure_ascii=False)
    for old in ("Модель для переписки", "Лимит одной задачи", "Составить проект", "без ограничения"):
        assert old not in ru
    en = json.dumps([center.get(s, "en") for s in ("ai-openai", "ai-models", "phone-twilio")], ensure_ascii=False)
    for old in ("Get key", "Choose model", "Per-task limit", "Connect number"):
        assert old not in en
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert '"nav.help": "Справка"' in i18n and "«Справка»" in center.words("ru")["done"]
    assert '"nav.help": "Guides"' in i18n and "“Guides”" in center.words("en")["done"]


# ------------------------------------------------------------------ ovoz uchun matn
def test_segments_are_speakable():
    for lang in center.LANGS:
        for slug in center.slugs():
            g = center.get(slug, lang)
            segs = narrate.segments(g, lang)
            assert len(segs) == len(g["steps"]) + 2, (lang, slug)      # kirish + qadamlar + yakun
            for s in segs:
                assert "://" not in s and "↗" not in s and "«" not in s and "  " not in s
    g = {"title": "T", "summary": "S", "note": "", "steps": ["Oching https://example.com/a?b=1 ↗ va «Saqlash» → OK",
                                                            r"Fayl C:\Users\Ali\HR-Agent\data ichida"]}
    segs = narrate.segments(g, "uz")
    assert segs[1] == "1-qadam. Oching va Saqlash, OK"
    assert segs[2].count(center.words("uz")["path"]) == 1 and "\\" not in segs[2]
    assert segs[-1] == narrate._speakable(center.words("uz")["done"], "uz") and "«" not in segs[-1]


def test_estimate_and_engine(rec):
    g = center.get("ai-anthropic", "uz")
    e = narrate.estimate(g, "uz", {"engine": "gemini", "voice": "Kore"})
    assert e["engine"] == "gemini" and e["segments"] == len(g["steps"]) + 2
    assert 20 < e["seconds"] < 400 and e["usd"] is not None and 0 < e["usd"] < 1
    e2 = narrate.estimate(g, "uz", {"engine": "eleven", "voice": "v"})
    assert e2["usd"] is None and e2["chars"] == e["chars"]
    eng = narrate.engine(rec.settings, rec.db)
    assert eng["engine"] in ("gemini", "")          # ElevenLabs kaliti yo'q
    with pytest.raises(narrate.NarrateError):
        narrate.folder(rec.settings, "de")


def test_build_cache_and_versions(rec, quiet):
    info = run(narrate.build(rec.settings, rec.db, "backup", "ru"))
    folder = narrate.folder(rec.settings, "ru")
    assert (folder / info["file"]).stat().st_size > 0 and info["engine"] == "gemini"
    assert len(info["segments"]) == len(center.get("backup", "ru")["steps"]) + 2
    assert all(c[0] == "ru" for c in quiet)
    n = len(quiet)
    again = run(narrate.build(rec.settings, rec.db, "backup", "ru"))       # keshdan, ovoz qayta yaratilmaydi
    assert again["file"] == info["file"] and len(quiet) == n
    c = narrate.cached(rec.settings, rec.db, "backup", "ru")
    assert c["current"] is True and c["file"] == info["file"]
    assert narrate.cached(rec.settings, rec.db, "backup", "en") is None
    assert narrate.cached(rec.settings, rec.db, "yoq", "ru") is None

    # Matn o'zgardi → eski fayl «eskirgan» bo'lib ko'rinadi, qayta yaratilganda o'chadi
    orig = center.get

    def changed(slug, lang):
        g = orig(slug, lang)
        if g and slug == "backup":
            g = g | {"summary": g["summary"] + " Yangi."}
        return g
    import recruiter.help.center as cmod
    cmod.get = changed
    try:
        stale = narrate.cached(rec.settings, rec.db, "backup", "ru")
        assert stale["current"] is False and stale["file"] == info["file"]
        new = run(narrate.build(rec.settings, rec.db, "backup", "ru"))
        assert new["file"] != info["file"] and not (folder / info["file"]).exists()
        assert {p.name for p in narrate._versions(folder, "backup")} == {new["file"], new["file"].replace(".ogg", ".json")}
    finally:
        cmod.get = orig
    # Boshqa yo'riqnoma fayllari tegilmaydi (nomi prefiks bo'lsa ham)
    (folder / "backup-extra-0123456789ab.json").write_text("{}", encoding="utf-8")
    assert all(p.name.startswith("backup-") and "extra" not in p.name for p in narrate._versions(folder, "backup"))


def test_build_refusals(rec, monkeypatch):
    monkeypatch.setattr(narrate, "engine", lambda s, d: {"engine": "", "voice": ""})
    with pytest.raises(narrate.NarrateError) as e:
        run(narrate.build(rec.settings, rec.db, "backup", "uz"))
    assert e.value.code == "no_voice"
    with pytest.raises(narrate.NarrateError) as e:
        run(narrate.build(rec.settings, rec.db, "yoq", "uz"))
    assert e.value.code == "not_found"
    monkeypatch.setattr(narrate, "engine", lambda s, d: {"engine": "gemini", "voice": "Kore"})
    import recruiter.llm_errors as le
    monkeypatch.setattr(le, "owner_paused", lambda db: True)
    with pytest.raises(narrate.NarrateError) as e:
        run(narrate.build(rec.settings, rec.db, "backup", "uz"))
    assert e.value.code == "ai_paused"
    monkeypatch.setattr(le, "owner_paused", lambda db: False)
    import recruiter.media as media
    monkeypatch.setattr(media, "over_budget", lambda s, d: True)
    with pytest.raises(narrate.NarrateError) as e:
        run(narrate.build(rec.settings, rec.db, "backup", "uz"))
    assert e.value.code == "over_budget"
    assert not narrate._versions(narrate.folder(rec.settings, "uz"), "backup")


def test_eleven_error_is_wrapped(rec, monkeypatch):
    from recruiter.phone.eleven import ElevenClient, PhoneError

    async def broken(self, *a, **k):
        raise PhoneError("quota", "")
    monkeypatch.setattr(ElevenClient, "tts", broken)
    import recruiter.phone.book as book
    monkeypatch.setattr(book.PhoneBook, "api_key", lambda self: "sk_x")
    with pytest.raises(narrate.NarrateError) as e:
        run(narrate._say(rec.settings, rec.db, "Salom", "uz", {"engine": "eleven", "voice": "v"}))
    assert e.value.code == "eleven_quota"


# ------------------------------------------------------------------ video
def test_srt_timing():
    from recruiter.help.video import srt
    s = srt([{"text": "Bir", "seconds": 2.5}, {"text": "Ikki", "seconds": 1.0}])
    assert s.startswith("1\n00:00:00,000 --> 00:00:02,100\nBir")
    assert "2\n00:00:02,500 --> 00:00:03,100\nIkki" in s


def test_slides_match_segments():
    video = pytest.importorskip("recruiter.help.video")
    pytest.importorskip("PIL")
    for lang in center.LANGS:
        g = center.get("ai-openai", lang)
        segs = narrate.segments(g, lang)
        try:
            imgs = video.slides(g, lang, segs)
        except video.VideoError as e:      # shrift topilmadi (CI)
            pytest.skip(e.code)
        assert len(imgs) == len(segs) and imgs[0].size == (1280, 720)


def test_video_build(rec, quiet):
    video = pytest.importorskip("recruiter.help.video")
    pytest.importorskip("PIL")
    from recruiter.media import ffmpeg_exe
    try:
        if not ffmpeg_exe():
            pytest.skip("ffmpeg yo'q")
    except Exception:  # noqa: BLE001
        pytest.skip("ffmpeg yo'q")
    try:
        info = run(video.build(rec.settings, rec.db, "tunnel", "uz_cyrl"))
    except video.VideoError as e:
        pytest.skip(e.code)
    out = narrate.folder(rec.settings, "uz_cyrl") / info["video"]
    assert out.suffix == ".mp4" and out.stat().st_size > 1000
    assert narrate.cached(rec.settings, rec.db, "tunnel", "uz_cyrl")["video"] == info["video"]
    probe = shutil.which("ffprobe")
    if probe:
        r = subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        assert sorted(r.stdout.split()) == ["audio", "subtitle", "video"]
    n = len(quiet)
    assert run(video.build(rec.settings, rec.db, "tunnel", "uz_cyrl"))["video"] == info["video"] and len(quiet) == n


# ------------------------------------------------------------------ panel API
@pytest.fixture()
def api():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    return client, app, ws


def test_api_list_and_get(api):
    client, app, ws = api
    d = client.get("/api/help?lang=ru").json()
    assert [g["slug"] for g in d["guides"]] == center.slugs()
    assert {g["id"] for g in d["groups"]} == set(content.GROUPS) and d["words"]["step"] == "Шаг {n}"
    assert client.get("/api/help?lang=de").json()["words"]["step"] == "{n}-qadam"       # noma'lum til → uz
    g = client.get("/api/help/ai-openai?lang=en").json()
    assert g["guide"]["slug"] == "ai-openai" and g["media"] is None and g["can_build"] is True
    for bad in ("yoq", "..%2Fx", "AI-openai"):
        assert client.get(f"/api/help/{bad}").status_code == 404


def test_api_build_and_media(api, quiet):
    client, app, ws = api
    r = client.post("/api/help/backup/audio?lang=en")
    assert r.status_code == 200, r.text
    m = r.json()["media"]
    assert m["audio"].startswith("/api/help-media/en/backup-") and m["current"] is True
    f = client.get(m["audio"])
    assert f.status_code == 200 and f.headers["content-type"] == "audio/ogg" and len(f.content) > 100
    g = client.get("/api/help/backup?lang=en").json()
    assert g["media"]["audio"] == m["audio"] and g["estimate"]["engine"] == "gemini"
    for bad in ("/api/help-media/en/..%2F..%2Fsettings.json", "/api/help-media/de/" + m["audio"].rsplit("/", 1)[1],
                "/api/help-media/en/backup-0123456789ab.ogg", "/api/help-media/en/backup.json"):
        assert client.get(bad).status_code == 404, bad
    ev = [e["detail"] for e in app.state.runtime.agents[ws].rec.db.events() if e["kind"] == "help_audio"]
    assert ev == ["en/backup"]


def test_api_errors_and_rights(api, monkeypatch):
    client, app, ws = api
    monkeypatch.setattr(narrate, "engine", lambda s, d: {"engine": "", "voice": ""})
    r = client.post("/api/help/backup/audio")
    assert r.status_code == 400 and r.json()["detail"] == "hl_no_voice"
    assert client.get("/api/help/backup").json()["estimate"] is None
    assert client.post("/api/help/yoq/video").status_code == 404
    assert client.post("/api/users", json={"name": "Xodim", "username": "xodim", "password": "parol123",
                                           "workspace": ws, "role": "hr"}).status_code == 200
    staff = TestClient(app, base_url="https://panel.test")
    staff.post("/api/auth/login", json={"username": "xodim", "password": "parol123"})
    anon = TestClient(app, base_url="https://panel.test")
    assert staff.get("/api/help").status_code == 200
    assert staff.get("/api/help/backup").json()["can_build"] is False
    for cl, code in ((staff, 403), (anon, 401)):
        assert cl.post("/api/help/backup/audio").status_code == code
        assert cl.post("/api/help/backup/video").status_code == code
    assert anon.get("/api/help").status_code == 401


# ------------------------------------------------------------------ panel: tarjimalar va «?» tugmalari
def _keys(block: str) -> set[str]:
    return set(re.findall(r'^"([a-z_]+\.[A-Za-z0-9_.]+)":', block, re.M))


def test_i18n_has_every_help_key():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    used = set(re.findall(r'\bt\("(hl\.[a-z_]+)"', js)) | {"nav.help"}
    assert '"nav.help"' in js
    used |= {"err.hl_" + c for c in ("not_found", "no_voice", "ai_paused", "over_budget", "tts_failed",
                                       "ffmpeg_failed", "no_pillow", "no_font", "bad_lang")}
    assert "hl.open_guide" in used and "nav.help" in used
    blocks = {name: i18n.split(f"const {name} = {{", 1)[1].split("\n};", 1)[0] for name in ("UZ", "RU", "EN")}
    for name, block in blocks.items():
        missing = used - _keys(block)
        assert not missing, (name, sorted(missing))


def test_guide_buttons_point_to_real_guides():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    slugs = set(center.slugs())
    fixed = re.findall(r'guideBtn\("([a-z0-9-]+)"\)', js)
    assert len(fixed) >= 10
    assert set(fixed) <= slugs, set(fixed) - slugs
    from recruiter.channels import guides as ch
    from recruiter.providers import PROVIDERS
    for pid in PROVIDERS:
        assert f"ai-{pid}" in slugs, pid
    for kind in ch.localized("uz")["channels"]:
        assert kind in slugs, kind
    ph = set(re.search(r"PH_GUIDE = new Set\(\[([^\]]*)\]\)", js).group(1).replace('"', "").replace(" ", "").split(","))
    assert {f"phone-{x}" for x in ph} <= slugs


def test_node_check_static():
    node = shutil.which("node")
    if not node:
        pytest.skip("node yo'q")
    for name in ("app.js", "i18n.js"):
        r = subprocess.run([node, "--check", str(STATIC / name)], capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stderr
