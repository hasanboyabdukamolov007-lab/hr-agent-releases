"""24/7 rejim: server nazoratchisi, Telegram qayta ulanishi, uyquga ketmaslik, buyruq bayroqlari — tarmoqsiz.

Ishga tushirish:  python -m pytest tests/test_always_on.py -q
"""
from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import always_on, desktop  # noqa: E402
from recruiter.runtime import RECONNECT_MINUTES, Runtime  # noqa: E402


# ================================================================== server nazoratchisi
def test_supervisor_restarts_after_crash_until_stopped():
    sleeps: list[float] = []
    runs = []
    sup = None

    def runner():
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("kutilmagan xato")
        if len(runs) == 2:
            raise SystemExit(1)               # uvicorn: port band
        if len(runs) == 3:
            return                            # o'z-o'zidan to'xtadi
        sup.stopping.set()                    # 4-marta: yangilanish so'radi

    sup = desktop.Supervisor(1, runner=runner, sleep=sleeps.append)
    sup.loop()
    assert len(runs) == 4 and sup.restarts == 3 and sleeps == [5, 15, 60]
    assert sup.finished.is_set() and sup.ready.is_set()


def test_supervisor_backoff_resets_after_healthy_run():
    t = [0.0]
    sleeps: list[float] = []
    runs = []
    sup = None

    def runner():
        runs.append(1)
        t[0] += 700 if len(runs) == 3 else 1   # 3-ishga tushish uzoq va sog'lom ishladi
        if len(runs) == 5:
            sup.stopping.set()
            return
        raise RuntimeError("x")

    sup = desktop.Supervisor(1, runner=runner, sleep=sleeps.append, clock=lambda: t[0])
    sup.loop()
    assert sleeps == [5, 15, 5, 15]


def test_supervisor_marks_update_shutdown_as_intentional():
    sup = desktop.Supervisor(1, runner=lambda: None, sleep=lambda s: None)
    stopped = []
    app = SimpleNamespace(state=SimpleNamespace(request_shutdown=lambda: stopped.append(1)))
    sup.attach(app)
    app.state.request_shutdown()            # updater shu funksiyani chaqiradi
    assert sup.stopping.is_set() and stopped == [1]
    sup.loop()                              # to'xtash so'ralgan → qayta ishga tushirilmaydi
    assert sup.restarts == 0 and sup.finished.is_set()


def test_supervisor_stop_from_tray():
    stopped = []
    gate = threading.Event()
    sup = desktop.Supervisor(1, runner=lambda: gate.wait(5), sleep=lambda s: None)
    sup.attach(SimpleNamespace(state=SimpleNamespace(request_shutdown=lambda: (stopped.append(1), gate.set()))))
    sup.start()
    sup.stop()
    assert sup.finished.wait(5) and stopped == [1] and sup.restarts == 0


def test_tray_not_used_outside_windows():
    if sys.platform != "win32":
        assert desktop._start_tray(lambda: None, lambda: None) is None


def test_main_background_and_attach_flags(monkeypatch):
    from recruiter import __main__ as entry
    got = {}
    monkeypatch.setattr(desktop, "main", lambda **kw: got.update(kw) or 0)
    monkeypatch.setattr(entry, "setup_logging", lambda: None)
    assert entry.main(["--background"]) == 0 and got == {"background": True}
    got.clear()
    assert entry.main(["--attach", "9000"]) == 0 and got == {"attach": 9000}
    got.clear()
    assert entry.main([]) == 0 and got == {"background": False}


# ================================================================== Windows sozlamalari
def test_keep_awake_flags_and_setting(monkeypatch, tmp_path):
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path))
    seen: list[int] = []
    always_on._apply(True, setter=seen.append)
    always_on._apply(False, setter=seen.append)
    assert seen == [0x80000001, 0x80000000]
    always_on.set_keep_awake(True)
    assert always_on.keep_awake_wanted() is True
    st = always_on.state()
    assert st["keep_awake"] is True and st["supported"] == (sys.platform == "win32")


def test_launch_command_has_background_flag():
    assert always_on.launch_command().endswith("--background")


def test_autostart_refused_outside_windows():
    if sys.platform != "win32":
        assert always_on.autostart_enabled() is False
        with pytest.raises(RuntimeError):
            always_on.set_autostart(True)


# ================================================================== Telegram qayta ulanishi
class FakeAgent:
    def __init__(self, state="error", enabled=True):
        self.tg_state, self.tg_error = state, "disconnected"
        self.rec = SimpleNamespace(settings=SimpleNamespace(telegram_enabled=enabled))
        self.telegram = None


def test_watchdog_reconnects_with_backoff():
    rt = Runtime(autostart=False)
    restarted = []

    async def restart(ws):
        restarted.append(ws)
        rt.agents[ws] = FakeAgent("error")      # hali ham ulanmadi

    rt.restart = restart
    rt.agents = {"a": FakeAgent("error"), "b": FakeAgent("on"), "c": FakeAgent("error", enabled=False)}

    async def main():
        t = 0.0
        assert await rt.watchdog_once(t) == []                       # birinchi ko'rish: vaqt belgilanadi
        assert await rt.watchdog_once(t + 59) == []
        assert await rt.watchdog_once(t + 60) == ["a"]               # 1 daqiqa
        assert await rt.watchdog_once(t + 61) == []                  # keyingisi 2 daqiqa
        assert await rt.watchdog_once(t + 61 + 119) == []
        assert await rt.watchdog_once(t + 61 + 120) == ["a"]
        rt.agents["a"] = FakeAgent("on")
        await rt.watchdog_once(t + 1000)
        assert "a" not in rt._reconnect                              # ulangach kutish qayta boshlanadi
    asyncio.run(main())
    assert restarted == ["a", "a"] and RECONNECT_MINUTES[:2] == (1, 2)


def test_watchdog_skips_during_live_call():
    rt = Runtime(autostart=False)
    a = FakeAgent("error")
    rt.agents = {"a": a, "b": FakeAgent("on")}
    rt.agents["b"].telegram = SimpleNamespace(calls=SimpleNamespace(busy=True))
    rt.restart = None   # chaqirilsa xato beradi

    async def main():
        assert await rt.watchdog_once(0) == [] and await rt.watchdog_once(10_000) == []
    asyncio.run(main())


def test_watchdog_stops_with_runtime():
    rt = Runtime(autostart=False)

    async def main():
        rt.start_watchdog()
        assert rt._watch is not None
        await rt.stop_all()
        assert rt._watch is None and rt._closing
    asyncio.run(main())


def test_telegram_disconnect_marks_error():
    from recruiter.runtime import Agent
    a = Agent.__new__(Agent)
    a.workspace, a.tg_state, a.tg_error, a._stopping = "w", "on", "", False

    class TG:
        async def run(self):
            return None
    asyncio.run(a._run_tg(TG()))
    assert a.tg_state == "error" and a.tg_error == "disconnected"
    a.tg_state, a._stopping = "on", True
    asyncio.run(a._run_tg(TG()))
    assert a.tg_state == "on"                    # ataylab to'xtatilganda xato emas
