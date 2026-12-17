"""2.9.0 (3.0 yo'lidagi 3a-faza): skillar — SKILL.md yuklash, APIsiz shablonlar (chatda savol-javob va panel
formasi), hujjat yaratish, AI ilovalariga uzatish, plaginlar va maket faylini tekshirish.
Tarmoqqa chiqmaydi, AI soxta.

Ishga tushirish:  python -m pytest tests/test_v290.py -q
"""
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_v260 import rec, run  # noqa: F401  (rec — fixture)
from test_v280 import SALES, FakeLLM, chat_with, fake_sender, turn, with_roles

from recruiter.agent import role_system
from recruiter.skillpacks import (BUILTIN_ROLES, SkillError, files_from_folder, parse_skill_md, skills_block,
                                  unpack_zip)
from recruiter.skillpacks.handoff import MAX_URL_PROMPT, handoff, targets
from recruiter.skillpacks.imagecheck import ImageCheckError, Target, check_image
from recruiter.skillpacks.plugins import PluginError, export_plugin, import_plugin
from recruiter.skillpacks.runs import MAX_ERRORS, MENU
from recruiter.skillpacks.template import (LANGS, Invalid, tr, build_prompt,  # noqa: F401
                                           calc_offer_total, calc_print_size, load_template, parse_date,
                                           parse_size, parse_template, render, summary, validate, validate_all)
from recruiter.textutil import detect_lang, to_cyrillic

DESIGNER = "dizayner-yordamchisi"
SKILL_MD = "---\nname: Narx so'rovi\ndescription: Mijoz narx so'raganda tartib bilan javob beradi\n---\n" \
           "1. Avval mahsulot va miqdorni aniqla.\n2. Narxni FAQ'dan ol.\n"
BUILTIN = Path(__file__).resolve().parent.parent / "recruiter" / "skillpacks" / "builtin"


# ------------------------------------------------------------------ yordamchilar
def make_zip(files: dict[str, str | bytes], *, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def say(rec, chat_id: int, text: str):
    rec.role_chats.add_message(chat_id, "in", text)
    return run(rec.role_process(chat_id))


def no_ai(rec, monkeypatch):
    monkeypatch.setattr(rec.llm, "available", lambda: [])


def image(size, mode="RGB", fmt="PNG", dpi=None) -> bytes:
    buf = io.BytesIO()
    kw = {"dpi": dpi} if dpi else {}
    Image.new(mode, size, 0 if mode != "RGB" else (200, 30, 30)).save(buf, fmt, **kw)
    return buf.getvalue()


# ================================================================== 1. arxiv va SKILL.md
def test_parse_skill_md():
    meta, body = parse_skill_md(SKILL_MD)
    assert meta.name == "Narx so'rovi" and body.startswith("1. Avval")
    for bad in ("Sarlavhasiz matn", "---\nname: X\n---\nmatn", "---\n- ro'yxat\n---\n", "---\nname: [\n---\n"):
        with pytest.raises(SkillError):
            parse_skill_md(bad)


def test_unpack_zip_accepts_folder_root_and_cleans_files():
    up = unpack_zip(make_zip({"narx/SKILL.md": SKILL_MD, "narx/misol.md": "Misol", "narx/run.py": "print(1)",
                              "narx/logo.png": b"\x89PNG", "narx/tool.exe": b"MZ", "narx/.DS_Store": b"x",
                              "__MACOSX/narx/._SKILL.md": b"x"}))
    assert set(up.files) == {"SKILL.md", "misol.md", "run.py.txt", "logo.png"}
    assert up.renamed == ["run.py"] and up.skipped == ["tool.exe"]


@pytest.mark.parametrize("files,symlink,err", [
    ({"../SKILL.md": SKILL_MD}, None, "xavfli"),
    ({"/abs/SKILL.md": SKILL_MD}, None, "xavfli"),
    ({"SKILL.md": SKILL_MD}, "link.md", "simvolik"),
    ({"readme.md": "x"}, None, "SKILL.md yo'q"),
    ({"SKILL.md": SKILL_MD, "b/SKILL.md": SKILL_MD, "c/SKILL.md": SKILL_MD}, None, None),
    ({"a/b/SKILL.md": SKILL_MD}, None, "ildizida"),
    ({"a/SKILL.md": SKILL_MD, "b/SKILL.md": SKILL_MD}, None, "ildizida"),
])
def test_unpack_zip_rejects_unsafe_archives(files, symlink, err):
    data = make_zip(files, symlink=symlink)
    if err is None:      # ildizdagi bitta SKILL.md — qolganlari ichki papkada, ular chiqarib tashlanmaydi
        assert "SKILL.md" in unpack_zip(data).files
        return
    with pytest.raises(SkillError, match=err):
        unpack_zip(data)


def test_unpack_zip_size_and_format_limits():
    with pytest.raises(SkillError, match="katta"):
        unpack_zip(make_zip({"SKILL.md": SKILL_MD}), max_bytes=10)
    with pytest.raises(SkillError, match="zip"):
        unpack_zip(b"bu zip emas")


# ================================================================== 2. skillar kitobi
def test_builtin_skills_are_approved_enabled_and_wired(rec):
    book = rec.skillpacks
    allsk = book.all()
    assert set(BUILTIN_ROLES) <= set(allsk)
    for slug, roles in BUILTIN_ROLES.items():
        sk = allsk[slug]
        assert sk.source == "builtin" and sk.approved and sk.enabled and sk.roles == roles
        assert sk.mode == "template" and load_template(sk.path) is not None
    assert [s.slug for s in book.for_role(DESIGNER)] == ["grafik-dizayn-tz", "maket-olchami"]
    # tayyor skillni o'chirib, keyin «o'chirish» bilan asl holiga qaytarish
    book.set_enabled("maket-olchami", False)
    book.set_roles("maket-olchami", [SALES], set(rec.roles.all()))
    assert "maket-olchami" not in {s.slug for s in book.for_role(DESIGNER)}
    assert book.delete("maket-olchami") == "reset"
    sk = book.get("maket-olchami")
    assert sk.enabled and sk.roles == [DESIGNER]


def test_upload_is_unapproved_until_reviewed(rec):
    book = rec.skillpacks
    sk = book.install(unpack_zip(make_zip({"SKILL.md": SKILL_MD, "a.sh": "rm -rf /"})))
    assert sk.slug == "narx-sorovi" and not sk.approved and not sk.enabled and sk.mode == "api"
    assert sk.public()["scripts"] == ["a.sh.txt"]
    with pytest.raises(SkillError, match="tasdiqlang"):
        book.set_enabled(sk.slug, True)
    book.set_roles(sk.slug, [SALES, "yoq-rol"], set(rec.roles.all()))
    assert book.get(sk.slug).roles == [SALES]
    with_roles(rec, SALES)
    assert "Narx so'rovi" not in role_system(rec, rec.roles.get(SALES))       # tasdiqlanmagan — AI ko'rmaydi
    assert book.approve(sk.slug).enabled
    prompt = role_system(rec, rec.roles.get(SALES))
    assert "# Skillar" in prompt and "Narx so'rovi" in prompt and "Avval mahsulot" in prompt
    assert prompt.index("# Skillar") < prompt.index("# Qat'iy qoidalar")       # qat'iy qoidalar oxirida qoladi
    book.set_enabled(sk.slug, False)
    assert "Narx so'rovi" not in role_system(rec, rec.roles.get(SALES))
    # «*» — barcha rollar; ikkinchi yuklash yangi nom oladi; eksport — zip
    book.set_roles(sk.slug, ["*", SALES], set(rec.roles.all()))
    assert book.get(sk.slug).roles == ["*"] and book.get(sk.slug).applies_to("kotib")
    again = book.install(unpack_zip(make_zip({"SKILL.md": SKILL_MD})))
    assert again.slug == "narx-sorovi-2"
    with zipfile.ZipFile(io.BytesIO(book.export(sk.slug))) as zf:
        assert "narx-sorovi/SKILL.md" in zf.namelist()
    assert book.delete(sk.slug) == "deleted" and book.get(sk.slug) is None
    with pytest.raises(SkillError):
        book.install(unpack_zip(make_zip({"SKILL.md": SKILL_MD})), slug="maket-olchami", replace=True)


def test_broken_template_upload_is_rejected_and_leaves_nothing(rec):
    bad = make_zip({"SKILL.md": SKILL_MD, "template.yaml": "title: X\nquestions: []\n"})
    with pytest.raises(Exception):
        rec.skillpacks.install(unpack_zip(bad))
    assert "narx-sorovi" not in rec.skillpacks.all()
    assert not any(p.name.startswith(".") for p in rec.skillpacks.dir.glob("*"))


def test_skills_block_respects_limits():
    from recruiter.skillpacks import BODY_LIMIT, TOTAL_LIMIT, Skill
    big = [Skill(slug=f"s{i}", name=f"S{i}", description="d", body="x\n" * BODY_LIMIT, path=Path("."))
           for i in range(6)]
    block = skills_block(big)
    assert "qisqartirildi" in block and "sig'madi" in block and len(block) < TOTAL_LIMIT + 2000
    assert skills_block([]) == ""


def test_builtin_folder_passes_upload_checks():
    for d in BUILTIN.iterdir():
        if d.is_dir():
            up = files_from_folder(d)
            assert not up.renamed and not up.skipped and "template.yaml" in up.files


# ================================================================== 3. shablon dvigateli
@pytest.fixture()
def maket():
    return load_template(BUILTIN / "maket-olchami")


@pytest.fixture()
def offer():
    return load_template(BUILTIN / "tijorat-taklifi")


def test_all_builtin_templates_have_four_languages():
    for d in BUILTIN.iterdir():
        t = load_template(d)
        assert isinstance(t.title, dict) and {"uz", "ru", "en"} <= set(t.title), d.name
        for lang in LANGS:
            assert tr(t.title, lang), (d.name, lang)
            for q in t.questions:
                if isinstance(q.ask, dict):
                    assert {"uz", "ru", "en"} <= set(q.ask), (d.name, q.id)


def test_validate_answers(maket, offer):
    product = maket.questions[0]
    assert validate(product, "1") == "vizitka"
    assert validate(product, "Vizitka (90×50 mm)") == "vizitka"
    assert validate(product, "billbord") == "billbord"
    assert validate(product, "Визитка (90×50 мм)", "ru") == "vizitka"
    with pytest.raises(Invalid):
        validate(product, "99")
    size = maket.questions[1]
    assert validate(size, "300x200 sm") == "3000x2000"
    assert validate(size, "1200 х 800 мм") == "1200x800"
    with pytest.raises(Invalid):
        validate(size, "5x5 mm")                                                   # min 10 mm
    with pytest.raises(Invalid):
        validate(size, "katta")
    qty = next(q for q in offer.questions if q.id == "quantity")
    assert validate(qty, "1500") == 1500
    with pytest.raises(Invalid):
        validate(qty, "")                                                          # majburiy
    disc = next(q for q in offer.questions if q.id == "discount_pct")
    assert validate(disc, "-") == "" and validate(disc, "o'tkazish") == ""         # ixtiyoriy — o'tkazib yuboriladi


def test_validate_typed_questions():
    t = parse_template("""
title: Sinov
questions:
  - {id: tel, type: phone, ask: Telefon}
  - {id: sana, type: date, ask: Sana}
  - {id: pochta, type: email, ask: Pochta, required: false}
  - {id: rozi, type: yesno, ask: Rozimisiz}
  - {id: izoh, type: yesno, ask: Izoh, required: false}
""")
    tel, sana, pochta, rozi, izoh = t.questions
    assert validate(tel, "90 123 45 67").endswith("901234567")
    with pytest.raises(Invalid):
        validate(tel, "123")
    assert validate(sana, "2027-03-05") == "2027-03-05"
    assert validate(sana, "ertaga") == (parse_date("ertaga")).isoformat()
    with pytest.raises(Invalid):
        validate(sana, "qachondir")
    assert validate(pochta, "Ali@Mail.UZ") == "ali@mail.uz" and validate(pochta, "-") == ""
    assert validate(rozi, "ha") == "yes" and validate(rozi, "Нет", "ru") == "no" and validate(rozi, "-") == "no"
    assert validate(izoh, "-") == ""
    with pytest.raises(Invalid) as e:
        validate(rozi, "balki")
    assert e.value.text("uz") and e.value.text("ru") != e.value.text("uz")
    answers, errors = validate_all(t, {"tel": "901234567", "sana": "x", "rozi": "ha"})
    assert set(errors) == {"sana"} and answers["rozi"] == "yes"


def test_parse_helpers():
    assert parse_size("6x3 m") == (6000, 3000) and parse_size("90*50") == (90, 50) and parse_size("abc") is None


def test_template_rejects_bad_definitions():
    for bad in ("title: X\nquestions: []",
                "title: X\nquestions:\n  - {id: a, ask: A}\n  - {id: a, ask: B}",
                "title: X\nquestions:\n  - {id: a, ask: A, when: {b: c}}\n  - {id: b, ask: B}",
                "title: X\ncalc: yoq\nquestions:\n  - {id: a, ask: A}",
                "title: X\nquestions:\n  - {id: a, type: choice, ask: A}",
                "title: X\nquestions:\n  - {id: A-1, ask: A}"):
        with pytest.raises(Exception):
            parse_template(bad)


def test_print_size_calculator():
    c = calc_print_size({"product": "vizitka"})
    assert (c["width_mm"], c["height_mm"], c["dpi"], c["bleed_mm"], c["safe_mm"]) == ("90", "50", 300, "2", "3")
    assert (c["full_width_mm"], c["full_height_mm"]) == ("94", "54")
    assert (c["full_width_px"], c["full_height_px"]) == (1110, 638)
    big = calc_print_size({"product": "boshqa", "size": "3000x2000", "distance": "far"})
    assert big["dpi"] == 72 and big["width_px"] == 8504
    assert calc_print_size({}) == {}


def test_offer_calculator():
    c = calc_offer_total({"quantity": 100, "unit_price": 12000, "discount_pct": 10, "vat_pct": 12})
    assert c["subtotal"] == "1 200 000" and c["discount_sum"] == "120 000"
    assert c["vat_sum"] == "129 600" and c["total"] == "1 209 600"


def test_render_documents(maket, offer):
    name, data, _ = render(maket, {"product": "vizitka"}, "uz")
    assert name.startswith("maket-90x50mm") and name.endswith(".svg") and data.startswith(b"<svg")
    assert b"94" in data
    ans = {"client": "Nur MChJ", "item": "Vizitka", "quantity": 1000, "unit_price": 300}
    name, data, ctx = render(offer, ans, "ru", company="Nur Print")
    assert name.endswith(".docx") and data[:2] == b"PK"
    from docx import Document
    text = "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    tables = " ".join(c.text for tb in Document(io.BytesIO(data)).tables for r in tb.rows for c in r.cells)
    assert "Nur MChJ" in text + tables and "300 000" in text + tables
    s = summary(offer, ans, "uz")
    assert s.startswith("• ") and "• Miqdor: 1000\n" in s and "300 000" in s     # bo'sh birlik «—» qoldirmaydi
    p = build_prompt(maket, {"product": "vizitka"}, "en")
    assert "90×50 mm" in p and "1110×638 px" in p


def test_render_xlsx_and_cyrillic_filename():
    t = parse_template("""
title: {uz: Ro'yxat, ru: Список, en: List}
questions:
  - {id: nom, ask: {uz: Nomi, ru: Название, en: Name}}
document:
  format: xlsx
  filename: "royxat-{nom}"
  sections:
    - rows:
        - [{uz: Nomi, ru: Название, en: Name}, "{nom}"]
""")
    name, data, _ = render(t, {"nom": "Olma"}, "uz_cyrl")
    assert name.endswith(".xlsx") and "royxat" in name.lower() and data[:2] == b"PK"   # fayl nomi — lotin
    from openpyxl import load_workbook
    vals = [c.value for row in load_workbook(io.BytesIO(data)).active.iter_rows() for c in row]
    assert "Olma" in vals and "Номи" in vals      # javob o'zgarmaydi, yorliqlar — kirillda


# ================================================================== 4. chatda APIsiz shablon
@pytest.fixture()
def designer_chat(rec, monkeypatch):
    with_roles(rec, DESIGNER)
    sent = fake_sender(rec)
    no_ai(rec, monkeypatch)
    chat = chat_with(rec, DESIGNER, "Salom, maket kerak edi")
    return rec, chat["id"], sent


def test_template_menu_then_finish_creates_document(designer_chat):
    rec, cid, sent = designer_chat
    assert run(rec.role_process(cid)) is not None
    assert "1. " in sent[-1][1] and "2. Maket" in sent[-1][1]
    say(rec, cid, "2")
    assert "Qaysi mahsulot" in sent[-1][1] and "1/" in sent[-1][1]
    say(rec, cid, "1")                                       # vizitka — boshqa savol kerak emas
    runs = rec.skillpacks_runs.list()
    assert len(runs) == 1 and runs[0]["status"] == "done" and runs[0]["skill"] == "maket-olchami"
    path = rec.skillpacks_runs.output_path(runs[0])
    assert path and path.read_bytes().startswith(b"<svg")
    assert "90 × 50 mm" in sent[-1][1] and "Tayyor" in sent[-1][1]
    items = rec.role_chats.items(chat_id=cid)
    assert len(items) == 1 and items[0]["title"] == "Maket o'lchami"
    assert any("🧩" in n and "Maket o'lchami" in n for n in rec.notes)
    assert rec.role_chats.get(cid)["status"] == "handoff"    # AI yo'q — davomini xodim olib boradi
    assert rec.skillpacks_runs.open_for_chat(cid) is None


def test_template_back_and_conditional_questions(designer_chat):
    rec, cid, sent = designer_chat
    run(rec.role_process(cid))
    say(rec, cid, "maket")                                   # nom bo'yicha tanlash
    say(rec, cid, "boshqa")
    assert "eni×bo'yi" in sent[-1][1]
    say(rec, cid, "orqaga")
    assert "Qaysi mahsulot" in sent[-1][1]
    r = rec.skillpacks_runs.open_for_chat(cid)
    assert r["answers"] == {}
    say(rec, cid, "7")
    say(rec, cid, "abc")                                     # noto'g'ri o'lcham — qayta so'raydi
    assert "eni×bo'yi" in sent[-1][1] and rec.skillpacks_runs.open_for_chat(cid)["errors"] == 1
    say(rec, cid, "3x2 m")
    say(rec, cid, "3")
    done = rec.skillpacks_runs.list(status="done")[0]
    assert done["answers"] == {"product": "boshqa", "size": "3000x2000", "distance": "far"}


def test_template_cancel_hands_off(designer_chat):
    rec, cid, sent = designer_chat
    run(rec.role_process(cid))
    say(rec, cid, "1")
    say(rec, cid, "Bekor")
    assert "to'xtatdim" in sent[-1][1]
    assert rec.skillpacks_runs.open_for_chat(cid) is None
    assert rec.role_chats.get(cid)["status"] == "handoff"


def test_three_wrong_answers_hand_off(designer_chat):
    rec, cid, sent = designer_chat
    run(rec.role_process(cid))
    for _ in range(MAX_ERRORS):
        say(rec, cid, "bilmadim")
    assert "xodimga uzatdim" in sent[-1][1]
    menu = rec.db._q("SELECT status, errors FROM skill_runs WHERE skill=?", (MENU,))[0]
    assert menu["status"] == "cancelled" and menu["errors"] == MAX_ERRORS
    assert rec.role_chats.get(cid)["status"] == "handoff" and any("🙋" in n for n in rec.notes)


def test_russian_chat_gets_russian_questions(rec, monkeypatch):
    with_roles(rec, DESIGNER)
    sent = fake_sender(rec)
    no_ai(rec, monkeypatch)
    chat = chat_with(rec, DESIGNER, "Здравствуйте, нужен макет визитки")
    run(rec.role_process(chat["id"]))
    assert sent[-1][1].startswith("Чем могу помочь")
    say(rec, chat["id"], "2")
    assert "Для какого продукта" in sent[-1][1]


def test_single_template_starts_without_menu(rec, monkeypatch):
    with_roles(rec, DESIGNER)
    rec.skillpacks.set_enabled("grafik-dizayn-tz", False)
    sent = fake_sender(rec)
    no_ai(rec, monkeypatch)
    chat = chat_with(rec, DESIGNER)
    run(rec.role_process(chat["id"]))
    assert "Maket o'lchamini hisoblab beraman" in sent[-1][1]


def test_ai_available_skips_no_ai_templates(rec, monkeypatch):
    with_roles(rec, DESIGNER)
    sent = fake_sender(rec)
    monkeypatch.setattr(rec.llm, "available", lambda: ["gemini"])
    monkeypatch.setattr(rec.llm, "blocked", lambda: False)
    ai = FakeLLM(turn("AI javobi"))
    monkeypatch.setattr(rec.llm, "parse", ai)
    chat = chat_with(rec, DESIGNER)
    assert run(rec.role_process(chat["id"])) == "AI javobi"
    assert len(ai.calls) == 1 and rec.skillpacks_runs.open_for_chat(chat["id"]) is None
    assert "# Skillar" in ai.calls[0]["system"] and "Maket o'lchami kalkulyatori" in ai.calls[0]["system"]


def test_always_template_starts_even_with_ai(rec, monkeypatch):
    with_roles(rec, SALES)
    folder = Path(tempfile.mkdtemp()) / "x"
    folder.mkdir()
    (folder / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (folder / "template.yaml").write_text(
        "title: Buyurtma\nuse_in_chat: always\nintro: Bir savol beraman.\nquestions:\n  - {id: nima, ask: \"Nima kerak?\"}\n",
        encoding="utf-8")
    sk = rec.skillpacks.install(files_from_folder(folder))
    rec.skillpacks.approve(sk.slug)
    rec.skillpacks.set_roles(sk.slug, [SALES], set(rec.roles.all()))
    sent = fake_sender(rec)
    monkeypatch.setattr(rec.llm, "available", lambda: ["gemini"])
    monkeypatch.setattr(rec.llm, "blocked", lambda: False)
    monkeypatch.setattr(rec.llm, "parse", FakeLLM())                    # AI chaqirilsa — xato
    chat = chat_with(rec, SALES, "Salom")
    run(rec.role_process(chat["id"]))
    assert "Bir savol beraman" in sent[-1][1] and "Nima kerak" in sent[-1][1]
    say(rec, chat["id"], "Banner")
    assert rec.skillpacks_runs.list(status="done")[0]["answers"] == {"nima": "Banner"}
    assert rec.role_chats.get(chat["id"])["status"] == "open"           # AI bor — suhbat AI'da qoladi
    shutil.rmtree(folder.parent, ignore_errors=True)


def test_deleting_chat_removes_template_results(designer_chat):
    rec, cid, _ = designer_chat
    run(rec.role_process(cid))
    say(rec, cid, "2")
    say(rec, cid, "1")
    path = rec.skillpacks_runs.output_path(rec.skillpacks_runs.list()[0])
    rec.skillpacks_runs.delete_for_chat(cid)
    assert rec.skillpacks_runs.list() == [] and not path.exists()
    assert rec.db._q("SELECT COUNT(*) AS n FROM skill_runs")[0]["n"] == 0


# ================================================================== 5. AI ilovalariga uzatish
def test_handoff_urls():
    a = handoff("chatgpt", "Salom & xayr?")
    assert a["url"] == "https://chatgpt.com/?q=Salom%20%26%20xayr%3F" and not a["copy"]
    assert handoff("claude", "x")["url"].startswith("https://claude.ai/new?q=")
    g = handoff("gemini", "x")
    assert g["url"] == "https://gemini.google.com/app" and g["copy"]
    long = handoff("chatgpt", "a" * (MAX_URL_PROMPT + 1))
    assert long["url"] == "https://chatgpt.com/" and long["copy"]
    assert handoff("claude", "")["copy"] is False
    with pytest.raises(KeyError):
        handoff("boshqa", "x")
    assert {t["id"]: t["prefill"] for t in targets()} == {"chatgpt": True, "claude": True, "gemini": False}


# ================================================================== 6. plaginlar
def test_plugin_roundtrip(rec):
    with_roles(rec, SALES)
    sk = rec.skillpacks.install(unpack_zip(make_zip({"SKILL.md": SKILL_MD, "a.py": "x"})))
    rec.skillpacks.approve(sk.slug)
    rec.skillpacks.set_roles(sk.slug, [SALES], set(rec.roles.all()))
    data = export_plugin({"name": "Savdo to'plami"}, [SALES, "hr-rekruter"], [sk.slug, "maket-olchami"],
                         rec.roles, rec.skillpacks, app_version="2.9.0")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
    assert "plugin.yaml" in names and f"roles/{SALES}.yaml" in names and "roles/hr-rekruter.yaml" not in names
    assert f"skills/{sk.slug}/SKILL.md" in names and f"skills/{sk.slug}/a.py.txt" in names

    dry = import_plugin(data, rec.roles, rec.skillpacks, dry_run=True)
    assert not dry["applied"] and dry["plugin"]["name"] == "Savdo to'plami"
    role = dry["roles"][0]
    assert role["slug"] == SALES and role["renamed"] and role["as"] != SALES
    skills = {s["slug"]: s for s in dry["skills"]}
    assert skills[sk.slug]["renamed"] and skills[sk.slug]["roles"] == [role["as"]]
    assert skills["maket-olchami"]["template"] and skills["maket-olchami"]["as"] != "maket-olchami"
    assert rec.roles.get(role["as"]) is None                                    # sinovda hech narsa yozilmaydi

    res = import_plugin(data, rec.roles, rec.skillpacks, dry_run=False)
    assert res["applied"]
    new_role = rec.roles.get(res["roles"][0]["as"])
    assert new_role is not None and new_role.slug not in rec.roles.enabled_slugs()      # o'chiq holda
    new_sk = rec.skillpacks.get({s["slug"]: s for s in res["skills"]}[sk.slug]["as"])
    assert new_sk.source == "plugin" and not new_sk.approved and not new_sk.enabled
    assert new_sk.roles == [new_role.slug]


def test_plugin_errors(rec):
    with pytest.raises(PluginError):
        export_plugin({}, ["hr-rekruter"], [], rec.roles, rec.skillpacks)
    with pytest.raises(PluginError):
        import_plugin(b"zip emas", rec.roles, rec.skillpacks)
    with pytest.raises(PluginError):
        import_plugin(make_zip({"readme.md": "x"}), rec.roles, rec.skillpacks)
    hr = make_zip({"plugin.yaml": "name: X\nroles: [hr-rekruter]\n",
                   "roles/hr-rekruter.yaml": "slug: hr-rekruter\nname: HR\ngoal: x\nhr: true\n",
                   "skills/ab/SKILL.md": SKILL_MD})
    res = import_plugin(hr, rec.roles, rec.skillpacks)
    assert res["roles"] == [] and any("hr" in w.lower() for w in res["warnings"])
    bad = make_zip({"plugin.yaml": "name: X\n", "skills/a/../../x/SKILL.md": SKILL_MD})
    with pytest.raises((PluginError, SkillError)):
        import_plugin(bad, rec.roles, rec.skillpacks)


# ================================================================== 7. maket faylini tekshirish
VIZITKA = Target(width_mm=90, height_mm=50, bleed_mm=2)


def test_image_check_print_ok():
    r = check_image(image((1110, 638), "CMYK", "JPEG", dpi=(300, 300)), VIZITKA)
    assert r["level"] == "ok" and r["effective_dpi"] == 300 and r["need_px"] == [1110, 638], r["issues"]


def test_image_check_print_problems():
    codes = lambda r: {i["code"]: i["level"] for i in r["issues"]}  # noqa: E731
    low = check_image(image((555, 319)), VIZITKA)
    assert codes(low)["dpi_low"] == "fail" and codes(low)["not_cmyk"] == "warn" and low["level"] == "fail"
    warn = check_image(image((1000, 575), "CMYK", "JPEG"), VIZITKA)
    assert codes(warn) == {"dpi_low": "warn"} and warn["level"] == "warn"
    assert "ratio" in codes(check_image(image((1000, 1000)), VIZITKA))
    rot = check_image(image((638, 1110), "CMYK", "JPEG"), VIZITKA)
    assert codes(rot) == {"rotated": "warn"}
    meta = check_image(image((1110, 638), "CMYK", "JPEG", dpi=(72, 72)), VIZITKA)
    assert codes(meta) == {"dpi_meta": "warn"}
    alpha = check_image(image((1110, 638), "RGBA"), VIZITKA)
    assert {"alpha_print", "not_cmyk"} <= set(codes(alpha))


def test_image_check_screen_and_errors():
    post = Target(width_px=1080, height_px=1080)
    assert check_image(image((1080, 1080)), post)["level"] == "ok"
    assert {i["code"] for i in check_image(image((500, 500)), post)["issues"]} == {"px_small"}
    assert {i["code"] for i in check_image(image((3000, 3000)), post)["issues"]} == {"px_big"}
    for data, target, code in ((b"salom", post, "not_image"), (image((10, 10)), Target(), "no_target")):
        with pytest.raises(ImageCheckError, match=code):
            check_image(data, target)


# ================================================================== 8. panel API
@pytest.fixture()
def api(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    r = app.state.runtime.agents[ws].rec

    async def note(text, files=None):
        pass
    monkeypatch.setattr(r, "notify", note)
    return client, r, app, ws


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_api_skills_flow(api):
    client, r, _, _ = api
    d = client.get("/api/skillpacks").json()
    slugs = [s["slug"] for s in d["skills"]]
    assert set(BUILTIN_ROLES) <= set(slugs) and d["plugin_ext"] == ".hrplugin"
    assert {t["id"] for t in d["handoff"]} == {"chatgpt", "claude", "gemini"} and d["roles"]
    one = client.get("/api/skillpacks/maket-olchami").json()
    assert one["form"]["questions"][0]["id"] == "product" and one["form"]["questions"][1]["when"] == {"product": "boshqa"}
    assert client.get("/api/skillpacks/yoq").status_code == 404
    en = client.get("/api/skillpacks/maket-olchami?lang=en").json()["form"]       # ekrandagi til ustun
    assert en["questions"][0]["ask"] == "Which product is it for?" and en["title"] == "Artwork size"
    assert client.get("/api/skillpacks/maket-olchami?lang=xx").json()["form"]["title"] == "Maket o'lchami"

    up = client.post("/api/skillpacks", json={"name": "narx.zip", "data_b64": b64(make_zip(
        {"narx/SKILL.md": SKILL_MD, "narx/x.py": "1", "narx/y.exe": "2"}))}).json()
    assert up["ok"] and up["renamed"] == ["x.py"] and up["skipped"] == ["y.exe"]
    slug = up["skill"]["slug"]
    assert not up["skill"]["approved"] and up["skill"]["template"] is None
    assert client.post("/api/skillpacks", json={"data_b64": b64(b"buzuq")}).status_code == 400
    assert client.post(f"/api/skillpacks/{slug}/enabled", json={"enabled": True}).json() == {"detail": "not_approved"}
    assert client.post(f"/api/skillpacks/{slug}/approve").json() == {"ok": True}
    assert r.skillpacks.get(slug).enabled
    assert client.post(f"/api/skillpacks/{slug}/roles", json={"roles": [SALES, "yoq"]}).json()["roles"] == [SALES]
    exp = client.get(f"/api/skillpacks/{slug}/export")
    assert exp.status_code == 200 and exp.headers["content-type"] == "application/zip"
    assert client.delete(f"/api/skillpacks/{slug}").json() == {"ok": True, "result": "deleted"}
    assert client.delete("/api/skillpacks/maket-olchami").json()["result"] == "reset"


def test_api_template_run_download_handoff(api):
    client, r, _, _ = api
    bad = client.post("/api/skill-runs", json={"skill": "maket-olchami", "answers": {"product": "boshqa",
                                                                                     "size": "x"}}).json()
    assert bad["ok"] is False and set(bad["errors"]) == {"size", "distance"}
    ok = client.post("/api/skill-runs", json={"skill": "maket-olchami", "lang": "ru",
                                              "answers": {"product": "1", "size": "ignored"}}).json()
    assert ok["ok"] and ok["run"]["status"] == "done" and ok["run"]["has_file"]
    rid = ok["run"]["id"]
    assert "90 × 50" in ok["run"]["summary"]
    assert r.skillpacks_runs.get(rid)["answers"] == {"product": "vizitka"}          # keraksiz javob saqlanmaydi
    dl = client.get(f"/api/skill-runs/{rid}/download")
    assert dl.status_code == 200 and dl.content.startswith(b"<svg")
    h = client.post(f"/api/skill-runs/{rid}/handoff", json={"target": "chatgpt"}).json()
    assert h["url"].startswith("https://chatgpt.com/?q=") and "90" in h["prompt"]
    assert client.post(f"/api/skill-runs/{rid}/handoff", json={"target": "x"}).json() == {"detail": "bad_target"}
    assert [x["id"] for x in client.get("/api/skill-runs").json()["runs"]] == [rid]
    assert client.delete(f"/api/skill-runs/{rid}").json() == {"ok": True}
    assert client.get(f"/api/skill-runs/{rid}/download").status_code == 404
    # tasdiqlanmagan va shablonsiz skillar
    sk = r.skillpacks.install(unpack_zip(make_zip({"SKILL.md": SKILL_MD})))
    assert client.post("/api/skill-runs", json={"skill": sk.slug}).json() == {"detail": "not_approved"}
    r.skillpacks.approve(sk.slug)
    assert client.post("/api/skill-runs", json={"skill": sk.slug}).json() == {"detail": "no_template"}


def test_api_plugins_and_image_check(api):
    client, r, _, _ = api
    assert client.post("/api/plugins/export", json={"name": "Bo'sh"}).json() == {"detail": "plugin_empty"}
    pl = client.post("/api/plugins/export", json={"name": "Dizayn to'plami", "roles": [DESIGNER],
                                                  "skills": ["maket-olchami"]})
    assert pl.status_code == 200 and "dizayn-toplami.hrplugin" in pl.headers["content-disposition"]
    dry = client.post("/api/plugins/import", json={"data_b64": b64(pl.content)}).json()
    assert dry["applied"] is False and dry["roles"][0]["renamed"]
    res = client.post("/api/plugins/import", json={"data_b64": b64(pl.content), "apply": True}).json()
    assert res["applied"] and r.roles.get(res["roles"][0]["as"]) is not None
    assert client.post("/api/plugins/import", json={"data_b64": b64(b"x")}).status_code == 400

    img = client.post("/api/skill-tools/image-check", json={"data_b64": b64(image((555, 319))), "width_mm": 90,
                                                            "height_mm": 50, "bleed_mm": 2}).json()
    assert img["level"] == "fail" and img["effective_dpi"] == 150
    assert client.post("/api/skill-tools/image-check", json={"data_b64": b64(b"x"), "width_px": 10,
                                                             "height_px": 10}).json() == {"detail": "img_not_image"}
    assert client.post("/api/skill-tools/image-check",
                       json={"data_b64": b64(image((10, 10)))}).json() == {"detail": "img_no_target"}


def test_api_admin_only_steps(api):
    client, r, app, ws = api
    assert client.post("/api/users", json={"name": "Xodim", "username": "xodim", "password": "parol123",
                                           "workspace": ws, "role": "hr"}).status_code == 200
    staff = TestClient(app)
    assert staff.post("/api/auth/login", json={"username": "xodim", "password": "parol123"}).status_code == 200
    up = staff.post("/api/skillpacks", json={"data_b64": b64(make_zip({"SKILL.md": SKILL_MD}))}).json()
    slug = up["skill"]["slug"]                                                     # yuklash — mumkin
    assert staff.post(f"/api/skillpacks/{slug}/approve").status_code == 403         # tasdiqlash — faqat admin
    assert staff.delete(f"/api/skillpacks/{slug}").status_code == 403
    pl = client.post("/api/plugins/export", json={"name": "P", "skills": ["maket-olchami"]}).content
    assert staff.post("/api/plugins/import", json={"data_b64": b64(pl)}).status_code == 200      # sinov — mumkin
    assert staff.post("/api/plugins/import", json={"data_b64": b64(pl), "apply": True}).status_code == 403
    assert not r.skillpacks.get(slug).approved


def test_skill_api_requires_login():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    anon = TestClient(create_app())
    for path in ("/api/skillpacks", "/api/skillpacks/maket-olchami", "/api/skill-runs"):
        assert anon.get(path).status_code == 401
    for path, body in (("/api/skillpacks", {"data_b64": ""}), ("/api/skill-runs", {"skill": "x"}),
                       ("/api/plugins/import", {"data_b64": ""}), ("/api/skill-tools/image-check", {"data_b64": ""}),
                       ("/api/plugins/export", {"name": "x"})):
        assert anon.post(path, json=body).status_code == 401


# ================================================================== 9. til yordamchilari
SAMPLES = ["Salom, qalaysiz?", "O'zbekiston", "Ma'lumot", "shahar", "chiroyli", "yozuv", "G'ayrat", "Ertaga soat 10 da",
           "Toshkent shahri, Yunusobod", "Maket o'lchami", "Hujjatni yuboring", "Sentyabr", "Yoqubjon", "aksiya"]


def test_detect_lang():
    assert detect_lang("Здравствуйте, нужен макет") == "ru"
    assert detect_lang("Assalomu alaykum, maket kerak") == "uz"
    assert detect_lang("Ассалому алайкум, макет керак") == "uz_cyrl"
    assert detect_lang("Hello, I need a business card") == "en"
    assert detect_lang("", default="uz") == "uz"


@pytest.mark.skipif(shutil.which("node") is None, reason="node o'rnatilmagan")
def test_to_cyrillic_matches_panel_js():
    js = Path(__file__).resolve().parent.parent / "recruiter" / "web" / "static" / "i18n.js"
    script = ("const {toCyrillic} = require(process.argv[1]);"
              "process.stdout.write(JSON.stringify(JSON.parse(process.argv[2]).map(toCyrillic)));")
    out = subprocess.run(["node", "-e", script, str(js), json.dumps(SAMPLES)], capture_output=True, text=True,
                         encoding="utf-8", timeout=30, check=True).stdout  # Windows: cp1252 emas
    assert json.loads(out) == [to_cyrillic(s) for s in SAMPLES]
