# -*- mode: python ; coding: utf-8 -*-
# HR-Agent → bitta papkali ilova (onedir). Windows'da: dist\HR-Agent\HR-Agent.exe
# Ishga tushirish: pyinstaller packaging/hr_agent.spec --noconfirm   (loyiha ildizidan)
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
pkg = ROOT / "recruiter"

datas = [
    (str(pkg / "web" / "static"), "recruiter/web/static"),
    (str(pkg / "templates"), "recruiter/templates"),
    (str(pkg / "skills"), "recruiter/skills"),
    (str(pkg / "roles" / "builtin"), "recruiter/roles/builtin"),   # 2.8.0: rol paketlari
    (str(pkg / "skillpacks" / "builtin"), "recruiter/skillpacks/builtin"),   # 2.9.0: tayyor skillar
    (str(pkg / "billing" / "vendor_keys.txt"), "recruiter/billing"),   # 2.14.0: litsenziya ochiq kalitlari
]
datas += collect_data_files("imageio_ffmpeg")          # ovozli xabarlar uchun ffmpeg
datas += collect_data_files("telethon")

hidden = collect_submodules("recruiter") + collect_submodules("uvicorn") + ["webview", "pystray", "pystray._win32", "PIL.Image", "PIL.ImageDraw", "PIL.ImageFont"]
binaries = []

# 2.7.0: Claude (Anthropic) SDK va kalit shifrlash — kodda kechiktirib import qilinadi, shuning uchun aniq yig'iladi.
for _mod in ("anthropic", "cryptography"):
    _d, _b, _h = collect_all(_mod)
    datas += _d
    binaries += _b
    hidden += _h

# Jonli qo'ng'iroqlar (ixtiyoriy): ntgcalls DLL, py-tgcalls, google-genai. O'rnatilmagan bo'lsa — o'tkazib yuboriladi.
for _mod in ("ntgcalls", "pytgcalls", "google.genai"):
    try:
        _d, _b, _h = collect_all(_mod)
    except Exception as _e:  # noqa: BLE001
        print(f"[hr_agent.spec] {_mod} topilmadi, jonli qo'ng'iroqlarsiz yig'iladi: {_e}")
        continue
    datas += _d
    binaries += _b
    hidden += _h

a = Analysis(
    [str(ROOT / "packaging" / "run_hr_agent.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "playwright"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="HR-Agent",
    icon=str(ROOT / "packaging" / "hr_agent.ico"),
    console=False,          # oynasiz ilova; loglar %LOCALAPPDATA%\HR-Agent\logs da
    upx=False,
)
# 3.1.0: Claude Desktop uchun MCP server — konsolli alohida .exe (oynasiz HR-Agent.exe da stdin/stdout yo'q).
# Faqat standart kutubxona ishlatadi; DLL va python kutubxonasi HR-Agent bilan umumiy _internal papkasida.
m = Analysis(
    [str(ROOT / "packaging" / "run_mcp.py")],
    pathex=[str(ROOT)],
    hiddenimports=["recruiter.mcp_server", "recruiter.claude_bridge", "recruiter.settings"],
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "playwright", "numpy", "telethon", "anthropic",
              "fastapi", "uvicorn", "pydantic", "webview", "pystray", "PIL", "yaml"],
    noarchive=False,
)
mcp_pyz = PYZ(m.pure)
mcp_exe = EXE(
    mcp_pyz, m.scripts, [],
    exclude_binaries=True,
    name="HR-Agent-MCP",
    icon=str(ROOT / "packaging" / "hr_agent.ico"),
    console=True,           # MCP stdio transporti; Claude Desktop oynasiz ishga tushiradi
    upx=False,
)
coll = COLLECT(exe, mcp_exe, a.binaries, a.datas, m.binaries, m.datas, name="HR-Agent", upx=False)
