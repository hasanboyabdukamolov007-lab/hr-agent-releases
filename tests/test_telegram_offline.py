"""Telegram qatlamini haqiqiy akkauntsiz (soxta hodisalar bilan) tekshirish. API chaqirmaydi.

Ishga tushirish:  python tests/test_telegram_offline.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from telethon.tl.types import User  # noqa: E402

from recruiter.core import Recruiter  # noqa: E402
from recruiter.settings import load_settings  # noqa: E402

OWNER = 111


def make_rec() -> Recruiter:
    s = replace(load_settings(), data_dir=Path(tempfile.mkdtemp()), tg_api_id=1, tg_api_hash="x", tg_owner_ids=[OWNER])
    rec = Recruiter.create(s)
    rec.cfg.company.reply_timing.debounce_seconds = 0.05
    return rec


def user(uid: int, username="nomzod") -> User:
    return User(id=uid, first_name="Ali", last_name="Valiyev", username=username, bot=False, is_self=False)


class FakeEvent:
    def __init__(self, sender, text, msg_id=1, private=True, out=False):
        self._sender, self.raw_text, self.id = sender, text, msg_id
        self.is_private, self.is_group, self.chat_id = private, not private, sender.id
        self.out = out
        self.message = SimpleNamespace(id=msg_id, message=text, voice=None, video_note=None, audio=None, photo=None,
                                       document=None, sticker=None, gif=None, contact=None, geo=None, file=None)
        self.responses: list[str] = []

    async def get_sender(self):
        return self._sender

    async def respond(self, text, **_):
        self.responses.append(text)


async def main() -> int:
    from recruiter.telegram_agent import TelegramAgent

    rec = make_rec()
    tg = TelegramAgent(rec)
    tg.me = user(999, "hr_bot")
    processed: list[int] = []

    async def fake_process(cid):  # LLM chaqirmasdan
        processed.append(cid)
        return None

    async def fake_is_new(_event):
        return True

    async def fake_ack(*_a, **_k):
        return None

    rec.process = fake_process          # type: ignore[assignment]
    tg._is_new_chat = fake_is_new        # type: ignore[assignment]
    tg.client.send_read_acknowledge = fake_ack  # type: ignore[assignment]
    ok = True

    # 1) Nomzod ketma-ket 3 ta xabar yozadi → debounce: bitta javob navbati
    u = user(501)
    for i, t in enumerate(["salom", "haydovchi", "ishi bormi"], 1):
        await tg.on_incoming(FakeEvent(u, t, msg_id=i))
    await asyncio.sleep(0.3)
    cand = rec.db.find_candidate("telegram", 501)
    msgs = rec.db.get_messages(cand["id"])
    c1 = len(msgs) == 3 and processed == [cand["id"]] and cand["full_name"] == "Ali Valiyev"
    print(("✔" if c1 else "✘"), "debounce: 3 xabar → 1 marta qayta ishlash", processed, len(msgs))
    ok &= c1

    # 2) HR shu akkauntdan qo'lda yozadi → AI to'xtaydi
    ev = FakeEvent(u, "Salom, men HR Dilshod, o'zim gaplashaman", msg_id=10, out=True)
    await tg.on_outgoing(ev)
    cand = rec.db.get_candidate(cand["id"])
    c2 = cand["ai_paused"] and rec.db.get_messages(cand["id"])[-1]["role"] == "hr"
    print(("✔" if c2 else "✘"), "inson HR aralashuvi → AI to'xtatildi")
    ok &= c2

    # 3) AI'ning o'z xabari (yuborish oynasida) aralashuv deb hisoblanmaydi
    rec.db.update_candidate(cand["id"], ai_paused=False)
    import time
    tg._sending_until[501] = time.time() + 10
    await tg.on_outgoing(FakeEvent(u, "AI javobi", msg_id=11, out=True))
    c3 = not rec.db.get_candidate(cand["id"])["ai_paused"]
    print(("✔" if c3 else "✘"), "AI o'z xabari aralashuv emas")
    ok &= c3

    # 4) To'xtatilgan chatga kelgan xabar — saqlanadi, lekin AI javob bermaydi
    rec.db.update_candidate(cand["id"], ai_paused=True)
    processed.clear()
    await tg.on_incoming(FakeEvent(u, "hali javob yo'qmi?", msg_id=12))
    await asyncio.sleep(0.2)
    c4 = processed == [] and rec.db.get_messages(cand["id"])[-1]["text"] == "hali javob yo'qmi?"
    print(("✔" if c4 else "✘"), "to'xtatilgan chat: xabar saqlandi, AI jim")
    ok &= c4

    # 5) Rahbar tezkor buyrug'i (/holat) — LLM'siz javob
    owner_ev = FakeEvent(user(OWNER, "boss"), "/holat", msg_id=20)

    class _Act:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False
    tg.client.action = lambda *a, **k: _Act()  # type: ignore[assignment]
    await tg.on_incoming(owner_ev)
    c5 = bool(owner_ev.responses) and "Rekruting holati" in owner_ev.responses[0]
    print(("✔" if c5 else "✘"), "rahbar /holat buyrug'i")
    ok &= c5

    # 6) Bot va guruh xabarlari e'tiborsiz
    bot = User(id=777, first_name="Bot", bot=True)
    await tg.on_incoming(FakeEvent(bot, "spam", msg_id=30))
    c6 = rec.db.find_candidate("telegram", 777) is None
    print(("✔" if c6 else "✘"), "bot xabari e'tiborsiz")
    ok &= c6

    # 7) Ovozli javob: Telegram'ga OGG/Opus ovozli xabar + matn izohi; ovoz yaratilmasa — oddiy matn
    from types import SimpleNamespace as NS

    from recruiter import media
    sent: list[tuple[str, dict]] = []

    async def fake_entity(_cand):
        return NS(id=501)

    async def fake_send_file(ent, f, **kw):
        sent.append(("file", {**kw, "head": f.getvalue()[:4]}))
        return NS(chat_id=501, id=900 + len(sent))

    async def fake_send_message(ent, text, **kw):
        sent.append(("text", {"text": text}))
        return NS(chat_id=501, id=900 + len(sent))

    async def fake_tts(_s, text, voice="Kore", _db=None):
        return b"\x00\x10" * 24000, 24000          # 1 soniyalik PCM

    async def no_tts(*_a, **_k):
        return None
    tg._entity = fake_entity                  # type: ignore[assignment]
    tg.client.send_file = fake_send_file      # type: ignore[assignment]
    tg.client.send_message = fake_send_message  # type: ignore[assignment]
    orig_tts = media.synthesize
    try:
        media.synthesize = fake_tts           # type: ignore[assignment]
        ext, as_voice = await tg.send_to_candidate(cand, "Rahmat! Qaysi tumanda yashaysiz?", voice=True)
        kind, kw = sent[-1]
        c7 = (as_voice and kind == "file" and kw["voice_note"] and kw["caption"] == "Rahmat! Qaysi tumanda yashaysiz?"
              and kw["head"] == b"OggS" and kw["attributes"][0].voice)
        print(("✔" if c7 else "✘"), "ovozli javob: OGG/Opus ovozli xabar + matn izohi")
        ok &= c7
        media.synthesize = no_tts             # type: ignore[assignment]
        rec.cfg.company.reply_timing.typing_min_seconds = rec.cfg.company.reply_timing.typing_max_seconds = 0
        ext, as_voice = await tg.send_to_candidate(cand, "Matnli javob", voice=True)
        c8 = not as_voice and sent[-1] == ("text", {"text": "Matnli javob"})
        print(("✔" if c8 else "✘"), "ovoz yaratilmasa — matn bilan javob (nomzod javobsiz qolmaydi)")
        ok &= c8
    finally:
        media.synthesize = orig_tts           # type: ignore[assignment]

    # 8) mirror rejimi: nomzod ovoz yuborsa — ovoz bilan, matn yozsa — matn bilan
    rec.voice_channels.add("telegram")
    rec.db.update_candidate(cand["id"], ai_paused=False)
    rec.db.add_message(cand["id"], "candidate", "[Ovozli xabar] salom", kind="voice")
    v1 = rec.wants_voice(rec.db.get_candidate(cand["id"]))
    rec.db.add_message(cand["id"], "candidate", "yozma savol")
    v2 = rec.wants_voice(rec.db.get_candidate(cand["id"]))
    rec.cfg.company.voice.replies = "never"
    rec.db.add_message(cand["id"], "candidate", "[Ovozli xabar] yana", kind="voice")
    v3 = rec.wants_voice(rec.db.get_candidate(cand["id"]))
    c9 = v1 and not v2 and not v3
    print(("✔" if c9 else "✘"), "ovoz rejimi: mirror / never")
    ok &= c9
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
