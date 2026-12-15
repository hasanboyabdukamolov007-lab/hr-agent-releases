"""Rahbarning (HR boshlig'i) Telegramdagi ovozli xabari matnga o'giriladi va buyruq sifatida bajariladi. API chaqirmaydi."""
from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telethon.tl.types import User  # noqa: E402

from recruiter import media  # noqa: E402
from recruiter.core import Recruiter  # noqa: E402
from recruiter.settings import create_workspace, load_settings  # noqa: E402

OWNER = 111


class _Act:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class VoiceEvent:
    def __init__(self, sender: User, msg_id: int = 5):
        self._sender, self.raw_text, self.id = sender, "", msg_id
        self.is_private, self.is_group, self.chat_id = True, False, sender.id
        self.out = False
        self.responses: list[str] = []
        self.downloaded: list[str] = []

        async def download_media(file=None):
            p = Path(f"{file}.ogg")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"OggS")
            self.downloaded.append(str(p))
            return str(p)
        self.message = SimpleNamespace(id=msg_id, message="", voice=object(), video_note=None, audio=None, photo=None,
                                       document=None, sticker=None, gif=None, contact=None, geo=None, file=None,
                                       download_media=download_media)

    async def get_sender(self):
        return self._sender

    async def respond(self, text, **_):
        self.responses.append(text)


def _setup(monkeypatch, tmp_path, transcript):
    from recruiter.telegram_agent import TelegramAgent
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
    create_workspace("owner-voice", template="gift-master")
    s = replace(load_settings("owner-voice"), tg_api_id=1, tg_api_hash="x",
                tg_owner_ids=[OWNER])
    rec = Recruiter.create(s)
    tg = TelegramAgent(rec)
    tg.client.action = lambda *a, **k: _Act()  # type: ignore[assignment]
    handled: list[tuple[str, str]] = []

    async def fake_transcribe(_settings, path):
        assert Path(path).exists()
        return transcript

    async def fake_handle(chat, text):
        handled.append((chat, text))
        return SimpleNamespace(text="Bajarildi.", files=[])

    monkeypatch.setattr(media, "transcribe", fake_transcribe)
    monkeypatch.setattr(rec.admin, "handle", fake_handle)
    owner = User(id=OWNER, first_name="Boss", username="boss", bot=False, is_self=False)
    return tg, VoiceEvent(owner), handled


def test_owner_voice_is_transcribed_and_executed(monkeypatch, tmp_path):
    tg, ev, handled = _setup(monkeypatch, tmp_path, "yangi nomzodlar ro'yxatini ko'rsat")
    asyncio.run(tg.on_incoming(ev))
    assert handled == [(str(OWNER), "yangi nomzodlar ro'yxatini ko'rsat")]
    assert ev.responses[0] == "🎙 Eshitdim: yangi nomzodlar ro'yxatini ko'rsat"
    assert ev.responses[-1] == "Bajarildi."
    assert ev.downloaded, "ovoz fayli yuklab olinishi kerak"


def test_owner_voice_untranscribable_apologises(monkeypatch, tmp_path):
    tg, ev, handled = _setup(monkeypatch, tmp_path, None)
    asyncio.run(tg.on_incoming(ev))
    assert handled == []
    assert len(ev.responses) == 1
    assert "matnga o'gira olmadim" in ev.responses[0]
