# IMPLEMENTATION_ROADMAP — bosqichlar, PR'lar va qabul mezonlari

Tartib qoidalari:
- Har bosqich bir nechta kichik PR; har PR to'g'ridan-to'g'ri `main` ga (boshqa PR tarmog'i ustiga emas).
- Har PR: testlar yashil, tenant izolyatsiyasi testlari yashil, migratsiya `upgrade → downgrade → upgrade` sinovidan o'tgan, nima jonli sinalmagani PR tavsifida aniq yozilgan.
- Merge va reliz — doim egasining qadami.
- Hajm belgisi: **S** — kichik, **M** — o'rta, **L** — katta (vaqt emas, ish hajmi).
- 0-bosqich (shu hujjatlar) tasdiqlanmaguncha hech qanday arxitektura o'zgarishi yoki buzuvchi o'zgarish qilinmaydi.

## Tasdiqlash kerak bo'lgan qarorlar (1-bosqichdan oldin)

| # | Savol | Tavsiyam | Nega muhim |
|---|---|---|---|
| Q1 | SaaS kodi qayerda: yangi yopiq repozitoriy yoki shu repozitoriyda? | Yangi **yopiq** repozitoriy (`ai-recruiter-saas`); `hrcore` shu yerda ajratiladi va paket bo'lib ulanadi | Bu repozitoriy ochiq (public) va desktop relizlari uchun |
| Q2 | Desktop 3.x davom etadimi? | Ha, «on-premise» nashr sifatida, faqat xatolar va xavfsizlik tuzatishlari; yangi funksiyalar SaaS'da | Mavjud mijozlar ishlashda davom etadi |
| Q3 | Birinchi bozor va hosting | O'zbekiston, O'zbekistondagi data-markaz | Shaxsiy ma'lumotlarni lokalizatsiya qilish talabi |
| Q4 | To'lovni kim qabul qiladi (yuridik shaxs, Payme/Click merchant shartnomasi) | Egasining yuridik shaxsi; shartnoma 3-bosqichdan oldin | Merchant API kalitlari shartnomasiz berilmaydi |
| Q5 | AI xarajati kimda: platforma kaliti (tarif ichida) yoki mijoz kaliti? | Ikkalasi: tarifda AI kvotasi platforma kalitida, Enterprise'da o'z kaliti (BYOK) | Narxlash va marja |
| Q6 | Telefon raqamlari: qaysi SIP operator? | 4-bosqichdan oldin 2–3 mahalliy operatordan taklif olish | Twilio O'zbekiston raqamlarini bermasligi mumkin |
| Q7 | Mahsulot nomi va domen | Egasi tanlaydi | Sayt, xatlar, brend |
| Q8 | Tariflar va narxlar (boshlang'ich qiymatlar) | Egasi beradi; tizimda istalgan payt o'zgartiriladi | Sayt va billing uchun |
| Q9 | AI'ga nomzod ma'lumotini chet el provayderiga yuborish | Yurist xulosasi + nomzod roziligi matni 4-bosqichdan oldin | Huquqiy xatar |
| Q10 | Jamoa | Kamida: 1 backend, 1 frontend, 0.5 DevOps, yurist maslahati | Hajm katta |

## Bosqichlar

### 0-bosqich — Repozitoriy auditi ✅ (shu PR)

Natija: `PROJECT_AUDIT.md`, `ARCHITECTURE.md`, `DATABASE_DESIGN.md`, `TECHNOLOGY_DECISIONS.md`, shu hujjat. Kod o'zgarmagan.

### 1-bosqich — Poydevor, multi-tenancy va RBAC

| PR | Mazmun | Hajm |
|---|---|---|
| 1.1 | `hrcore` ajratish (1-qism): portlar (`Protocol`), `config` modellar, `providers`/`llm`/`pricing`, `prompts`, `schemas`. Desktop shu paketdan import qiladi. Mavjud testlar o'zgarishsiz o'tadi | L |
| 1.2 | `hrcore` ajratish (2-qism): `interviewer`, `evaluator`, `screening`, `roles`, `router`, `skillpacks` (parsing) — SQLite'dan portlar orqali | L |
| 1.3 | SaaS skeleti: `apps/api` (FastAPI, modul tuzilmasi, sozlamalar, loglar, health), `apps/web` (Next.js bo'sh), Docker Compose (Postgres, Redis, MinIO), CI (lint, test, Testcontainers) | M |
| 1.4 | Baza asosi: Alembic, rollar (`app_owner`, `app_user`, `platform_admin`), `enable_tenant_rls()` yordamchisi, RLS qamrovi testi, tenant konteksti (`SET LOCAL`) | M |
| 1.5 | `identity`: ro'yxatdan o'tish, e-pochta tasdiqi, kirish, chiqish, argon2id, sessiya, CSRF, rate limit, parol tiklash, TOTP 2FA | L |
| 1.6 | `tenancy`: kompaniya yaratish, a'zolik, taklifnoma, workspace almashish, kompaniya profili va brendi | M |
| 1.7 | RBAC: ruxsatlar katalogi, tizim rollari, maxsus rollar, `require()` dekoratori, ko'rish doirasi (assigned) RLS siyosati | M |
| 1.8 | `audit`: jurnal, avtomatik yozish (yozuvchi endpoint'lar), ko'rish sahifasi | S |
| 1.9 | Frontend: kirish, ro'yxatdan o'tish, kompaniya yaratish, a'zolar va rollar sahifalari, workspace almashtirgich, uz/ru/en | L |

Qabul: ikki kompaniya mustaqil ro'yxatdan o'tadi; bir foydalanuvchi ikkalasiga a'zo bo'lib almasha oladi; Admin xodim taklif qiladi va rol beradi; ikki tenant testi (§6, `DATABASE_DESIGN.md`) va RLS qamrovi testi yashil; desktop testlari yashil.

### 2-bosqich — Rekruting yadrosi

| PR | Mazmun | Hajm |
|---|---|---|
| 2.1 | Vakansiyalar: CRUD, nashr/yopish, talablar, maosh (valyuta bilan), savollar; shablonlar (mavjud `templates/workspaces` dan) | M |
| 2.2 | Nomzodlar: qo'lda qo'shish, CSV/XLSX import, qidiruv va filtr, takroriy nomzodni aniqlash | M |
| 2.3 | CV: yuklash, antivirus, MinIO, matn ajratish, AI tuzilmali profil (dalil bilan), `ai_requests` jurnali | L |
| 2.4 | Pipeline: moslashtiriladigan bosqichlar, kanban, o'tishlar tarixi, mas'ul shaxs, «rad etildi/ishga olindi» faqat inson | M |
| 2.5 | Nomzod-vakansiya moslash: ball va izoh (tavsiya sifatida) | M |
| 2.6 | Kanallar (1-qism): Telegram bot va sayt chati orqali nomzod suhbati (`hrcore` suhbat dvigateli), onlayn anketa (sezgir maydonlarsiz standart shablon) | L |
| 2.7 | Dashboard: voronka, manbalar, javob vaqti (mavjud `reports.py`/metrikalar asosida) | M |
| 2.8 | Desktop'dan import (`.hragent` paket): quruq yugurish hisoboti, rozilik tasdig'i, import | M |

Qabul: kompaniya vakansiya ochadi, CV yuklaydi, AI profil va moslash balini ko'radi, nomzodni bosqichlar bo'yicha suradi; Telegram bot orqali kelgan nomzod bilan AI suhbatlashadi; boshqa tenant hech narsani ko'rmaydi.

### 3-bosqich — Obuna va billing

| PR | Mazmun | Hajm |
|---|---|---|
| 3.1 | Tariflar, narxlar, feature'lar jadvallari; `entitlements` servisi; limitlarni tekshirish (yangi resurs yaratishda) va `usage_counters` | M |
| 3.2 | Obuna hayot sikli: sinov, faollashtirish, upgrade (darhol, proratsiya), downgrade (davr oxirida), bekor qilish, yangilash, grace, muddati tugashi, kompaniyani to'xtatish | L |
| 3.3 | `PaymentProvider` abstraksiyasi + Payme Merchant API (JSON-RPC, imzo, idempotentlik, holat jadvali), sandbox testlari | L |
| 3.4 | Click SHOP API (Prepare/Complete, imzo) | M |
| 3.5 | Bank o'tkazmasi: invoys PDF, super admin tasdig'i | M |
| 3.6 | Invoyslar, to'lov tarixi, muvaffaqiyatsiz to'lov qayta urinishi, bildirishnomalar | M |
| 3.7 | Frontend: tarif tanlash, obuna sahifasi, to'lovlar, limit ogohlantirishlari | M |

Qabul: kompaniya sinovni boshlaydi, tarif tanlaydi, Payme/Click sandbox'da to'laydi; limitdan oshganda yangi resurs yaratilmaydi (mavjudlari o'chmaydi); to'lov o'tmasa grace va bildirishnoma; super admin tarif narxini o'zgartirsa kodga tegilmaydi. Haqiqiy pul bilan sinov — merchant shartnomasidan keyin (Q4).

### 4-bosqich — AI ovozli rekruter

| PR | Mazmun | Hajm |
|---|---|---|
| 4.1 | `VoiceAgentProvider` va `TelephonyProvider` abstraksiyalari; ElevenLabs Agents (mavjud `phone/` dan), SIP trunk | L |
| 4.2 | Suhbat oqimi muharriri: kompaniya savollari, tillar (uz/ru/en), shartlar; vakansiyadan avtomatik qoralama | M |
| 4.3 | Rozilik va qoidalar: AI ekanini aytish, yozib olish roziligi, «qo'ng'iroq qilmang», ish vaqti, kunlik limit, rozilik bermagan raqamga qo'ng'iroq yo'q | M |
| 4.4 | Natija: transkript, yozuv, tuzilmali javoblar, xulosa, mos vakansiyalar, keyingi qadam tavsiyasi; nomzod kartasi | M |
| 4.5 | Daqiqa hisobi va tarif limiti; qo'ng'iroqlar sahifasi | S |

Qabul: rozilik bergan nomzodga qo'ng'iroq qilinadi, AI o'zini tanishtiradi va rozilik so'raydi, savollar beradi, natija kartaga yoziladi; rad etgan raqamga qayta qo'ng'iroq bo'lmaydi. Jonli sinov — SIP operator ulangach (Q6).

### 5-bosqich — Rejalashtirish va video intervyu

| PR | Mazmun | Hajm |
|---|---|---|
| 5.1 | Mavjudlik qoidalari, ichki kalendar, slot hisoblash (vaqt mintaqalari), `EXCLUDE` cheklovi, to'qnashuv testlari | M |
| 5.2 | Google va Microsoft kalendar (OAuth, free/busy, hodisa yaratish) | L |
| 5.3 | Nomzodga taklif, tasdiq, ICS, eslatmalar, qayta rejalashtirish, bekor qilish, no-show | M |
| 5.4 | LiveKit (self-hosted) + coturn; xavfsiz havola, rozilik sahifasi, qurilma tekshiruvi, real vaqt xona, intervyuer paneli | L |
| 5.5 | Asinxron video intervyu: savollar, yozish, bo'laklab yuklash, davom ettirish; video o'rniga audio yoki yozma variant | L |
| 5.6 | Yozib olish (Egress), shifrlangan saqlash, saqlash muddati | M |

Qabul: AI yoki recruiter intervyu belgilaydi, bir intervyuerga ikki intervyu bir vaqtga tushmaydi (parallel so'rov testi bilan), nomzod havola orqali kirib kamera ruxsatini o'zi beradi, yozuv faqat rozilik bilan.

### 6-bosqich — AI baholash

| PR | Mazmun | Hajm |
|---|---|---|
| 6.1 | Baholash shablonlari: mezon, og'irlik, rubrika, tasdiqlash oqimi, versiyalar | M |
| 6.2 | `TranscriptionProvider` (Gemini audio, Scribe/Whisper-mos) va til sifati sinovi (uz/ru/en namunalar) | M |
| 6.3 | AI baholash (`hrcore.evaluator` kengaytmasi): ball, dalil (iqtibos + vaqt belgisi), izoh, ishonch, cheklovlar | L |
| 6.4 | Ko'rib chiqish interfeysi: asl javob yonma-yon, ballni o'zgartirish (sabab majburiy), tasdiqlash, override jurnali | L |
| 6.5 | Halollik hodisalari: obyektiv texnik signallar, ogohlantirish siyosati (1-2-3), nomzod izohi, inson ko'rib chiqishi; ballga ta'sir yo'q | M |
| 6.6 | Strukturali hisobot (PDF), vakansiya bo'yicha nomzodlarni solishtirish | M |

Qabul: tasdiqlanmagan shablon bilan baholash ishlamaydi; har AI balli dalilga havola qiladi; recruiter ballni sabab bilan o'zgartiradi va bu jurnalda; AI hech qachon bosqichni `rejected`/`hired` ga o'zi o'tkazmaydi (alohida test).

### 7-bosqich — Ikkinchi bosqich baholash

| PR | Mazmun | Hajm |
|---|---|---|
| 7.1 | Topshiriqlar: situatsion, texnik, amaliy (fayl), xulq-atvor savollari; shablonlar (mavjud skillar asosida) | M |
| 7.2 | Nomzod uchun topshiriq sahifasi (xavfsiz havola, muddat, davom ettirish) | M |
| 7.3 | Baholash (6-bosqich tartibida) va yakuniy inson qarori oqimi, rad etish/taklif xatlari (inson tasdig'i bilan) | M |

Qabul: HR nomzodni 2-bosqichga taklif qiladi, nomzod topshiriqni bajaradi, AI tavsiya beradi, yakuniy qarorni inson chiqaradi va bu jurnalda.

### 8-bosqich — Super Admin

| PR | Mazmun | Hajm |
|---|---|---|
| 8.1 | Admin ilovasi (alohida subdomen, majburiy 2FA), kompaniyalar ro'yxati, holat, to'xtatish/qayta yoqish (sabab bilan) | M |
| 8.2 | Tariflar va narxlar muharriri, obunalarni boshqarish, invoys va to'lovlar, bank o'tkazmasini tasdiqlash | M |
| 8.3 | Daromad tahlili (MRR, churn, sinovdan konversiya), platforma foydalanishi, AI xarajati tenant bo'yicha | M |
| 8.4 | Provayder sozlamalari, feature flag'lar, platforma sozlamalari | S |
| 8.5 | Qo'llab-quvvatlash: muddatli kirish ruxsati (egasi beradi), audit jurnali, tizim holati | M |

### 9-bosqich — Ishlab chiqarishga tayyorlik

| PR | Mazmun | Hajm |
|---|---|---|
| 9.1 | Ochiq sayt: bosh sahifa, imkoniyatlar, qanday ishlaydi, narxlar (bazadan), biz haqimizda, aloqa, FAQ, foydalanish shartlari va maxfiylik siyosati (yurist matni bilan) | L |
| 9.2 | Maxfiylik: rozilik matnlari versiyalari, saqlash muddati worker'i, eksport va o'chirish so'rovlari | M |
| 9.3 | Xavfsizlik: tashqi pentest, OWASP ASVS L2 tekshiruvi, bog'liqlik skanerlari, sirlarni Vault'ga | M |
| 9.4 | Yuk testi (k6): 500 tenant, parallel suhbatlar, video; indeks va so'rov tuzatishlari | M |
| 9.5 | Deploy: staging va production, pgBackRest zaxira va tiklash mashqi, monitoring va ogohlantirishlar, runbook'lar | M |
| 9.6 | Hujjatlar: foydalanuvchi qo'llanmasi (mavjud 41 yo'riqnoma asosida), API hujjati, admin runbook | M |

Qabul (master prompt §23 to'liq ro'yxati): hamma bandlar staging'da ko'rsatiladi, izolyatsiya va xavfsizlik testlari yashil, tiklash mashqi muvaffaqiyatli, hujjatlar tayyor.

## Bog'liqliklar

```
0 ─▶ 1 ─▶ 2 ─▶ 3
          │    │
          ├──▶ 4 ─┐
          │       ├─▶ 6 ─▶ 7
          └──▶ 5 ─┘
1 ─▶ 8 (8.1–8.2 3-bosqich bilan parallel bo'lishi mumkin)
hammasi ─▶ 9
```

4 va 5 bosqichlar 2 dan keyin parallel ketishi mumkin. 6 ikkalasining natijasidan (transkriptlar) foydalanadi.

## Asosiy xatarlar

| Xatar | Ta'siri | Kamaytirish |
|---|---|---|
| `hrcore` ajratishda desktop regressiyasi | Mavjud mijozlar | Mavjud ~900 test har PR'da; ajratish faqat import yo'llarini o'zgartiradi, mantiqni emas |
| O'zbek tilida transkripsiya va ovoz sifati | Ovozli skrining va baholash | 6.2 da namunalar bilan provayderlarni solishtirish; inson ko'rib chiqishi majburiy |
| SIP operator va raqamlar | 4-bosqich kechikadi | Q6 ni erta hal qilish; ungacha veb-qo'ng'iroq (WebRTC) orqali sinash |
| Payme/Click shartnomasi | Haqiqiy to'lov kechikadi | Bank o'tkazmasi provayderi bilan boshlash |
| Huquqiy talablar (lokalizatsiya, AI'ga uzatish, yozib olish) | Ishga tushirish to'xtaydi | Q3, Q9 ni 4-bosqichdan oldin yurist bilan yopish |
| Telegram userbot'ga o'rgangan mijozlar | Kutilmalar | SaaS'da Telegram bot; userbot faqat desktop'da — ochiq tushuntirish |

## SaaS 1-versiyaga kirmaydigan narsalar (ataylab)

Telethon userbot va Telegram kanallardan nomzod qidirish, e'lon kanallari adminlari bilan muzokara, Telegram jonli qo'ng'iroqlari, «Kompyuter» konnektori (Photoshop/CorelDRAW), Claude Desktop ko'prigi, tabriklar, mikroxizmatlar, Kubernetes (boshida), SAML SSO, qozoq tili tarjimasi (katalog tayyor, tarjima keyin), mobil ilova.
