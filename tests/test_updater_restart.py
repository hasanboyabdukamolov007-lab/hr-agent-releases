"""2.4.5: paneldan yangilash ilovani albatta yopadi, o'rnatuvchi jurnal yozadi, yangi versiya oyna bilan ochiladi."""
from __future__ import annotations

import asyncio
import os
import time

import pytest

from recruiter import desktop, updater


@pytest.fixture()
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path))
    return tmp_path


def _installer(data):
    d = data / "updates"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "HR-Agent-Setup-9.9.9.exe"
    p.write_bytes(b"MZ")
    return p


_STARTED: list = []


class _Timer:
    def __init__(self, delay, fn):
        self.delay, self.fn, self.daemon = delay, fn, False

    def start(self):
        _STARTED.append(self)


def test_apply_forces_close_logs_and_arms_hard_exit(data, monkeypatch):
    monkeypatch.setattr(updater, "can_apply", lambda: True)
    monkeypatch.setattr(updater.threading, "Timer", _Timer)
    _STARTED.clear()
    calls, stopped = [], []
    exe = _installer(data)
    updater.apply(exe, lambda: stopped.append(1), reopen_panel=True, popen=lambda a, **kw: calls.append(a))
    args = calls[0]
    assert args[0] == str(exe)
    assert "/FORCECLOSEAPPLICATIONS" in args and "/AUTORELAUNCH" in args and "/VERYSILENT" in args
    assert f"/LOG={exe.with_suffix('.log')}" in args
    assert stopped == [1]
    t = _STARTED[0]
    assert t.daemon and t.delay == updater.EXIT_GRACE < 30     # o'rnatuvchi 30 s kutadi
    assert t.fn is updater._hard_exit
    assert updater.reopen_marker().exists()


def test_auto_update_does_not_reopen_window(data, monkeypatch):
    monkeypatch.setattr(updater, "can_apply", lambda: True)
    updater.reopen_marker().parent.mkdir(parents=True, exist_ok=True)
    updater.reopen_marker().write_text("old")
    updater.apply(_installer(data), None, popen=lambda a, **kw: None, exit_after=None)
    assert not updater.reopen_marker().exists()


def test_installer_start_failure_is_reported_and_app_keeps_running(data, monkeypatch):
    monkeypatch.setattr(updater, "can_apply", lambda: True)
    stopped = []

    def boom(a, **kw):
        raise OSError(740, "elevation")
    with pytest.raises(updater.UpdateError, match="installer_start"):
        updater.apply(_installer(data), lambda: stopped.append(1), reopen_panel=True, popen=boom, exit_after=None)
    assert stopped == [] and not updater.reopen_marker().exists()


def test_reopen_marker_is_read_once_and_expires(data):
    assert updater.consume_reopen_marker() is False
    m = updater.reopen_marker()
    m.parent.mkdir(parents=True, exist_ok=True)
    m.write_text("x")
    assert updater.consume_reopen_marker() is True
    assert updater.consume_reopen_marker() is False
    m.write_text("x")
    old = time.time() - 7200
    os.utime(m, (old, old))
    assert updater.consume_reopen_marker() is False and not m.exists()


def test_panel_install_passes_reopen(monkeypatch):
    seen = {}

    async def fake_download(rel, transport=None):
        return "x"
    monkeypatch.setattr(updater, "can_apply", lambda: True)
    monkeypatch.setattr(updater, "download", fake_download)
    monkeypatch.setattr(updater, "apply", lambda p, s, reopen_panel=False: seen.update(reopen=reopen_panel))
    u = updater.Updater(current="1.0.0")
    u.release = updater.Release(version="1.0.1", tag="v1.0.1", available=True, exe_url="https://x", sha_url="https://y")
    asyncio.run(u.install_now(reopen_panel=True))
    assert seen == {"reopen": True}


def test_background_relaunch_opens_window_after_panel_update(data, monkeypatch):
    m = updater.reopen_marker()
    m.parent.mkdir(parents=True, exist_ok=True)
    m.write_text("x")
    got = {}
    monkeypatch.setattr(desktop, "_port_free", lambda p: False)
    monkeypatch.setattr(desktop, "_is_ours", lambda p: True)
    monkeypatch.setattr(desktop, "_window_only", lambda p: got.setdefault("window", p) and 0)
    assert desktop.main(background=True) == 0
    assert "window" in got and not m.exists()


def test_background_start_without_marker_stays_hidden(data, monkeypatch):
    got = {}
    monkeypatch.setattr(desktop, "_port_free", lambda p: False)
    monkeypatch.setattr(desktop, "_is_ours", lambda p: True)
    monkeypatch.setattr(desktop, "_window_only", lambda p: got.setdefault("window", p) and 0)
    assert desktop.main(background=True) == 0
    assert got == {}


def test_version_change_is_announced_once(data):
    from recruiter import __version__
    from recruiter.settings import get_store
    store = get_store()
    shown = []

    class Tray:
        def notify(self, text, title):
            shown.append(text)
    assert desktop._announce_version(store, Tray()) is False        # birinchi o'rnatish: xabar yo'q
    store.set("_global", "last_version", "0.0.1")
    assert desktop._announce_version(store, Tray()) is True
    assert shown == [f"HR-Agent {__version__} versiyasiga yangilandi"]
    assert desktop._announce_version(store, Tray()) is False


def test_server_shutdown_is_bounded():
    from recruiter.__main__ import GRACEFUL_SHUTDOWN, server_config
    cfg = server_config(object(), "127.0.0.1", 1)
    assert cfg.timeout_graceful_shutdown == GRACEFUL_SHUTDOWN <= 10


def test_hung_agent_stop_does_not_block_shutdown(data, monkeypatch):
    from fastapi.testclient import TestClient

    from recruiter.runtime import Runtime
    from recruiter.web import app as web

    monkeypatch.setattr(web, "STOP_TIMEOUT", 0.2)
    rt = Runtime(autostart=False)

    async def hang():
        await asyncio.sleep(3600)
    rt.stop_all = hang
    t0 = time.monotonic()
    with TestClient(web.create_app(rt)):
        pass
    assert time.monotonic() - t0 < 5


def test_installer_force_closes_hung_app_without_killing_itself():
    from pathlib import Path
    iss = (Path(__file__).resolve().parents[1] / "packaging" / "hr_agent.iss").read_text(encoding="utf-8")
    assert "taskkill.exe'), '/F /IM HR-Agent.exe'" in iss
    assert "/T /IM" not in iss and "/F /T" not in iss
