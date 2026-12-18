"""3.4.0: «Kompyuter» konnektori — dizayner agent rahbar kompyuteridagi dasturlarda ishlaydi.

Qanday ishlaydi:
- Konnektorlar ro'yxatiga «Kompyuter» qo'shiladi (manzil: local://computer). U MCP serverga o'xshab asboblar
  beradi, lekin hech qayerga ulanmaydi: buyruqlar shu kompyuterning o'zida bajariladi.
- Photoshop, Illustrator va CorelDRAW Windows'da COM orqali boshqariladi: biz WSH JScript skript yozamiz va
  `cscript` bilan ishga tushiramiz (yangi kutubxona kerak emas).
- Boshqa dasturlar uchun rahbar o'z skriptini «skriptlar» papkasiga qo'yadi — agent faqat o'sha skriptlarni
  ishga tushira oladi (`run_script`).

Xavfsizlik (sozlab o'chirib bo'lmaydi):
- Har bir yozish/ishga tushirish asbobi rahbar tasdig'idan keyingina bajariladi (ConnectorBook qoidasi).
- Agent o'zi skript yoza olmaydi: dizayn faqat tekshirilgan parametrlardan quriladi, matnlar JSON sifatida
  qochiriladi (kod sifatida emas).
- Fayl ochish faqat natijalar papkasi ichida va bajariladigan kengaytmalarsiz.
- Faqat Windows; boshqa tizimda asboblar aniq xato qaytaradi.
- 3.9.1: tayyor maketni mijozga yuborish — `deliver.py`: faqat rahbar panelda bosganda, maket so'ralgan suhbatga.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

LOCAL_URL = "local://computer"
TEMPLATE = "computer"

APPS: dict[str, dict] = {
    "photoshop": {"name": "Adobe Photoshop", "progid": "Photoshop.Application", "ext": ".psd"},
    "illustrator": {"name": "Adobe Illustrator", "progid": "Illustrator.Application", "ext": ".ai"},
    "coreldraw": {"name": "CorelDRAW", "progid": "CorelDRAW.Application", "ext": ".cdr"},
}
EXPORTS = ("pdf", "jpg", "png")
BLOCKED_EXT = {".exe", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta",
               ".lnk", ".msi", ".msp", ".scr", ".com", ".reg", ".cpl", ".dll", ".jar", ".url", ".pif", ".application"}
MAX_TEXTS = 20
MAX_TEXT_CHARS = 500
MAX_PX = 30_000           # Photoshop chegarasi (piksel, har tomoni)
RUN_TIMEOUT = 300
FONT_RE = re.compile(r"[A-Za-z0-9 _.-]{1,64}")
SCRIPT_RE = re.compile(r"[A-Za-z0-9_.-]{1,80}\.(jsx|js)")


class ComputerError(ValueError):
    pass


@dataclass
class Result:
    """MCP ToolResult bilan bir xil shakl (ConnectorBook uchun)."""
    text: str
    is_error: bool = False


# --------------------------------------------------------------------------- asboblar ta'rifi
_COLOR = {"type": "string", "description": "Rang: «#RRGGBB» yoki «cmyk(C,M,Y,K)» (0–100)."}
TOOLS: list[dict] = [
    {"name": "list_apps",
     "description": "Kompyuterda qaysi dizayn dasturlari (Photoshop, Illustrator, CorelDRAW) borligini, rahbar "
                    "qo'ygan skriptlarni va natijalar papkasini ko'rsatadi.",
     "input_schema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
    {"name": "design_create",
     "description": "Tanlangan dasturda yangi maket ochadi: o'lcham (mm), chetga qo'shimcha (bleed), CMYK/RGB, "
                    "fon rangi va matnlar; faylni saqlaydi va PDF/JPG/PNG eksport qiladi. Natija rahbarga "
                    "ko'rib chiqish uchun boradi: rahbar panelda ko'rib, «Mijozga yuborish»ni bossa, maket shu "
                    "suhbatga sening akkauntingdan o'zi yuboriladi. Faylni o'zing yubormaysan va «tayyor» demaysan; "
                    "mijozga maket ko'rib chiqilgach shu yerga yuborilishini ayt. Mijoz ko'rishi uchun export'ga "
                    "jpg yoki png ham qo'sh.",
     "input_schema": {
         "type": "object", "required": ["app", "title", "width_mm", "height_mm"],
         "properties": {
             "app": {"type": "string", "enum": list(APPS)},
             "title": {"type": "string", "description": "Maket nomi (masalan «Vizitka — Alisher»)."},
             "width_mm": {"type": "number"}, "height_mm": {"type": "number"},
             "dpi": {"type": "integer", "description": "72–1200, chop etish uchun 300."},
             "bleed_mm": {"type": "number", "description": "0–10, odatda 2–3."},
             "color_mode": {"type": "string", "enum": ["cmyk", "rgb"]},
             "background": _COLOR,
             "texts": {"type": "array", "maxItems": MAX_TEXTS, "items": {
                 "type": "object", "required": ["text"],
                 "properties": {"text": {"type": "string"}, "x_mm": {"type": "number"}, "y_mm": {"type": "number"},
                                "size_pt": {"type": "number"}, "font": {"type": "string"}, "color": _COLOR}}},
             "export": {"type": "array", "items": {"type": "string", "enum": list(EXPORTS)}},
         }},
     "annotations": {"destructiveHint": True}},
    {"name": "run_script",
     "description": "Rahbar «skriptlar» papkasiga qo'ygan skriptni ishga tushiradi: .jsx — Photoshop/Illustrator "
                    "ichida, .js — Windows Script Host'da (CorelDRAW va boshqa COM dasturlar). params skriptga "
                    "PARAMS o'zgaruvchisi bo'lib boradi.",
     "input_schema": {"type": "object", "required": ["script"],
                      "properties": {"script": {"type": "string"}, "app": {"type": "string", "enum": list(APPS)},
                                     "params": {"type": "object"}}},
     "annotations": {"destructiveHint": True}},
    {"name": "open_file",
     "description": "Natijalar papkasidagi faylni kompyuterda ochadi (rahbar ko'rishi uchun).",
     "input_schema": {"type": "object", "required": ["path"],
                      "properties": {"path": {"type": "string",
                                              "description": "Natijalar papkasiga nisbatan yo'l."}}},
     "annotations": {"destructiveHint": True}},
]


# --------------------------------------------------------------------------- tekshiruv
def parse_color(value: Any) -> dict | None:
    """«#RRGGBB» → {"rgb":[r,g,b]}, «cmyk(c,m,y,k)» → {"cmyk":[…]}; bo'sh → None."""
    if value in (None, ""):
        return None
    s = str(value).strip().lower().replace(" ", "")
    m = re.fullmatch(r"#?([0-9a-f]{6})", s)
    if m:
        h = m.group(1)
        return {"rgb": [int(h[i:i + 2], 16) for i in (0, 2, 4)]}
    m = re.fullmatch(r"cmyk\((\d{1,3}(?:\.\d+)?),(\d{1,3}(?:\.\d+)?),(\d{1,3}(?:\.\d+)?),(\d{1,3}(?:\.\d+)?)\)", s)
    if m:
        vals = [float(x) for x in m.groups()]
        if all(0 <= v <= 100 for v in vals):
            return {"cmyk": [round(v, 2) for v in vals]}
    raise ComputerError(f"Rang noto'g'ri: {value!r}. «#RRGGBB» yoki «cmyk(0,100,100,0)» yozing.")


def _num(args: dict, key: str, default: float | None, lo: float, hi: float) -> float:
    v = args.get(key, default)
    if v is None:
        raise ComputerError(f"«{key}» kerak.")
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ComputerError(f"«{key}» son bo'lishi kerak.") from None
    if not lo <= v <= hi:
        raise ComputerError(f"«{key}» {lo:g}–{hi:g} oralig'ida bo'lishi kerak.")
    return v


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return s[:40] or "maket"


def clean_spec(args: dict) -> dict:
    """AI argumentlarini tekshiradi va skript uchun toza parametrga aylantiradi."""
    if not isinstance(args, dict):
        raise ComputerError("Argumentlar obyekt bo'lishi kerak.")
    app = str(args.get("app") or "").lower()
    if app not in APPS:
        raise ComputerError(f"«app» quyidagilardan biri bo'lsin: {', '.join(APPS)}.")
    title = " ".join(str(args.get("title") or "").split())[:80]
    if not title:
        raise ComputerError("«title» kerak.")
    w = _num(args, "width_mm", None, 5, 5000)
    h = _num(args, "height_mm", None, 5, 5000)
    dpi = int(_num(args, "dpi", 300, 72, 1200))
    bleed = _num(args, "bleed_mm", 0, 0, 10)
    if app == "photoshop" and max(w + 2 * bleed, h + 2 * bleed) / 25.4 * dpi > MAX_PX:
        raise ComputerError("Photoshop uchun o'lcham juda katta: dpi'ni kamaytiring.")
    mode = str(args.get("color_mode") or "cmyk").lower()
    if mode not in ("cmyk", "rgb"):
        raise ComputerError("«color_mode» cmyk yoki rgb bo'lsin.")
    texts = []
    raw_texts = args.get("texts") or []
    if not isinstance(raw_texts, list) or len(raw_texts) > MAX_TEXTS:
        raise ComputerError(f"«texts» ro'yxat bo'lsin (ko'pi bilan {MAX_TEXTS} ta).")
    for i, t in enumerate(raw_texts, 1):
        if not isinstance(t, dict):
            raise ComputerError(f"Matn №{i} obyekt bo'lishi kerak.")
        text = str(t.get("text") or "").replace("\r", "")
        if not text.strip():
            continue
        if len(text) > MAX_TEXT_CHARS:
            raise ComputerError(f"Matn №{i} juda uzun (ko'pi bilan {MAX_TEXT_CHARS} belgi).")
        font = str(t.get("font") or "Arial").strip()
        if not FONT_RE.fullmatch(font):
            raise ComputerError(f"Matn №{i}: shrift nomi noto'g'ri.")
        texts.append({"text": text, "x": _num(t, "x_mm", 5, 0, w), "y": _num(t, "y_mm", 5 + 10 * (i - 1), 0, h),
                      "size": _num(t, "size_pt", 14, 2, 1000), "font": font,
                      "color": parse_color(t.get("color")) or ({"cmyk": [0, 0, 0, 100]} if mode == "cmyk"
                                                               else {"rgb": [0, 0, 0]})})
    export = args.get("export") or ["pdf"]
    if not isinstance(export, list) or any(str(e).lower() not in EXPORTS for e in export):
        raise ComputerError(f"«export» faqat: {', '.join(EXPORTS)}.")
    return {"app": app, "title": title, "w": w, "h": h, "dpi": dpi, "bleed": bleed, "cmyk": mode == "cmyk",
            "bg": parse_color(args.get("background")), "texts": texts,
            "export": sorted({str(e).lower() for e in export}, key=EXPORTS.index)}


# --------------------------------------------------------------------------- skript generatsiyasi
def _lit(value: Any) -> str:
    """Python qiymat → ES3 JavaScript literal (JSON, faqat ASCII — U+2028 ham qochiriladi)."""
    return json.dumps(value, ensure_ascii=True)


_ECHO = """
function out(k, v) { WScript.Echo(k + "\\t" + v); }
"""

_PS_JSX = r"""
(function (P) {
  var old = app.preferences.rulerUnits; app.preferences.rulerUnits = Units.MM;
  var oldT = app.preferences.typeUnits; app.preferences.typeUnits = TypeUnits.POINTS;
  var res = [];
  function col(c) { var s = new SolidColor();
    if (c.cmyk) { s.cmyk.cyan = c.cmyk[0]; s.cmyk.magenta = c.cmyk[1]; s.cmyk.yellow = c.cmyk[2]; s.cmyk.black = c.cmyk[3]; }
    else { s.rgb.red = c.rgb[0]; s.rgb.green = c.rgb[1]; s.rgb.blue = c.rgb[2]; }
    return s; }
  try {
    var doc = app.documents.add(UnitValue(P.w + 2 * P.bleed, "mm"), UnitValue(P.h + 2 * P.bleed, "mm"), P.dpi,
      P.title, P.cmyk ? NewDocumentMode.CMYK : NewDocumentMode.RGB, DocumentFill.WHITE);
    if (P.bg) { doc.selection.selectAll(); doc.selection.fill(col(P.bg)); doc.selection.deselect(); }
    for (var i = 0; i < P.texts.length; i++) { var t = P.texts[i];
      var l = doc.artLayers.add(); l.kind = LayerKind.TEXT; var ti = l.textItem;
      ti.contents = t.text.replace(/\n/g, "\r"); ti.size = t.size;
      try { ti.font = t.font; } catch (e) {}
      ti.color = col(t.color);
      ti.position = [UnitValue(t.x + P.bleed, "mm"), UnitValue(t.y + P.bleed + t.size * 0.3528, "mm")]; }
    doc.saveAs(new File(P.out + ".psd"), new PhotoshopSaveOptions(), false); res.push("OK\t" + P.out + ".psd");
    for (var j = 0; j < P.export.length; j++) { var x = P.export[j];
      try {
        if (x == "pdf") { var o = new PDFSaveOptions(); o.embedColorProfile = true; doc.saveAs(new File(P.out + ".pdf"), o, true); }
        if (x == "jpg") { var q = new JPEGSaveOptions(); q.quality = 12; doc.saveAs(new File(P.out + ".jpg"), q, true); }
        if (x == "png") { if (P.cmyk) { res.push("ERR\tpng: CMYK maketni PNG qilib bo'lmaydi"); continue; }
          doc.saveAs(new File(P.out + ".png"), new PNGSaveOptions(), true); }
        res.push("OK\t" + P.out + "." + x);
      } catch (e) { res.push("ERR\t" + x + ": " + e.message); } }
  } catch (e) { res.push("ERR\tphotoshop: " + e.message); }
  app.preferences.rulerUnits = old; app.preferences.typeUnits = oldT;
  return res.join("\n");
})(PARAMS);
"""

_AI_JSX = r"""
(function (P) {
  var res = []; var pt = 72 / 25.4;
  function col(c) { var s;
    if (c.cmyk) { s = new CMYKColor(); s.cyan = c.cmyk[0]; s.magenta = c.cmyk[1]; s.yellow = c.cmyk[2]; s.black = c.cmyk[3]; }
    else { s = new RGBColor(); s.red = c.rgb[0]; s.green = c.rgb[1]; s.blue = c.rgb[2]; }
    return s; }
  try {
    var pr = new DocumentPreset(); pr.title = P.title; pr.width = P.w * pt; pr.height = P.h * pt;
    pr.colorMode = P.cmyk ? DocumentColorSpace.CMYK : DocumentColorSpace.RGB; pr.units = RulerUnits.Millimeters;
    pr.rasterResolution = DocumentRasterResolution.HighResolution;
    var b = P.bleed * pt; pr.documentBleedOffsetRect = [b, b, b, b];
    var doc = app.documents.addDocument(P.cmyk ? "Print" : "Web", pr);
    var ab = doc.artboards[0].artboardRect;   // [chap, tepa, o'ng, past]
    if (P.bg) { var r = doc.pathItems.rectangle(ab[1] + b, ab[0] - b, P.w * pt + 2 * b, P.h * pt + 2 * b);
      r.stroked = false; r.filled = true; r.fillColor = col(P.bg); }
    for (var i = 0; i < P.texts.length; i++) { var t = P.texts[i];
      var f = doc.textFrames.add(); f.contents = t.text.replace(/\n/g, "\r");
      var a = f.textRange.characterAttributes; a.size = t.size; a.fillColor = col(t.color);
      try { a.textFont = app.textFonts.getByName(t.font); } catch (e) {}
      f.left = ab[0] + t.x * pt; f.top = ab[1] - t.y * pt; }
    doc.saveAs(new File(P.out + ".ai")); res.push("OK\t" + P.out + ".ai");
    for (var j = 0; j < P.export.length; j++) { var x = P.export[j];
      try {
        if (x == "jpg") { var q = new ExportOptionsJPEG(); q.qualitySetting = 100; q.artBoardClipping = true;
          doc.exportFile(new File(P.out + ".jpg"), ExportType.JPEG, q); }
        if (x == "png") { var g = new ExportOptionsPNG24(); g.artBoardClipping = true;
          doc.exportFile(new File(P.out + ".png"), ExportType.PNG24, g); }
        if (x == "pdf") { var o = new PDFSaveOptions(); o.bleedOffsetRect = [b, b, b, b]; o.trimMarks = P.bleed > 0;
          doc.saveAs(new File(P.out + ".pdf"), o); }
        res.push("OK\t" + P.out + "." + x);
      } catch (e) { res.push("ERR\t" + x + ": " + e.message); } }
  } catch (e) { res.push("ERR\tillustrator: " + e.message); }
  return res.join("\n");
})(PARAMS);
"""

_ADOBE_WSH = """
var JSX = %(jsx)s;
try {
  var app = new ActiveXObject(%(progid)s);
  var r = app.DoJavaScript("var PARAMS = " + %(params)s + ";\\n" + JSX);
  WScript.Echo(String(r));
} catch (e) { out("ERR", %(name)s + ": " + e.message); }
"""

_COREL_WSH = """
var P = %(params)s;
function fill(f, c) { if (c.cmyk) f.UniformColor.CMYKAssign(c.cmyk[0], c.cmyk[1], c.cmyk[2], c.cmyk[3]);
  else f.UniformColor.RGBAssign(c.rgb[0], c.rgb[1], c.rgb[2]); }
try {
  var app = new ActiveXObject("CorelDRAW.Application"); app.Visible = true;
  var doc = app.CreateDocument(); doc.Unit = 3;  /* cdrMillimeter */
  doc.ActivePage.SizeWidth = P.w; doc.ActivePage.SizeHeight = P.h;
  var L = doc.ActiveLayer;
  if (P.bg) { var r = L.CreateRectangle(-P.bleed, P.h + P.bleed, P.w + P.bleed, -P.bleed);
    fill(r.Fill, P.bg); r.Outline.SetNoOutline(); }
  for (var i = 0; i < P.texts.length; i++) { var t = P.texts[i];
    var s = L.CreateArtisticText(t.x, P.h - t.y - t.size * 0.3528, t.text.replace(/\\n/g, "\\r"), 0, 0, t.font, t.size);
    fill(s.Fill, t.color); }
  doc.SaveAs(P.out + ".cdr"); out("OK", P.out + ".cdr");
  for (var j = 0; j < P.export.length; j++) { var x = P.export[j];
    try {
      if (x == "pdf") { doc.PDFSettings.Bleed = P.bleed > 0; doc.PublishToPDF(P.out + ".pdf"); }
      if (x == "jpg" || x == "png") {
        var e = doc.ExportBitmap(P.out + "." + x, x == "jpg" ? 774 : 802, 1, P.cmyk && x == "jpg" ? 5 : 4,
                                 0, 0, P.dpi, P.dpi);
        e.Finish(); }
      out("OK", P.out + "." + x);
    } catch (ex) { out("ERR", x + ": " + ex.message); } }
} catch (e) { out("ERR", "CorelDRAW: " + e.message); }
"""

_RUN_WSH = _ECHO + """
var PARAMS = %(params)s;
%(body)s
"""


def build_script(spec: dict, out_base: str) -> str:
    """Toza parametrdan cscript uchun WSH JScript matni."""
    params = {**spec, "out": out_base}
    if spec["app"] == "coreldraw":
        return _ECHO + _COREL_WSH % {"params": _lit(params)}
    jsx = _PS_JSX if spec["app"] == "photoshop" else _AI_JSX
    meta = APPS[spec["app"]]
    return _ECHO + _ADOBE_WSH % {"jsx": _lit(jsx), "progid": _lit(meta["progid"]), "params": _lit(_lit(params)),
                                 "name": _lit(meta["name"])}


def build_run_script(kind: str, source: str, params: dict, app: str | None) -> str:
    """Rahbar skripti: .js — to'g'ridan WSH; .jsx — Adobe dasturi ichida DoJavaScript."""
    if kind == "js":
        return _RUN_WSH % {"params": _lit(params), "body": source}
    if app not in ("photoshop", "illustrator"):
        raise ComputerError(".jsx skript uchun «app»: photoshop yoki illustrator.")
    meta = APPS[app]
    return _ECHO + _ADOBE_WSH % {"jsx": _lit(source), "progid": _lit(meta["progid"]), "params": _lit(_lit(params)),
                                 "name": _lit(meta["name"])}


def parse_output(text: str) -> tuple[list[str], list[str]]:
    ok, err = [], []
    for line in (text or "").splitlines():
        k, _, v = line.partition("\t")
        if k == "OK" and v:
            ok.append(v.strip())
        elif k == "ERR":
            err.append(v.strip())
    return ok, err


# --------------------------------------------------------------------------- Windows qismi
def detect_apps() -> dict[str, bool]:
    """Qaysi dasturlar COM orqali ro'yxatdan o'tgan (Windows reyestri)."""
    found = {k: False for k in APPS}
    if sys.platform != "win32":
        return found
    import winreg  # noqa: PLC0415 — faqat Windows
    for key, meta in APPS.items():
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, meta["progid"]))
            found[key] = True
        except OSError:
            pass
    return found


def run_cscript(script: str, timeout: int = RUN_TIMEOUT) -> str:
    """Skriptni vaqtinchalik faylga yozib `cscript` bilan ishga tushiradi; chiqishini qaytaradi."""
    fd, path = tempfile.mkstemp(suffix=".js", prefix="hr-agent-")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:   # WSH UTF-16 (BOM) faylni to'g'ri o'qiydi
            f.write(script)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(["cscript", "//nologo", "//E:jscript", path], capture_output=True, timeout=timeout,
                           creationflags=flags)
        out = p.stdout.decode("utf-8", "replace") if p.stdout[:3] == b"\xef\xbb\xbf" else \
            p.stdout.decode(_oem(), "replace")
        if p.returncode and not out.strip():
            out = "ERR\t" + p.stderr.decode(_oem(), "replace").strip()[:500]
        return out
    except subprocess.TimeoutExpired:
        return f"ERR\tDastur {timeout} soniyada javob bermadi."
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _oem() -> str:
    try:
        import ctypes  # noqa: PLC0415
        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    except Exception:  # noqa: BLE001
        return "cp866"


def open_path(path: Path) -> None:
    os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606 — faqat natijalar papkasidagi fayl


# --------------------------------------------------------------------------- MCPClient o'rnini bosuvchi
@dataclass
class Computer:
    """ConnectorBook uchun MCPClient'ga o'xshash mahalliy «server». Testlarda runner/detector/opener almashtiriladi."""
    workspace_dir: Path
    platform: str = field(default_factory=lambda: sys.platform)
    runner: Callable[[str], str] = run_cscript
    detector: Callable[[], dict[str, bool]] = detect_apps
    opener: Callable[[Path], None] = open_path

    @property
    def out_dir(self) -> Path:
        return Path(self.workspace_dir) / "dizayn"

    @property
    def scripts_dir(self) -> Path:
        return Path(self.workspace_dir) / "kompyuter" / "skriptlar"

    async def __aenter__(self) -> "Computer":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def list_tools(self) -> list[dict]:
        return [dict(t) for t in TOOLS]

    async def call_tool(self, name: str, args: dict) -> Result:
        fn = {"list_apps": self._list_apps, "design_create": self._design_create, "run_script": self._run_script,
              "open_file": self._open_file}.get(name)
        if fn is None:
            return Result(f"Noma'lum asbob: {name}", True)
        if self.platform != "win32" and name != "list_apps":
            return Result("Kompyuter asboblari faqat Windows'da ishlaydi (HR-Agent ilovasi o'rnatilgan kompyuterda).",
                          True)
        try:
            return await fn(args or {})
        except ComputerError as e:
            return Result(str(e), True)

    def scripts(self) -> list[str]:
        d = self.scripts_dir
        if not d.is_dir():
            return []
        return sorted(p.name for p in d.iterdir() if p.is_file() and SCRIPT_RE.fullmatch(p.name))

    async def _list_apps(self, args: dict) -> Result:
        lines = ["Dasturlar:"]
        if self.platform != "win32":
            lines.append("- (bu kompyuter Windows emas — dasturlarni boshqarib bo'lmaydi)")
        else:
            found = await asyncio.to_thread(self.detector)
            for key, meta in APPS.items():
                lines.append(f"- {key} ({meta['name']}): {'bor' if found.get(key) else 'topilmadi'}")
        sc = self.scripts()
        lines.append("Rahbar skriptlari: " + (", ".join(sc) if sc else "yo'q"))
        lines.append(f"Natijalar papkasi: {self.out_dir}")
        return Result("\n".join(lines))

    async def _design_create(self, args: dict) -> Result:
        spec = clean_spec(args)
        found = await asyncio.to_thread(self.detector)
        if not found.get(spec["app"]):
            return Result(f"{APPS[spec['app']]['name']} bu kompyuterda topilmadi.", True)
        folder = self.out_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{slug(spec['title'])}"
        folder.mkdir(parents=True, exist_ok=True)
        out_base = (folder / slug(spec["title"])).as_posix()
        text = await asyncio.to_thread(self.runner, build_script(spec, out_base))
        ok, err = parse_output(text)
        if not ok:
            return Result("Maket yaratilmadi: " + ("; ".join(err) or (text.strip()[:300] or "dastur javob bermadi")),
                          True)
        lines = [f"Maket tayyor ({APPS[spec['app']]['name']}): {spec['title']}", f"Papka: {folder}"]
        lines += [f"- {Path(p).name}" for p in ok]
        if err:
            lines.append("Bajarilmadi: " + "; ".join(err))
        lines.append("Rahbar panelda ko'rib chiqadi va «Mijozga yuborish» bilan shu suhbatga yuboradi.")
        return Result("\n".join(lines))

    async def _run_script(self, args: dict) -> Result:
        name = str(args.get("script") or "").strip()
        if not SCRIPT_RE.fullmatch(name) or name not in self.scripts():
            return Result("Bunday skript yo'q. Skriptni rahbar «skriptlar» papkasiga qo'yadi: "
                          f"{self.scripts_dir}", True)
        params = args.get("params") or {}
        if not isinstance(params, dict):
            raise ComputerError("«params» obyekt bo'lishi kerak.")
        source = (self.scripts_dir / name).read_text(encoding="utf-8-sig", errors="replace")
        app = str(args.get("app") or "").lower() or None
        script = build_run_script(name.rsplit(".", 1)[1], source, params, app)
        text = await asyncio.to_thread(self.runner, script)
        ok, err = parse_output(text)
        body = text.strip()[:4000] or "(skript hech narsa chiqarmadi)"
        return Result(f"Skript {name} bajarildi.\n{body}", bool(err) and not ok)

    async def _open_file(self, args: dict) -> Result:
        raw = str(args.get("path") or "").strip()
        if not raw:
            raise ComputerError("«path» kerak.")
        base = self.out_dir.resolve()
        target = (base / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
        if base != target and base not in target.parents:
            raise ComputerError("Faqat natijalar papkasidagi fayllarni ochish mumkin.")
        if target.suffix.lower() in BLOCKED_EXT:
            raise ComputerError("Bu turdagi faylni ochib bo'lmaydi.")
        if not target.is_file():
            raise ComputerError("Fayl topilmadi.")
        await asyncio.to_thread(self.opener, target)
        return Result(f"Ochildi: {target.name}")
