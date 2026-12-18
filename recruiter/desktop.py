"""Ish stoli rejimi: server orqa fonda, panel o'z oynasida (Windows'da WebView2), belgi soat yonida (tray).

24/7 ishlash uchun:
- Oyna yopilsa agent to'xtamaydi: dastur soat yonidagi belgida (tray) ishlashda davom etadi.
  To'liq chiqish — belgi menyusidagi «Chiqish». Tray ishlamasa — eski xatti-harakat (oyna yopilsa dastur tugaydi).
- `--background` — oyna ochilmaydi (Windows bilan birga avtoyuklashda shu bayroq bilan ishga tushadi).
- Server kutilmaganda to'xtasa, qayta ishga tushiriladi (5 s, 15 s, 1 daq, 5 daq kutib).
  Yangilanish o'rnatilayotganda yoki «Chiqish» bosilganda server ataylab to'xtaydi va dastur tugaydi.
- Ilova ikkinchi marta ochilsa — yangi server ko'tarilmaydi, mavjud panel oynasi ochiladi.
- pywebview/WebView2 bo'lmasa — panel odatiy brauzerda ochiladi.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from typing import Callable

from . import always_on
from . import instance
from .settings import get_store

log = logging.getLogger("recruiter.desktop")
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
TITLE = "HR-Agent"


def title() -> str:
    """3.7.0: alohida dastur (agent paketi) bo'lsa — oyna va belgi agent nomida."""
    try:
        from .handover import locked
        lock = locked(get_store()) or {}
    except Exception:  # noqa: BLE001
        lock = {}
    name = str(lock.get("name") or "").strip()
    try:                                  # 3.8.1: kompaniya o'z panel nomini qo'ygan bo'lsa — oyna shu nomda
        from .branding import login_name
        brand = login_name(get_store())
    except Exception:  # noqa: BLE001
        brand = ""
    if brand:
        return f"{name} — {brand}" if name and name != brand else brand
    return f"{name} — HR-Agent" if name else TITLE


RESTART_DELAYS = (5, 15, 60, 300)   # soniya
HEALTHY_AFTER = 600                 # shuncha ishlagan server qayta «sog'lom» hisoblanadi (kutish qayta boshlanadi)


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def _is_ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/auth/state", timeout=2) as r:
            if r.status != 200:
                return False
            data = json.loads(r.read(200_000).decode("utf-8", "replace"))
        # 3.10.0: shu portda boshqa o'rnatilgan nusxa (boshqa agent dasturi) ishlayotgan bo'lsa — u «biz» emas
        return isinstance(data, dict) and "setup" in data and (data.get("instance") or "") == instance.instance_id()
    except Exception:  # noqa: BLE001
        return False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


# ------------------------------------------------------------------ server nazoratchisi
class Supervisor:
    """Serverni alohida oqimda yuritadi va kutilmagan to'xtashda qayta ko'taradi."""

    def __init__(self, port: int, *, runner: Callable | None = None, sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.port = port
        self.ready = threading.Event()      # birinchi marta ishga tushdi (yoki umuman tusha olmadi)
        self.stopping = threading.Event()   # ataylab to'xtatilmoqda (yangilanish yoki «Chiqish»)
        self.finished = threading.Event()   # nazoratchi butunlay tugadi → dastur chiqishi mumkin
        self.restarts = 0
        self._app = None
        self._runner = runner or self._serve
        self._sleep = sleep or (lambda s: self.stopping.wait(s))
        self._clock = clock
        self._thread: threading.Thread | None = None

    def attach(self, app) -> None:
        """serve() chaqiradi: yangilanish so'ragan to'xtashni «ataylab» deb belgilaymiz."""
        self._app = app
        original = getattr(app.state, "request_shutdown", None)

        def request_shutdown() -> None:
            self.stopping.set()
            if original:
                original()
        app.state.request_shutdown = request_shutdown

    def _serve(self) -> None:
        from .__main__ import serve
        asyncio.run(serve(HOST, self.port, started=self.ready.set, on_app=self.attach))

    def stop(self) -> None:
        """«Chiqish»: serverni muloyim to'xtatadi (Telegram va qo'ng'iroqlar yopiladi)."""
        self.stopping.set()
        fn = getattr(getattr(self._app, "state", None), "request_shutdown", None)
        if fn:
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("Serverni to'xtatib bo'lmadi")

    def loop(self) -> None:
        attempt = 0
        try:
            while not self.stopping.is_set():
                started = self._clock()
                try:
                    self._runner()
                    if self.stopping.is_set():
                        break
                    log.error("Server kutilmaganda to'xtadi")
                except BaseException:  # noqa: BLE001 — uvicorn port band bo'lsa SystemExit chiqaradi
                    if self.stopping.is_set():
                        break
                    log.exception("Server xato bilan to'xtadi")
                self.ready.set()
                if self._clock() - started >= HEALTHY_AFTER:
                    attempt = 0
                delay = RESTART_DELAYS[min(attempt, len(RESTART_DELAYS) - 1)]
                attempt += 1
                self.restarts += 1
                log.warning("Server %s soniyadan keyin qayta ishga tushiriladi (%s-urinish)", delay, attempt)
                self._sleep(delay)
        finally:
            self.ready.set()
            self.finished.set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self.loop, name="hr-agent-server", daemon=True)
        self._thread.start()


# ------------------------------------------------------------------ panel oynasi
_window = None


def _close_windows() -> None:
    try:
        import webview
        for w in list(webview.windows):
            w.destroy()
    except Exception:  # noqa: BLE001
        pass


def _allow_downloads(webview) -> None:
    """3.7.1: pywebview sukut bo'yicha yuklab olishni bekor qiladi (arxiv, Word anketa, eksportlar yuklanmasdi).
    Yoqilsa, havola bosilganda Windows «Saqlash» oynasi chiqadi."""
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
    except Exception:  # noqa: BLE001  (eski pywebview'da bu sozlama yo'q)
        log.warning("pywebview yuklab olishni yoqib bo'lmadi", exc_info=True)


def _open_window(url: str) -> bool:
    global _window
    try:
        import webview  # pywebview
    except Exception:  # noqa: BLE001
        log.warning("pywebview yo'q — panel brauzerda ochiladi")
        return False
    try:
        _allow_downloads(webview)
        _window = webview.create_window(title(), url, width=1360, height=860, min_size=(1024, 640), text_select=True)
        webview.start(private_mode=False, storage_path=str(get_store().path.parent / "webview"))
        return True
    except Exception:  # noqa: BLE001
        log.exception("Oyna ochilmadi — brauzerga o'tamiz")
        return False
    finally:
        _window = None


def _show_own_window() -> bool:
    w = _window
    if w is None:
        return False
    try:
        w.restore()
        w.show()
        return True
    except Exception:  # noqa: BLE001
        return False


def _spawn_panel(port: int) -> None:
    """Alohida jarayonda faqat panel oynasini ochadi (asosiy jarayonning oynasi yopilgan bo'lsa)."""
    cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "recruiter"]
    try:
        subprocess.Popen(cmd + ["--attach", str(port)], close_fds=True)
    except Exception:  # noqa: BLE001
        log.exception("Panel oynasini ochib bo'lmadi — brauzerda ochamiz")
        webbrowser.open(f"http://{HOST}:{port}/")


def _watch_server(port: int) -> None:
    """Faqat-oyna jarayoni: server yo'qolsa (yangilanish o'rnatilmoqda) oynani yopamiz — o'rnatuvchi kutib qolmasin."""
    def loop() -> None:
        misses = 0
        while True:
            time.sleep(5)
            misses = 0 if _is_ours(port) else misses + 1
            if misses >= 2:
                _close_windows()
                return
    threading.Thread(target=loop, name="server-watch", daemon=True).start()


def _window_only(port: int) -> int:
    url = f"http://{HOST}:{port}/"
    _watch_server(port)
    if not _open_window(url):
        webbrowser.open(url)
    return 0


# ------------------------------------------------------------------ soat yonidagi belgi (tray)
def _tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(37, 99, 235, 255))
    d.rectangle((18, 16, 24, 48), fill="white")
    d.rectangle((40, 16, 46, 48), fill="white")
    d.rectangle((18, 29, 46, 35), fill="white")
    return img


def _start_tray(on_open: Callable[[], None], on_exit: Callable[[], None]):
    """Belgini alohida oqimda ishga tushiradi. Ishlamasa None (masalan, pystray yo'q)."""
    if sys.platform != "win32":
        return None
    try:
        import pystray
        icon = pystray.Icon(
            instance.app_name(), _tray_image(), f"{title()} — agent ishlayapti"[:120],
            menu=pystray.Menu(
                pystray.MenuItem("Panelni ochish", lambda _i, _m: on_open(), default=True),
                pystray.MenuItem("Chiqish (agent to'xtaydi)", lambda _i, _m: on_exit()),
            ))
    except Exception:  # noqa: BLE001
        log.exception("Soat yonidagi belgi yaratilmadi")
        return None
    threading.Thread(target=icon.run, name="tray", daemon=True).start()
    return icon


def _notify(icon, text: str) -> None:
    try:
        icon.notify(text, title())
    except Exception:  # noqa: BLE001
        pass


def _announce_version(store, tray) -> bool:
    """Yangilanishdan keyingi birinchi ishga tushishda soat yonida xabar: fonda yangilangani ko'rinadi."""
    from . import __version__
    last = store.get("_global", "last_version", None)
    if last != __version__:
        store.set("_global", "last_version", __version__)
    if last and last != __version__:
        if tray is not None:
            _notify(tray, f"HR-Agent {__version__} versiyasiga yangilandi")
        log.info("Yangilandi: %s → %s", last, __version__)
        return True
    return False


# ------------------------------------------------------------------ kirish nuqtasi
def main(background: bool = False, attach: int | None = None) -> int:
    if attach:
        return _window_only(attach)
    from .updater import consume_reopen_marker
    if background and consume_reopen_marker():
        background = False      # paneldan bosilgan yangilanishdan keyin yangi versiya oynasi bilan ochiladi
    store = get_store()
    try:                                         # 3.7.0: o'rnatuvchi qo'ygan agent paketi — oyna nomi to'g'ri bo'lsin
        from .handover import apply_pending
        apply_pending(store)
    except Exception:  # noqa: BLE001
        log.exception("Agent paketi ochilmadi")
    base = instance.default_port(DEFAULT_PORT)
    port = int(store.get("_global", "port", base) or base)
    if not _port_free(port):
        if _is_ours(port):                       # ilova allaqachon ishlayapti
            return 0 if background else _window_only(port)
        port = _free_port()                       # port boshqa dastur bilan band

    always_on.state_flags["background"] = background
    always_on.start_keep_awake_thread()
    sup = Supervisor(port)
    sup.start()
    url = f"http://{HOST}:{port}/"

    def open_panel() -> None:
        if not _show_own_window():
            _spawn_panel(port)

    def exit_all() -> None:
        log.info("Foydalanuvchi dasturdan chiqdi (belgi menyusi)")
        sup.stop()
        _close_windows()

    tray = _start_tray(open_panel, exit_all)
    always_on.state_flags["tray"] = tray is not None
    _announce_version(store, tray)

    def finish() -> int:
        try:
            sup.finished.wait()
        except KeyboardInterrupt:
            sup.stop()
            sup.finished.wait(20)
        _close_windows()
        if tray is not None:
            try:
                tray.stop()
            except Exception:  # noqa: BLE001
                pass
        return 0

    # Server butunlay to'xtasa (yangilanish yoki «Chiqish») panel oynasi ham yopiladi
    threading.Thread(target=lambda: (sup.finished.wait(), _close_windows()), name="close-on-exit",
                     daemon=True).start()

    sup.ready.wait(60)
    if background:
        return finish()
    if _open_window(url):
        if tray is None and not sup.finished.is_set():   # belgi yo'q → eski xatti-harakat: oyna yopilsa dastur tugaydi
            sup.stop()
            sup.finished.wait(20)
            return 0
        if not sup.finished.is_set():
            _notify(tray, "Agent fonda ishlashda davom etadi. To'liq chiqish: belgi menyusi → «Chiqish».")
        return finish()
    webbrowser.open(url)                          # brauzer rejimi: server ishlab turadi
    return finish()
