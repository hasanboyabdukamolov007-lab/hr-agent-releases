# HR-Agent 3.0 — «Universal agent» qurish rejasi

> Holat: **reja** (kod hali yozilmagan). Asos: `main` = v2.6.5 (`428cedd`).
> Yozilgan sana: 2026-12-16. Narx va qoidalar shu sanada tekshirilgan, manbalari 12-bo'limda.
> Bu fayl ish boshlanishidan oldin yoziladi va har bir bosqich PR'i shu rejaga bog'lanadi.
> Rejadan chetga chiqilsa, avval shu fayl yangilanadi, keyin kod.

---

## 1. Maqsad

HR-Agent hozir bitta ishni qiladi: Telegram orqali nomzod topadi, suhbatlashadi, baholaydi.
3.0 da u **istalgan kompaniya uchun istalgan lavozimdagi yordamchi**ga aylanadi:

| Hozir (2.6.5) | 3.0 |
|---|---|
| Faqat HR rekruter | Cheksiz rollar: HR, savdo menejeri, kotib, mijozlarga xizmat, grafik dizayner yordamchisi, nazoratchi va boshqalar. HR — rollardan biri |
| Faqat Gemini | Gemini, OpenAI (ChatGPT), Anthropic (Claude), DeepSeek, Groq, Mistral, OpenRouter, xAI va OpenAI'ga mos har qanday API — mijozning o'z kaliti bilan |
| Ichki 9 ta HR skill | Skill yuklash (Claude skill formati), shablonlar (API'siz ishlaydi), videodan skill o'rganish |
| — | Konnektorlar (MCP) va plaginlar |
| Faqat Telegram | Telegram + WhatsApp + Instagram + Facebook Messenger + YouTube izohlari + e-pochta + sayt chati |
| Telegram qo'ng'iroqlari | + oddiy telefon raqamiga kelgan qo'ng'iroqlarga javob |
| Gemini ovozi | + ElevenLabs ovozlari |
| Matnli yordam | Har bir sozlama uchun matn + audio + video qo'llanma (o'zbek, ўзбек, русский, English) |
| — | Tariflar shabloni, to'lov tizimi sozlamasi (Payme, Click) |
| — | AI ilovalarga tayyor prompt topshirish (ChatGPT, Claude, Gemini) |

**Asosiy mezonlar** (buyurtmachi bergan): aniqlik, tezlik, qulaylik, sifat, tushunarlilik, ijodiylik,
samaradorlik, soddalik, tartib, chiroy, professionallik, moslashuvchanlik, ommaboplik, yuqori daromad.

Ulardan kelib chiqadigan qat'iy qoidalar:

1. **Eski ma'lumot buzilmaydi.** 2.6.5 dagi har bir ish joyi, nomzod, sozlama, kalit 3.0 ga o'zi ko'chadi (migratsiya), HR ishi avvalgidek davom etadi.
2. **Pauza hamma narsani to'xtatadi.** 2.6.5 da tuzatilgan `owner_paused` tekshiruvi har bir yangi kanal, rol, konnektor va qo'ng'iroq oqimiga ham qo'yiladi va testlanadi.
3. **Hech narsa to'qib chiqarilmaydi.** Narx, havola, ko'rsatma — faqat rasmiy manbadan, sanasi bilan. Bilmagan narsani agent «bilmayman, mana qayerdan tekshirsa bo'ladi» deydi.
4. **Platforma qoidalari buzilmaydi.** Rasmiy API bo'lmagan joyga «aylanma yo'l» qilinmaydi (8-bo'lim).
5. **Har bir bosqich alohida PR**, testlar o'tadi, panel skrinshotlari bilan. Birlashtirish (merge) va reliz — buyurtmachi qadami.

---

## 2. Hozirgi holat (2.6.5) — nimaga tayanamiz

- Python 3.12, FastAPI panel (`recruiter/web/app.py`, ~96 yo'l), vanilla JS (`app.js`, `i18n.js`, `app.css`), pywebview desktop, PyInstaller + Inno Setup (GitHub Actions «Windows o'rnatuvchi»).
- AI: faqat `gemini.py` (REST), `llm.py` Gemini bo'lmagan modelni rad etadi. `LLM._guard` — pauza, kunlik byudjet, kvota. Narxlar `pricing.py`.
- Ma'lumot: har ish joyi uchun `recruiter.db` (SQLite: candidates, messages, evaluations, events, kv, tasks, scheduled_calls, posts, plans, files, ad_channels, usage), umumiy `app.db` (foydalanuvchilar, sessiyalar, sozlamalar). Maxfiy qiymatlar `store.seal()` — Windowsda DPAPI.
- Kanal tushunchasi allaqachon bor: `Recruiter.ingest(channel, external_id, ...)`, `senders[channel]`, `file_senders`, `voice_channels`. Yangi kanallar shu joyga ulanadi — yadro qayta yozilmaydi.
- Skillar: `recruiter/skills/<nom>/SKILL.md` (frontmatter + metodika), ish joyida `skills/` papkasi.
- Telegram qo'ng'iroqlari: `voicecall.py` (py-tgcalls + Gemini Live), `callsched.py`.

**Topilgan zaiflik:** `store.seal()` DPAPI ishlamasa `b64:` ga tushadi — bu shifrlash emas. 3.0 da tuzatiladi (1-faza).

---

## 3. Arxitektura 3.0

```
                ┌──────────────────────── Panel (FastAPI + JS) ────────────────────────┐
                │ Bosh sahifa · Suhbat · Vazifalar · Kontaktlar · Rollar · Skillar ·    │
                │ Kanallar · Qo'ng'iroqlar · Konnektorlar · Qo'llanmalar · Sozlamalar   │
                └───────────────────────────────┬───────────────────────────────────────┘
                                                │
 Kanallar (kirish/chiqish)          ┌───────────▼────────────┐        AI provayderlar
 Telegram (bot, akkaunt)  ─────────►│      Router            │        recruiter/providers/
 WhatsApp Cloud API       ─────────►│  kontakt → thread →    │──────► gemini · openai_compat ·
 Instagram DM             ─────────►│  qaysi rol javob beradi│        anthropic · (eleven: ovoz)
 Messenger                ─────────►└───────────┬────────────┘
 YouTube izohlari         ─────────►            │
 E-pochta (IMAP/SMTP)     ─────────►┌───────────▼────────────┐        Skillar va shablonlar
 Sayt chati (widget)      ─────────►│      RoleAgent         │◄────── recruiter/skills/ + ish joyi
 Telefon (ElevenLabs)     ◄────────►│ persona + bilim baza + │        Konnektorlar (MCP)
                                    │ rol skillari + asboblar│◄────── recruiter/connectors/
                                    └───────────┬────────────┘
                                                │ HR roli = hozirgi Interviewer/Evaluator/Sourcer
                                                ▼
                                  SQLite (recruiter.db + yangi jadvallar)
```

Uch qatlam:

1. **Provayder qatlami** — qaysi AI ishlatilishidan qat'i nazar bir xil interfeys (`parse`, `text`, `run_tools`, `transcribe`, `speak`).
2. **Rol qatlami** — `RoleAgent`: rol paketi (persona, vazifa, ohang, chegaralar, skillar, asboblar ro'yxati) + kompaniya bilim bazasi. HR roli hozirgi kodni o'rab oladi, uni buzmaydi.
3. **Kanal qatlami** — har bir kanal bitta adapter: xabarni qabul qiladi → `ingest()` → javobni o'z platformasiga jo'natadi.

---

## 4. Bosqichlar

Har bosqich — alohida tarmoq (`claude/v3-…`) va alohida PR. Ketma-ketlik muhim: keyingi bosqich oldingisiga tayanadi.

### Faza 0 — Reja (shu PR)
- `docs/PLAN-3.0.md` (shu fayl). Kod o'zgarmaydi.

### Faza 1 — AI provayderlar va kalitlar xavfsizligi → v2.7.0
**Nima:** istalgan provayder kaliti bilan ishlash, eng arzon rasmiy modelni avtomatik tanlash, vazifa bo'yicha xarajat chegarasi.

Fayllar:
- `recruiter/providers/__init__.py` — `Provider` protokoli, ro'yxat, model katalogi.
- `recruiter/providers/gemini.py` — hozirgi `gemini.py` shu yerga ko'chadi (eski import yo'li saqlanadi).
- `recruiter/providers/openai_compat.py` — OpenAI Chat Completions formati: OpenAI, DeepSeek, Groq, Mistral, OpenRouter, xAI, Together va «o'z manzilim» (base URL + kalit). Bitta adapter — ko'p provayder.
- `recruiter/providers/anthropic.py` — Anthropic Messages API (rasmiy `anthropic` Python SDK orqali).
- `recruiter/providers/catalog.py` — modellar, imkoniyatlari (matn, rasm, audio, video, asboblar, JSON) va narxlari, manba + sana bilan. `pricing.py` shu katalogdan o'qiydi.
- `recruiter/llm.py` — Gemini'ga bog'liqlik olib tashlanadi; `_guard` (pauza, byudjet, kvota) har provayder uchun ishlaydi.
- `recruiter/store.py` — kalit saqlash.

Avtomatik tanlash qoidasi («Avto» rejim):
1. Vazifa turi aniqlanadi: oddiy javob / tahlil / uzun matn / rasm / audio / video / asbob chaqirish.
2. Kaliti bor provayderlar ichidan shu imkoniyatga ega **eng arzon rasmiy tarif** tanlanadi.
3. Natija sifat tekshiruvidan o'tmasa (JSON buzuq, javob bo'sh) — bir pog'ona qimmatroq modelga qayta yuboriladi, xarajat jurnalga yoziladi.
4. Har vazifa uchun **narx chegarasi** (masalan, $0.05): oshsa — to'xtaydi, rahbardan so'raydi.
5. Foydalanuvchi har bir rol uchun modelni qo'lda ham tanlay oladi.

Narxlar katalogda saqlanadi va panelda ko'rinadi. Masalan (2026-12-16 holatiga, 1 mln token uchun kirish/chiqish):
Anthropic Claude Haiku 5.5 — $0.10 / $0.50; Claude Sonnet 5.5 — $2 / $10; Claude Opus 5.5 — $4 / $20.
Gemini narxlari 2.6.5 dagi `pricing.py` dan olinadi. OpenAI, DeepSeek va boshqalarning narxi shu fazada
rasmiy sahifalaridan olinib, manba + sana bilan katalogga yoziladi; tasdiqlanmagani «taxminiy» deb belgilanadi (2.6.5 dagi `source` tizimi kabi).

Kalitlar xavfsizligi:
- DPAPI ishlamasa `b64:` o'rniga **AES-GCM** (kalit — Windows foydalanuvchi profilida saqlanadigan tasodifiy 256-bit; `cryptography` kutubxonasi). Eski `b64:` qiymatlar birinchi ishga tushishda qayta shifrlanadi.
- Kalit panelda faqat oxirgi 4 belgisi bilan ko'rinadi, logga yozilmaydi, eksport faylga tushmaydi.
- «Kalitni tekshirish» tugmasi: eng arzon so'rov bilan tekshiradi va qaysi modellarga ruxsat borligini ko'rsatadi.

Testlar: har provayder uchun soxta HTTP javoblar (`httpx.MockTransport`), avto-tanlash jadvali, narx chegarasi, pauza → `AIPausedError` hamma provayderda, eski `b64:` → AES migratsiyasi.

### Faza 2 — Rollar va universal agent → v2.8.0
**Nima:** cheksiz rollar; har rol o'z kanallari va o'z bilim bazasi bilan.

Fayllar:
- `recruiter/roles/` — rol paketlari (YAML + markdown): `role.yaml` (nomi, maqsadi, ohangi, kim bilan gaplashadi, nima qila oladi / qila olmaydi, qachon rahbarga uzatadi, kerakli skillar, asboblar), `persona.md`, `faq.md`.
- `recruiter/agent.py` — `RoleAgent`: rol + kompaniya bilimi + suhbat tarixi + asboblar bilan javob beradi.
- `recruiter/router.py` — kelgan xabarni qaysi rolga berishni hal qiladi (kanal sozlamasi → kalit so'zlar → AI tasnifi → standart rol).
- `recruiter/tools.py` — rollar uchun umumiy asboblar: bilim bazasidan qidirish, lid/vazifa yaratish, rahbarga xabar, fayl yuborish, qo'ng'iroq rejalash, shablonni ishga tushirish, prompt topshirish, konnektor asboblari.
- HR roli: `Interviewer`, `Evaluator`, `Sourcer`, `Intake` o'z joyida qoladi, `roles/hr-rekruter/` ular uchun o'rov. HR xulq-atvori o'zgarmasligi testlar bilan qotiriladi.

Boshlang'ich rollar katalogi (har biri tahrirlanadi, nusxa olinadi, yangisini noldan yaratish mumkin; panelda «Rol yaratish» ustasi AI yordamida yangi rol paketini yozib beradi):

| Rol | Asosiy ishi |
|---|---|
| HR rekruter | Hozirgi barcha HR ishi |
| Savdo menejeri | Lidni qabul qilish, ehtiyojni aniqlash, narx/taklif, CRM'ga yozish, qayta aloqa |
| Kotib / ofis menejeri | Qo'ng'iroq va xabarlarni qabul qilish, uchrashuv yozish, eslatma, hujjat tayyorlash |
| Mijozlarga xizmat operatori | FAQ, buyurtma holati, shikoyatni qabul qilish va rahbarga uzatish |
| Grafik dizayner yordamchisi | TZ olish, maket o'lchamlari, chop etishga tayyorlik tekshiruvi (5-bo'lim) |
| Nazoratchi (ijro va sifat) | Vazifa muddatlari, hisobotlarni yig'ish, kechikkanlarga eslatma, rahbarga xulosa |
| Marketing / SMM menejeri | Post rejasi, izohlarga javob, kontent g'oyalari |
| Buxgalter yordamchisi | Hisob-faktura eslatmalari, to'lov holati, hujjat so'rash (maslahat emas) |
| Logistika dispetcheri | Yetkazish holati, haydovchi bilan aloqa, marshrut eslatmalari |
| Qabulxona / bron | Navbat, vaqt band qilish, tasdiqlash |
| O'quv kuratori | Yangi xodim adaptatsiyasi, test, savol-javob |
| Ombor / inventar | Qoldiq so'rovi, kam qolgan tovar haqida ogohlantirish |

Chegaralar (har rolga yozilgan): yuridik, tibbiy, moliyaviy maslahat bermaydi — hujjat tayyorlaydi va mutaxassisga yo'naltiradi;
pul o'tkazish, shartnoma imzolash, narxni tasdiqlash kabi qadamlar faqat rahbar tasdig'i bilan.

Testlar: router, har rol uchun «oltin» suhbatlar (kutilgan xulq), rahbarga uzatish, pauza.

### Faza 3 — Skillar, shablonlar, konnektorlar, plaginlar, prompt topshirish → v2.9.0 + v2.10.0
**3.1. Skill yuklash.** Claude skill formati: papka yoki `.zip` ichida `SKILL.md` (frontmatter: `name`, `description`) + qo'shimcha fayllar.
- Panel: «Skill yuklash» → tekshiruv (o'lcham ≤ 20 MB, zip-slip himoyasi, faqat matn/rasm/hujjat fayllari) → qaysi rollarga ulanishini tanlash.
- **Skill ichidagi skriptlar hech qachon ishga tushirilmaydi** (xavfsizlik). Ular faqat matn sifatida o'qiladi. Buni foydalanuvchiga ochiq aytamiz.
- Ikki rejim: **API rejimi** (skill matni AI'ga ko'rsatma bo'lib boradi) va **shablon rejimi** (pastda).

**3.2. Shablon rejimi (API kalitsiz).** Skill ichida `template.yaml` bo'lsa, agent AI'siz, qat'iy qoidalar bo'yicha ishlaydi:
savollar ketma-ketligi → javoblarni tekshirish → hujjat/fayl yaratish (`python-docx`, `openpyxl`, SVG, PDF).
Tayyor shablonlar: «Grafik dizayn TZ», «Maket o'lchami va chop etishga tayyorlash», «Tijorat taklifi», «Ishga qabul anketasi», «Uchrashuv bayonnomasi».
Halol chegara: **API'siz erkin ijodiy dizayn (yangi g'oya, chizish) mumkin emas** — shablon rejimi o'lcham hisoblash, TZ yozish, fayl tekshirish, tayyor maketni to'ldirish kabi qoidaga asoslangan ishlarni qiladi.

**3.3. Videodan skill o'rganish.** Foydalanuvchi ish jarayoni videosini yuklaydi (yoki ekranni yozadi):
1. `imageio-ffmpeg` (allaqachon bor) bilan kalit kadrlar + audio ajratiladi.
2. Audio → matn (tanlangan provayder STT), kadrlar → tavsif (rasm tushunadigan model). Gemini kaliti bo'lsa video to'g'ridan-to'g'ri beriladi.
3. AI qadamlar ro'yxatini, qoidalarni, kerakli savollarni chiqaradi → `SKILL.md` + iloji bo'lsa `template.yaml` qoralamasi.
4. Foydalanuvchi qoralamani panelda ko'radi, tahrirlaydi, tasdiqlaydi. Tasdiqsiz skill ishlamaydi.
Bu qadam API kalit talab qiladi; tayyor bo'lgan shablon keyin API'siz ishlaydi.

**3.4. Konnektorlar (MCP).** Model Context Protocol mijozi (`mcp` Python SDK):
- Masofaviy MCP serverlar (Streamable HTTP, token yoki OAuth) — panelda URL + kalit, ro'yxatdagi asboblarni ko'rish, har asbobni rolga ruxsat berish/taqiqlash.
- Yozuvchi asboblar (xabar yuborish, o'chirish, to'lov) har safar rahbar tasdig'idan o'tadi — sozlamada o'zgartirilmaydi.
- Mahalliy (stdio) MCP serverlar 3.0 da yo'q (8-bo'lim, sabab).
- Tayyor shablonlar: Google Sheets/Drive, Notion, HubSpot, amoCRM, Bitrix24 — rasmiy MCP serveri yoki ochiq API'si borlari; har biri qo'llanma bilan.

**3.5. Plaginlar.** Plagin = deklarativ to'plam (`plugin.yaml`): rol(lar) + skill(lar) + konnektor sozlamalari + qo'llanma. Kod emas. Import/eksport `.hrplugin` (zip). Bitta kompaniyada sozlangan rolni boshqasiga ko'chirish shu bilan.

**3.6. AI ilovalarga prompt topshirish.** Agent sifatli prompt yozadi, keyin:
- «Nusxa olish» + «ChatGPT'da ochish» (`https://chatgpt.com/?q=…`), «Claude'da ochish» (`https://claude.ai/new?q=…`), «Gemini'da ochish» (Gemini'da tayyor parametr yo'q → prompt nusxalanadi va `gemini.google.com/app` ochiladi).
- Uzun prompt (URL chegarasidan oshsa) — faqat nusxa + ochish.
- Yuborish tugmasini **foydalanuvchi o'zi** bosadi, javobni o'zi qaytarib qo'yadi («Javobni joylash» maydoni).
- Kursor/brauzerni avtomatlashtirib iste'molchi AI ilovalarini boshqarish **qilinmaydi** (8-bo'lim).

### Faza 4 — Kanallar → v2.11.0
Har kanal — `recruiter/channels/<nom>.py`, bitta interfeys: `start()`, `stop()`, `send_text()`, `send_file()`, `send_voice()`, `health()`.
Hammasi pauzaga bo'ysunadi va har kanal uchun «faqat birinchi yozganga javob» rejimi bor.

| Kanal | Qanday ulanadi | Nima kerak (mijozdan) | Cheklov |
|---|---|---|---|
| Telegram bot | Bot API, long polling | @BotFather tokeni | Yo'q (bepul) |
| Telegram akkaunt | Hozirgi Telethon | Raqam + kod | Hozirgidek; spamga qarshi limitlar saqlanadi |
| WhatsApp | WhatsApp Cloud API (Meta) | Meta Business, tasdiqlangan raqam, ilova, tokenlar | Webhook kerak (pastda). 24 soatlik oyna: mijoz yozgandan keyin erkin javob, oynadan tashqari faqat tasdiqlangan shablon, pullik (narxi davlat/turga qarab) |
| Instagram DM | Instagram API (Meta) | Professional akkaunt, `instagram_manage_messages` ruxsati, App Review | Webhook kerak; 24 soat oynasi |
| Facebook Messenger | Messenger Platform | Facebook sahifa, App Review | Webhook kerak; 24 soat oynasi |
| YouTube | YouTube Data API v3 | Google loyiha, OAuth | **Shaxsiy xabar yo'q** — faqat izohlarni o'qish va javob yozish. Kunlik 10 000 birlik: izohlarni o'qish 1, javob yozish 50 birlik |
| E-pochta | IMAP (o'qish) + SMTP (yuborish) | Pochta manzili, ilova paroli | — |
| Sayt chati | Kichik JS vidjet + panel API | Saytga 1 qator kod qo'yish | Webhook manzili kerak (tunnel) |
| Viber | Viber Bot API | Viber rasmiy hamkori orqali shartnoma | Bot uchun oyiga **115 EUR** (Viber, 2026-12-16). Shuning uchun ixtiyoriy, 3.0 dan keyin |
| imo | — | — | **Ochiq API yo'q → qilinmaydi** |
| TikTok | — | — | Biznes xabarlari API ommaga ochiq emas → kuzatamiz |

**Webhook muammosi va yechimi.** WhatsApp, Instagram, Messenger va sayt chati xabarni internetdagi ochiq manzilga (webhook) yuboradi.
Dastur ofis kompyuterida turadi va internetdan ko'rinmaydi. Yechim:
- **Cloudflare Tunnel** (`cloudflared`, bepul): panelda «Ochiq manzil yaratish» → qo'llanma bo'yicha bir marta sozlanadi, keyin dastur o'zi ishga tushiradi. Webhook so'rovlari Meta imzosi (`X-Hub-Signature-256`) bilan tekshiriladi, imzosiz so'rov rad etiladi.
- Alternativ: kompaniyaning o'z serveri/domeni bo'lsa — teskari proksi.
- Telegram, YouTube, e-pochta webhooksiz ishlaydi (so'rov bilan tekshiradi).

**Alohida telefon raqami.** Har kanal o'z raqami/akkaunti bilan: WhatsApp Business uchun alohida raqam (oddiy WhatsApp'dagi raqam API'ga ulanmaydi), telefon qo'ng'iroqlari uchun virtual raqam (Faza 5).

Ma'lumot modeli: `contacts` (bitta odam, bir necha kanalda), `threads` (kontakt × kanal × rol), `thread_messages`, `leads`, `channel_accounts` (shifrlangan tokenlar). Hozirgi `candidates`/`messages` saqlanadi va HR uchun ishlatilaveradi; yangi kontaktlar ular bilan `contact_id` orqali bog'lanadi.

Testlar: har adapter uchun soxta API, webhook imzo tekshiruvi, 24 soat oynasi qoidasi, pauza, takroriy xabar (idempotentlik).

### Faza 5 — Oddiy telefon qo'ng'iroqlari → v2.12.0
**Yo'l:** ElevenLabs Agents (ovozli agent platformasi) + telefon raqami (Twilio yoki SIP trunk).
Dastur ElevenLabs API orqali agentni o'zi yaratadi va yangilab turadi: rol ko'rsatmasi, kompaniya bilimi, tanlangan ovoz, til.
Qo'ng'iroq tugagach, yozuv va xulosani olib, kontakt tarixiga yozadi, kerak bo'lsa rahbarga xabar beradi.

Raqam olish yo'llari (panelda narxi, havolasi va qadam-baqadam qo'llanmasi bilan chiqadi):

| Variant | Raqam | Narx (2026-12-16) | Kimga mos |
|---|---|---|---|
| ElevenLabs Agents | — (raqam sotmaydi) | Free $0 — oyiga 15 daqiqa; Starter $6 — 75 daq; Creator $22 — 275 daq; Pro $99 — 1 238 daq; ortiqcha daqiqa ~$0.08. AI model xarajati alohida, telefoniya — provayder narxida | Hamma variantning «miya»si |
| Twilio | Xalqaro raqamlar oyiga $1.15 dan (O'zbekiston raqami mavjudligi alohida tekshiriladi) | Kiruvchi SIP/brauzer $0.004/daq; O'zbekistonga chiquvchi: mobil $0.1972/daq, shahar $0.1982/daq | Tez boshlash |
| Zadarma | Toshkent raqami | Ulash $33, oyiga $39.60, kiruvchi bepul; kompaniya guvohnomasi yoki pasport + tekshiruv + O'zbekistondagi manzil kerak | Mahalliy raqam kerak bo'lsa |
| Telnyx | O'zbekiston raqami | Oyiga $50 dan | Katta hajm |
| Uztelecom / mahalliy operator | SIP trunk | Narx so'rov bo'yicha, yuridik shaxs bilan shartnoma | Mavjud ofis raqamini ulash |

Muhim: **o'zbek tilida ovozli agent sifati** Faza 5 boshida sinovdan o'tkaziladi (ElevenLabs saytida o'zbek TTS sahifasi bor,
lekin Agents uchun til ro'yxati yangi modelga bog'liq). Sifat yetarli bo'lmasa — qo'ng'iroq rus/ingliz tilida yoki
o'zbekcha matn + Gemini Live yo'li bilan; bu buyurtmachiga sinov natijasi bilan aytiladi.

Qonuniy: qo'ng'iroq boshida «bu sun'iy intellekt yordamchisi, suhbat yozib olinadi» degan ogohlantirish majburiy (o'chirib bo'lmaydi).
Chiquvchi qo'ng'iroqlar — faqat oldin aloqa qilgan yoki rozilik bergan odamlarga, kunlik limit bilan.

ElevenLabs ovozlari: Sozlamalar → «Ovoz» bo'limida ElevenLabs kaliti, ovozni tanlash va eshitib ko'rish;
ovozli xabarlar, qo'ng'iroqlar va qo'llanma audiolari shu ovozda. Kalit bo'lmasa — hozirgi Gemini TTS.

### Faza 6 — Qo'llanmalar: matn + audio + video → v2.13.0
Maqsad: «5 yoshli bola ham tushunsin».

- **Qo'llanmalar markazi** (panelda yangi sahifa) + har sozlama yonida «?» tugmasi → shu sozlamaning qo'llanmasi.
- Har qo'llanma: qisqa matn (1 qadam = 1 jumla + skrinshot), audio (ElevenLabs ovozi), video (panel ekrani yozuvi + ovoz).
- Tillar: o'zbek (lotin) birinchi, keyin ўзбек (кирилл), русский, English — panelning mavjud tillari.
- Ro'yxat: AI kalitini olish (har provayder), Telegram bot/akkaunt, WhatsApp, Instagram, Messenger, YouTube, e-pochta, sayt chati, Cloudflare Tunnel, telefon raqami (har variant), ElevenLabs, rol yaratish, skill yuklash, videodan skill, konnektor ulash, tariflar va to'lov, zaxira nusxa.
- **Qanday yasaladi:** qo'llanma ssenariysi `docs/guides/<til>/<nom>.md` da; video — panel demo rejimida (soxta ma'lumot bilan, hech qanday haqiqiy kalit/shaxsiy ma'lumot ko'rinmaydi) Playwright bilan ekran yoziladi, ElevenLabs bilan ovoz beriladi, `ffmpeg` bilan birlashtiriladi va subtitr qo'shiladi. Skript repoda (`tools/guides/`) — panel o'zgarsa, video qayta yasaladi.
- Tashqi saytdagi qadamlar (Meta, Google, Twilio kabi) — rasmiy sahifa havolasi + skrinshot o'rniga aniq matnli ko'rsatma (ularning ekranlari tez o'zgaradi, eskirgan video aldaydi).
- ElevenLabs krediti ishlatiladi (oz miqdor, faqat qo'llanmalar uchun); qancha ketgani PR'da yoziladi.
- Sifat tekshiruvi: har audio qayta tinglanadi (STT bilan matnga solishtiriladi), har video kadrma-kadr ko'riladi; xato bo'lsa qayta yasaladi.

**Amalda qanday qilindi (2.13.0) va nega rejadan farq qiladi:**
- Yo'riqnomalar matni `recruiter/help/` da (panel, kanallar, telefon va konnektorlar yo'riqnomalari bitta markazga yig'iladi) — `docs/guides/*.md` o'rniga: panel bilan bitta joyda turadi, testlar tugma nomlari mosligini tekshiradi.
- Ovoz va video oldindan yasab repoga qo'yilmaydi: admin panelda tugmani bosganda **mijozning o'z kaliti** bilan (ElevenLabs ovozi tanlangan bo'lsa — u, aks holda Gemini) yaratiladi, narx oldindan ko'rsatiladi, fayl keshlanadi, matn o'zgarsa «yangilash» taklif qilinadi. Shu sabab ElevenLabs krediti sarflanmadi.
- Video — ekran yozuvi emas, har qadam uchun aniq slayd (panel uslubida) + ovoz + subtitr (MP4). Ekran yozuvi panel o'zgarganda eskiradi va soxta ma'lumot bilan demo rejim talab qiladi; slayd har doim matn bilan mos.
- STT bilan avtomatik solishtirish qilinmadi (kredit sarflaydi); ovoz qadam matnidan to'g'ridan-to'g'ri yasaladi, havolalar va fayl yo'llari ovozda o'qilmaydi.

### Faza 7 — Tariflar, to'lov, panel, yakuniy tekshiruv → v2.14.0 (7a) + v3.0.0 (7b)
**7.1. Tariflar shabloni** (Sozlamalar → Tariflar, hammasi tahrirlanadi):

| Tarif | Rollar | Kanallar | Oylik AI xabar | Telefon | Narx |
|---|---|---|---|---|---|
| Start | 1 | 2 | 1 000 | — | sozlanadi |
| Biznes | 5 | 5 | 10 000 | bor | sozlanadi |
| Korporativ | cheksiz | cheksiz | cheksiz | bor | sozlanadi |

Narx so'm/dollarda, oylik/yillik, sinov muddati — hammasi sozlamada. Shablon faqat boshlang'ich qiymat.

**7.2. Litsenziya.** Oflayn imzolangan kalit (Ed25519): sotuvchi `tools/license/` dagi buyruq bilan kalit chiqaradi
(kompaniya, tarif, muddat), dastur ochiq kalit bilan tekshiradi. Internet bo'lmasa ham ishlaydi, soxtalashtirib bo'lmaydi.

**7.3. To'lov tizimi.** Sozlamalar → To'lov: Payme (merchant ID), Click (service ID, merchant ID) — to'lov havolasini yaratish.
Muhim: Payme va Click to'lovni avtomatik tasdiqlash uchun **sotuvchining internetdagi serveriga** so'rov yuboradi;
ofis kompyuteridagi dastur buni qabul qila olmaydi. Shuning uchun 3.0 da:
- to'lov havolasi yaratiladi, to'lov qo'lda tasdiqlanadi → litsenziya kaliti beriladi;
- avtomatik tasdiqlash uchun alohida kichik «sotuvchi serveri» — ixtiyoriy keyingi faza (server, domen, Payme/Click shartnomasi kerak — bu buyurtmachi qadami).

**7.4. Panel.** Yangi sahifalar: Kontaktlar (barcha kanallar bir joyda), Rollar, Skillar, Kanallar, Qo'ng'iroqlar, Konnektorlar, Qo'llanmalar.
Mavjud dizayn tizimi (IBM Plex, `app.css`) saqlanadi; yangi ekranlar o'sha uslubda. Birinchi ishga tushirishda «Ustoz» (onboarding):
kompaniya → rol tanlash → AI kaliti → kanal ulash → sinov xabari. 5 daqiqada ishlaydigan holatga keltirish maqsad.

**7.5. Yakuniy tekshiruv:** to'liq testlar, 2.6.5 → 3.0 migratsiyasi haqiqiy nusxa bazada, har sahifa skrinshoti
(`/mnt/project-files/hr-recruiter-agent/screenshots-3.0/`), xavfsizlik ko'rigi (kalitlar, webhook imzolari, yuklangan fayllar), `README.md` va `CHANGELOG` yangilanishi.

**Amalda qanday qilindi (7a → 2.14.0) va nega rejadan farq qiladi:**
- Faza ikkiga bo'lindi: 7a (2.14.0) — tariflar, litsenziya, to'lov havolalari va cheklovlar; 7b (3.0.0) — «Ustoz», Kontaktlar sahifasi, yakuniy tekshiruv, README/CHANGELOG. Bitta PR juda katta bo'lib ketmasin.
- Tariflar, litsenziya va to'lov bitta joyda: Sozlamalar → «Tarif va litsenziya» (faqat admin). Narx faqat so'mda — Payme va Click so'mda ishlaydi.
- Litsenziya buyrug'i `tools/license/` o'rniga `python -m recruiter.billing.cli` (dastur bilan bir paketda, testlanadi). Panelda ham «Sotuvchi rejimi» bor: imzo kaliti, buyurtma, litsenziya chiqarish.
- Ochiq kalit `recruiter/billing/vendor_keys.txt` da. Fayl bo'sh bo'lsa — «ochiq» rejim, hech qanday cheklov yo'q: mavjud mijozlar yangilanganda hech narsa o'zgarmaydi. Sotuvchi o'z ochiq kalitini yozib dasturni yig'gandan keyingina cheklovlar ishlaydi.
- Sinov muddati 14 kun va qo'shimcha muddat 7 kun — kodda doimiy (sozlamada emas): mijozning o'zi sinovni uzaytira olmasligi uchun.
- Cheklovlar faqat yangi narsa qo'shishni to'xtatadi (rol, kanal, telefon yoqish); yoqilganlar o'chirilmaydi. Oylik AI so'rovlari tugasa AI keyingi oyning 1-kunigacha to'xtaydi. Hisob har ish maydoni uchun alohida.
- To'lov avtomatik tasdiqlanmaydi (ofis kompyuteri Payme/Click so'rovini qabul qila olmaydi): sotuvchi to'lovni o'z kabinetida ko'rib, «To'landi» bosadi va kalit chiqaradi. Payme/Click shartnomasi va merchant ID — sotuvchining qadami.
- Oflayn litsenziyaning chegarasi: kompyuter sanasini orqaga surish yoki dastur fayllarini o'zgartirish bilan aylanib o'tish mumkin. Bu halol mijozlar uchun tartib, qattiq himoya emas; qattiq himoya uchun onlayn tekshiruv serveri kerak (keyingi bosqich).

**Amalda qanday qilindi (7b → 3.0.0) va nega rejadan farq qiladi:**
- «Ustoz» alohida sahifa (`#/ustoz`, faqat admin), ustasi yo'q: holat har safar haqiqiy ma'lumotdan hisoblanadi (kompaniya nomi, sohasi va manzili; yoqilgan rollar; AI holati; Telegram yoki yoqilgan kanal; sinov xabari). Shuning uchun «bajarildi» belgisini qo'lda qo'yib bo'lmaydi. Faqat ikkita belgi saqlanadi: rollar ko'rib chiqildi va sinov xabari o'tdi.
- Rol qadamida faqat HR yoqilgan bo'lsa ham admin «Davom etish» ni bosishi kerak — HR sukut bo'yicha yoqilgani uchun aks holda qadam o'zicha ✓ bo'lib qolardi.
- AI qadamida «o'z serveringiz» (custom) yo'q — u manzil ham so'raydi; uni Sozlamalar → AI dan ulash yo'riqnomada aytilgan.
- Kanal qadami kanal sozlamalarini takrorlamaydi: kerakli sahifani ochadi (Telegram akkaunt, Aloqa kanallari, Qo'ng'iroqlar).
- Sinov xabari HR roli uchun simulyator nomzodi orqali o'tadi (Kontaktlar va hisobotlarda ko'rinmaydi), boshqa rollar uchun saqlanmaydigan sinov suhbati.
- Kontaktlar uchun yangi jadval yo'q: mavjud nomzodlar, rol suhbatlari va qo'ng'iroqlar o'qilib, telefonning oxirgi 9 raqami, kanal + tashqi ID va qo'ng'iroqning nomzodi bo'yicha birlashtiriladi. Migratsiya kerak emas, eski ma'lumot darhol ko'rinadi. Qo'ng'iroqlar faqat adminga.
- 2.6.5 → 3.0 tekshiruvi: 2.6.5 kodi (main'dagi #15 birlashmasi) bilan yaratilgan haqiqiy ma'lumot papkasi `tests/fixtures/data_265.zip` da (sessiyalar o'chirilgan, parol test paroli). Test uni nusxalab, yangi panelni ochadi va login, kompaniya, nomzodlar, yozishmalar, rollar, «Ustoz» va Kontaktlarni tekshiradi; ikkinchi ishga tushirish ham sinaladi.
- Xavfsizlik ko'rigi: webhook tokenlari va imzolari `hmac.compare_digest` bilan; yuklashlarda hajm chegarasi (fayl 10 MB, video 200 MB, sozlama paketi 512 KB); kalitlar javoblarda faqat yashirilgan ko'rinishda; Kontaktlar javobida tashqi ID yo'q, sinov xabari 1000 belgigacha.

---

## 5. Grafik dizayn — shablon rejimi nimani qila oladi (API'siz)

| Qila oladi | Qila olmaydi (API kerak yoki umuman yo'q) |
|---|---|
| Buyurtmachidan TZ savollarini so'rab, TZ faylini (DOCX/PDF) yaratish | Yangi g'oya, kompozitsiya, rasm chizish |
| Maket o'lchami: mm ↔ px (DPI bo'yicha), vylet (bleed), xavfsiz zona, banner/billbord/lightboks/vizitka standart o'lchamlari | Brend uslubini «his qilish» |
| Yuklangan faylni tekshirish: o'lcham, piksel zichligi, rang modeli (RGB/CMYK), shaffoflik, vylet bormi | Rasmni sifatli tahrirlash |
| Chop etishga tayyorlik ro'yxati (checklist) va xato bo'lsa nima qilish kerakligi | |
| Tayyor SVG maketga matn/logotip joyini to'ldirish (qat'iy joylashuv) | |

Rang modeli va DPI tekshiruvi uchun `Pillow` qo'shiladi (PyInstaller bilan mos).

---

## 6. Ma'lumot modeli va migratsiya

Yangi jadvallar (`recruiter.db`, har ish joyida):

| Jadval | Maydonlar (asosiylari) |
|---|---|
| `schema_version` | `version` — migratsiyalar raqami |
| `contacts` | id, full_name, phone, email, tags, consent_at, consent_source, created_at |
| `contact_handles` | contact_id, channel, external_id, username (bitta odam — bir necha kanal) |
| `threads` | id, contact_id, channel, role_id, status, window_expires_at, last_message_at |
| `thread_messages` | id, thread_id, direction, kind, text, media_path, provider_msg_id (takrorlanmaslik uchun unique), created_at |
| `leads` | id, contact_id, role_id, stage, value, note, owner, created_at |
| `roles` | id, slug, name, enabled, model_policy, channels, config_path |
| `skills` | id, slug, source (builtin/upload/video), mode (api/template), approved_at, roles |
| `jobs` | id, kind (skill_run/video_learn/guide_build), status, cost_usd, input, output, created_at |
| `channel_accounts` | id, channel, name, secrets (shifrlangan), settings, health, enabled |
| `connectors` | id, name, url, auth (shifrlangan), allowed_tools, write_needs_approval |
| `calls` | id, contact_id, provider, direction, duration_s, cost_usd, transcript_path, summary |
| `usage` | + `provider`, `role_id` ustunlari |

Migratsiya qoidalari:
- Ishga tushishda `schema_version` ga qarab ketma-ket qadamlar; har qadamdan oldin `recruiter.db` nusxasi (`backup-2.6.5-<sana>.db`).
- Mavjud `candidates` → `contacts` + `contact_handles` (Telegram), `messages` → `thread_messages` ga **nusxa emas, bog'lanish**: HR kodi eski jadvallar bilan ishlayveradi, yangi ekranlar ikkalasini ko'rsatadi.
- Eski `gemini_api_key` → yangi provayder kalitlari ro'yxatiga «Gemini» sifatida.
- Sozlamalar `app.db` da: yangi kalitlar standart qiymat bilan qo'shiladi, eskisi o'zgarmaydi.
- Orqaga qaytish: 3.0 ni o'chirib 2.6.5 o'rnatilsa ham eski jadvallar butun qoladi.

---

## 7. Yangi sozlamalar (panel → Sozlamalar)

- **AI:** provayderlar ro'yxati (kalit, holat, ruxsat berilgan modellar), «Avto» / qo'lda model har rol uchun, vazifa narx chegarasi, kunlik/oylik byudjet (bor), zaxira provayder.
- **Ovoz:** ElevenLabs kaliti, ovoz, model, eshitib ko'rish; Gemini TTS zaxira.
- **Rollar:** yoqish/o'chirish, kanal → rol bog'lanishi, ish vaqti, rahbarga uzatish qoidalari.
- **Kanallar:** har kanal uchun ulash ustasi + qo'llanma, holat, «faqat birinchi yozganga javob», kunlik limit.
- **Ochiq manzil (tunnel):** Cloudflare Tunnel holati.
- **Telefon:** ElevenLabs Agents, raqam provayderi, AI ogohlantirish matni (o'chirilmaydi), yozuvni saqlash muddati.
- **Konnektorlar:** MCP serverlar, asbob ruxsatlari.
- **Maxfiylik:** ma'lumot saqlash muddati, avtomatik tozalash, rozilik matni, maxfiylik siyosati shabloni, eksport/o'chirish so'rovi.
- **Tariflar va to'lov:** 7-fazadagi shablon, Payme/Click.
- **Qo'llanmalar:** til, ovoz.

---

## 8. Huquqiy va platforma cheklovlari

**Qilinmaydigan narsalar va sababi:**

1. **ChatGPT/Claude/Gemini ilovalarini kursor yoki brauzer avtomatikasi bilan boshqarish.** Bu xizmatlarning foydalanish shartlari avtomatlashtirilgan kirishni taqiqlaydi; mijozlarimizning akkauntlari bloklanishi mumkin. O'rniga — rasmiy API (Faza 1) va prompt topshirish (Faza 3.6).
2. **imo.** Ochiq API yo'q; norasmiy yo'llar akkauntni bloklatadi.
3. **WhatsApp'ga norasmiy kutubxonalar (WhatsApp Web emulyatsiyasi).** Meta qoidasiga zid, raqam bloklanadi. Faqat WhatsApp Cloud API.
4. **Yuklangan skill ichidagi kodni ishga tushirish.** Begona kod mijoz kompyuterida ishlashi — katta xavf.
5. **Mahalliy (stdio) MCP serverlar** 3.0 da — ular kompyuterda dastur ishga tushiradi; avval masofaviy konnektorlar barqarorlashadi.
6. **Ommaviy reklama xabarlari (spam).** Birinchi bo'lib yozish faqat rozilik bergan yoki avval aloqa qilganlarga, kunlik limit bilan.

**Meta (WhatsApp, Instagram, Messenger):**
- Business verification va App Review — mijozning o'z akkauntida, mijoz qadami. Qo'llanma beriladi.
- 2026-yil 15-yanvardan WhatsApp Business'da **umumiy maqsadli AI yordamchilar** taqiqlangan; biznesning o'z mijozlariga xizmat qiluvchi yordamchiga ruxsat bor. Bizning agent — kompaniyaning o'z ishi uchun; har rol shu doirada qoladi.
- 24 soatlik oyna va pullik shablon xabarlar — narxi davlat va turga qarab (Meta narx jadvali havolasi panelda).

**Telegram:** akkaunt orqali ishlashda Telegram spam limitlari (2.6.5 dagi himoyalar saqlanadi). Bot API — afzal yo'l sifatida taklif qilinadi.

**YouTube:** faqat izohlar, kunlik kvota; avtomatik javoblar spamga o'xshamasligi uchun limit.

**Shaxsga doir ma'lumotlar:**
- O'zbekiston «Shaxsga doir ma'lumotlar to'g'risida»gi qonuni (O'RQ-547, 2019) va uning 27¹-moddasi (O'zbekiston fuqarolari ma'lumotlarini O'zbekistondagi serverlarda saqlash). Dastur ma'lumotni **mijozning o'z kompyuterida** saqlaydi. AI provayderga yuborilgan matn esa chet eldagi serverga boradi — bu haqda panelda ochiq ogohlantirish, rozilik matni, ixtiyoriy «ismlar va raqamlarni yashirish» rejimi (AI'ga yuborishdan oldin almashtiriladi). **Yakuniy huquqiy xulosa — kompaniya yuristi bilan tekshirilsin**; reja yuridik maslahat emas.
- Yevropadagi mijozlar uchun GDPR talablari (rozilik, o'chirish huquqi, eksport) shu mexanizmlar bilan qoplanadi.
- Ma'lumotni minimallashtirish: kanal faqat kerakli maydonlarni saqlaydi; saqlash muddati sozlanadi, muddati o'tgani avtomatik o'chadi (`cleanup.py` kengaytiriladi).
- Maxfiylik siyosati shabloni (`docs/legal/privacy-policy.<til>.md`) — kompaniya o'zi to'ldiradi va saytiga qo'yadi (Meta App Review buni talab qiladi).
- Telefon: AI ekanini aytish va yozib olish haqida ogohlantirish majburiy.

---

## 9. Xavfsizlik

- Kalitlar va tokenlar: DPAPI yoki AES-GCM; logga, eksportga, skrinshotga tushmaydi.
- Webhooklar: imzo tekshiruvi, takrorlanishdan himoya, o'lcham limiti.
- Yuklangan fayllar: zip-slip, o'lcham, ruxsat etilgan turlar; skriptlar ishga tushmaydi.
- Kiruvchi xabarlar «begona matn» sifatida AI'ga beriladi: xabar ichidagi «ko'rsatma» agentning qoidalarini o'zgartira olmaydi (prompt injection'ga qarshi ajratish + yozuvchi asboblar tasdiq bilan).
- Konnektorlardagi yozuvchi asboblar — rahbar tasdig'i.
- Panel: mavjud login/sessiya tizimi; tunnel ochilganda panel tashqariga ochilmaydi — faqat webhook yo'llari.
- Har faza oxirida xavfsizlik ko'rigi.

---

## 10. Test rejasi

- **Birlik testlari:** har provayder, router, rol paketi o'qish, shablon dvigateli, litsenziya imzosi, narx katalogi, migratsiya qadamlari.
- **Integratsiya (soxta tashqi API bilan):** har kanal adapteri, webhook → javob → jo'natish zanjiri, ElevenLabs Agents sinxronlash, MCP konnektor.
- **Regressiya:** 2.6.5 dagi barcha testlar o'zgarishsiz o'tishi shart (HR xulqi buzilmagani kafolati).
- **Pauza testi:** har kanal, rol, qo'ng'iroq, konnektor — pauzada hech narsa yubormaydi, AI chaqirmaydi.
- **Migratsiya testi:** 2.6.5 bazasi namunasi → 3.0 → ma'lumot butun, panel ochiladi.
- **Panel:** har sahifa skrinshoti 4 tilda, kichik ekran va katta ekran.
- **Jonli sinov** (haqiqiy kalit va akkauntlar bilan) — buyurtmachi bilan birga, har kanal uchun ro'yxat bo'yicha; PR'larda jonli sinovdan o'tmagan narsa ochiq yoziladi.
- Windows o'rnatuvchi: GitHub Actions'da yig'iladi; reliz — buyurtmachi qadami.

---

## 11. Kim nima qiladi

| Ish | Kim |
|---|---|
| Reja, kod, testlar, skrinshotlar, qo'llanmalar, PR'lar | Claude |
| PR'ni ko'rib chiqish va birlashtirish (merge) | Buyurtmachi |
| Reliz (Actions → «Windows o'rnatuvchi», release) | Buyurtmachi |
| Meta Business, App Review, WhatsApp raqami, Google loyiha, Twilio/Zadarma akkaunti, ElevenLabs tarifi, Payme/Click shartnomasi | Buyurtmachi yoki uning mijozi (qo'llanma bo'yicha) |
| Jonli sinov (haqiqiy akkauntlar) | Birgalikda |
| Maxfiylik siyosatini yurist bilan tasdiqlash | Kompaniya |

Bosqichlar va PR'lar:

| Faza | PR | Versiya |
|---|---|---|
| 0 | Reja | — |
| 1 | AI provayderlar + kalitlar xavfsizligi | 2.7.0 |
| 2 | Rollar + universal agent | 2.8.0 |
| 3 | Skillar, shablonlar, video, konnektorlar, plaginlar, prompt topshirish | 2.9.0 + 2.10.0 |
| 4 | Kanallar | 2.11.0 |
| 5 | Telefon + ElevenLabs ovozlari | 2.12.0 |
| 6 | Qo'llanmalar | 2.13.0 |
| 7a | Tariflar, litsenziya, to'lov havolalari, cheklovlar | 2.14.0 |
| 7b | «Ustoz», Kontaktlar, yakuniy tekshiruv | 3.0.0 |

Versiyalar raqamli: yangilagich (`updater.py`, `^v?(\d+)\.(\d+)\.(\d+)$`) va Inno o'rnatuvchisi faqat `X.Y.Z` ni tushunadi, `-alpha` kabi qo'shimchalar bilan yangilanish ishlamaydi. Shuning uchun har faza 2.7.0 dan boshlab raqamli versiya oladi, oxirgisi 3.0.0.

Katta faza ichida PR juda kattalashsa, u ikkiga bo'linadi (masalan, 4a: WhatsApp + Instagram + Messenger, 4b: YouTube + e-pochta + sayt chati).

---

## 12. Manbalar (2026-12-16 da tekshirilgan)

- Anthropic model narxlari — Claude API hujjatlari (Haiku 5.5 $0.10/$0.50, Sonnet 5.5 $2/$10, Opus 5.5 $4/$20 / 1 mln token).
- Gemini narxlari — https://ai.google.dev/gemini-api/docs/pricing (2.6.5 `pricing.py`, 2026-12-15).
- ElevenLabs Agents narxi — https://elevenlabs.io/pricing/agents
- ElevenLabs Agents tillari — https://elevenlabs.io/docs/help-center/product/conversational-agents/eleven-labs-agents-formerly-conversational-ai/which-languages-can-i-use-with-eleven-agents
- Twilio O'zbekiston ovoz narxlari — https://www.twilio.com/en-us/voice/pricing/uz
- Telnyx O'zbekiston raqamlari — https://telnyx.com/phone-numbers/uzbekistan
- Zadarma Toshkent raqami — https://zadarma.com/en/tariffs/numbers/uzbekistan/
- Uztelecom SIP trunk (ko'rsatma) — https://stepline.uz/uz/sip-trank/
- WhatsApp Cloud API narxlari — https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing
- WhatsApp Business Solution qoidalari (AI provayderlar) — Meta for Developers, «AI Providers» bo'limi
- Instagram Messaging API — Meta for Developers (Instagram Platform, `instagram_manage_messages`)
- YouTube Data API kvotasi — https://developers.google.com/youtube/v3/determine_quota_cost
- Viber bot tijorat modeli — https://help.viber.com/hc/articles/15247629658525-Bot-commercial-model
- ChatGPT/Claude prompt havolasi (`?q=`) — rasmiy hujjatlashtirilmagan, ishlashi Faza 3 da qayta tekshiriladi.

Narxlar o'zgaradi: panelda har narx yonida «tekshirilgan sana» va manba havolasi turadi; dastur yangilanishi bilan katalog ham yangilanadi.
