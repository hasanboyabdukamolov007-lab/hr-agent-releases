# O'zgarishlar tarixi

Har bir versiya GitHub'da alohida PR bo'lib qo'shilgan. To'liq tafsilot — `docs/PLAN-3.0.md` va PR tavsiflarida.

## 3.0.0 — Universal agent

- **«Ustoz»** (faqat admin): agentni 5 qadamda ishga tushirish — kompaniya (nom, soha, manzil), rollar, AI kaliti (tekshirib saqlanadi), kanal (Telegram yoki boshqa), sinov xabari. Qadam faqat ma'lumot haqiqatan saqlanganda ✓ bo'ladi. Yangi o'rnatishda bosh sahifadan bir marta o'zi ochiladi, «Keyinroq» bosilsa ochilmaydi.
- **Kontaktlar**: barcha kanallardagi nomzodlar, rol suhbatlari va telefon qo'ng'iroqlari bitta odam kartasiga yig'iladi (telefon raqamining oxirgi 9 raqami, kanal va qo'ng'iroq bog'lanishi bo'yicha). Qidiruv va kanal filtri, umumiy yozishma tarixi, nomzod kartasi va suhbatga o'tish. Qo'ng'iroqlar faqat adminga ko'rinadi.
- 41 ta yo'riqnoma: «Ustoz» va «Kontaktlar» qo'llanmalari 4 tilda.
- 2.6.5 dan ko'chish testi: haqiqiy 2.6.5 kodi yaratgan ma'lumot papkasi (`tests/fixtures/data_265.zip`) ustida login, kompaniya, nomzodlar va yozishmalar saqlanishi tekshiriladi.
- README 3.0 ga yangilandi, ushbu fayl qo'shildi.

## 2.14.0 — Tarif va litsenziya

Tahrirlanadigan tariflar (Start, Biznes, Korporativ), oflayn Ed25519 litsenziya, 14 kun sinov + 7 kun qo'shimcha muddat, Payme va Click to'lov havolasi, sotuvchi rejimi va `python -m recruiter.billing.cli`. Ochiq kalit bo'lmasa hech qanday cheklov yo'q.

## 2.13.0 — «Qo'llanma»

38 ta yo'riqnoma 4 tilda (havola, qadamlar, narx, tekshirilgan sana), qidiruv, «?» tugmalari, admin bosganda ovozli va video variant (o'z kaliti bilan, narx oldindan).

## 2.12.0 — Telefon qo'ng'iroqlari

ElevenLabs ovozli agenti orqali kiruvchi qo'ng'iroqqa javob va rozilik bergan nomzodga chiquvchi qo'ng'iroq; Twilio/Telnyx/Zadarma yo'riqnomalari; qo'ng'iroq xulosasi nomzod kartasiga.

## 2.11.0 — Aloqa kanallari

Telegram bot, WhatsApp, Instagram Direct, Messenger, YouTube izohlari, e-pochta, sayt chati; Cloudflare Tunnel; webhook imzolari tekshiriladi.

## 2.10.0 — Konnektorlar va videodan skill

MCP konnektorlar (Notion, HubSpot, Google Sheets/Drive, Bitrix24, amoCRM yoki istalgan MCP), yozish rahbar tasdig'i bilan; videodan skill qoralamasi; skill fayllarini tahrirlash.

## 2.9.0 — Skillar va plaginlar

SKILL.md yuklash (admin tasdig'i bilan), API'siz shablon skillar (Word/Excel), ChatGPT/Claude/Gemini'ga tayyor matn bilan o'tish, `.hrplugin` import/eksport, chop etish fayli tekshiruvi.

## 2.8.0 — Cheksiz rollar

12 ta tayyor rol, o'z rolingizni tavsif yoki YAML'dan yaratish, kanal/kalit so'z/AI bo'yicha yo'naltirish, «Yozuvlar», suhbatni rahbarga uzatish.

## 2.7.0 — Istalgan AI provayder

Gemini, OpenAI, Claude, DeepSeek, Mistral, xAI, Groq, OpenRouter va OpenAI'ga mos server; eng arzon mos model, rasmiy narxlar, bitta ish uchun xarajat chegarasi, shifrlangan kalitlar.

## 2.6.5 va oldingilar

`.github/workflows/build-windows.yml` dagi reliz izohida va README bo'limlarida.
