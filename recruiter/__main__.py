"""HR-Agent buyruqlari.

  (buyruqsiz)            — ish stoli ilovasi (panel oynasi + soat yonidagi belgi). .exe shu rejimda ishga tushadi
  --background           — oynasiz, faqat agent va belgi (Windows bilan birga avtoyuklash shu bayroq bilan)
  serve [--port 8765]    — faqat server (brauzerda http://127.0.0.1:8765), masalan serverga o'rnatish uchun
  simulate -w <agent>    — sun'iy nomzodlar bilan sifat sinovi (Gemini API sarflaydi)
  mcp [--install-claude] — 3.1.0: Claude Desktop uchun MCP server (stdio); .exe da — HR-Agent-MCP.exe
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .settings import data_root


def setup_logging(log_dir: Path | None = None) -> None:
    log_dir = log_dir or data_root() / "logs"
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined,union-attr]
        except Exception:  # noqa: BLE001
            pass
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(log_dir / "hr-agent.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    handlers: list[logging.Handler] = [fh]
    if sys.stderr is not None:          # --noconsole .exe da stderr yo'q
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        handlers.append(sh)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers = handlers
    for noisy in ("httpx", "telethon", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


INSTANCE_MUTEX = "HR-Agent-App-Running"   # packaging/hr_agent.iss shu nom bilan ilova yopilishini kutadi


def mutex_name() -> str:
    """3.10.0: alohida o'rnatilgan nusxa o'z mutexini ushlaydi (o'rnatuvchi faqat shu nusxani kutadi)."""
    from .instance import suffix
    return INSTANCE_MUTEX + suffix()


_mutex_handle = None


def hold_instance_mutex() -> None:
    """Jarayon tirik ekan nomlangan mutex ushlab turiladi; jim yangilash o'rnatuvchisi uni kutadi."""
    global _mutex_handle
    if sys.platform != "win32" or _mutex_handle:
        return
    try:
        import ctypes
        _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name())
    except Exception:  # noqa: BLE001
        pass


GRACEFUL_SHUTDOWN = 5   # soniya: ochiq panel so'rovlari yopilishni cheksiz ushlab turmasin


def server_config(app, host: str, port: int):
    import uvicorn
    return uvicorn.Config(app, host=host, port=port, log_level="warning", log_config=None,
                          timeout_graceful_shutdown=GRACEFUL_SHUTDOWN)


async def serve(host: str = "127.0.0.1", port: int = 8765, started=None, on_app=None) -> None:
    import uvicorn

    from .web.app import create_app

    app = create_app()
    server = uvicorn.Server(server_config(app, host, port))
    if started is not None:
        app.state.on_started = started
    # Yangilanish o'rnatilayotganda: uvicorn to'xtaydi → lifespan agentlarni (Telegram, qo'ng'iroqlar) yopadi
    app.state.request_shutdown = lambda: setattr(server, "should_exit", True)
    if on_app is not None:      # desktop.Supervisor: ataylab to'xtashni (yangilanish, «Chiqish») ajratadi
        on_app(app)
    logging.getLogger("recruiter").info("HR-Agent paneli: http://%s:%s", host, port)
    await server.serve()


def cmd_simulate(args) -> int:
    from .core import Recruiter
    from .settings import load_settings
    from .simulation import run_suite

    async def go():
        rec = Recruiter.create(load_settings(args.workspace))
        return await run_suite(rec, args.vacancy or None, per_vacancy=args.count)
    return asyncio.run(go())


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["mcp"]:      # stdout faqat MCP protokoli uchun; mutex ushlanmaydi (yangilanishni to'smasin)
        from .mcp_server import main as mcp_main
        return mcp_main(argv[1:])
    p = argparse.ArgumentParser(prog="hr-agent", description="HR-Agent — AI rekruter yordamchisi")
    p.add_argument("--background", action="store_true", help="oynasiz ishga tushish (avtoyuklash uchun)")
    p.add_argument("--attach", type=int, default=None, help=argparse.SUPPRESS)   # faqat panel oynasi (shu port)
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="faqat server (brauzer orqali)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    sim = sub.add_parser("simulate", help="sun'iy nomzodlar bilan sinov")
    sim.add_argument("-w", "--workspace", required=True)
    sim.add_argument("vacancy", nargs="*")
    sim.add_argument("-n", "--count", type=int, default=3)
    sub.add_parser("mcp", help="Claude Desktop uchun MCP server (stdio); --install-claude / --uninstall-claude")
    args = p.parse_args(argv)
    setup_logging()
    from .winproc import hide_console_windows
    hide_console_windows()       # 3.8.0: ffmpeg va boshqa yordamchi dasturlar qora oyna ochmasin
    if args.attach:              # faqat panel oynasi: server boshqa jarayonda
        from .desktop import main as desktop_main
        return desktop_main(attach=args.attach)
    hold_instance_mutex()
    if args.cmd == "serve":
        if args.host not in ("127.0.0.1", "localhost"):
            logging.getLogger("recruiter").warning("Panel tarmoqqa ochiq: kirish faqat login/parol bilan.")
        asyncio.run(serve(args.host, args.port))
        return 0
    if args.cmd == "simulate":
        return cmd_simulate(args)
    from .desktop import main as desktop_main
    return desktop_main(background=args.background)


if __name__ == "__main__":
    raise SystemExit(main())
