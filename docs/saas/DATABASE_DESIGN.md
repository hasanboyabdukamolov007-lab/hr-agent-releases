# DATABASE_DESIGN — PostgreSQL sxemasi, tenant izolyatsiyasi va migratsiya

Bu hujjat sxemaning **loyihasi**. Aniq DDL Alembic migratsiyalarida, har bosqichda o'z jadvallari bilan yoziladi (`IMPLEMENTATION_ROADMAP.md`). Mavjud 38 ta SQLite jadvali qanday aks etishi §7 da.

## 1. Umumiy qoidalar

- PostgreSQL 16. Kalitlar: `uuid` (UUIDv7 — vaqt bo'yicha tartiblangan, indeksga qulay). Odamga ko'rinadigan raqamlar (nomzod #124) — tenant ichidagi alohida ketma-ketlik `number` ustunida.
- Har tenant jadvalida: `tenant_id uuid NOT NULL REFERENCES tenants(id)`, `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz`, kerak bo'lsa `deleted_at timestamptz` (yumshoq o'chirish faqat foydalanuvchi qaytarishi mumkin bo'lgan narsalar uchun; shaxsiy ma'lumot o'chirish so'rovi — haqiqiy o'chirish).
- Vaqt — hammasi `timestamptz` (UTC). Sana-vaqtni ko'rsatish tenant/foydalanuvchi mintaqasida.
- Pul — `bigint` eng kichik birlikda + `currency char(3)`. Float yo'q.
- Moslashuvchan tuzilmalar (vakansiya savollari, rubrika, AI javobi) — `jsonb`, lekin har biri Pydantic sxemasi bilan versiyalanadi (`schema_version int`).
- Enum'lar — `text` + `CHECK` (yangi qiymat qo'shish oson), Postgres `ENUM` emas.
- Har tenant jadvalining birinchi indeks ustuni — `tenant_id` (masalan, `(tenant_id, status, created_at DESC)`).
- Tashqi kalitlar tenant ichida qoladi: kompozit tashqi kalit `(tenant_id, candidate_id) → candidates(tenant_id, id)` — boshqa tenant yozuviga bog'lab bo'lmaydi.

## 2. Domenlar va jadvallar

### 2.1 Platforma va identifikatsiya (tenant'siz, RLS boshqacha)

| Jadval | Asosiy ustunlar | Izoh |
|---|---|---|
| `users` | id, email (citext, unique), phone, name, password_hash, locale, timezone, email_verified_at, status, last_login_at | Bitta odam — bitta foydalanuvchi, ko'p kompaniyada a'zo bo'lishi mumkin |
| `user_sessions` | id, user_id, token_hash, active_tenant_id, ip, user_agent, created_at, expires_at, revoked_at | Token o'zi saqlanmaydi |
| `user_mfa` | user_id, kind (totp), secret_enc, recovery_codes_hash[], enabled_at | |
| `auth_tokens` | id, user_id, purpose (verify_email, reset_password), token_hash, expires_at, used_at | |
| `platform_staff` | user_id, role (super_admin, support, billing_admin), mfa_required | Platforma rollari |
| `plans` | id, code, name (jsonb: uz/ru/en), is_public, is_active, trial_days, sort | Narx kodda emas |
| `plan_prices` | id, plan_id, period (month, year), currency, amount, active_from, active_to | Narx tarixi saqlanadi |
| `plan_features` | plan_id, feature_key, limit_value (bigint, NULL=cheksiz), enabled | `seats`, `vacancies_active`, `candidates_month`, `ai_credits_month`, `voice_minutes_month`, `video_minutes_month`, `storage_gb`, `custom_roles`, `api_access` ... |
| `feature_flags` | key, description, default, rules (jsonb) | Super admin boshqaradi |
| `platform_settings` | key, value (jsonb) | |
| `ai_provider_configs` | id, scope (platform, tenant), tenant_id NULL, provider, key_enc, base_url, enabled | Platforma kaliti yoki BYOK |

### 2.2 Tenancy

| Jadval | Asosiy ustunlar |
|---|---|
| `tenants` | id, slug (unique), name, legal_name, tin (STIR), country, locale, timezone, currency, logo_file_id, brand (jsonb), status (trial, active, grace, past_due, suspended, cancelled), suspended_reason, region (uz, kz ...), created_by |
| `memberships` | id, tenant_id, user_id, status (invited, active, disabled), joined_at, UNIQUE(tenant_id, user_id) |
| `roles` | id, tenant_id NULL (tizim roli), key, name (jsonb), is_system |
| `permissions` | key (`candidates.read` ...), module, description |
| `role_permissions` | role_id, permission_key |
| `membership_roles` | membership_id, role_id |
| `invitations` | id, tenant_id, email, role_ids uuid[], token_hash, invited_by, expires_at, accepted_at |
| `tenant_settings` | tenant_id, key, value (jsonb) | Saralash qoidalari, ish vaqti, suhbat sozlamalari (hozirgi `company.yaml` va `settings` jadvali o'rniga) |
| `support_access_grants` | id, tenant_id, granted_by, staff_user_id, scope, expires_at |

### 2.3 Billing

| Jadval | Asosiy ustunlar |
|---|---|
| `subscriptions` | id, tenant_id, plan_id, price_id, status (trialing, active, past_due, grace, cancelled, expired), current_period_start/end, trial_end, cancel_at_period_end, grace_until, payment_method_id |
| `subscription_changes` | id, subscription_id, from_plan, to_plan, kind (upgrade, downgrade, renew, cancel), effective_at, proration (jsonb), actor |
| `payment_methods` | id, tenant_id, provider, provider_token_enc, card_mask, expires, is_default | Karta raqami hech qachon saqlanmaydi, faqat provayder tokeni |
| `invoices` | id, tenant_id, number (unique, ketma-ket), status (draft, open, paid, void, uncollectible), currency, subtotal, tax, total, due_at, paid_at, lines (jsonb), pdf_file_id |
| `payments` | id, tenant_id, invoice_id, provider (payme, click, bank_transfer), provider_tx_id, amount, currency, status (pending, succeeded, failed, cancelled, refunded), failure_reason, raw (jsonb) |
| `payment_provider_events` | id, provider, external_id (unique per provider), payload (jsonb), received_at, processed_at, result | Webhook idempotentligi |
| `usage_counters` | tenant_id, feature_key, period_start, used (bigint), PRIMARY KEY(tenant_id, feature_key, period_start) | Tez limit tekshiruvi; atomik `UPDATE ... SET used = used + n WHERE used + n <= limit` |

### 2.4 Rekruting

| Jadval | Asosiy ustunlar |
|---|---|
| `vacancies` | id, tenant_id, number, title, slug, status (draft, published, paused, closed), department, location, employment_type, work_mode, salary_min, salary_max, salary_currency, description, duties[], conditions[], requirements (jsonb: must_have, screening, skills, experience_years), languages[], interview_questions (jsonb), evaluation_template_id, pipeline_id, owner_user_id, published_at, closed_at, search (tsvector) |
| `vacancy_members` | tenant_id, vacancy_id, user_id, role (recruiter, interviewer, hiring_manager) | Interviewer/Hiring manager ko'rish doirasi |
| `candidates` | id, tenant_id, number, full_name, email, phone_e164, city, languages[], source (manual, upload, import, channel, career_page, referral), profile (jsonb: tajriba, ko'nikma, ta'lim — har birida dalil), sensitive_enc (bytea, alohida shifrlangan), tags[], duplicate_of, consent_status, retention_until, search (tsvector) |
| `candidate_files` | id, tenant_id, candidate_id, kind (cv, document, photo, audio, video, anketa), object_key, mime, size, sha256, scan_status, extracted_text_key, created_by |
| `applications` | id, tenant_id, candidate_id, vacancy_id, pipeline_stage_id, status (active, hired, rejected, withdrawn), match_score, match_explanation (jsonb), assigned_to, rejected_reason, decided_by, decided_at, UNIQUE(tenant_id, candidate_id, vacancy_id) |
| `pipelines` | id, tenant_id, name, is_default |
| `pipeline_stages` | id, tenant_id, pipeline_id, key, name (jsonb), position, kind (system_auto, human_decision, terminal_hired, terminal_rejected), sla_hours, responsible_role_id |
| `stage_transitions` | id, tenant_id, application_id, from_stage_id, to_stage_id, actor_type (user, system, ai_suggestion_accepted), actor_user_id, reason, created_at |
| `notes` | id, tenant_id, application_id NULL, candidate_id, author_id, body, visibility (team, private) |
| `imports` | id, tenant_id, kind (csv, xlsx, hragent_package), file_id, status, stats (jsonb), errors (jsonb) |

### 2.5 Suhbatlar va kanallar

| Jadval | Asosiy ustunlar |
|---|---|
| `channel_connections` | id, tenant_id, kind (tgbot, whatsapp, instagram, messenger, email, webchat), name, secrets_enc, webhook_secret_hash, status, settings (jsonb) |
| `agent_roles` | id, tenant_id, key, definition (jsonb — hozirgi rol YAML), enabled, is_builtin_copy |
| `conversations` | id, tenant_id, channel_connection_id, external_id, candidate_id NULL, application_id NULL, role_key, state (jsonb — hrcore suhbat holati: covered, test_asked ...), ai_paused, last_inbound_at, last_outbound_at, UNIQUE(tenant_id, channel_connection_id, external_id) |
| `messages` | id, tenant_id, conversation_id, direction (in, out), author (candidate, ai, user), user_id, kind (text, voice, file, system), body, file_id, external_id, created_at |

`messages` eng tez o'sadigan jadval — `created_at` bo'yicha oylik partitsiyalash (5-bosqichdan keyin, hajm talab qilsa).

### 2.6 Ovoz, kalendar, intervyu

| Jadval | Asosiy ustunlar |
|---|---|
| `call_scripts` | id, tenant_id, vacancy_id NULL, language, flow (jsonb: savollar, shartlar), version, approved_by |
| `voice_calls` | id, tenant_id, application_id, candidate_id, direction, provider, provider_call_id, phone_e164, language, status (queued, ringing, in_progress, completed, no_answer, failed, refused_consent), consent_recorded, started_at, ended_at, duration_s, recording_file_id, transcript_file_id, structured_answers (jsonb), summary, recommendation (jsonb), cost_minor |
| `call_consents` | id, tenant_id, phone_e164, status (allowed, do_not_call), source, recorded_at |
| `calendar_connections` | id, tenant_id, user_id, provider (google, microsoft), tokens_enc, calendar_ids[], status |
| `availability_rules` | id, tenant_id, user_id, weekday, start_local, end_local, timezone |
| `interviews` | id, tenant_id, application_id, kind (onsite, video_live, video_async, phone, written), status (proposed, scheduled, confirmed, completed, cancelled, no_show, rescheduled), slot tstzrange, timezone, location, created_by |
| `interview_participants` | id, tenant_id, interview_id, user_id NULL, role (interviewer, candidate, observer), slot tstzrange, status | `EXCLUDE USING gist (tenant_id WITH =, user_id WITH =, slot WITH &&) WHERE (user_id IS NOT NULL AND status <> 'cancelled')` |
| `interview_sessions` | id, tenant_id, interview_id, token_hash, expires_at, livekit_room, consent_id, started_at, ended_at, device_check (jsonb) |
| `interview_recordings` | id, tenant_id, session_id, file_id, kind (video, audio), duration_s, transcript_file_id |
| `async_answers` | id, tenant_id, session_id, question_id, file_id, duration_s, retries, transcript |
| `integrity_events` | id, tenant_id, session_id, kind (camera_lost, mic_lost, reconnect, face_not_visible, multiple_people_possible, rule_violation), at, detail (jsonb), warning_number, policy_action (none, warned, paused, ended), candidate_comment, reviewed_by, review_note |

### 2.7 Baholash va topshiriqlar

| Jadval | Asosiy ustunlar |
|---|---|
| `evaluation_templates` | id, tenant_id, name, criteria (jsonb: id, title, weight, rubric), thresholds (jsonb), version, status (draft, approved, archived), approved_by, approved_at |
| `evaluations` | id, tenant_id, application_id, source (voice_call, video, async, assessment, chat), source_id, template_id, template_version, status (ai_draft, in_review, approved, rejected_by_reviewer), ai_total, final_total, ai_model, ai_request_id, limitations (text), created_at |
| `evaluation_scores` | id, tenant_id, evaluation_id, criterion_id, ai_score, ai_confidence, evidence (jsonb: iqtibos, vaqt belgisi, manba), ai_explanation, final_score |
| `evaluation_overrides` | id, tenant_id, evaluation_id, criterion_id NULL, old_value, new_value, reason (NOT NULL), user_id, created_at |
| `assessments` | id, tenant_id, vacancy_id, name, kind (situational, technical, practical, behavioral), items (jsonb), time_limit_min, evaluation_template_id |
| `assessment_attempts` | id, tenant_id, assessment_id, application_id, token_hash, status, started_at, submitted_at, answers (jsonb), file_ids uuid[] |

### 2.8 AI, bildirishnoma, maxfiylik, audit

| Jadval | Asosiy ustunlar |
|---|---|
| `ai_requests` | id, tenant_id, user_id NULL, purpose, provider, model, resource_type, resource_id, input_tokens, output_tokens, cache_tokens, cost_usd_micros, latency_ms, status, error_code, created_at | Oylik partitsiya |
| `ai_usage_daily` | tenant_id, day, provider, model, purpose, calls, input_tokens, output_tokens, cost_usd_micros |
| `notifications` | id, tenant_id, user_id, kind, payload (jsonb), read_at, created_at |
| `notification_preferences` | tenant_id, user_id, kind, channels text[] |
| `notification_templates` | id, tenant_id NULL, key, locale, channel, subject, body |
| `outbox` | id, tenant_id, kind, payload (jsonb), idempotency_key (unique), status, attempts, next_attempt_at, last_error |
| `consents` | id, tenant_id, candidate_id, purpose (processing, ai_processing, call_recording, video_recording, cross_border_transfer, marketing), text_version, granted, granted_at, withdrawn_at, ip, user_agent |
| `retention_policies` | tenant_id, data_kind, keep_days |
| `data_requests` | id, tenant_id, candidate_id, kind (export, delete), status, requested_at, completed_at, completed_by |
| `audit_log` | id, tenant_id NULL, actor_type (user, staff, system), actor_id, action, resource_type, resource_id, changes (jsonb, sezgir maydonsiz), ip, user_agent, created_at | Faqat qo'shish (INSERT), UPDATE/DELETE huquqi yo'q; oylik partitsiya |

## 3. Bog'lanishlar (asosiy)

```
tenants 1─* memberships *─1 users
memberships *─* roles (membership_roles) ─* permissions
tenants 1─1 subscriptions *─1 plans 1─* plan_features / plan_prices
subscriptions 1─* invoices 1─* payments
vacancies 1─* applications *─1 candidates 1─* candidate_files
applications *─1 pipeline_stages *─1 pipelines
applications 1─* stage_transitions
applications 1─* voice_calls / interviews / evaluations / assessment_attempts
interviews 1─* interview_participants, 1─* interview_sessions 1─* recordings / async_answers / integrity_events
evaluations 1─* evaluation_scores, 1─* evaluation_overrides; evaluations *─1 evaluation_templates
conversations *─1 channel_connections; conversations 1─* messages; conversations *─0..1 candidates
```

## 4. Row Level Security

Har tenant jadvali uchun bir xil shablon (Alembic yordamchi funksiyasi `enable_tenant_rls(table)` yaratadi):

```sql
ALTER TABLE candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE candidates FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON candidates
  USING      (tenant_id = current_setting('app.tenant_id', true)::uuid)
  WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
```

- `current_setting(..., true)` o'rnatilmagan bo'lsa NULL qaytaradi → hech bir qator mos kelmaydi (yopiq tomonga xato).
- Ilova roli `app_user`: `NOSUPERUSER NOBYPASSRLS`, jadvallar egasi `app_owner` (migratsiya roli). `FORCE` egasini ham cheklaydi.
- Ko'rish doirasi cheklangan rollar uchun qo'shimcha siyosat (masalan, Interviewer faqat biriktirilgan vakansiyalar):

```sql
CREATE POLICY scoped_read ON applications AS RESTRICTIVE FOR SELECT
  USING (
    current_setting('app.scope', true) IS DISTINCT FROM 'assigned'
    OR EXISTS (SELECT 1 FROM vacancy_members vm
               WHERE vm.tenant_id = applications.tenant_id
                 AND vm.vacancy_id = applications.vacancy_id
                 AND vm.user_id = current_setting('app.user_id', true)::uuid)
  );
```

- `users`, `plans`, `permissions` kabi tenant'siz jadvallar: `app_user` uchun faqat kerakli ustunlarga `SELECT`, yozish — servis funksiyalari orqali.
- `audit_log`: `app_user` uchun faqat `INSERT` va o'z tenant'i bo'yicha `SELECT`.
- Platforma admini: alohida `platform_admin` roli `BYPASSRLS` bilan, faqat admin API'sida, har so'rov audit jurnaliga.

Ilova tomonida (SQLAlchemy):

```python
async with session.begin():
    await session.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ctx.tenant_id)})
    await session.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(ctx.user_id)})
    ...  # servis kodi
```

`set_config(..., true)` = `SET LOCAL`: tranzaksiya tugashi bilan o'chadi, PgBouncer transaction rejimida xavfsiz.

## 5. Indekslar (asosiylari)

| Jadval | Indeks | Kimga |
|---|---|---|
| candidates | `(tenant_id, created_at DESC)`, `(tenant_id, phone_e164)`, `(tenant_id, lower(email))`, GIN `(search)` | Ro'yxat, takror nomzod, qidiruv |
| applications | `(tenant_id, vacancy_id, pipeline_stage_id)`, `(tenant_id, assigned_to, status)` | Kanban, «menga biriktirilgan» |
| messages | `(tenant_id, conversation_id, created_at)` | Suhbat tarixi |
| conversations | `(tenant_id, last_inbound_at DESC)`, unique `(tenant_id, channel_connection_id, external_id)` | Javobsiz suhbatlar |
| interview_participants | GiST `EXCLUDE` (§2.6), `(tenant_id, user_id, lower(slot))` | To'qnashuv, kalendar |
| voice_calls | `(tenant_id, status, created_at)`, unique `(provider, provider_call_id)` | Webhook idempotentligi |
| ai_requests | `(tenant_id, created_at)` (partitsiya ichida) | Xarajat hisoboti |
| payments | unique `(provider, provider_tx_id)` | To'lov takrorlanmasligi |
| outbox | `(status, next_attempt_at)` WHERE status IN ('pending','retry') | Worker |
| audit_log | `(tenant_id, created_at DESC)`, `(resource_type, resource_id)` | Audit ko'rinishi |

Qoidalar: har yangi so'rov `EXPLAIN` bilan tekshiriladi; `pg_stat_statements` yoqiladi; katta jadvallarda indeks `CREATE INDEX CONCURRENTLY` bilan.

## 6. Tenant izolyatsiyasi testlari (majburiy, CI'da)

1. **RLS qamrovi testi:** `information_schema` dan `tenant_id` ustuni bor har jadvalda RLS yoqilgan va `FORCE` qilinganini tekshiradi. Yangi jadval siyosatsiz qo'shilsa — CI qizil.
2. **Ikki tenant testi:** A va B tenant, har modul uchun: B foydalanuvchisi A resursini ID bo'yicha o'qiy/o'zgartira/o'chira olmaydi (404), ro'yxatlarda A yozuvi chiqmaydi.
3. **Baza darajasi testi:** servis qatlamini chetlab, `app_user` bilan xom SQL: `app.tenant_id` o'rnatilmagan bo'lsa 0 qator; boshqa tenant `tenant_id` bilan INSERT `WITH CHECK` xatosi.
4. **Fayl testi:** A tenant fayli uchun imzolangan havolani B sessiyasi ola olmaydi.
5. **Fon vazifasi testi:** vazifa boshqa tenant ID bilan ishga tushirilsa ham faqat o'z tenant ma'lumotini ko'radi.
6. **Webhook testi:** A tenant kanaliga kelgan soxta imzoli so'rov rad etiladi; to'g'ri imzo bilan ham B ma'lumotiga yozilmaydi.
7. **Ulanish oqishi testi:** PgBouncer orqali ketma-ket ikki tenant so'rovi — ikkinchisida birinchining konteksti qolmaydi.

## 7. Mavjud SQLite ma'lumotidan migratsiya

| Desktop (SQLite/YAML) | SaaS (PostgreSQL) |
|---|---|
| `app.db.users` | `users` + `memberships` (role `admin` → Owner/Admin, `hr` → HR Manager) |
| `app.db.settings` (scope = workspace) | `tenant_settings`, `channel_connections.secrets_enc`, `ai_provider_configs` |
| `workspaces/<slug>/config/company.yaml` | `tenants` + `tenant_settings` |
| `config/vacancies/*.yaml` | `vacancies` + `evaluation_templates` (Criterion → criteria jsonb, `ext_filter` ko'chirilmaydi) |
| `config/knowledge/*.md` | `tenant_settings.knowledge` yoki alohida `knowledge_docs` |
| `candidates` | `candidates` + `applications` (vacancy slug → vacancy_id; stage → pipeline_stage) |
| `messages` | `conversations` + `messages` |
| `evaluations` | `evaluations` (status = `approved`, chunki tarixiy) + `evaluation_scores` |
| `files` + `data/files/*` | `candidate_files` + MinIO |
| `events` | `stage_transitions` (stage hodisalari) va `audit_log` (qolganlari, `actor_type=system`) |
| `tasks`, `plans` | `hiring_requests` / `plans` (Phase 2 da aniqlanadi) |
| `scheduled_calls`, `phone_*` | `voice_calls`, `call_consents` |
| `role_defs`, `role_chats`, `role_messages`, `role_items` | `agent_roles`, `conversations`, `messages`, `role_items` |
| `skill_packs`, `connectors` | tenant skill/konnektor jadvallari (Phase 2/4) |
| `usage` | `ai_usage_daily` |
| `ad_channels`, `seen_posts`, `greet_*`, `design_sends`, `claude_prompts` | Ko'chirilmaydi (desktop'ga xos) |

Import jarayoni: `.hragent` paket yoki ma'lumot papkasi yuklanadi → worker tekshiradi (versiya, yaxlitlik) → «quruq yugurish» (dry run) hisoboti: nechta nomzod, vakansiya, fayl, nima ko'chmaydi → egasi tasdiqlaydi → tranzaksiyalar bilan import → `imports.stats`. Nomzodlarning shaxsiy ma'lumoti faqat egasi «menda ularning roziligi bor» deb tasdiqlasa ko'chiriladi. Test: mavjud `tests/fixtures/data_265.zip` va 3.13 ma'lumot papkasi ustida.

## 8. Migratsiya tartibi (Alembic)

- Har PR — o'z migratsiyasi, oldinga va orqaga (`downgrade`) yozilgan, CI'da `upgrade → downgrade → upgrade` sinovi.
- Xavfsiz o'zgartirish tartibi (to'xtovsiz deploy uchun): ustun qo'shish (NULL) → kod ikkalasini yozadi → ma'lumotni to'ldirish (fon vazifasi) → NOT NULL → eski ustunni keyingi relizda olib tashlash.
- Ma'lumot ko'chirish migratsiyalari partiyalab (batch), qayta ishga tushirsa bo'ladigan (idempotent) qilib yoziladi.
