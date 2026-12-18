"""2.10.0: tayyor konnektor shablonlari va oddiy qo'llanmalar (uz / ru / en; kirill — avtomatik).

Ma'lumotlar rasmiy sahifalardan 2026-12-17 da tekshirilgan (`checked`). Narx va tarif o'zgarishi mumkin —
panel har doim manbani ko'rsatadi.

auth:
- "oauth"        — tugmani bosasiz, brauzerda xizmatga kirasiz; mijoz avtomatik ro'yxatdan o'tadi.
- "oauth_client" — OAuth, lekin xizmat o'z mijozingizni (client_id + secret) talab qiladi (Google).
- "token"        — xizmatdan olingan tokenni nusxalab qo'yasiz (Authorization: Bearer …).
- "header"       — xizmat bergan sarlavha nomi va qiymati (masalan Composio, Zapier).
"""
from __future__ import annotations

import re

CHECKED = "2026-12-17"

# Google'ning umumiy OAuth endpointlari (MCP server metama'lumot bermasa) va refresh_token olish uchun parametrlar.
GOOGLE_OAUTH = {
    "oauth_fallback": {"issuer": "https://accounts.google.com",
                       "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
                       "token_endpoint": "https://oauth2.googleapis.com/token"},
    "auth_extra": {"access_type": "offline", "prompt": "consent"},
    "send_resource": False,
}

TEMPLATES: list[dict] = [
    {
        # 3.4.0: o'rnatilgan mahalliy konnektor — dizayner agent shu kompyuterdagi dasturlarda ishlaydi
        "slug": "computer", "name": "Kompyuter (Photoshop, Illustrator, CorelDRAW)", "url": "local://computer",
        "auth": "none", "links": [],
        "price": {"uz": "HR-Agent'ning o'zida, bepul. Dasturlar (Photoshop, Illustrator, CorelDRAW) litsenziyasi sizniki.",
                  "ru": "Встроено в HR-Agent, бесплатно. Лицензии программ (Photoshop, Illustrator, CorelDRAW) — ваши.",
                  "en": "Built into HR-Agent, free. The program licences (Photoshop, Illustrator, CorelDRAW) are yours."},
        "steps": {
            "uz": ["HR-Agent ilovasi Windows kompyuterda ishlashi va Photoshop, Illustrator yoki CorelDRAW o'rnatilgan "
                   "bo'lishi kerak.",
                   "«Qo'shish» ni bosing, keyin «Tekshirish» — asboblar ro'yxati chiqadi.",
                   "«Asboblar» da dizayner roli uchun list_apps va design_create ni yoqing.",
                   "Agent maket so'raganda panel → «Tasdiq kutmoqda» da ma'lumotni ko'rib «Tasdiqlash» ni bosing — "
                   "dastur ochiladi, maket saqlanadi va PDF/JPG chiqadi.",
                   "O'z skriptlaringizni (.jsx yoki .js) ishchi papkadagi kompyuter/skriptlar ga qo'ysangiz, agent "
                   "run_script bilan ularni ham ishga tushira oladi."],
            "ru": ["Приложение HR-Agent должно работать на компьютере с Windows, где установлен Photoshop, Illustrator "
                   "или CorelDRAW.",
                   "Нажмите «Добавить», затем «Проверить» — появится список инструментов.",
                   "В «Инструментах» включите list_apps и design_create для роли дизайнера.",
                   "Когда агент запросит макет, откройте «Ждут подтверждения», проверьте данные и нажмите "
                   "«Подтвердить» — программа откроется, макет сохранится и выгрузится в PDF/JPG.",
                   "Свои скрипты (.jsx или .js) положите в папку kompyuter/skriptlar рабочей папки — агент сможет "
                   "запускать их через run_script."],
            "en": ["The HR-Agent app must run on a Windows computer with Photoshop, Illustrator or CorelDRAW installed.",
                   "Click “Add”, then “Check” — the tool list appears.",
                   "Under “Tools”, turn on list_apps and design_create for the designer role.",
                   "When the agent asks for a layout, open “Waiting for approval”, review it and click “Approve” — the "
                   "program opens, the file is saved and exported to PDF/JPG.",
                   "Put your own scripts (.jsx or .js) in the kompyuter/skriptlar folder of the workspace and the agent "
                   "can run them with run_script."]},
        "note": {"uz": "Har bir maket va skript faqat siz tasdiqlagandan keyin bajariladi. Agent mijozga faylni o'zi "
                       "yubormaydi — natijani siz ko'rib chiqasiz.",
                 "ru": "Каждый макет и скрипт выполняется только после вашего подтверждения. Агент не отправляет файлы "
                       "клиенту сам — результат проверяете вы.",
                 "en": "Every layout and script runs only after you approve it. The agent never sends files to the client "
                       "itself — you review the result."},
    },
    {
        "slug": "notion", "name": "Notion", "url": "https://mcp.notion.com/mcp", "auth": "oauth",
        "links": ["https://developers.notion.com/guides/mcp/get-started-with-mcp",
                  "https://developers.notion.com/guides/mcp/build-mcp-client"],
        "price": {"uz": "Notion'ning o'z MCP serveri — qo'shimcha to'lov yo'q, Notion tarifingiz amal qiladi.",
                  "ru": "Собственный MCP-сервер Notion — без доплаты, действует ваш тариф Notion.",
                  "en": "Notion's own MCP server — no extra charge, your Notion plan applies."},
        "steps": {
            "uz": ["«Qo'shish» ni bosing — manzil o'zi yozilgan.", "«Ulash» ni bosing — yangi oynada Notion ochiladi.",
                   "Notion'ga kiring va qaysi sahifalarga ruxsat berishni tanlang.", "Oyna «Ulandi» deydi — uni yoping.",
                   "«Asboblar» da kerakli asboblarni yoqing va qaysi rol ishlatishini belgilang."],
            "ru": ["Нажмите «Добавить» — адрес уже подставлен.", "Нажмите «Подключить» — откроется окно Notion.",
                   "Войдите в Notion и выберите, к каким страницам дать доступ.", "Окно скажет «Подключено» — закройте его.",
                   "В разделе «Инструменты» включите нужные и выберите роли."],
            "en": ["Click “Add” — the address is already filled in.", "Click “Connect” — Notion opens in a new window.",
                   "Sign in to Notion and choose which pages to share.", "The window says “Connected” — close it.",
                   "Under “Tools”, turn on the tools you need and pick the roles."]},
        "note": {"uz": "Notion ulanishi 30 kun ishlatilmasa yoki 180 kundan keyin qayta kirishni so'raydi.",
                 "ru": "Notion попросит войти заново через 30 дней простоя или через 180 дней.",
                 "en": "Notion asks you to sign in again after 30 idle days or 180 days."},
    },
    {
        "slug": "hubspot", "name": "HubSpot CRM", "url": "https://mcp.hubspot.com", "auth": "oauth",
        "links": ["https://developers.hubspot.com/docs/build-with-ai/remote-mcp-server"],
        "price": {"uz": "HubSpot'ning rasmiy MCP serveri. Qo'shimcha to'lov haqida sahifada ma'lumot yo'q — HubSpot tarifingiz amal qiladi.",
                  "ru": "Официальный MCP-сервер HubSpot. О доплате на странице не сказано — действует ваш тариф HubSpot.",
                  "en": "HubSpot's official MCP server. The page names no extra charge — your HubSpot plan applies."},
        "steps": {
            "uz": ["«Qo'shish» ni bosing.", "«Ulash» ni bosing va HubSpot akkauntingizga kiring.",
                   "Agar «client_id kerak» desa: HubSpot'da MCP ilova (app) yarating, uning Client ID va Secret'ini shu yerga qo'ying.",
                   "Asboblarni yoqing va rollarni belgilang."],
            "ru": ["Нажмите «Добавить».", "Нажмите «Подключить» и войдите в HubSpot.",
                   "Если попросит client_id: создайте MCP-приложение в HubSpot и вставьте его Client ID и Secret.",
                   "Включите инструменты и выберите роли."],
            "en": ["Click “Add”.", "Click “Connect” and sign in to HubSpot.",
                   "If it asks for a client_id: create an MCP app in HubSpot and paste its Client ID and Secret here.",
                   "Turn on tools and pick the roles."]},
    },
    {
        "slug": "google-sheets", "name": "Google Sheets", "url": "https://sheetsmcp.googleapis.com/mcp/v1",
        "auth": "oauth_client", **GOOGLE_OAUTH,
        "scopes": ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file",
                   "https://www.googleapis.com/auth/spreadsheets.readonly", "https://www.googleapis.com/auth/spreadsheets"],
        "links": ["https://developers.google.com/workspace/guides/configure-mcp-servers",
                  "https://console.cloud.google.com/"],
        "price": {"uz": "Google'ning rasmiy MCP serveri — Google Cloud loyihasi bepul ochiladi; Workspace tarifingiz amal qiladi.",
                  "ru": "Официальный MCP-сервер Google — проект Google Cloud создаётся бесплатно; действует ваш тариф Workspace.",
                  "en": "Google's official MCP server — a Google Cloud project is free to create; your Workspace plan applies."},
        "steps": {
            "uz": ["console.cloud.google.com da loyiha oching (shaxsiy bo'lsa «Personal mode onboarding» ko'p ishni o'zi qiladi).",
                   "Sheets MCP va Sheets API xizmatlarini yoqing.",
                   "OAuth mijozi yarating: turi «Web application», «Use this client for an AI-powered agent» ni belgilang.",
                   "Redirect URI ga paneldagi manzilni (pastda ko'rsatilgan) qo'shing.",
                   "Client ID va Client Secret'ni shu yerga qo'ying, «Ulash» ni bosing va Google'ga kiring."],
            "ru": ["Создайте проект на console.cloud.google.com (для личного — «Personal mode onboarding» сделает почти всё сам).",
                   "Включите сервисы Sheets MCP и Sheets API.",
                   "Создайте OAuth-клиент: тип «Web application», отметьте «Use this client for an AI-powered agent».",
                   "Добавьте в Redirect URI адрес из панели (показан ниже).",
                   "Вставьте Client ID и Client Secret, нажмите «Подключить» и войдите в Google."],
            "en": ["Create a project at console.cloud.google.com (for personal use, “Personal mode onboarding” does most of it).",
                   "Enable the Sheets MCP and Sheets API services.",
                   "Create an OAuth client: type “Web application”, tick “Use this client for an AI-powered agent”.",
                   "Add the panel's address (shown below) as a Redirect URI.",
                   "Paste the Client ID and Client Secret, click “Connect” and sign in to Google."]},
    },
    {
        "slug": "google-drive", "name": "Google Drive", "url": "https://drivemcp.googleapis.com/mcp/v1",
        "auth": "oauth_client", **GOOGLE_OAUTH,
        "scopes": ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file"],
        "links": ["https://developers.google.com/workspace/guides/configure-mcp-servers",
                  "https://console.cloud.google.com/"],
        "price": {"uz": "Google'ning rasmiy MCP serveri — Google Cloud loyihasi bepul ochiladi; Workspace tarifingiz amal qiladi.",
                  "ru": "Официальный MCP-сервер Google — проект Google Cloud создаётся бесплатно; действует ваш тариф Workspace.",
                  "en": "Google's official MCP server — a Google Cloud project is free to create; your Workspace plan applies."},
        "steps": {
            "uz": ["Google Sheets bilan bir xil: loyiha, «Drive MCP» va «Drive API» ni yoqing.",
                   "Shu OAuth mijozidan foydalanishingiz mumkin — Redirect URI qo'shilgan bo'lsin.",
                   "Client ID va Secret'ni qo'ying, «Ulash» ni bosing."],
            "ru": ["Как для Google Sheets: проект, включите «Drive MCP» и «Drive API».",
                   "Можно использовать тот же OAuth-клиент — Redirect URI должен быть добавлен.",
                   "Вставьте Client ID и Secret, нажмите «Подключить»."],
            "en": ["Same as Google Sheets: a project, enable “Drive MCP” and “Drive API”.",
                   "You can reuse the same OAuth client — the Redirect URI must be added.",
                   "Paste the Client ID and Secret, click “Connect”."]},
    },
    {
        "slug": "bitrix24", "name": "Bitrix24", "url": "https://mcp.bitrix24.com/mcp/", "auth": "token",
        "links": ["https://helpdesk.bitrix24.com/open/25866707/", "https://www.bitrix24.ru/features/ai/mcp/"],
        "price": {"uz": "Bitrix24 yordam sahifasiga ko'ra tashqi AI ulash Vibe+ tarifida ishlaydi.",
                  "ru": "По справке Bitrix24, подключение внешних ИИ работает на тарифе Vibe+.",
                  "en": "Per Bitrix24 help, connecting external AI needs the Vibe+ plan."},
        "steps": {
            "uz": ["Bitrix24 administratori: Sozlamalar → MCP serverlar → «Tashqi AI'larni ulashga ruxsat» ni yoqsin.",
                   "Ilovalar → MCP ulanishlar → «Ulanish tokenini olish» ni bosing va tokenni nusxalang.",
                   "Bu yerda «Qo'shish» → tokenni qo'ying → «Saqlash».", "«Tekshirish» ni bosing — asboblar ro'yxati chiqadi."],
            "ru": ["Администратор Bitrix24: Настройки → MCP-серверы → включить «Разрешить подключение внешних ИИ».",
                   "Приложения → MCP-подключения → «Получить токен подключения», скопируйте токен.",
                   "Здесь «Добавить» → вставьте токен → «Сохранить».", "Нажмите «Проверить» — появится список инструментов."],
            "en": ["Bitrix24 admin: Settings → MCP servers → turn on “Allow connection of external AIs”.",
                   "Applications → MCP connections → “Get connection token”, copy the token.",
                   "Here: “Add” → paste the token → “Save”.", "Click “Check” — the tool list appears."]},
    },
    {
        "slug": "amocrm", "name": "amoCRM / Kommo", "url": "", "auth": "header",
        "links": ["https://composio.dev/toolkits/kommo", "https://docs.zapier.com/mcp/usage"],
        "price": {"uz": "amoCRM/Kommo'ning o'z MCP serveri yo'q (2026-12-17). Vositachi orqali: Composio — bepul tarifda oyiga 100 000 chaqiruv; Zapier MCP — har chaqiruv 1 task.",
                  "ru": "Собственного MCP-сервера у amoCRM/Kommo нет (2026-12-17). Через посредника: Composio — бесплатно до 100 000 вызовов в месяц; Zapier MCP — 1 task за вызов.",
                  "en": "amoCRM/Kommo has no MCP server of its own (2026-12-17). Through a middleman: Composio — free up to 100,000 calls a month; Zapier MCP — 1 task per call."},
        "steps": {
            "uz": ["Composio yoki Zapier'da akkaunt oching va Kommo/amoCRM'ni ulang.",
                   "U yerdan MCP manzilini va kalit sarlavhasini (nomi va qiymati) nusxalang.",
                   "Bu yerda «Qo'shish» → manzil, sarlavha nomi va qiymatini qo'ying → «Saqlash» → «Tekshirish»."],
            "ru": ["Создайте аккаунт в Composio или Zapier и подключите Kommo/amoCRM.",
                   "Скопируйте оттуда MCP-адрес и заголовок с ключом (имя и значение).",
                   "Здесь «Добавить» → адрес, имя и значение заголовка → «Сохранить» → «Проверить»."],
            "en": ["Create an account at Composio or Zapier and connect Kommo/amoCRM.",
                   "Copy the MCP address and the key header (name and value) from there.",
                   "Here: “Add” → address, header name and value → “Save” → “Check”."]},
    },
    {
        "slug": "custom", "name": "", "url": "", "auth": "token", "links": ["https://modelcontextprotocol.io/"],
        "price": {"uz": "Narx — o'sha xizmatning o'zida.", "ru": "Цена — у самого сервиса.", "en": "Pricing is set by that service."},
        "steps": {
            "uz": ["Xizmatning MCP manzilini (https://…) va kirish usulini (token, sarlavha yoki OAuth) bilib oling.",
                   "«Qo'shish» → nom, manzil va kalitni kiriting → «Saqlash» → «Tekshirish».",
                   "Faqat ishonchli xizmatlarni ulang: asbob tavsiflari ham AI'ga boradi."],
            "ru": ["Узнайте MCP-адрес сервиса (https://…) и способ входа (токен, заголовок или OAuth).",
                   "«Добавить» → название, адрес и ключ → «Сохранить» → «Проверить».",
                   "Подключайте только надёжные сервисы: описания инструментов тоже идут в ИИ."],
            "en": ["Find the service's MCP address (https://…) and how it signs in (token, header or OAuth).",
                   "“Add” → name, address and key → “Save” → “Check”.",
                   "Only connect services you trust: tool descriptions are sent to the AI too."]},
    },
]

BY_SLUG = {t["slug"]: t for t in TEMPLATES}

# Kirillga o'girilmaydigan narsalar: havolalar, domenlar, xizmat va tugma nomlari (ular o'sha xizmatda lotincha)
_KEEP_WORDS = ("Photoshop", "Illustrator", "CorelDRAW", "Windows", "HR-Agent", "list_apps",
               "design_create", "run_script", "kompyuter/skriptlar", "Notion", "HubSpot", "Google Cloud", "Google", "Sheets", "Drive", "Workspace", "Bitrix24", "Vibe+",
               "Composio", "Zapier", "Kommo", "amoCRM", "MCP", "API", "OAuth", "Client ID", "Client Secret", "Secret",
               "Redirect URI", "Web application", "Use this client for an AI-powered agent", "Personal mode onboarding",
               "AI", "app", "task", "client_id", "https://…")
_KEEP_RE = re.compile(r"(https?://\S+|\b[\w-]+(?:\.[\w-]+)+\b|"
                      + "|".join(re.escape(w) + (r"\b" if w[-1].isalnum() else "") for w in
                                 sorted(_KEEP_WORDS, key=len, reverse=True)) + ")")


def cyr(text: str) -> str:
    from ..textutil import to_cyrillic
    return "".join(p if i % 2 else to_cyrillic(p) for i, p in enumerate(_KEEP_RE.split(text)))


def localized(lang: str) -> list[dict]:
    """Panel uchun: tanlangan tildagi qo'llanma (uz_cyrl — lotinchadan avtomatik)."""
    base = "uz" if lang == "uz_cyrl" else (lang if lang in ("uz", "ru", "en") else "uz")
    conv = cyr if lang == "uz_cyrl" else (lambda s: s)
    out = []
    for t in TEMPLATES:
        out.append({
            "slug": t["slug"], "name": t["name"], "url": t["url"], "auth": t["auth"], "scopes": t.get("scopes", []),
            "links": t["links"], "checked": CHECKED, "price": conv(t["price"][base]),
            "steps": [conv(s) for s in t["steps"][base]],
            "note": conv(t["note"][base]) if t.get("note") else "",
        })
    return out
