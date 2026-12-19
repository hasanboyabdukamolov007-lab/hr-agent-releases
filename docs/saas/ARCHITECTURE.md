# ARCHITECTURE — AI Recruiter multi-tenant SaaS arxitekturasi

Bog'liq hujjatlar: `PROJECT_AUDIT.md` (hozirgi holat), `TECHNOLOGY_DECISIONS.md` (nega aynan shu texnologiyalar), `DATABASE_DESIGN.md` (sxema), `IMPLEMENTATION_ROADMAP.md` (bosqichlar).

## 1. Asosiy qaror: qayta yozish emas, domen yadrosini ajratish

```
                        ┌─────────────────────────────────┐
                        │  hrcore  (umumiy Python paket)  │
                        │  suhbat dvigateli, baholash,    │
                        │  AI provayderlar, rollar,       │
                        │  skillar, kanal adapterlari,    │
                        │  narxlar, qo'llanmalar          │
                        └───────────┬──────────┬──────────┘
                     Repository/Port│          │Repository/Port
                 ┌──────────────────┘          └──────────────────┐
     ┌───────────▼────────────┐                     ┌─────────────▼─────────────┐
     │ HR-Agent Desktop 3.x   │                     │ AI Recruiter SaaS (server)│
     │ SQLite, YAML, Telethon │                     │ PostgreSQL+RLS, Redis,    │
     │ Windows, on-premise    │                     │ MinIO, LiveKit, Next.js   │
     └────────────────────────┘                     └───────────────────────────┘
```

- `recruiter/` dagi domen mantiqi saqlash va tashqi xizmatlardan **portlar** (Python `Protocol`) orqali ajratiladi: `CandidateRepo`, `VacancyRepo`, `MessageRepo`, `UsageRecorder`, `SecretStore`, `Clock`, `Notifier`, `FileStore`.
- Desktop shu portlarning SQLite/YAML/lokal disk realizatsiyasini ishlatadi — mavjud ~900 test o'zgarmasdan o'tishda davom etadi. Bu migratsiyaning xavfsizlik kafolati.
- SaaS shu portlarning PostgreSQL/MinIO realizatsiyasini ishlatadi.
- Desktop'dan SaaS'ga ko'chish: mavjud `.hragent` paket formati (`handover.py`) asosida «Desktop'dan import» funksiyasi — kompaniya o'z vakansiyalari, rollari, skillari va (rozilik bilan) nomzodlarini olib o'tadi.

## 2. Tizim ko'rinishi

```
 Internet
   │
   ▼
 ┌──────────────┐   HTTPS (TLS 1.3)
 │ Caddy/Nginx  │──────────────────────────────────────────────┐
 │ reverse proxy│                                              │
 └──┬───────┬───┘                                              │
    │       │                                                  │
    ▼       ▼                                                  ▼
 ┌──────┐ ┌──────────────────────────┐   ┌───────────────┐  ┌──────────────┐
 │Next.js│ │ API (FastAPI, N nusxa)  │──▶│ PostgreSQL 16 │  │ LiveKit SFU  │
 │ web   │ │  modullar: identity,    │   │ RLS, PgBouncer│  │ + Egress     │
 │(sayt, │ │  tenancy, billing,      │   └───────────────┘  │ + coturn     │
 │ app,  │ │  recruiting, voice,     │──▶┌───────────────┐  └──────┬───────┘
 │ admin)│ │  interviews, evaluation,│   │ Redis 7       │         │
 └──────┘ │  notifications, admin,  │   │ navbat, kesh,  │         │
          │  ai, audit              │   │ rate limit     │         │
          └───────────┬─────────────┘   └───────┬───────┘         │
                      │                         │                 │
                      ▼                         ▼                 ▼
          ┌──────────────────────┐   ┌────────────────────┐  ┌──────────┐
          │ Webhook kirishlari   │   │ arq worker'lar     │  │ MinIO    │
          │ Payme, Click, Meta,  │   │ AI, CV tahlil,     │  │ (S3)     │
          │ Telegram bot,        │   │ transkripsiya,     │  │ CV, audio│
          │ ElevenLabs, LiveKit  │   │ eslatmalar, cron,  │  │ video,   │
          └──────────────────────┘   │ hisobotlar, outbox │  │ hisobot  │
                                     └─────────┬──────────┘  └──────────┘
                                               ▼
                         Tashqi: LLM (Gemini, ...), ElevenLabs, SIP trunk,
                         Google/Microsoft kalendar, SMTP, SMS shlyuz
```

## 3. Modullar (modular monolit)

Har modul: `api/` (router), `service/` (biznes mantiq), `repo/` (baza), `schemas/` (Pydantic), `events.py` (modul hodisalari). Boshqa modulga faqat uning `service` interfeysi orqali murojaat qilinadi.

| Modul | Vazifasi | Asosiy jadvallar |
|---|---|---|
| `identity` | Foydalanuvchi, parol, sessiya, 2FA, e-pochta tasdiqi, parol tiklash | `users`, `user_sessions`, `user_mfa`, `auth_tokens` |
| `tenancy` | Kompaniya, a'zolik, taklifnoma, rollar va ruxsatlar, workspace almashish, kompaniya sozlamalari va brendi | `tenants`, `memberships`, `invitations`, `roles`, `role_permissions`, `tenant_settings` |
| `billing` | Tariflar, obuna, sinov, limitlar, foydalanish hisobi, invoys, to'lov provayderlari | `plans`, `plan_prices`, `plan_features`, `subscriptions`, `invoices`, `payments`, `payment_provider_events`, `usage_counters` |
| `recruiting` | Vakansiyalar, nomzodlar, CV, pipeline, eslatmalar, moslash | `vacancies`, `candidates`, `candidate_files`, `applications`, `pipelines`, `pipeline_stages`, `stage_transitions`, `notes` |
| `conversations` | Kanal orqali yozishma (hrcore suhbat dvigateli), rollar, kanal ulanishlari | `channel_connections`, `conversations`, `messages`, `agent_roles` |
| `voice` | AI ovozli skrining qo'ng'iroqlari, rozilik, «qo'ng'iroq qilmang» ro'yxati | `voice_calls`, `call_consents`, `call_scripts` |
| `scheduling` | Kalendar ulanishi, mavjudlik, slotlar, intervyu bron qilish, eslatma, no-show | `calendar_connections`, `availability_rules`, `interviews`, `interview_participants` |
| `interviews` | Video xona, xavfsiz havola, yozuv, asinxron javoblar, halollik hodisalari | `interview_sessions`, `interview_recordings`, `async_answers`, `integrity_events` |
| `evaluation` | Mezonlar (kompaniya tasdiqlaydi), AI baholash, dalillar, inson ko'rib chiqishi va bekor qilish | `evaluation_templates`, `evaluations`, `evaluation_scores`, `evaluation_overrides` |
| `assessments` | Ikkinchi bosqich: situatsion, texnik, amaliy topshiriqlar | `assessments`, `assessment_items`, `assessment_attempts` |
| `ai` | Provayder ro'yxati, model tanlovi, so'rov jurnali, xarajat, oylik limit | `ai_provider_configs`, `ai_requests`, `ai_usage_daily` |
| `notifications` | In-app, e-pochta, Telegram bot, SMS; shablonlar; foydalanuvchi afzalliklari | `notifications`, `notification_preferences`, `notification_templates`, `outbox` |
| `privacy` | Rozilik, saqlash muddati, o'chirish so'rovi, eksport | `consents`, `retention_policies`, `data_requests` |
| `audit` | Hamma muhim amallar jurnali | `audit_log` |
| `platform_admin` | Super admin: kompaniyalar, obunalar, daromad, provayderlar, feature flag'lar, qo'llab-quvvatlash | `feature_flags`, `platform_settings`, `support_access_grants` |

## 4. So'rov yo'li va tenant konteksti

```
Brauzer ──cookie──▶ API
  1. Sessiya → user_id (identity)
  2. URL'dagi workspace slug yoki X-Workspace sarlavhasi → tenant (faqat ko'rsatma!)
  3. memberships: (user_id, tenant_id, status=active) bormi?  Yo'q → 404
  4. tenant.status: active/trial/grace → davom; suspended → 423; ruxsatlar yuklanadi
  5. Tranzaksiya: SET LOCAL app.tenant_id, app.user_id
  6. Ruxsat tekshiruvi: require("candidates.read") va h.k.
  7. Limit tekshiruvi (billing.entitlements) — yangi resurs yaratishda
  8. Servis → repo → PostgreSQL (RLS qo'shimcha filtr)
  9. audit_log (yozuvchi amallar)
```

- Frontend yuborgan `tenant_id` hech qachon ishonchli manba emas. U faqat «qaysi workspace'ni nazarda tutyapman» degan ko'rsatma, haqiqiy qiymat a'zolik tekshiruvidan keyin serverda o'rnatiladi.
- Boshqa tenant resursiga murojaat 403 emas, **404** qaytaradi (resurs borligini ham oshkor qilmaslik uchun).
- Webhook'lar (Payme, Meta, ElevenLabs, LiveKit) sessiyasiz keladi: tenant imzolangan identifikatordan aniqlanadi (masalan, `channel_connections.webhook_secret` yoki to'lov `invoice_id`), keyin kontekst o'rnatiladi.

## 5. Rollar va ruxsatlar (RBAC)

- **Ruxsat** — `soha.amal` ko'rinishidagi qator: `vacancies.create`, `candidates.read`, `candidates.read_sensitive`, `evaluations.override`, `interviews.schedule`, `members.invite`, `billing.manage`, `settings.ai`, `audit.read` ...
- **Rol** — ruxsatlar to'plami. Tizim rollari (o'chirib bo'lmaydi, kod yangilanishi bilan yangilanadi) va kompaniya o'zi yaratadigan maxsus rollar.
- **Platforma rollari** (tenant'ga bog'liq emas): Super Admin, Platform Support, Billing Administrator.
- **Kompaniya rollari** (standart): Owner, Admin, HR Manager, Recruiter, Interviewer, Hiring Manager, Read-only.
- Qo'shimcha cheklov: Interviewer va Hiring Manager faqat o'zlariga biriktirilgan vakansiya va intervyularni ko'radi (`vacancy_members` orqali, RLS siyosatiga ham qo'shiladi).
- Platform Support tenant ma'lumotini faqat kompaniya egasi bergan vaqtinchalik ruxsat (`support_access_grants`, muddatli) bilan ko'radi; har ko'rish audit jurnaliga.

| Ruxsat (namuna) | Owner | Admin | HR Mgr | Recruiter | Interviewer | Hiring Mgr | Read-only |
|---|---|---|---|---|---|---|---|
| Billing va obuna | ✓ | — | — | — | — | — | — |
| A'zolar va rollar | ✓ | ✓ | — | — | — | — | — |
| Kompaniya, AI sozlamalari | ✓ | ✓ | — | — | — | — | — |
| Vakansiya yaratish/yopish | ✓ | ✓ | ✓ | ✓ | — | — | — |
| Nomzodlar (o'qish) | ✓ | ✓ | ✓ | ✓ | biriktirilgan | biriktirilgan | ✓ |
| Sezgir maydonlar | ✓ | ✓ | ✓ | — | — | — | — |
| Intervyu rejalashtirish | ✓ | ✓ | ✓ | ✓ | o'ziniki | — | — |
| AI bahosini bekor qilish | ✓ | ✓ | ✓ | ✓ | o'z intervyusi | ✓ | — |
| Yakuniy qaror (hired/rejected) | ✓ | ✓ | ✓ | — | — | ✓ | — |
| Audit jurnali | ✓ | ✓ | — | — | — | — | — |

## 6. AI qatlami

- Mavjud `providers/` + `llm.py` `hrcore.ai` ga ko'chadi. Har chaqiriq `AiContext(tenant_id, user_id, purpose, resource)` bilan.
- Kalit manbai: (a) platforma kaliti — tarif ichidagi AI kvotasi bilan, yoki (b) kompaniyaning o'z kaliti (BYOK, Enterprise). Kalitlar faqat backend'da, envelope encryption bilan; frontend'ga hech qachon chiqmaydi, panelda faqat oxirgi 4 belgi.
- Har chaqiriq `ai_requests` jurnaliga: provayder, model, maqsad, kirish/chiqish tokenlari, narx (USD, mavjud `pricing.py` jadvalidan), davomiylik, xato. Kunlik agregat `ai_usage_daily`.
- Limitlar: tarif oylik AI kvotasi (so'rov yoki $), kompaniyaning o'z kunlik chegarasi (mavjud `budget.py` g'oyasi), vazifa narxi chegarasi (`max_task_usd`). Kvota tugasa — AI to'xtaydi, ma'lumot saqlanadi, egasiga bildirishnoma.
- Ma'lumotni minimallashtirish: AI'ga faqat baholash uchun kerakli maydonlar boradi, sezgir maydonlar (`sensitive=true`) hech qachon. Bu `hrcore` da allaqachon qisman bor (anketa sezgir maydonlari).

## 7. Asosiy jarayonlar

### 7.1 Pipeline

Standart bosqichlar (kompaniya o'zgartiradi, qo'shadi, olib tashlaydi): Qo'shildi → CV tahlil → AI moslash → Ovozli skrining → Intervyu belgilandi → Video intervyu → AI baholash → HR ko'rib chiqish → 2-bosqich taklif → 2-bosqich baholash → Yakuniy suhbat → Qaror → Ishga olindi / Rad etildi.

- Har bosqichning `kind` turi bor (`system_auto` — tizim o'tkazishi mumkin, masalan «CV tahlil qilindi»; `human_decision` — faqat inson). «Rad etildi» va «Ishga olindi» doim `human_decision`.
- Har o'tish `stage_transitions` ga: kimdan-kimga, kim, qachon, sabab, AI tavsiyasi bormi.

### 7.2 CV qabul qilish

Yuklash (PDF/DOCX/rasm, maks. hajm tarifda) → antivirus (ClamAV) → MinIO → fon vazifasi: matn ajratish → AI tuzilmali profil (tajriba, ko'nikma, ta'lim, tillar) dalil bilan → takroriy nomzodni aniqlash (telefon, e-pochta) → vakansiyalar bilan moslash bali va izohi.

### 7.3 AI ovozli skrining

```
Recruiter «Qo'ng'iroq qilish» (yoki qoida: nomzod rozilik bergan + ish vaqti)
 → voice.start_call: rozilik bor? «qo'ng'iroq qilmang»da emas? ish vaqti? limit?
 → VoiceAgentProvider: vakansiya savollari + kompaniya sozlagan suhbat oqimi
 → Qo'ng'iroq: AI o'zini tanishtiradi → maqsad → yozib olish roziligi → savollar
 → Webhook: transkript, yozuv, tuzilmali javoblar
 → worker: xulosa, mos vakansiyalar, keyingi qadam TAVSIYASI
 → nomzod kartasi + Recruiter'ga bildirishnoma
 → (qiziqish bor va talablar bajarilgan) → 7.4 ga taklif
```

### 7.4 Intervyu rejalashtirish

- Mavjudlik: intervyuerning ish vaqti qoidalari + ulangan kalendarlardagi band vaqtlar (Google/Microsoft free/busy) + tizimdagi intervyular.
- Slot hisoblash tenant vaqt mintaqasida, nomzodga uning vaqt mintaqasida ko'rsatiladi; bazada hammasi UTC (`timestamptz`).
- To'qnashuv **baza darajasida** taqiqlanadi: `interview_participants` da `EXCLUDE USING gist (user_id WITH =, slot WITH &&)` — ikki parallel so'rov ham bir intervyuerni bir vaqtga band qila olmaydi.
- Bron → kalendar hodisasi (ulangan bo'lsa) + ICS ilova bilan xat + eslatmalar (24 soat va 1 soat oldin) + qayta rejalashtirish/bekor qilish havolasi + no-show belgilash.

### 7.5 Video intervyu

```
Nomzodga xavfsiz havola: /i/<token>  (token: 256-bit, xeshlangan, muddatli, bir sessiyaga)
 → Sahifa: kim, qaysi kompaniya, nima yoziladi, qancha saqlanadi, kim ko'radi
 → Nomzod rozilik beradi (consents ga yoziladi) → brauzer kamera/mikrofon ruxsati
 → Texnik tekshiruv (kamera, mikrofon, internet)
 → Rejim:
     real vaqt — LiveKit xona (nomzod + intervyuer, ixtiyoriy AI yordamchi)
     asinxron — savol → javob yozish → yuklash (bo'laklab, davom ettirsa bo'ladi)
 → Yozuv (rozilik bilan) → MinIO (shifrlangan) → transkripsiya → AI hisobot
 → Video istamagan/qila olmagan nomzodga: audio-only yoki yozma intervyu
```

### 7.6 AI baholash va inson nazorati

1. Kompaniya vakansiya uchun `evaluation_template` tuzadi va **tasdiqlaydi** (mezon, og'irlik, rubrika — mavjud `Criterion` modeli). Tasdiqlanmagan shablon bilan baholash ishga tushmaydi.
2. AI har mezon bo'yicha: ball (0–5), dalil (nomzodning asl so'zidan iqtibos va vaqt belgisi), izoh, ishonch darajasi, «ma'lumot yetarli emas» belgisi.
3. Yakuniy ball mavjud shaffof formula bilan kodda hisoblanadi (`evaluator.py`).
4. Natija holati `ai_draft`. Recruiter/Hiring Manager ko'rib chiqadi: qabul qiladi, ballni o'zgartiradi (sabab majburiy → `evaluation_overrides`), yoki rad etadi.
5. Asl javoblar (transkript, yozuv) o'zgarmas saqlanadi; AI natijasi faqat ularga havola qiladi.
6. AI hech qachon nomzodni o'zi rad etmaydi va ishga olmaydi.

### 7.7 Halollik hodisalari (anti-cheating)

- Faqat obyektiv texnik hodisalar: kamera uzildi, mikrofon uzildi, sessiya qayta-qayta uzildi, kamera ko'rinishi yo'qoldi, (kompaniya yoqgan va nomzod rozi bo'lgan bo'lsa) kadrda bir necha odam ehtimoli, oldindan e'lon qilingan qoida buzilishi (masalan, boshqa oynaga o'tish — faqat asinxron testda va oldindan aytilgan bo'lsa).
- Ko'z harakati, yuz ifodasi, his-tuyg'u, tashqi ko'rinish, nogironlik, aksent — **ishlatilmaydi** va hech qanday xulosaga asos bo'lmaydi.
- Kompaniya siyosati yoqilgan bo'lsa: 1-hodisa — ogohlantirish, 2-hodisa — ikkinchi ogohlantirish, 3-hodisa — siyosatga ko'ra pauza yoki yakunlash. Har safar nomzodga sababi va texnik yordam (qayta ulanish) ko'rsatiladi.
- Hodisalar ballga ta'sir qilmaydi — faqat inson ko'rib chiqishi uchun kontekst (`integrity_events`), nomzod izoh qoldira oladi.

### 7.8 Ikkinchi bosqich

HR AI hisobotini va asl javoblarni ko'rib chiqib, nomzodni 2-bosqichga taklif qiladi. Topshiriq turlari: situatsion savollar, texnik test, amaliy topshiriq (fayl yuklash), strukturali xulq-atvor savollari. Klinik psixologik test va shaxsiyat turini aniqlash yo'q. Baholash yana 7.6 tartibida, yakuniy qaror inson tomonidan.

## 8. Bildirishnomalar

- Kanal: in-app (SSE), e-pochta, Telegram bot (O'zbekistonda eng ko'p ishlatiladigan), SMS (keyin).
- Hamma tashqi yuborish **outbox** jadvali orqali: biznes tranzaksiya bilan birga yoziladi, worker yuboradi, qayta urinadi, natijani yozadi. Takroriy yuborish idempotency kaliti bilan bloklanadi.
- Shablonlar tilga qarab (uz/ru/en), kompaniya o'z matnini kiritishi mumkin.

## 9. Ko'p tillilik va mintaqa

- Interfeys: uz (lotin), ru, en; uz_cyrl mavjud tarjimalardan; kk — katalog tayyorlanadi, tarjima keyin.
- Kompaniya: asosiy til, vaqt mintaqasi (IANA, masalan `Asia/Tashkent`, `Asia/Almaty`), valyuta (ISO 4217: UZS, KZT, USD, RUB), sana va son formati (CLDR orqali).
- Foydalanuvchi: o'z interfeys tili va vaqt mintaqasi (kompaniyanikidan farq qilishi mumkin).
- Pul summalari: butun son eng kichik birlikda (tiyin) + valyuta kodi; hech qachon float.
- AI suhbat tili: nomzod yozgan til, vakansiyada ruxsat etilgan tillar ichida.

## 10. Xavfsizlik arxitekturasi (qisqa)

- Tarmoq: faqat 443 ochiq; baza, Redis, MinIO ichki tarmoqda. Admin paneli alohida subdomen, IP cheklovi ixtiyoriy.
- Transport: TLS 1.3, HSTS. Ichki xizmatlar orasida ham TLS (o'sish bosqichida).
- Ma'lumot: Postgres disk shifrlash (LUKS), MinIO server tomonida shifrlash (SSE-KMS), tenant sirlari envelope encryption.
- Fayllarga kirish: faqat backend tekshirgandan keyin beriladigan 5 daqiqalik imzolangan havola; havolada tenant va fayl ID, boshqa tenant fayliga havola yasab bo'lmaydi.
- Kirish validatsiyasi: Pydantic (backend), Zod (frontend), fayl turi magic-bytes bo'yicha, hajm chegarasi.
- Rate limit: auth, ochiq nomzod sahifalari, AI'ga bog'liq so'rovlar, webhook'lar.
- Audit: kim, qachon, qaysi tenant, qaysi resurs, qaysi amal, IP, user-agent; o'zgartirishlar uchun oldingi/keyingi qiymat (sezgir maydonlarsiz).
- Sezgir ma'lumot: CV, audio, video, transkript — `sensitive` deb belgilanadi, saqlash muddati bilan; muddat tugaganda worker o'chiradi va `data_requests`/audit'ga yozadi.
- Bog'liqliklar: Dependabot, `pip-audit`, `npm audit`, konteyner skaneri (Trivy) CI'da.

## 11. Repozitoriy tuzilmasi (taklif)

```
/                         (yangi yopiq repozitoriy tavsiya etiladi — PROJECT_AUDIT §8 #12)
├── packages/
│   └── hrcore/           recruiter/ dan ajratilgan domen yadrosi (desktop ham ishlatadi)
├── apps/
│   ├── api/              FastAPI modular monolit
│   │   ├── app/
│   │   │   ├── core/     config, db (session + tenant context), security, rate limit, i18n
│   │   │   ├── modules/  identity, tenancy, billing, recruiting, conversations, voice,
│   │   │   │             scheduling, interviews, evaluation, assessments, ai,
│   │   │   │             notifications, privacy, audit, platform_admin
│   │   │   └── workers/  arq vazifalari (modul bo'yicha)
│   │   ├── migrations/   Alembic
│   │   └── tests/        unit, integration (Testcontainers), tenant_isolation/
│   ├── web/              Next.js: (marketing) (app) (admin)
│   └── interview-agent/  LiveKit agent (AI intervyu yordamchisi), alohida jarayon
├── infra/
│   ├── docker/           Dockerfile'lar, docker-compose.{dev,staging}.yml
│   ├── deploy/           server sozlamalari, Caddy, pgBackRest, monitoring
│   └── k8s/              (o'sish bosqichida)
└── docs/                 ADR (arxitektura qarorlari), runbook'lar, API
```

`hrcore` ni hozirgi `hr-agent-releases` repozitoriysida ajratish (desktop shu paketga o'tadi), keyin SaaS repozitoriysi uni versiyalangan paket sifatida ishlatadi. Yoki ikkalasi bitta monorepoda. Bu egasi tanlaydigan qaror (`IMPLEMENTATION_ROADMAP.md` §Qarorlar).
