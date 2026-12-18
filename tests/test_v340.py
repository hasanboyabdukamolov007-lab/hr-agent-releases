"""3.4.0: dizayner agent uchun «Kompyuter» konnektori (Photoshop, Illustrator, CorelDRAW, rahbar skriptlari)
va panel chatidan promptni ChatGPT/Claude'da ochish (prompt maydonga yozilgan, Enter — foydalanuvchida).

Ishga tushirish:  python -m pytest tests/test_v340.py -q
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from recruiter import claude_bridge, computer
from recruiter.computer import Computer, ComputerError, build_script, clean_spec, parse_color, parse_output
from recruiter.connectors import ConnectorError, is_write
from recruiter.skillpacks.handoff import MAX_URL_PROMPT
from tests.test_panel_chat import _setup
from tests.test_v260 import rec, run  # noqa: F401  (rec — fixture)

STATIC = Path(__file__).resolve().parent.parent / "recruiter" / "web" / "static"
NODE = shutil.which("node")
SPEC = {"app": "coreldraw", "title": 'Vizitka "Nur" </script>', "width_mm": 90, "height_mm": 50, "bleed_mm": 2,
        "background": "cmyk(0,100,100,0)", "export": ["pdf", "jpg"],
        "texts": [{"text": 'Alisher"); WScript.Quit(); ("\nDizayner', "x_mm": 5, "y_mm": 8, "size_pt": 12,
                   "color": "#FFFFFF"}]}


# ================================================================== 1. tekshiruv
def test_parse_color_and_spec_validation():
    assert parse_color("#ff8000") == {"rgb": [255, 128, 0]}
    assert parse_color("cmyk(0, 100, 100, 0)") == {"cmyk": [0, 100, 100, 0]}
    assert parse_color("") is None
    for bad in ("red", "cmyk(0,0,0,200)", "#12345"):
        with pytest.raises(ComputerError):
            parse_color(bad)
    s = clean_spec(SPEC)
    assert s["cmyk"] and s["dpi"] == 300 and s["export"] == ["pdf", "jpg"] and s["texts"][0]["font"] == "Arial"
    for patch in ({"app": "gimp"}, {"width_mm": 2}, {"bleed_mm": 30}, {"color_mode": "lab"}, {"export": ["exe"]},
                  {"title": " "}, {"texts": [{"text": "x", "font": "Arial; rm"}]}, {"texts": [{"text": "x" * 600}]},
                  {"app": "photoshop", "width_mm": 3000, "height_mm": 3000, "dpi": 600}):
        with pytest.raises(ComputerError):
            clean_spec({**SPEC, **patch})


def test_tool_kinds_need_approval():
    kinds = {t["name"]: is_write(t) for t in computer.TOOLS}
    assert kinds == {"list_apps": False, "design_create": True, "run_script": True, "open_file": True}


# ================================================================== 2. skript generatsiyasi
def test_user_text_cannot_break_out_of_script():
    script = build_script(clean_spec(SPEC), "C:/x/vizitka")
    head, rest = script.split("var P = ", 1)
    literal, body = rest.split(";\n", 1)
    assert json.loads(literal)["texts"][0]["text"] == SPEC["texts"][0]["text"]   # matn faqat JSON satri ichida
    assert "Alisher" not in head + body and "Nur" not in head + body
    assert parse_output("OK\tC:/a.pdf\nERR\tjpg: yo'q\nshovqin") == (["C:/a.pdf"], ["jpg: yo'q"])


class _Fake:
    """Node'da WSH va COM o'rnini bosadigan JS (skript sintaksisi va oqimini tekshirish uchun)."""
    COREL = r"""
var calls = []; var echo = [];
function obj(name) { return new Proxy(function () {}, {
  get: function (t, k) { if (k === "Fill" || k === "Outline" || k === "UniformColor" || k === "ActivePage" ||
                             k === "ActiveLayer" || k === "PDFSettings") return obj(name + "." + String(k));
                         return function () { calls.push(name + "." + String(k) + "(" + JSON.stringify([].slice.call(arguments)) + ")");
                                              return obj(String(k)); }; },
  set: function (t, k, v) { calls.push(name + "." + String(k) + "=" + JSON.stringify(v)); return true; } }); }
global.ActiveXObject = function (id) { calls.push("new " + id); return obj("app"); };
global.WScript = {Echo: function (s) { echo.push(String(s)); }};
"""


@pytest.mark.skipif(NODE is None, reason="node yo'q")
def test_corel_script_runs_with_fake_com(tmp_path):
    js = tmp_path / "s.js"
    js.write_text(_Fake.COREL + build_script(clean_spec(SPEC), "C:/d/vizitka") +
                  "\nconsole.log(JSON.stringify({calls: calls, echo: echo}));", encoding="utf-8")
    out = json.loads(subprocess.run([NODE, str(js)], capture_output=True, text=True, check=True).stdout)
    calls = "\n".join(out["calls"])
    assert "new CorelDRAW.Application" in calls and "Unit=3" in calls
    assert 'Alisher\\"); WScript.Quit(); (\\"\\rDizayner' in calls            # matn — oddiy satr sifatida
    assert "CMYKAssign([0,100,100,0])" in calls and "RGBAssign([255,255,255])" in calls
    assert "SaveAs([\"C:/d/vizitka.cdr\"])" in calls and "PublishToPDF([\"C:/d/vizitka.pdf\"])" in calls
    assert out["echo"][:2] == ["OK\tC:/d/vizitka.cdr", "OK\tC:/d/vizitka.pdf"]


@pytest.mark.skipif(NODE is None, reason="node yo'q")
@pytest.mark.parametrize("app", ["photoshop", "illustrator"])
def test_adobe_script_passes_valid_jsx(tmp_path, app):
    """WSH qobiq JSX'ni DoJavaScript'ga beradi; JSX + PARAMS sintaksisi to'g'ri va PARAMS asl qiymatni saqlaydi."""
    fake = r"""
var got = null; global.WScript = {Echo: function () {}};
global.ActiveXObject = function (id) { return {DoJavaScript: function (src) { got = {id: id, src: src}; return "OK"; }}; };
"""
    js = tmp_path / "s.js"
    js.write_text(fake + build_script(clean_spec({**SPEC, "app": app}), "C:/d/v") + r"""
new Function(got.src);                                     // sintaksis xatosi bo'lsa — istisno
var P = new Function(got.src.split("\n")[0] + " return PARAMS;")();
console.log(JSON.stringify({id: got.id, title: P.title, text: P.texts[0].text, out: P.out}));""", encoding="utf-8")
    out = json.loads(subprocess.run([NODE, str(js)], capture_output=True, text=True, check=True).stdout)
    assert out["id"] == computer.APPS[app]["progid"] and out["out"] == "C:/d/v"
    assert out["title"] == SPEC["title"] and out["text"] == SPEC["texts"][0]["text"]


# ================================================================== 3. asboblar
def _pc(tmp_path, *, apps=("coreldraw",), output="OK\t{base}.cdr\nOK\t{base}.pdf\nERR\tjpg: filtr yo'q"):
    seen = {"scripts": [], "opened": []}

    def runner(script):
        seen["scripts"].append(script)
        base = json.loads(script.split("var P = ", 1)[1].split(";\n", 1)[0])["out"] if "var P = " in script else "x"
        return output.format(base=base)

    pc = Computer(tmp_path, platform="win32", runner=runner, detector=lambda: {k: k in apps for k in computer.APPS},
                  opener=lambda p: seen["opened"].append(p))
    return pc, seen


def test_non_windows_only_lists(tmp_path):
    pc = Computer(tmp_path, platform="linux")
    assert not run(pc.call_tool("list_apps", {})).is_error
    r = run(pc.call_tool("design_create", SPEC))
    assert r.is_error and "Windows" in r.text


def test_design_create_saves_into_output_folder(tmp_path):
    pc, seen = _pc(tmp_path)
    r = run(pc.call_tool("design_create", SPEC))
    assert not r.is_error, r.text
    assert "vizitka-nur-script.cdr" in r.text and "vizitka-nur-script.pdf" in r.text and "jpg: filtr" in r.text
    assert "mijozga o'zi yuboradi" in r.text
    folders = list((tmp_path / "dizayn").iterdir())
    assert len(folders) == 1 and folders[0].name.endswith("vizitka-nur-script")
    r = run(pc.call_tool("design_create", {**SPEC, "app": "photoshop"}))
    assert r.is_error and "topilmadi" in r.text                       # dastur o'rnatilmagan
    pc2, _ = _pc(tmp_path, output="ERR\tCorelDRAW: litsenziya")
    r = run(pc2.call_tool("design_create", SPEC))
    assert r.is_error and "litsenziya" in r.text
    assert run(pc.call_tool("design_create", {**SPEC, "width_mm": "katta"})).is_error


def test_run_script_only_admin_scripts(tmp_path):
    pc, seen = _pc(tmp_path, output="OK\tbajarildi")
    assert run(pc.call_tool("run_script", {"script": "yoq.js"})).is_error
    assert run(pc.call_tool("run_script", {"script": "../x.js"})).is_error
    pc.scripts_dir.mkdir(parents=True)
    (pc.scripts_dir / "logo.js").write_text("out('OK', PARAMS.name);", encoding="utf-8")
    (pc.scripts_dir / "eslatma.txt").write_text("x", encoding="utf-8")
    assert "logo.js" in run(pc.call_tool("list_apps", {})).text and "eslatma" not in run(pc.call_tool("list_apps", {})).text
    r = run(pc.call_tool("run_script", {"script": "logo.js", "params": {"name": "Nur"}}))
    assert not r.is_error and 'var PARAMS = {"name": "Nur"};' in seen["scripts"][-1]
    assert "out('OK', PARAMS.name);" in seen["scripts"][-1]
    (pc.scripts_dir / "fon.jsx").write_text("app.activeDocument;", encoding="utf-8")
    assert run(pc.call_tool("run_script", {"script": "fon.jsx"})).is_error           # .jsx uchun app kerak
    assert not run(pc.call_tool("run_script", {"script": "fon.jsx", "app": "photoshop"})).is_error


def test_open_file_stays_in_output_folder(tmp_path):
    pc, seen = _pc(tmp_path)
    (pc.out_dir / "a").mkdir(parents=True)
    (pc.out_dir / "a" / "maket.pdf").write_bytes(b"%PDF")
    (pc.out_dir / "a" / "zarar.bat").write_text("x")
    (tmp_path / "maxfiy.txt").write_text("x")
    assert not run(pc.call_tool("open_file", {"path": "a/maket.pdf"})).is_error
    assert seen["opened"] == [(pc.out_dir / "a" / "maket.pdf").resolve()]
    for bad in ("../maxfiy.txt", str(tmp_path / "maxfiy.txt"), "a/zarar.bat", "a/yoq.pdf", ""):
        assert run(pc.call_tool("open_file", {"path": bad})).is_error, bad
    assert len(seen["opened"]) == 1


# ================================================================== 4. konnektorlar bilan
def test_computer_connector_end_to_end(rec, tmp_path):  # noqa: F811
    book = rec.connectors
    with pytest.raises(ConnectorError):           # begona shablon local:// ga ulana olmaydi
        book.create(name="X", url="local://computer", auth="none", template="custom")
    with pytest.raises(ConnectorError):
        book.create(name="X", url="https://example.com/mcp", auth="none", template="computer")
    pc, seen = _pc(tmp_path)
    book.computer_factory = lambda: pc
    c = book.create(name="", url="local://computer", auth="none", template="computer")
    assert c["name"].startswith("Kompyuter") and c["url"] == "local://computer"
    c = run(book.sync(c["id"]))
    assert {t["name"] for t in c["tools"]} == {"list_apps", "design_create", "run_script", "open_file"}
    slug = "dizayner-yordamchisi"
    book.set_rules(c["id"], {"list_apps": {"on": True, "roles": [slug]}, "design_create": {"on": True, "roles": [slug]}},
                   set(rec.roles.all()))
    tools = {t["name"]: t for t in book.tools_for_role(slug)}
    assert not tools["list_apps"]["approval"] and tools["design_create"]["approval"]
    assert run(book.request(tools["list_apps"]["key"], {}, role=slug, chat_id=None))["status"] == "done"
    res = run(book.request(tools["design_create"]["key"], SPEC, role=slug, chat_id=None))
    assert res["status"] == "pending" and seen["scripts"] == []         # tasdiqsiz hech narsa ishga tushmaydi
    done = run(book.approve(res["call_id"], "hr"))
    assert done["status"] == "done" and "vizitka-nur-script.cdr" in done["text"] and len(seen["scripts"]) == 1
    assert run(book.request(f"c{c['id']}.run_script", {"script": "x.js"}, role=slug, chat_id=None))["status"] == "denied"


def test_designer_role_mentions_computer(rec):  # noqa: F811
    role = rec.roles.all()["dizayner-yordamchisi"]
    assert any("design_create" in x for x in role.can)
    assert any("dizayner ko'rmasdan" in x for x in role.cannot)


# ================================================================== 5. prompt handoff
def test_panel_chat_prompt_opens_in_chatgpt_and_claude(monkeypatch):
    holder = {}

    def reply(_text):
        from recruiter.admin import AdminReply
        text = claude_bridge.tool_ask(holder["rec"].db, "Vakansiya e'loni", "Dizayner uchun e'lon yoz & qisqa bo'lsin?",
                                      holder["owner"])
        return AdminReply(text)

    client, rec, seen = _setup(monkeypatch, reply=reply)
    me = client.get("/api/me").json()["user"]
    holder.update(rec=rec, owner=f"panel:{me['id']}")
    d = client.post("/api/chat", json={"text": "ChatGPT uchun prompt yoz"}).json()
    ho = d["agent"]["handoff"]
    assert len(ho) == 1 and ho[0]["title"] == "Vakansiya e'loni"
    assert "Enter" in d["agent"]["text"] and "ChatGPT'da ochish" in d["agent"]["text"]
    assert client.get("/api/chat").json()["messages"][-1]["handoff"] == ho          # tarixda ham saqlanadi
    pid = ho[0]["id"]
    g = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "chatgpt"}).json()
    assert g["url"] == "https://chatgpt.com/?q=Dizayner%20uchun%20e%27lon%20yoz%20%26%20qisqa%20bo%27lsin%3F"
    assert not g["copy"] and g["prompt"].startswith("Dizayner")
    c = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "claude"}).json()
    assert c["url"].startswith("https://claude.ai/new?q=Dizayner%20uchun")
    gm = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "gemini"}).json()
    assert gm["copy"] and gm["url"] == "https://gemini.google.com/app"              # Gemini — nusxa + bo'sh oyna
    assert client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "x"}).status_code == 400
    other = claude_bridge.queue(rec.db).add("Boshqa", "maxfiy", "panel:999")
    assert client.post(f"/api/claude-prompts/{other['id']}/handoff", json={"target": "chatgpt"}).status_code == 404
    long = claude_bridge.queue(rec.db).add("Uzun", "a" * (MAX_URL_PROMPT + 5), holder["owner"])
    lg = client.post(f"/api/claude-prompts/{long['id']}/handoff", json={"target": "chatgpt"}).json()
    assert lg["copy"] and lg["url"] == "https://chatgpt.com/"                     # juda uzun — nusxalab ochadi


def test_plain_reply_has_no_handoff(monkeypatch):
    client, _rec, _seen = _setup(monkeypatch)
    d = client.post("/api/chat", json={"text": "holat?"}).json()
    assert d["agent"]["handoff"] == []


def test_panel_js_wires_handoff_buttons():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "async function handoffOpen(btn, path, target)" in js
    assert "/api/claude-prompts/${b.dataset.pid}/handoff" in js and "/api/skill-runs/${run.id}/handoff" in js
    # 3.8.5: endi bo'sh brauzer oynasi oldindan ochilmaydi (shu sabab prompt brauzerga «yashirin» chiqib ketardi)
    assert 'window.open("about:blank", "_blank")' not in js and "copyPrompt(r.prompt)" in js
    assert "data-cho" in js and "HANDOFF_TARGETS" in js
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    for k in ("chat.open_in", "chat.ho_hint", "cn.result"):
        assert src.count(json.dumps(k) + ":") == 3, k
