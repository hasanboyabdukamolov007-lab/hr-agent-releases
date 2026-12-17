"""2.10.0 (3.0 yo'lidagi 3b-faza): videodan skill — kadrlar, AI qoralamasi, SKILL.md/template.yaml yig'ish,
fon ishlari va panel API; SKILL.md/template.yaml tahriri (tahrirdan keyin qayta tasdiq).
AI so'rovi soxta: tarmoqqa chiqmaydi. Kichik sinov videosi ffmpeg (imageio-ffmpeg) bilan shu yerda yasaladi.

Ishga tushirish:  python -m pytest tests/test_v2100_video.py -q
"""
from __future__ import annotations

import subprocess

import pytest
from test_v260 import rec, run  # noqa: F401  (rec — fixture)
from test_v280 import FakeLLM
from test_v2100 import api  # noqa: F401  (api — fixture)

from recruiter.llm import AIPausedError, _task_spent
from recruiter.media import ffmpeg_exe
from recruiter.skillpacks import SkillError
from recruiter.skillpacks import video as v
from recruiter.skillpacks.template import parse_template
from recruiter.skillpacks.video import DraftQuestion, SkillDraft, VideoError, VideoJobs


def make_video(path, seconds=3, audio=True, video=True):
    args = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y"]
    if video:
        args += ["-f", "lavfi", "-i", f"testsrc=duration={seconds}:size=320x240:rate=10"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    args += (["-c:v", "mpeg4"] if video else []) + (["-c:a", "aac"] if audio else []) + ["-shortest", str(path)]
    subprocess.run(args, check=True, capture_output=True, timeout=60)
    return path


def draft(**kw) -> SkillDraft:
    base = dict(
        name="Banner buyurtmasini qabul qilish",
        description="Mijozdan banner buyurtmasi uchun o'lcham, material va muddatni yig'ish.",
        summary="Menejer mijoz bilan gaplashib, banner o'lchami va materialini yozib oladi.",
        steps=["O'lchamni so'rash", "Materialni tanlash", "Muddatni kelishish"],
        rules=["Narxni o'zingdan aytma"],
        questions=[
            DraftQuestion(id="Mijoz ismi", ask="Mijozning ismi?"),
            DraftQuestion(id="width", ask="Eni (sm)?", type="number"),
            DraftQuestion(id="material", ask="Material?", type="choice", options=["Banner", "Setka", "Banner"]),
            DraftQuestion(id="material", ask="Izoh", type="long", required=False),
            DraftQuestion(id="1rang", ask="Rang bitta?", type="choice", options=["Ha"]),
        ],
        audience="manager", record="order", document_title="Banner buyurtmasi",
        uncertain=["Muddat aniq eshitilmadi"],
    )
    base.update(kw)
    return SkillDraft(**base)


# ================================================================== 1. ffmpeg
def test_probe_frames_and_limits(tmp_path):
    p = make_video(tmp_path / "a.mp4")
    sec = v.probe(p)
    assert 2.5 < sec < 3.5
    shots = v.frames(p, sec)
    assert len(shots) == 3 and all(jpg[:3] == b"\xff\xd8\xff" for _, jpg in shots)
    assert v.frame_times(600) == [round((i + 0.5) * 50, 2) for i in range(12)]
    with pytest.raises(VideoError):
        v.check_duration(v.MAX_SECONDS + 1)
    with pytest.raises(VideoError):
        v.check_duration(0.2)
    with pytest.raises(VideoError, match="video topilmadi"):
        v.probe(make_video(tmp_path / "ovoz.m4a", video=False))
    bad = tmp_path / "x.mp4"
    bad.write_bytes(b"bu video emas")
    with pytest.raises(VideoError):
        v.probe(bad)


# ================================================================== 2. fayllarni yig'ish
def test_build_files_skill_md_and_template():
    up, notes = v.build_files(draft(), filename="dars.mp4", seconds=125, notes=["Ovoz matni olinmadi"])
    md = up.files["SKILL.md"].decode()
    assert md.startswith("---\nname: Banner buyurtmasini qabul qilish\n")
    assert "## Qadamlar" in md and "1. O'lchamni so'rash" in md and "2:05" in md
    assert "Ovoz matni olinmadi" in md and "Muddat aniq eshitilmadi" in md      # tekshirish kerak bo'limi
    t = parse_template(up.files["template.yaml"].decode())
    ids = [q.id for q in t.questions]
    assert ids == ["mijoz_ismi", "width", "material", "material_2", "q5_1rang"]   # tozalangan, takrorlanmagan
    by = {q.id: q for q in t.questions}
    assert [o.label for o in by["material"].options] == ["Banner", "Setka"]       # takror variant olib tashlandi
    assert by["q5_1rang"].type == "text"                                          # bitta variantli choice → matn
    assert by["material_2"].required is False and t.use_in_chat == "never" and t.record == "order"
    assert t.document.format == "md" and any(s.heading == "Izoh" for s in t.document.sections)
    assert notes == ["Ovoz matni olinmadi"]


def test_build_files_without_questions_and_bad_yaml_chars():
    d = draft(questions=[], name="Nom: «qo'shtirnoq» va # belgi", description="a: b\nc")
    up, notes = v.build_files(d, filename="v.mp4", seconds=10, notes=[])
    assert set(up.files) == {"SKILL.md"}
    from recruiter.skillpacks import parse_skill_md
    meta, _ = parse_skill_md(up.files["SKILL.md"].decode())
    assert meta.name == "Nom: «qo'shtirnoq» va # belgi" and meta.description == "a: b c"


def test_messages_have_frames_and_transcript():
    msgs = v.build_messages([(1.0, b"\xff\xd8\xffjpg"), (61.0, b"\xff\xd8\xffjpg")], "Salom " * 10,
                            filename="d.mp4", seconds=90)
    blocks = msgs[0]["content"]
    assert sum(b["type"] == "image" for b in blocks) == 2
    assert any(b.get("text") == "Kadr 1:01:" for b in blocks)
    assert any("<transcript>" in b.get("text", "") for b in blocks)
    none = v.build_messages([(1.0, b"x")], None, filename="d.mp4", seconds=5)[0]["content"]
    assert any("Ovoz matni yo'q" in b.get("text", "") for b in none)


# ================================================================== 3. fon ishi
def test_job_installs_unapproved_draft(rec, tmp_path, monkeypatch):
    async def fake_stt(settings, path, db=None):
        return "Avval o'lchamni so'raymiz, keyin material."
    monkeypatch.setattr("recruiter.media.transcribe", fake_stt)

    async def parse(**kw):
        _task_spent.get()[0] += 0.0123
        return draft()
    monkeypatch.setattr(rec.llm, "parse", parse)
    jobs: VideoJobs = rec.video_jobs
    job_id = jobs.create("dars.mp4", "uz")
    path = jobs.path_for(job_id, "dars.mp4")
    make_video(path)
    run(jobs.run(job_id, path, rec=rec))
    job = jobs.get(job_id)
    assert job["status"] == "done" and job["stage"] == "done" and job["cost_usd"] == 0.0123
    assert 2.5 < job["seconds"] < 3.5 and not path.exists()                       # video o'chirildi
    assert job["notes"] == "uncertain:1"           # ovoz bor, shablon tuzildi; panel kodni tarjima qiladi
    sk = rec.skillpacks.get(job["slug"])
    assert sk.source == "video" and not sk.approved and not sk.enabled
    assert sk.template_path() is not None
    with pytest.raises(SkillError):
        rec.skillpacks.set_enabled(sk.slug, True)                                 # tasdiqsiz ishlamaydi


def test_job_failures_are_recorded_and_video_removed(rec, monkeypatch):
    async def no_stt(settings, path, db=None):
        return None
    monkeypatch.setattr("recruiter.media.transcribe", no_stt)
    jobs = rec.video_jobs
    monkeypatch.setattr(rec.llm, "parse", FakeLLM(AIPausedError()))
    j1 = jobs.create("a.mp4", "uz")
    p1 = make_video(jobs.path_for(j1, "a.mp4"))
    run(jobs.run(j1, p1, rec=rec))
    assert jobs.get(j1)["status"] == "failed" and jobs.get(j1)["error"] == "ai_paused" and not p1.exists()
    j2 = jobs.create("b.mp4", "uz")
    p2 = jobs.path_for(j2, "b.mp4")
    p2.write_bytes(b"buzuq")
    run(jobs.run(j2, p2, rec=rec))
    assert jobs.get(j2)["status"] == "failed" and jobs.get(j2)["error"] and not p2.exists()
    assert rec.skillpacks.all().keys() == {s for s, k in rec.skillpacks.all().items() if k.source == "builtin"}


def test_restart_marks_unfinished_jobs_failed(rec):
    jobs = rec.video_jobs
    j = jobs.create("a.mp4", "uz")
    jobs.update(j, status="working", stage="ai")
    assert jobs.busy()
    VideoJobs(rec.db, rec.settings.workspace_dir)
    assert jobs.get(j)["status"] == "failed" and jobs.get(j)["error"] == "restart" and not jobs.busy()


# ================================================================== 4. tahrirlash
def test_update_files_requires_new_approval(rec):
    up, _ = v.build_files(draft(), filename="v.mp4", seconds=30, notes=[])
    sk = rec.skillpacks.install(up, source="video")
    rec.skillpacks.approve(sk.slug)
    assert rec.skillpacks.get(sk.slug).enabled
    f = rec.skillpacks.files(sk.slug)
    assert f["editable"] and "template.yaml" not in f["skill_md"] and f["template_yaml"].startswith("title:")
    new_md = f["skill_md"].replace("Narxni o'zingdan aytma", "Narxni faqat rahbar aytadi")
    sk2 = rec.skillpacks.update_files(sk.slug, new_md, f["template_yaml"])
    assert sk2.slug == sk.slug and not sk2.approved and not sk2.enabled and "faqat rahbar" in sk2.body
    with pytest.raises(SkillError):                                               # buzuq shablon — o'zgarmaydi
        rec.skillpacks.update_files(sk.slug, new_md, "title: X\nquestions: []\n")
    assert rec.skillpacks.get(sk.slug).template_path() is not None
    sk3 = rec.skillpacks.update_files(sk.slug, new_md, "")                       # shablonni olib tashlash
    assert sk3.template_path() is None
    builtin = next(s for s, k in rec.skillpacks.all().items() if k.source == "builtin")
    assert not rec.skillpacks.files(builtin)["editable"]
    with pytest.raises(SkillError):
        rec.skillpacks.update_files(builtin, "---\nname: a\ndescription: b\n---\n", None)


# ================================================================== 5. panel API
def test_api_video_upload_and_files(api, tmp_path, monkeypatch):
    client, r, app, ws = api
    started = []
    monkeypatch.setattr(r.video_jobs, "start", lambda job_id, path, rec: started.append((job_id, path)))
    d = client.get("/api/skill-video").json()
    assert d["jobs"] == [] and d["max_mb"] == 200 and ".mp4" in d["ext"]
    data = make_video(tmp_path / "dars.mp4").read_bytes()
    up = lambda name="dars.mp4", body=data: client.post(f"/api/skill-video?name={name}", content=body,  # noqa: E731
                                                         headers={"Content-Type": "application/octet-stream"})
    monkeypatch.setattr(r.llm, "available", lambda: [])
    assert up().json()["detail"] == "no_ai"
    monkeypatch.setattr(r.llm, "available", lambda: ["gemini"])
    assert up("dars.exe").json()["detail"] == "video_type"
    assert up(body=b"emas").status_code == 400
    res = up().json()
    assert res["ok"] and res["job"]["status"] == "queued" and res["job"]["filename"] == "dars.mp4"
    job_id, path = started[0]
    assert path.read_bytes() == data
    assert up().json()["detail"] == "video_busy"
    r.video_jobs.update(job_id, status="failed", error="x")
    r.db.ai_paused = True
    assert up().json()["detail"] == "ai_paused"
    r.db.ai_paused = False
    assert not [p for p in r.video_jobs.tmp.iterdir() if p.name.startswith("upload-")]   # rad etilganlar o'chdi
    # tahrirlash
    upk, _ = v.build_files(draft(), filename="v.mp4", seconds=30, notes=[])
    sk = r.skillpacks.install(upk, source="video")
    f = client.get(f"/api/skillpacks/{sk.slug}/files").json()
    bad = client.put(f"/api/skillpacks/{sk.slug}/files", json={"skill_md": "nom yo'q", "template_yaml": None})
    assert bad.status_code == 400
    ok = client.put(f"/api/skillpacks/{sk.slug}/files", json={"skill_md": f["skill_md"], "template_yaml": None}).json()
    assert ok["ok"] and ok["skill"]["template"] is None and not ok["skill"]["approved"]


def test_video_error_codes_have_translations():
    """Video xatolari «kod: izoh» ko'rinishida — panel kodni har tilda tarjima qiladi."""
    import json
    import re
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    src = (root / "recruiter/skillpacks/video.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'VideoError\(f?"(video_[a-z_]+):', src))
    api_src = (root / "recruiter/web/skills_api.py").read_text(encoding="utf-8")
    codes |= set(re.findall(r'HTTPException\(\d+, "((?:video_|no_ai|ai_paused)[a-z_]*)"\)', api_src))
    assert {"video_none", "video_long", "video_busy", "no_ai", "ai_paused"} <= codes
    js = ("const m=require(process.argv[1]);const L=['uz','uz_cyrl','ru','en'];"
          "console.log(JSON.stringify(JSON.parse(process.argv[2]).filter(c=>L.some(l=>!m.I18N[l]['err.'+c]))))")
    out = subprocess.run(["node", "-e", js, str(root / "recruiter/web/static/i18n.js"), json.dumps(sorted(codes))],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == []
