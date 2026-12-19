# PROJECT_AUDIT — HR-Agent 3.13.0 ni multi-tenant SaaS'ga aylantirish oldidan audit

Sana: 2026-12-19. Tekshirilgan holat: `main`, commit `513d441` (PR #54, versiya 3.13.0).
Bu hujjat kodni o'zgartirmaydi. Testlar bu auditda ishga tushirilmadi (kutubxonalar o'rnatilmadi); raqamlar kodni o'qish va hisoblash orqali olingan.

## 1. Qisqa xulosa

HR-Agent bugun **bitta kompyuterda ishlaydigan desktop dastur** (Windows o'rnatuvchi, ixtiyoriy Linux VPS rejimi). Ichida «workspace» degan tushuncha bor va u tenant'ga o'xshaydi: har workspace'ning o'z SQLite bazasi, fayllari, YAML sozlamalari va Telegram akkaunti bor. Lekin bu izolyatsiya **papka darajasida**, server va baza darajasida emas, foydalanuvchi faqat bitta «uy» workspace'ga bog'langan, rollar faqat `admin | hr`.

Domen qismi (suhbat dvigateli, baholash, AI provayderlar, rollar, skillar, kanal adapterlari, narx jadvali) kuchli va ko'p sinovdan o'tgan. Uni saqlab qolish kerak. Infratuzilma qismi (SQLite, DPAPI shifrlash, Telethon userbot, Windows COM, tray, avto-yangilanish, Cloudflare tunnel) SaaS'ga to'g'ridan-to'g'ri ko'chmaydi.

**Tavsiya:** mavjud kodni qayta yozmaslik va uni SaaS serveriga aylantirishga urinmaslik. Domen mantiqini alohida `hrcore` paketiga ajratib, ustiga yangi server ilova (PostgreSQL + RLS, FastAPI modular monolit, Next.js frontend) qurish. Desktop 3.x o'z mijozlari uchun «on-premise» nashr sifatida yashashda davom etadi va `hrcore` dan foydalanadi. Batafsil — `ARCHITECTURE.md`.

## 2. Raqamlarda

| Ko'rsatkich | Qiymat |
|---|---|
| Python kodi (`recruiter/`) | ~39 500 qator, 125 ta `.py` fayl |
| Frontend (`recruiter/web/static`) | ~12 000 qator: `app.js` 5 626, `i18n.js` 4 263, `avatar3d.js` 820, vanilla JS, build bosqichi yo'q |
| HTTP yo'llari (FastAPI) | 262 ta (`web/app.py` 2 401 qator + 11 ta `*_api.py`) |
| Baza jadvallari | 38 ta, 2 xil SQLite faylda: umumiy `app.db` (3 jadval) va har workspace'ning `recruiter.db` (qolganlari, modullar o'z jadvallarini shu faylga qo'shadi) |
| Testlar | 64 fayl, ~904 `test_` funksiya (CHANGELOG bo'yicha parametrlar bilan 966) |
| Tashqi kutubxonalar | 13 asosiy + 3 desktop (`requirements*.txt`) |
| CI | bitta workflow: Windows'da testlar → PyInstaller → Inno Setup → ixtiyoriy reliz |
| Til | Python 3.12, interfeys 4 tilda (uz, uz_cyrl, ru, en) |

## 3. Mavjud texnologiyalar

- **Backend:** FastAPI + uvicorn, bitta jarayon, asyncio. Pydantic 2 modellari, YAML sozlamalar (`config.py`).
- **Baza:** SQLite (WAL), har workspace alohida fayl. Migratsiya — `CREATE TABLE IF NOT EXISTS` va `_add_columns()` (ALTER ADD COLUMN). Alembic yo'q.
- **Sozlamalar ombori:** `store.py` — `settings(scope, key, value)`, scope = workspace yoki `_global`. Maxfiy qiymatlar: Windows'da DPAPI, boshqa joyda AES-256-GCM, kalit `app.db.key` faylida.
- **Autentifikatsiya:** login/parol, PBKDF2-SHA256 (200 000 iteratsiya), server tomonidagi sessiya (`sessions` jadvali, 30 kun), cookie `httponly; samesite=strict`.
- **AI:** `llm.py` umumiy qatlam + backendlar: Gemini (`gemini.py`), OpenAI'ga mos (DeepSeek, Mistral, xAI, Groq, OpenRouter, custom), Anthropic SDK. `providers/select.py` — «auto» rejimi (vazifaga yetadigan eng arzon model), `pricing.py` — rasmiy narxlar, `budget.py` — kunlik $ chegarasi, `usage` jadvali — token hisobi.
- **Ovoz:** Gemini TTS/STT, ElevenLabs TTS, Telegram jonli qo'ng'iroqlari (py-tgcalls + Gemini Live), telefon (ElevenLabs Agents + Twilio/SIP).
- **Kanallar:** Telethon userbot (asosiy), Telegram bot, WhatsApp/Instagram/Messenger (Meta webhook, imzo tekshiruvi bor), YouTube izohlari, e-pochta (IMAP/SMTP), sayt chati.
- **Integratsiyalar:** MCP konnektorlar (Notion, HubSpot, Bitrix24, amoCRM, Google Sheets/Drive), OAuth, «Kompyuter» konnektori (Windows COM orqali Photoshop/Illustrator/CorelDRAW), Claude Desktop ko'prigi (`claude_bridge.py`, `mcp_server.py`).
- **Billing:** oflayn Ed25519 litsenziya kaliti, tahrirlanadigan tariflar (`billing/plans.py`), Payme/Click to'lov **havolasi** (avtomatik tasdiq yo'q), buyurtmalar ro'yxati `settings` ichida JSON.
- **Yetkazish:** PyInstaller + Inno Setup, GitHub Releases'dan sha256 bilan avto-yangilanish, systemd unit (Linux).

## 4. Mavjud modullar va ularning SaaS uchun taqdiri

Belgilar: **S** — saqlanadi (o'zgarishsiz yoki kichik o'zgarish bilan `hrcore`ga), **Q** — qayta ishlanadi (mantiq saqlanadi, saqlash/integratsiya qatlami yangilanadi), **A** — almashtiriladi, **D** — faqat desktop nashrida qoladi, **Y** — yangidan yoziladi (hozir yo'q).

| Soha | Modullar | Holat | Izoh |
|---|---|---|---|
| Suhbat dvigateli | `interviewer.py`, `prompts.py`, `schemas.py`, `screening.py`, `stages.py` | **Q** | Eng qimmatli qism. SQLite `DB` va YAML `AppConfig` ga bog'liqligini interfeys orqali ajratish kerak. |
| Baholash | `evaluator.py`, `integrity.py` | **Q** | Mezon + dalil + shaffof formula — yaxshi. Lekin AI natijasi bosqichni o'zi `rejected` qiladi (`evaluator.py:174`) — SaaS talabiga zid (§7). |
| Vakansiya modeli | `config.py` (Vacancy, Criterion, TestQuestion, Thresholds) | **S** | Pydantic sxemasi bazaga JSONB bo'lib o'tadi. `ext_filter` (IQ/16Personalities) olib tashlanadi (§7). |
| Rollar, yo'naltirish | `roles/`, `router.py`, 14 ta tayyor rol | **S** | Ko'p rolli agent — mahsulotning farqlovchi jihati. Tenant'ga bog'lanadi. |
| Skillar, plaginlar | `skillpacks/`, `skills/`, `playbooks.py` | **S/Q** | SKILL.md yuklash — tenant ichida, admin tasdig'i bilan. Videodan skill — fon vazifasiga. |
| AI provayderlar | `llm.py`, `providers/`, `gemini.py`, `pricing.py`, `budget.py` | **S/Q** | Allaqachon modulli. Kalitlar tenant'ga yoki platformaga (BYOK yoki platforma kaliti) bog'lanadi, hisob `ai_usage` jadvaliga. |
| Rahbar rejalari | `planner.py`, `hiring.py`, `tasks` | **Q** | Topshiriq/reja mantiqi saqlanadi, Telegram buyruqlari o'rniga panel + bildirishnomalar. |
| Anketa | `anketa.py`, `anketa.html` | **Q** | Onlayn anketa SaaS'da tabiiy. Sezgir maydonlar standart shablondan chiqariladi (§7). |
| Kanallar | `channels/` (meta, mail, tgbot, webchat, youtube, hub) | **Q** | Rasmiy API'li kanallar SaaS'ga mos: webhook endi platformaning umumiy domeniga keladi, tunnel kerak emas. |
| Telethon userbot | `telegram_agent.py`, `sourcer.py`, `adplace.py`, `cleanup.py` | **D** | Server'da yuzlab kompaniyaning shaxsiy Telegram akkauntini yuritish Telegram qoidalari va ban xavfi jihatidan xatarli. SaaS'da Telegram **bot** ishlatiladi. |
| Telegram qo'ng'iroqlari | `voicecall.py` (1 615 qator), py-tgcalls | **D** | Userbot'ga bog'liq. SaaS'da ovozli skrining telefon/WebRTC orqali. |
| Telefon | `phone/` (ElevenLabs Agents, Twilio/SIP yo'riqnomalari) | **Q** | Provayder abstraksiyasiga aylanadi (`VoiceAgentProvider`, `TelephonyProvider`). |
| Billing | `billing/` | **A** | Oflayn litsenziya o'rniga server tomonida obuna, haqiqiy Payme/Click Merchant API (server-to-server), invoys, grace period. `plans.py` dagi limit g'oyasi saqlanadi. |
| Auth va foydalanuvchilar | `store.py`, `agents.py` | **A** | Kompaniya, a'zolik, ko'p kompaniyaga a'zolik, RBAC, taklifnoma, 2FA kerak. |
| Panel UI | `web/static/*` | **A** | 5,6 ming qatorli vanilla `app.js` uchta interfeys (sayt, workspace, super admin) uchun yetmaydi. i18n matnlari (4 til) yangi frontendga ko'chiriladi. |
| Qo'llanmalar | `help/` (41 yo'riqnoma, 4 til) | **S** | Kontent sifatida saqlanadi. |
| Hisobotlar | `reports.py` (Excel/Word) | **S** | Fon vazifasiga o'tadi, fayl obyekt omboriga. |
| Desktop infratuzilma | `desktop.py`, `always_on.py`, `winproc.py`, `updater.py`, `instance.py`, `handover.py`, `usage.py`, `packaging/` | **D** | SaaS'da kerak emas. `handover.py` paket formati — desktop'dan SaaS'ga import uchun foydali. |
| Kompyuter konnektori | `computer/` | **D** | Mijoz kompyuteridagi COM avtomatlashtirish serverdan ishlamaydi. Kelajakda alohida «local agent» bo'lishi mumkin. |
| Claude Desktop ko'prigi | `claude_bridge.py`, `mcp_server.py` | **D** | Lokal MCP. SaaS'da kerak bo'lsa — platformaning o'z MCP serveri (OAuth bilan) keyingi bosqichda. |
| Tabriklar | `greetings.py`, `greet_orders.py` | **D/kelajak** | Rekruting mahsulotiga aloqasi yo'q. SaaS 1-versiyaga kirmaydi. |
| Video intervyu | — | **Y** | Kodda yo'q (`avatar3d.js` faqat 3D avatar). |
| Kalendar integratsiyasi | — | **Y** | Kodda yo'q. Hozir `/suhbat 12 ertaga 15:00` buyrug'i va `interview_at` ustuni. |
| Super Admin paneli | — | **Y** | Kodda yo'q (litsenziya «sotuvchi rejimi» bor, lekin u desktop ichida). |
| Ochiq sayt | — | **Y** | Kodda yo'q. |

## 5. Hozirgi arxitektura (qisqa)

```
Windows kompyuter (yoki bitta VPS)
└── HR-Agent jarayoni (FastAPI, 127.0.0.1:8765)
    ├── Runtime: har workspace uchun Agent (Recruiter + Scheduler + TelegramAgent + ChannelHub)
    ├── <DATA>/app.db                    users, sessions, settings (hamma workspace uchun bitta)
    ├── <DATA>/workspaces/<slug>/config  company.yaml, vacancies/*.yaml, knowledge/*.md
    └── <DATA>/workspaces/<slug>/data    recruiter.db, media, files, reports, backups
```

Har workspace'ning fon vazifasi (`scheduler.py`) har daqiqada bazani o'qiydi. Panel so'rovi `agent_of()` orqali foydalanuvchining faol workspace'iga yo'naltiriladi. Bu bitta kompaniya va bir necha agent uchun yaxshi, lekin minglab kompaniya uchun: bitta jarayon, bitta mashina, xotirada hamma agent, gorizontal kengayish yo'q.

## 6. Texnik qarz

1. **Migratsiya tizimi yo'q.** Sxema `CREATE IF NOT EXISTS` + `ALTER ADD COLUMN` bilan o'sadi; ustun o'chirish, tur o'zgartirish, ma'lumot ko'chirish versiyalanmagan.
2. **Katta fayllar:** `web/app.py` (2 401), `voicecall.py` (1 615), `telegram_agent.py` (983), `planner.py` (861), `core.py` (857), `db.py` (845). Domen va HTTP qatlami aralash.
3. **Sozlamalar uch joyda:** YAML fayllar, `settings` jadvali (JSON), `.env`. Bir xil ma'lumot (masalan, buyurtmalar, tariflar) `settings` ichida JSON ro'yxat bo'lib saqlanadi.
4. **Frontend build'siz vanilla JS** — komponentlar, tiplar, testlar yo'q.
5. **Testlar versiya bo'yicha nomlangan** (`test_v3130.py` va h.k.) — xususiyat bo'yicha emas; SaaS'da qaysi test qaysi domen qoidasini himoya qilishini topish qiyin.
6. **Bir jarayonli asyncio + global holat** (`_cache`, `TUNNEL`, `_BG`, `_YT_STATES`) — bir nechta server nusxasida ishlamaydi.
7. **Matnlar kodda o'zbekcha** (xato kodlari, shablonlar) — i18n katalogiga ko'chirish kerak.

## 7. SaaS talablariga zid bo'lgan mavjud xatti-harakatlar

Bu master prompt'ning 9–11-bo'limlariga (inson nazorati, shaxsiyatni taxmin qilmaslik) to'g'ridan-to'g'ri zid. SaaS'da o'zgartirilishi kerak, desktop'da esa rahbar qaroriga qoldiriladi.

| Joy | Hozir | SaaS'da |
|---|---|---|
| `evaluator.py:174` | AI bahosi bosqichni o'zi `shortlisted / reserve / rejected` qiladi | AI faqat **tavsiya** beradi. Bosqichni inson o'zgartiradi, har o'zgartirish va bekor qilish sababi bilan audit jurnaliga yoziladi. |
| `config.py` `ExtFilter`, `screening.py` | Mensa IQ va 16Personalities natijasi bo'yicha avtomatik rad | Olib tashlanadi. 16Personalities ilmiy tasdiqlangan ishga yaroqlilik o'lchovi emas. O'rniga ishga oid situatsion va texnik topshiriqlar (§11). |
| `integrity.py`, `evaluator.py:186–193` | «AI uslubidagi matn», «juda tez yozildi» belgilari balldan −5/−15 ayiradi | Belgilar faqat **inson ko'rib chiqishi uchun kontekst**. Ballga avtomatik ta'sir qilmaydi. |
| `anketa.py` | Standart anketada millat, sog'liq, sudlanganlik, oila, ota-ona maydonlari | Standart shablondan chiqariladi. Kompaniya qonun talab qilgan joyda (masalan, ayrim lavozimlarda sudlanganlik) alohida rozilik bilan qo'shadi. Millat — hech qachon. |
| `telegram_agent.py`, `sourcer.py` | Notanish odamlarga birinchi xabar (rahbar tasdig'i bilan) userbot orqali | SaaS'da faqat nomzod o'zi murojaat qilgan yoki rozilik bergan kanal orqali. |

Ijobiy jihat: ko'p joyda inson nazorati allaqachon bor (e'lon, chiquvchi qo'ng'iroq, CRM'ga yozish, birinchi xabar — faqat tasdiq bilan; qo'ng'iroq boshida «men AI» degan ogohlantirish; «qo'ng'iroq qilmang» ro'yxati). Bu madaniyat saqlanadi.

## 8. Xavfsizlik xatarlari

| # | Xatar | Darajasi (SaaS uchun) | Izoh |
|---|---|---|---|
| 1 | Tenant izolyatsiyasi faqat papka va `agent_of()` funksiyasida | Kritik | SaaS'da bitta `WHERE` unutilsa — boshqa kompaniya ma'lumoti chiqadi. Baza darajasida RLS kerak. |
| 2 | Login uchun urinishlar chegarasi (rate limit) yo'q | Yuqori | Desktop'da 127.0.0.1 da xavf kichik, internetda — parol tanlash hujumi. |
| 3 | CSRF tokeni yo'q, faqat `samesite=strict` | O'rta | SaaS'da qo'shimcha CSRF himoyasi va `Origin` tekshiruvi. |
| 4 | Parol xeshi PBKDF2 200k | Past | Argon2id'ga o'tish (eski xeshlar kirishda qayta xeshlanadi). |
| 5 | 2FA yo'q | Yuqori | Kompaniya egasi, admin va platforma xodimlari uchun majburiy TOTP. |
| 6 | Maxfiy kalitlar kaliti `app.db.key` faylida, baza yonida | O'rta | SaaS'da KMS/Vault yoki alohida maxfiy saqlagich, envelope encryption. |
| 7 | Nomzod fayllari, ovoz, qo'ng'iroq yozuvlari lokal diskda, shifrlanmagan | Yuqori | Obyekt ombori, server tomonida shifrlash, imzolangan qisqa muddatli havolalar. |
| 8 | `is_public()` tunnel orqali kelgan so'rovni sarlavhalar bo'yicha aniqlaydi | Past (desktop) | SaaS'da kerak emas — har yo'l o'z himoyasiga ega bo'ladi. |
| 9 | Audit jurnali yo'q (`events` — nomzod hodisalari, kim o'zgartirgani yo'q) | Yuqori | Har muhim amal: kim, qachon, nima, qaysi tenant. |
| 10 | Ma'lumotni saqlash muddati va o'chirish jarayoni yo'q (faqat chat tozalash) | Yuqori | Nomzod rozilik, saqlash muddati, «meni o'chiring» so'rovi. |
| 11 | Nomzod ma'lumoti AI provayderga (Gemini — chet el serverlari) yuboriladi | Yuqori (huquqiy) | Transchegaraviy uzatish. Nomzod roziligi, DPA, minimal ma'lumot, provayder tanlovi (§9). |
| 12 | Repozitoriy ochiq (public) | O'rta | Tijorat SaaS kodi uchun yopiq repozitoriy tavsiya etiladi. |

## 9. Huquqiy eslatma (ishga tushirishdan oldin yurist tekshirishi shart)

- **O'zbekiston:** «Shaxsga doir ma'lumotlar to'g'risida»gi qonun (ZRU-547, 2019) va 2021 yildagi o'zgartirishlar O'zbekiston fuqarolarining shaxsiy ma'lumotlarini O'zbekiston hududidagi serverlarda saqlashni talab qiladi. Shuning uchun asosiy baza va fayllar O'zbekistondagi data-markazda bo'lishi kerak.
- **Qozog'iston** va **Rossiya** ham ma'lumotni mamlakat ichida saqlashni talab qiladi. Har yangi bozor alohida mintaqa (region) bo'lib ochiladi.
- AI provayderiga (Gemini, OpenAI va h.k.) yuborish — transchegaraviy uzatish. Rozilik matni va qaysi ma'lumot yuborilishi aniq yozilishi kerak.
- Qo'ng'iroq va videoni yozib olish — ikki tomon roziligi bilan.
- Bu bo'lim huquqiy maslahat emas, faqat qaysi savollar yuristga berilishi kerakligi.

## 10. Qayta ishlatiladigan komponentlar (eng qimmatlilari)

1. `interviewer.py` + `prompts.py` + `schemas.py` — strukturali suhbat (skrining → talablar → test → yakun), faktlarni dalil bilan ajratish.
2. `evaluator.py` — mezon × dalil × og'irlik formulasi, «dalilsiz ball» va «ishonch past» qoidalari.
3. `providers/` + `llm.py` + `pricing.py` + `budget.py` — ko'p provayderli AI, eng arzon model tanlovi, xarajat hisobi va chegaralar.
4. `roles/` + `router.py` — ko'p rolli agent va suhbatni rolga yo'naltirish.
5. `skillpacks/` — Claude formatidagi skillar, shablon rejimi (AI'siz hujjat).
6. `channels/meta.py`, `mail.py`, `tgbot.py`, `webchat.py` — imzo tekshiruvi bilan kanal adapterlari.
7. `phone/` — ElevenLabs Agents integratsiyasi, rozilik va «qo'ng'iroq qilmang» ro'yxati.
8. `help/` — 41 yo'riqnoma, 4 tilda.
9. `i18n.js` — interfeys matnlari 4 tilda (yangi frontendga JSON qilib ko'chiriladi).
10. Testlar — domen qoidalarini himoya qiluvchi testlar `hrcore` bilan birga ko'chadi.

## 11. Yetishmayotgan funksiyalar (master prompt bo'yicha)

Kompaniya ro'yxatdan o'tishi va workspace · ko'p kompaniyaga a'zolik va workspace almashish · kengaytiriladigan RBAC (10 rol) · taklifnoma · server tomonidagi obuna, sinov, upgrade/downgrade, invoys, muvaffaqiyatsiz to'lov va grace · Payme/Click Merchant API · moslashtiriladigan pipeline bosqichlari · CV import va AI bilan ajratish (hozir faqat Telegram orqali kelgan fayl) · nomzod-vakansiya moslash · kalendar integratsiyasi va to'qnashuvsiz rejalashtirish · brauzerdagi video intervyu (real va asinxron) · transkripsiya va video hisobot · ikkinchi bosqich baholash · super admin paneli va daromad tahlili · audit jurnali · rozilik va saqlash muddati · e-pochta bildirishnomalari · ochiq sayt · qozoq tiliga tayyorgarlik · kompaniya valyutasi va vaqt mintaqasi (hozir Toshkent standart).
