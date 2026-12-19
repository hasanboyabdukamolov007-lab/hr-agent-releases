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

    async def fake_transcribe(_settings, path, _db=None):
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


# ------------------------------------------------------------ rahbarga ovozli xabar
from recruiter import admin, reports  # noqa: E402
from recruiter.admin import AdminReply  # noqa: E402


def _voice_setup(monkeypatch, tmp_path, transcript="holat qanday", reply=None, mode="mirror"):
    tg, ev, handled = _setup(monkeypatch, tmp_path, transcript)
    rec = tg.rec
    if mode != "mirror":
        rec.set_owner_voice(mode)
    spoken: list[str] = []
    sent: list[dict] = []
    texts: list[tuple] = []

    async def fake_tts(_s, text, voice="Kore", _db=None, speed=None):  # 3.13.0: speed
        spoken.append(text)
        return b"\x00\x01" * 24000, 24000

    async def fake_send_file(target, f, **kw):
        sent.append({"target": target, **kw})
        return SimpleNamespace(chat_id=getattr(target, "id", target), id=len(sent))

    async def fake_send_message(target, text, **kw):
        texts.append((target, text))
        return SimpleNamespace(chat_id=getattr(target, "id", target), id=100 + len(texts))

    monkeypatch.setattr(media, "synthesize", fake_tts)
    monkeypatch.setattr(media, "pcm_to_ogg_opus", lambda pcm, rate: b"OggS-fake")
    tg.client.send_file = fake_send_file  # type: ignore[assignment]
    tg.client.send_message = fake_send_message  # type: ignore[assignment]
    if reply is not None:
        async def fake_handle(chat, text):
            handled.append((chat, text))
            return reply
        monkeypatch.setattr(rec.admin, "handle", fake_handle)
    return tg, ev, handled, spoken, sent, texts


def _text_event(sender, text):
    ev = VoiceEvent(sender)
    ev.raw_text = text
    ev.message.voice = None
    return ev


def test_owner_voice_message_gets_voice_reply(monkeypatch, tmp_path):
    rep = AdminReply("📊 **Holat**: 3 ta nomzod saralandi.")
    tg, ev, _h, spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=rep)
    asyncio.run(tg.on_incoming(ev))
    assert spoken == ["Holat: 3 ta nomzod saralandi."]   # emoji va markdown o'qilmaydi
    assert len(sent) == 1 and sent[0]["voice_note"] is True
    assert ev.responses[-1] == rep.text                 # to'liq matn ham qoladi


def test_owner_text_asking_for_voice_gets_voice(monkeypatch, tmp_path):
    owner = User(id=OWNER, first_name="Boss", username="boss", bot=False, is_self=False)
    rep = AdminReply("Bugun 2 ta yangi nomzod bor.", voice=True)
    tg, _ev, _h, spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=rep)
    ev = _text_event(owner, "hisobotni ovozli xabar qilib yubor")
    asyncio.run(tg.on_incoming(ev))
    assert spoken and sent and sent[0]["voice_note"] is True


def test_owner_plain_text_stays_text(monkeypatch, tmp_path):
    owner = User(id=OWNER, first_name="Boss", username="boss", bot=False, is_self=False)
    tg, _ev, _h, spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=AdminReply("Hammasi joyida."))
    ev = _text_event(owner, "holat qanday")
    asyncio.run(tg.on_incoming(ev))
    assert spoken == [] and sent == [] and ev.responses == ["Hammasi joyida."]


def test_owner_voice_never_mode(monkeypatch, tmp_path):
    tg, ev, _h, spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=AdminReply("ok"), mode="never")
    asyncio.run(tg.on_incoming(ev))      # rahbar ovoz yubordi, lekin "hech qachon" — javob matn
    assert spoken == [] and sent == []


def test_explicit_voice_ask_overrides_never_mode(monkeypatch, tmp_path):
    """"Hech qachon" sozlamasi bo'lsa ham, rahbar aniq "ovozli yubor" desa — shu javob ovozli ketadi."""
    owner = User(id=OWNER, first_name="Boss", username="boss", bot=False, is_self=False)
    tg, _ev, _h, spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=AdminReply("ok", voice=True),
                                                 mode="never")
    asyncio.run(tg.on_incoming(_text_event(owner, "menga ovozli xabar yubor")))
    assert spoken and sent and sent[0]["voice_note"] is True
    assert tg.rec.cfg.company.voice.owner == "never"     # sozlama o'zgarmaydi


def test_voice_asked_but_tts_failed_explains(monkeypatch, tmp_path):
    """Ovoz so'ralgan, lekin yaratilmadi — rahbar jimlikni emas, sababini ko'radi."""
    owner = User(id=OWNER, first_name="Boss", username="boss", bot=False, is_self=False)
    tg, _ev, _h, _spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=AdminReply("Natija.", voice=True))

    async def broken_tts(*a, **k):
        return None
    monkeypatch.setattr(media, "synthesize", broken_tts)
    ev = _text_event(owner, "ovozli xabar qilib yubor")
    asyncio.run(tg.on_incoming(ev))
    assert sent == [] and ev.responses[0] == "Natija." and ev.responses[-1] == admin.VOICE_FAILED


def test_notifications_are_voiced_only_when_always(monkeypatch, tmp_path):
    tg, _ev, _h, spoken, sent, texts = _voice_setup(monkeypatch, tmp_path)
    asyncio.run(tg.notify("✅ Topshiriq #3 tayyor: 6 ta saralangan nomzod.", []))
    assert spoken == [] and sent == [] and len(texts) == 1
    tg.rec.set_owner_voice("always")
    asyncio.run(tg.notify("✅ Topshiriq #3 tayyor: 6 ta saralangan nomzod.", []))
    assert spoken == ["Topshiriq #3 tayyor: 6 ta saralangan nomzod."]
    assert sent[0]["voice_note"] is True and sent[0]["target"] == OWNER and len(texts) == 2


def test_voice_failure_falls_back_to_text(monkeypatch, tmp_path):
    tg, ev, _h, _spoken, sent, _t = _voice_setup(monkeypatch, tmp_path, reply=AdminReply("Natija tayyor."))

    async def broken_tts(*a, **k):
        return None
    monkeypatch.setattr(media, "synthesize", broken_tts)
    asyncio.run(tg.on_incoming(ev))
    assert sent == [] and ev.responses[-1] == "Natija tayyor."


def test_voice_reply_tool_sets_reply_and_persists_mode(monkeypatch, tmp_path):
    tg, *_ = _voice_setup(monkeypatch, tmp_path)
    rec = tg.rec
    agent = admin.AdminAgent(rec) if not hasattr(rec, "admin") else rec.admin

    async def fake_run_tools(*, handler, **_):
        out = await handler("voice_reply", {"mode": "always"})
        assert "ovozli" in out
        return "Bugun yangi nomzod yo'q."
    monkeypatch.setattr(rec.llm, "run_tools", fake_run_tools)
    rep = asyncio.run(agent.__class__.handle(agent, str(OWNER), "bundan keyin hisobotlarni ovozda yubor"))
    assert rep.voice is True and rep.text == "Bugun yangi nomzod yo'q."
    assert rec.cfg.company.voice.owner == "always"


def test_asks_for_voice_detection():
    yes = ["hisobotni ovozli xabar qilib yubor", "menga ovozli xabar jo'nat", "ovozda ayt", "ovoz bilan javob ber",
           "пришли голосовое", "ответь голосом", "send me a voice message", "menga ovoz yubor",
           "menga ovozli xabar yubora olasanmi?", "овозли хабар юбор", "озвучь отчёт", "ovozli hisobot tashla"]
    no = ["holat qanday", "12-nomzodning ovozli xabarini ko'rsat", "nomzodga ovozli xabar yubor",
          "ovozli qo'ng'iroqlar ro'yxati", "ovozli xabar yuborma", "ovozli javobni o'chir", "ovoz kerak emas",
          "не присылай голосовые", "don't send voice", "ovoz sozlamalari qayerda"]
    assert all(admin.asks_for_voice(t) for t in yes), [t for t in yes if not admin.asks_for_voice(t)]
    assert not any(admin.asks_for_voice(t) for t in no), [t for t in no if admin.asks_for_voice(t)]


def test_speakable_cleans_and_shortens():
    t = "✅ **Reja #1**\n- 1. Bazani tekshirish ✓\nHavola: https://t.me/x?start=1"
    assert reports.speakable(t) == "Reja #1\n1. Bazani tekshirish\nHavola: havola"
    long = ("Bu uzun hisobot gapi. " * 200).strip()
    s = reports.speakable(long, limit=300)
    assert len(s) < 340 and s.endswith("Qolgani matnda yozilgan.")


def test_old_voice_refusals_are_dropped_from_history():
    """Eski versiya "ovozli xabar yubora olmayman" degan bo'lsa — AI buni takrorlamasligi uchun tarixdan olinadi."""
    hist = [{"role": "user", "content": "menga ovozli xabar yubor"},
            {"role": "assistant", "content": "Kechirasiz, men ovozli xabar yubora olmayman, faqat matn yozaman."},
            {"role": "user", "content": "nechta nomzod bor"}, {"role": "assistant", "content": "5 ta."},
            {"role": "user", "content": "voice please"}, {"role": "assistant", "content": "Sorry, I can't send voice messages."},
            {"role": "user", "content": "голосом"}, {"role": "assistant", "content": "Я не могу отправлять голосовые."}]
    assert admin.without_voice_refusals(hist) == hist[2:4]


def test_admin_prompt_says_voice_is_possible(monkeypatch, tmp_path):
    from recruiter import prompts
    tg, *_ = _voice_setup(monkeypatch, tmp_path)
    assert "voice_reply" in tg.rec.admin.system and "yubora OLASAN" in tg.rec.admin.system
    assert "voice_reply" not in prompts.admin_system(tg.rec.cfg)    # rejalovchida bu vosita yo'q
