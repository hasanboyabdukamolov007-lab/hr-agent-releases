# TECHNOLOGY_DECISIONS — texnologiya tanlovi va sabablari

Har qaror: nima tanlandi, nega, qanday muqobillar ko'rildi, qachon qayta ko'rib chiqiladi. Narxlar va mintaqaviy mavjudlik ishga tushirishdan oldin rasmiy sahifalardan qayta tekshiriladi.

Umumiy tamoyil: **kam harakatlanuvchi qism, mavjud kod bilan bir til, o'zimiz o'rnata oladigan (self-hosted) komponentlar** — chunki asosiy ma'lumot O'zbekiston ichida saqlanishi kerak va global bulut xizmatlarining ko'pi bu yerda mintaqaga ega emas.

## Qisqa jadval

| Qatlam | Tanlov | Asosiy sabab |
|---|---|---|
| Arxitektura | Modular monolit | Bitta jamoa, bitta deploy, aniq modul chegaralari; mikroxizmat keyin kerak bo'lsa ajratiladi |
| Backend tili/freymvorki | Python 3.12 + FastAPI | 39 ming qator mavjud domen kodi Python'da; FastAPI allaqachon ishlatilgan |
| Baza | PostgreSQL 16 | RLS, JSONB, `tstzrange` + `EXCLUDE` (to'qnashuvsiz intervyu), ishonchli |
| ORM / migratsiya | SQLAlchemy 2.0 (async) + Alembic | Standart, RLS bilan ishlaydi, versiyalangan migratsiya |
| Tenant izolyatsiyasi | Umumiy sxema + `tenant_id` + Postgres RLS | Minglab kompaniyaga kengayadi, baza darajasida kafolat |
| Auth | O'zimizniki: argon2id, server sessiyasi, TOTP 2FA | Ma'lumot O'zbekistonda qoladi; tashqi IdP majburiy emas |
| Fon vazifalari | Redis + arq | Mavjud asyncio kodiga mos, yengil, cron vazifalari bor |
| Kesh, rate limit, pub/sub | Redis 7 | Bitta komponent ko'p vazifa uchun |
| Fayl ombori | S3-mos obyekt ombori (MinIO self-hosted) | Mahalliy data-markazda o'rnatiladi; imzolangan havolalar |
| Real vaqt (panel) | Server-Sent Events + Redis pub/sub | Bildirishnoma va holat uchun yetarli, WebSocket'dan sodda |
| Video intervyu | LiveKit (self-hosted SFU) + LiveKit Egress | Ochiq kodli WebRTC, yozib olish, AI agent ulash imkoni |
| Asinxron video | Brauzer MediaRecorder → obyekt ombori | SFU'siz, arzon, internet sekin bo'lsa ham ishlaydi |
| Ovozli AI qo'ng'iroq | `VoiceAgentProvider` abstraksiyasi, 1-provayder ElevenLabs Agents (mavjud kod) | Mavjud integratsiya, o'zbek/rus/ingliz |
| Telefoniya | `TelephonyProvider`: SIP trunk (mahalliy operator) va Twilio | O'zbekiston raqamlari uchun mahalliy SIP kerak bo'ladi |
| Transkripsiya | `TranscriptionProvider`: Gemini audio (1-), ElevenLabs Scribe / Whisper-mos (2-) | Til sifati turlicha, almashtirib sinash kerak |
| LLM | Mavjud `providers/` qatlami, 1-provayder Gemini | Tayyor, sinovdan o'tgan, narx hisobi bor |
| To'lov | `PaymentProvider` abstraksiyasi: Payme Merchant API, Click SHOP API, bank o'tkazmasi (invoys) | O'zbekiston B2B bozori |
| E-pochta | SMTP orqali (provayder almashtiriladigan) | Tranzaksion xatlar |
| SMS | `SmsProvider`, mahalliy shlyuz (baholanadi) | OTP va eslatmalar |
| Frontend | Next.js 15 (React, TypeScript) + Tailwind + shadcn/ui | Ochiq sayt uchun SSR/SEO, workspace va admin uchun boy UI |
| i18n | next-intl (frontend), Babel/JSON kataloglar (backend) | uz, ru, en; kk keyin |
| API | REST (JSON) + OpenAPI 3.1, frontend uchun avtomatik TS klient | Oddiy, hujjatlanadi, sinash oson |
| Monitoring | Prometheus + Grafana, Loki (loglar), Sentry (self-hosted yoki GlitchTip) | Self-hosted, mahalliy |
| Konteyner | Docker, Docker Compose (dev/staging), boshida Compose + bitta-ikki server, keyin k3s/Kubernetes | Murakkablik o'sish bilan qo'shiladi |
| CI/CD | GitHub Actions | Hozir ishlatilmoqda |
| Testlar | pytest + pytest-asyncio, Testcontainers (Postgres), Playwright (E2E), Vitest | Izolyatsiya testlari haqiqiy Postgres'da |

## 1. Modular monolit, mikroxizmat emas

- Jamoa kichik, mahsulot hali bozorni topyapti. Mikroxizmatlar tarqoq tranzaksiya, deploy va monitoring murakkabligini qo'shadi.
- Modullar (`identity`, `tenancy`, `billing`, `recruiting`, `voice`, `interviews`, `evaluation`, `notifications`, `admin`, `ai`) o'z papkasi, o'z jadvallari va ochiq servis interfeysi bilan. Modul boshqa modul jadvaliga to'g'ridan-to'g'ri yozmaydi — bu `import-linter` qoidasi bilan CI'da tekshiriladi.
- Ajratish uchun tabiiy nomzodlar (kerak bo'lganda): media/video ishlov berish va ovozli qo'ng'iroq worker'lari — ular allaqachon alohida jarayon (arq worker, LiveKit agent) bo'lib ishga tushadi.

## 2. Python + FastAPI (yangi tilga o'tmaslik)

Muqobil: NestJS/TypeScript (frontend bilan bir til). Rad etildi, chunki suhbat dvigateli, baholash, provayderlar, skillar va 900 ga yaqin test Python'da — ularni qayta yozish oylar va regressiya xatari. FastAPI async, Pydantic 2 bilan, OpenAPI'ni o'zi chiqaradi.

## 3. PostgreSQL + RLS (tenant izolyatsiyasi)

Ko'rilgan variantlar:

| Variant | Plyus | Minus | Qaror |
|---|---|---|---|
| Har tenant alohida baza | Eng kuchli izolyatsiya | Minglab baza — migratsiya, ulanish, zaxira og'ir | Yo'q (faqat Enterprise uchun kelajakda variant) |
| Har tenant alohida sxema | O'rtacha izolyatsiya | Minglab sxemada migratsiya sekin, katalog shishadi | Yo'q |
| Umumiy sxema + `tenant_id` + RLS | Kengayadi, bitta migratsiya, baza kafolati | Har jadvalda siyosat bo'lishi shart | **Ha** |

Qanday ishlaydi:
- Ilova `app_user` roli bilan ulanadi: `NOSUPERUSER`, `NOBYPASSRLS`, jadval egasi emas. Har tenant jadvalida `ENABLE` va `FORCE ROW LEVEL SECURITY`.
- Har so'rov tranzaksiyasi boshida: `SET LOCAL app.tenant_id = '<uuid>'` va `SET LOCAL app.user_id = '<uuid>'`. Qiymat **frontend'dan emas**, serverdagi sessiyadan va a'zolik tekshiruvidan olinadi.
- Siyosat: `USING (tenant_id = current_setting('app.tenant_id')::uuid)` va xuddi shunday `WITH CHECK`.
- `app.tenant_id` o'rnatilmagan bo'lsa `current_setting(..., true)` NULL qaytaradi va hech bir qator ko'rinmaydi — xato «yopiq» tomonga.
- Platforma admini boshqa rol (`platform_admin`) bilan, alohida ulanish havzasi orqali kiradi; har kirish audit jurnaliga yoziladi.
- Fon vazifalari ham tenant kontekstini aniq o'rnatadi (vazifa ichida `tenant_id` majburiy argument).
- PgBouncer **transaction** rejimida ishlaydi — `SET LOCAL` tranzaksiya bilan tugaydi, ulanish boshqa tenant'ga «oqib» o'tmaydi.

Ikki qavatli himoya: (1) servis qatlamida har so'rov `tenant_id` bilan, (2) baza RLS. Testlar ikkalasini alohida tekshiradi (`DATABASE_DESIGN.md` §6).

## 4. Autentifikatsiya

- Parol: argon2id (`argon2-cffi`). Eski PBKDF2 xeshlar desktop'dan import qilinganda kirishda argon2id'ga qayta xeshlanadi.
- Sessiya: tasodifiy 256-bit token, bazada faqat uning SHA-256 xeshi; cookie `__Host-` prefiksi, `Secure; HttpOnly; SameSite=Lax`. CSRF: double-submit token + `Origin` tekshiruvi.
- 2FA: TOTP (RFC 6238) + zaxira kodlar. Platforma xodimlari, kompaniya egasi va adminlari uchun majburiy.
- E-pochtani tasdiqlash, parolni tiklash, taklifnoma — bir martalik, muddatli, xeshlangan tokenlar.
- Rate limit: login, parol tiklash, OTP, ro'yxatdan o'tish — IP va login bo'yicha (Redis).
- Keyin: Google/Microsoft orqali kirish (OIDC), Enterprise uchun SAML SSO.
- Muqobillar: Keycloak (og'ir, alohida xizmat), Auth0/Clerk (ma'lumot chet elda) — boshida kerak emas.

## 5. Fon vazifalari: arq + Redis

- Mavjud kod asyncio'da; arq async funksiyalarni to'g'ridan-to'g'ri ishga tushiradi, cron vazifalari bor (hozirgi `scheduler.py` ning har daqiqalik tekshiruvlari shunga o'tadi).
- Muqobillar: Celery (sinxron, og'irroq), Dramatiq, Procrastinate (Postgres asosida). Agar Redis'ni olib tashlash kerak bo'lsa, Procrastinate — zaxira variant.
- Idempotentlik: har vazifa `idempotency_key` bilan; tashqi xizmatga yozuvchi vazifalar «outbox» jadvali orqali (tranzaksiya bilan birga yoziladi, keyin yuboriladi).

## 6. Video intervyu: LiveKit

- Real vaqt intervyu (nomzod + intervyuer, yoki nomzod + AI intervyuer) uchun WebRTC SFU kerak. LiveKit ochiq kodli, o'zimiz O'zbekistondagi serverda o'rnatamiz, Egress bilan yozib oladi, «Agents» freymvorki AI ishtirokchini ulashga imkon beradi.
- Muqobillar: Jitsi (yozib olish va AI ulash noqulayroq), Daily/Twilio Video (bulut, ma'lumot chet elda), mediasoup (past darajali, ko'p qo'l mehnati).
- Asinxron intervyu: savol ko'rsatiladi → nomzod javobni brauzerda yozadi (MediaRecorder) → bo'laklab (chunked) obyekt omboriga yuklanadi. Internet uzilsa davom ettiriladi.
- Kamera va mikrofon **faqat** nomzod xavfsiz havolani ochib, brauzer ruxsatini o'zi berganda yoqiladi. Telefon qo'ng'irog'i hech qachon kameraga ruxsat hisoblanmaydi.
- TURN server (coturn) — korporativ tarmoq va mobil internet uchun majburiy.

## 7. Ovozli skrining va telefoniya

- Abstraksiyalar: `VoiceAgentProvider` (suhbat yuritadi: ElevenLabs Agents, keyin Gemini Live yoki OpenAI Realtime SIP orqali), `TelephonyProvider` (raqam va qo'ng'iroq: SIP trunk, Twilio).
- O'zbekiston raqamlari uchun mahalliy operatorning SIP trunk'i kerak bo'ladi (operator tanlovi va narxi — ochiq savol, `IMPLEMENTATION_ROADMAP.md` §Qarorlar).
- Har qo'ng'iroq boshida: «Men kompaniya nomidan AI yordamchiman, suhbat yozib olinadi, davom etamizmi?» — rozilik «yo'q» bo'lsa qo'ng'iroq yakunlanadi va qayd etiladi (mavjud `phone/prompt.py` qoidasi kengaytiriladi).
- Telethon userbot va py-tgcalls SaaS'ga ko'chirilmaydi (`PROJECT_AUDIT.md` §4).

## 8. To'lov

- Abstraksiya `PaymentProvider`: `create_checkout()`, `handle_webhook()`, `refund()`, `tokenize_card()` (avto-yangilash uchun), `capabilities`.
- 1-bosqich provayderlari:
  - **Payme Merchant API** — server-to-server JSON-RPC (CheckPerformTransaction, CreateTransaction, PerformTransaction, CancelTransaction, CheckTransaction, GetStatement). Kartani saqlash (Subscribe API) avto-yangilash uchun.
  - **Click SHOP API** — Prepare/Complete, imzo tekshiruvi.
  - **Bank o'tkazmasi (invoys)** — O'zbekistonda B2B ko'pincha hisob-raqam orqali to'laydi. Tizim invoys chiqaradi, super admin to'lov tushganini tasdiqlaydi. Elektron hisob-faktura operatori integratsiyasi — keyingi bosqich.
- Keyin: Uzum (merchant API mavjudligi tekshiriladi), Qozog'iston uchun mahalliy provayder, xalqaro mijozlar uchun Stripe (alohida yuridik shaxs kerak bo'ladi).
- Kredentsiallar mavjud deb hisoblanmaydi: provayder sozlanmagan bo'lsa, u tarif sahifasida ko'rinmaydi.
- Narx va limitlar kodda emas — `plans`, `plan_prices`, `plan_features` jadvallarida, super admin panelidan tahrirlanadi.

## 9. Frontend: Next.js

- Uchta interfeys: (A) ochiq sayt — SEO kerak, (B) kompaniya workspace'i, (C) super admin.
- Bitta Next.js ilovasi, uchta route guruhi: `(marketing)`, `(app)`, `(admin)`. Admin alohida subdomen (`admin.`) va alohida cookie bilan; ruxsat baribir backend'da tekshiriladi.
- UI: Tailwind + shadcn/ui (Radix asosida, accessibility yaxshi), jadvallar uchun TanStack Table, so'rovlar uchun TanStack Query, formalar uchun React Hook Form + Zod.
- API klienti OpenAPI'dan avtomatik generatsiya qilinadi (`openapi-typescript`) — backend va frontend kelishmovchiligi build vaqtida ko'rinadi.
- Mavjud `i18n.js` dagi tarjimalar JSON kataloglarga ko'chiriladi.
- Muqobillar: SvelteKit (jamoa topish qiyinroq), mavjud vanilla JS'ni davom ettirish (uch interfeys uchun yetmaydi).

## 10. Infratuzilma va joylashuv

- Asosiy mintaqa: O'zbekistondagi data-markaz (shaxsiy ma'lumotlar qonuni). Provayder tanlovi — ochiq savol.
- Boshlanish: 3 ta server — (1) ilova + worker, (2) PostgreSQL (asosiy) + Redis, (3) LiveKit + TURN + MinIO; alohida zaxira joyi (boshqa data-markaz). Docker Compose bilan.
- O'sish: k3s/Kubernetes, Postgres replikasi, MinIO klaster.
- Zaxira: Postgres — pgBackRest (to'liq + WAL arxiv, nuqtaga qaytarish), MinIO — boshqa joyga replikatsiya. Qayta tiklash har chorakda sinab ko'riladi.
- Maxfiy qiymatlar: Vault yoki SOPS + age; ilova sirlari `.env` faylda emas. Tenant API kalitlari envelope encryption bilan (ma'lumot kaliti har tenant uchun, asosiy kalit Vault'da).

## 11. Qachon qayta ko'rib chiqiladi

- 500+ faol tenant yoki bitta tenant bazaning 20%+ yukini bersa — katta tenant'larni alohida bazaga ko'chirish varianti.
- Ovoz/video yuklamasi ilova serverini bosib qo'ysa — media worker'larni alohida klasterga.
- Qozog'iston bozori ochilganda — alohida mintaqa (o'z bazasi, o'z ombori), umumiy kod.
