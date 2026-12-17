"""2.13.0: «Qo'llanmalar» markazi — har bir sozlama uchun oddiy matn, ovoz va video yo'riqnoma (uz / uz_cyrl / ru / en).

- content.py — panelning o'z yo'riqnomalari (AI kalit, Telegram akkaunt, rollar, skillar, zaxira …);
- center.py  — ularni kanallar, telefon va konnektorlar qo'llanmalari bilan bitta ro'yxatga yig'adi;
- narrate.py — qadamlarni ovozga aylantiradi (ElevenLabs ovozi yoki Gemini TTS), mijozning o'z kaliti bilan;
- video.py   — har qadam uchun slayd + ovoz + subtitr → MP4.

Ovoz va video mijoz kompyuterida, tugma bosilganda yaratiladi: matn bilan doim mos bo'ladi va keshda saqlanadi.
"""
