"""2.6.1: rahbar va bosh HR'ga xabarlardagi buyruq shablonlari monospace (bosilganda nusxalanadi)."""
import asyncio

from telethon import types

from recruiter import adplace, interviews, reports
from recruiter.telegram_agent import TelegramAgent

KANAL = ("Adminiga yozib narx va shartlarni so'rashim uchun: /kanal_ok <id> (masalan /kanal_ok 1). "
         "Kerak emas: /kanal_yoq <id>. To'lovni men qilmayman — narx kelsa, HR menejeridan so'rayman.")


def cmds(text):
    return [text[a:b] for a, b in reports.command_spans(text)]


def test_command_spans_kanal_message():
    assert cmds(KANAL) == ["/kanal_ok <id>", "/kanal_ok 1", "/kanal_yoq <id>"]


def test_command_spans_suhbat_examples():
    assert cmds(interviews.USAGE) == [
        "/suhbat <nomzod raqami> <vaqt>", "/suhbat 12 ertaga 15:00", "/suhbat 12 juma 11:00",
        "/suhbat 12 18.12.2026 10:30"] + cmds(interviews.USAGE)[4:]


def test_command_spans_skips_links_and_words():
    assert cmds("https://t.me/abc/12 va/yoki 1/2 · /tasdiq yoki /bekor") == ["/tasdiq", "/bekor"]
    assert cmds("/kanal_ok <id> [vakansiya] — ruxsat") == ["/kanal_ok <id> [vakansiya]"]
    assert cmds("tayyor: `/tasdiq` yoki /bekor") == ["/bekor"]   # allaqachon `...` ichida — tegilmaydi


def test_md_commands_and_utf16_entities():
    assert reports.md_commands("Masalan /kanal_ok 1.") == "Masalan `/kanal_ok 1`."
    text = "🔎 Topildi: /kanal_ok 3"
    (off, n), = reports.code_entities(text)
    assert (off, n) == (12, 11)          # 🔎 Telegram'da 2 birlik (UTF-16)
    assert text.encode("utf-16-le")[off * 2:(off + n) * 2].decode("utf-16-le") == "/kanal_ok 3"


def test_adplace_texts_have_copyable_commands():
    assert cmds(adplace.USAGE) == ["/kanallar", "/kanal_qidir", "/kanal_ok <id> [vakansiya]", "/kanal_yoq <id>",
                                   "/tolandi <id>", "/tolamaymiz <id>", "/reklama"]


class FakeClient:
    def __init__(self):
        self.sent = []

    async def send_message(self, target, text, **kw):
        self.sent.append((text, kw))


def agent():
    a = object.__new__(TelegramAgent)
    a.client = FakeClient()
    return a


def test_send_owner_plain_uses_code_entities():
    a = agent()
    asyncio.run(a._send_owner("owner", KANAL, []))
    (text, kw), = a.client.sent
    assert text == KANAL and "parse_mode" not in kw
    ents = kw["formatting_entities"]
    assert all(isinstance(e, types.MessageEntityCode) for e in ents)
    assert [KANAL[e.offset:e.offset + e.length] for e in ents] == ["/kanal_ok <id>", "/kanal_ok 1", "/kanal_yoq <id>"]


def test_send_owner_markdown_wraps_commands():
    a = agent()
    asyncio.run(a._send_owner("owner", "**Tayyor.** Saqlash: /tasdiq · bekor: /bekor", [], markdown=True))
    (text, kw), = a.client.sent
    assert kw["parse_mode"] == "md"
    assert text == "**Tayyor.** Saqlash: `/tasdiq` · bekor: `/bekor`"


def test_send_owner_no_commands_no_entities():
    a = agent()
    asyncio.run(a._send_owner("owner", "Bugun 3 ta yangi nomzod.", []))
    (text, kw), = a.client.sent
    assert kw["formatting_entities"] is None
