"""2.11.0: «Aloqa kanallari» uchun oddiy qo'llanmalar (uz / ru / en; kirill — avtomatik).

Har kanal: rasmiy havolalar, qadamlar, narx (manba bilan) va muhim cheklovlar. Ma'lumotlar rasmiy sahifalardan
2026-12-17 da tekshirilgan (`checked`). Narx va qoidalar o'zgarishi mumkin — panel har doim manbani ko'rsatadi.
Menyu nomlari xizmat tomonidan o'zgartirilishi mumkin, shuning uchun qadamlar maqsadni ham aytadi.
"""
from __future__ import annotations

import re

CHECKED = "2026-12-17"

L_TG = ["https://core.telegram.org/bots/tutorial", "https://core.telegram.org/bots/features"]
L_WA = ["https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started",
        "https://business.whatsapp.com/products/platform-pricing#rates",
        "https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/ai-providers"]
L_IG = ["https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/messaging-api",
        "https://developers.facebook.com/docs/instagram-platform/create-an-instagram-app/"]
L_MS = ["https://developers.facebook.com/documentation/business-messaging/messenger-platform/get-started",
        "https://developers.facebook.com/documentation/business-messaging/messenger-platform/overview"]
L_YT = ["https://developers.google.com/youtube/data/guides/authentication", "https://console.cloud.google.com/"]
L_MAIL = ["https://support.google.com/accounts/answer/185833?hl=en"]
L_TUN = ["https://developers.cloudflare.com/tunnel/downloads/", "https://developers.cloudflare.com/tunnel/get-started/"]

GUIDES: dict[str, dict] = {
    "tgbot": {
        "links": L_TG,
        "price": {"uz": "Bepul — Telegram Bot API to'lov olmaydi.",
                  "ru": "Бесплатно — Telegram Bot API не берёт оплату.",
                  "en": "Free — the Telegram Bot API has no fees."},
        "steps": {
            "uz": ["Telegram'da @BotFather ni oching va /newbot yuboring.",
                   "Bot nomini yozing, keyin oxiri «bot» bilan tugaydigan username tanlang (masalan, kompaniya_hr_bot).",
                   "BotFather bergan tokenni nusxalang va shu yerdagi «Bot tokeni» maydoniga qo'ying.",
                   "«Faqat saqlash», keyin «Tekshirish» ni bosing — bot nomi chiqsa, hammasi to'g'ri.",
                   "Kanalni yoqing. Bot havolasini (t.me/…) vakansiya e'loniga qo'shing."],
            "ru": ["Откройте в Telegram @BotFather и отправьте /newbot.",
                   "Напишите имя бота, затем username, который заканчивается на «bot» (например, company_hr_bot).",
                   "Скопируйте токен от BotFather и вставьте в поле «Токен бота» здесь.",
                   "Нажмите «Только сохранить», затем «Проверить» — если появилось имя бота, всё верно.",
                   "Включите канал. Добавьте ссылку на бота (t.me/…) в объявление о вакансии."],
            "en": ["Open @BotFather in Telegram and send /newbot.",
                   "Type the bot's name, then a username ending in “bot” (for example, company_hr_bot).",
                   "Copy the token BotFather gives you and paste it into the “Bot token” field here.",
                   "Press “Save only”, then “Test” — if the bot's name appears, it's set up right.",
                   "Turn the channel on. Put the bot link (t.me/…) in your job post."],
        },
        "note": {"uz": "Bot birinchi bo'lib yoza olmaydi: nomzod botni ochib «Start» bosishi kerak. Bu 2.x dagi "
                       "Telegram akkauntidan alohida ishlaydi.",
                 "ru": "Бот не может написать первым: кандидат должен открыть бота и нажать «Start». Работает "
                       "отдельно от Telegram-аккаунта из 2.x.",
                 "en": "A bot can't write first: the candidate opens the bot and presses “Start”. It runs separately "
                       "from the 2.x Telegram account."},
    },
    "whatsapp": {
        "links": L_WA,
        "price": {"uz": "Har xabar uchun to'lov (Meta). O'zbekiston — «Rest of Asia Pacific»: marketing ≈ $0.0842, "
                        "utility va xizmat xabarlari ≈ $0.0113 (taxminiy, 17.12.2026). 2026-yil 1-oktabrdan xizmat "
                        "xabarlari ham pullik; to'lov usuli qo'shilmasa, xabar yetkazilmaydi.",
                  "ru": "Оплата за сообщение (Meta). Узбекистан — «Rest of Asia Pacific»: маркетинг ≈ $0.0842, "
                        "утилитарные и сервисные ≈ $0.0113 (ориентир, 17.12.2026). С 1 октября 2026 сервисные "
                        "сообщения тоже платные; без способа оплаты сообщения не доставляются.",
                  "en": "Paid per message (Meta). Uzbekistan is in “Rest of Asia Pacific”: marketing ≈ $0.0842, "
                        "utility and service ≈ $0.0113 (estimate, 17.12.2026). Since 1 October 2026 service messages "
                        "are charged too; without a payment method they aren't delivered."},
        "steps": {
            "uz": ["developers.facebook.com da «Business» turidagi ilova yarating va WhatsApp'ni qo'shing.",
                   "WhatsApp → API Setup: telefon raqamingizni qo'shing (oddiy WhatsApp ilovasida ishlatilmayotgan "
                   "raqam). Phone number ID va WhatsApp Business Account ID ni nusxalang.",
                   "Business Settings → System users: doimiy token yarating (ruxsatlar: whatsapp_business_messaging, "
                   "whatsapp_business_management).",
                   "App settings → Basic: App Secret ni nusxalang.",
                   "Hammasini shu yerga qo'ying va «Faqat saqlash» ni bosing. «Ochiq manzil (tunnel)» bo'limida tunnel yoqilgan bo'lsin.",
                   "WhatsApp → Configuration → Webhook: Callback URL va Verify token ni shu yerdan nusxalab qo'ying, "
                   "«messages» ga obuna bo'ling.",
                   "WhatsApp Manager'da to'lov usulini qo'shing, keyin kanalni yoqing."],
            "ru": ["На developers.facebook.com создайте приложение типа «Business» и добавьте WhatsApp.",
                   "WhatsApp → API Setup: добавьте номер телефона (не используемый в обычном приложении WhatsApp). "
                   "Скопируйте Phone number ID и WhatsApp Business Account ID.",
                   "Business Settings → System users: создайте постоянный токен (права: whatsapp_business_messaging, "
                   "whatsapp_business_management).",
                   "App settings → Basic: скопируйте App Secret.",
                   "Вставьте всё сюда и нажмите «Только сохранить». Туннель в разделе «Внешний адрес (туннель)» должен быть включён.",
                   "WhatsApp → Configuration → Webhook: вставьте Callback URL и Verify token отсюда, подпишитесь на "
                   "«messages».",
                   "Добавьте способ оплаты в WhatsApp Manager, затем включите канал."],
            "en": ["At developers.facebook.com create a “Business” app and add WhatsApp.",
                   "WhatsApp → API Setup: add your phone number (one not used in the regular WhatsApp app). Copy the "
                   "Phone number ID and WhatsApp Business Account ID.",
                   "Business Settings → System users: create a permanent token (permissions: "
                   "whatsapp_business_messaging, whatsapp_business_management).",
                   "App settings → Basic: copy the App Secret.",
                   "Paste everything here and press “Save only”. The tunnel in the “Public address (tunnel)” section must be on.",
                   "WhatsApp → Configuration → Webhook: paste the Callback URL and Verify token from here, subscribe "
                   "to “messages”.",
                   "Add a payment method in WhatsApp Manager, then turn the channel on."],
        },
        "note": {"uz": "Javob faqat nomzod yozgandan keyin 24 soat ichida yuboriladi. Meta shartlari (15.01.2026): "
                       "WhatsApp'da umumiy AI yordamchi taklif qilish taqiqlangan — agent faqat o'z kompaniyangiz "
                       "nomzodlari bilan ishlaydi.",
                 "ru": "Ответ отправляется только в течение 24 часов после сообщения кандидата. Условия Meta "
                       "(15.01.2026): предлагать в WhatsApp универсального AI-ассистента запрещено — агент работает "
                       "только с кандидатами вашей компании.",
                 "en": "Replies go out only within 24 hours of the candidate's message. Meta's terms (15.01.2026) ban "
                       "offering a general-purpose AI assistant on WhatsApp — the agent only talks to your own "
                       "company's candidates."},
    },
    "instagram": {
        "links": L_IG,
        "price": {"uz": "Meta sahifasida bu API uchun to'lov ko'rsatilmagan (17.12.2026).",
                  "ru": "На странице Meta плата за этот API не указана (17.12.2026).",
                  "en": "Meta's page lists no fee for this API (17.12.2026)."},
        "steps": {
            "uz": ["Instagram ilovasida akkauntni professional (Business yoki Creator) qiling.",
                   "Instagram → Settings → Messages → Connected tools: «Allow access to messages» ni yoqing.",
                   "developers.facebook.com da ilova yarating, Instagram API with Instagram Login ni tanlang.",
                   "API setup with Instagram login: akkauntingizni qo'shing va token yarating (ruxsatlar: "
                   "instagram_business_basic, instagram_business_manage_messages). Token, Instagram user ID va "
                   "Instagram app secret ni nusxalang.",
                   "Hammasini shu yerga qo'ying va «Faqat saqlash» ni bosing. Ochiq manzil (tunnel) yoqilgan bo'lsin.",
                   "Webhook bo'limiga Callback URL va Verify token ni shu yerdan qo'ying, «messages» ga obuna bo'ling, "
                   "keyin kanalni yoqing."],
            "ru": ["В приложении Instagram переведите аккаунт в профессиональный (Business или Creator).",
                   "Instagram → Settings → Messages → Connected tools: включите «Allow access to messages».",
                   "На developers.facebook.com создайте приложение и выберите Instagram API with Instagram Login.",
                   "API setup with Instagram login: добавьте аккаунт и создайте токен (права: instagram_business_basic, "
                   "instagram_business_manage_messages). Скопируйте токен, Instagram user ID и Instagram app secret.",
                   "Вставьте всё сюда и нажмите «Только сохранить». Открытый адрес (туннель) должен быть включён.",
                   "В разделе Webhook вставьте Callback URL и Verify token отсюда, подпишитесь на «messages», затем "
                   "включите канал."],
            "en": ["In the Instagram app switch the account to professional (Business or Creator).",
                   "Instagram → Settings → Messages → Connected tools: turn on “Allow access to messages”.",
                   "At developers.facebook.com create an app and choose Instagram API with Instagram Login.",
                   "API setup with Instagram login: add your account and generate a token (permissions: "
                   "instagram_business_basic, instagram_business_manage_messages). Copy the token, Instagram user ID "
                   "and Instagram app secret.",
                   "Paste everything here and press “Save only”. The public address (tunnel) must be on.",
                   "In the Webhook section paste the Callback URL and Verify token from here, subscribe to "
                   "“messages”, then turn the channel on."],
        },
        "note": {"uz": "O'z akkauntingiz uchun Standard Access yetarli. Nomzod birinchi yozadi, javob 24 soat ichida, "
                       "bitta xabar 1000 baytgacha (agent uzunini bo'lib yuboradi). Anketa fayli bu kanalda "
                       "yuborilmaydi.",
                 "ru": "Для своего аккаунта достаточно Standard Access. Кандидат пишет первым, ответ — в течение 24 "
                       "часов, одно сообщение до 1000 байт (агент делит длинные). Файл анкеты в этом канале не "
                       "отправляется.",
                 "en": "Standard Access is enough for your own account. The candidate writes first, replies go within "
                       "24 hours, one message is up to 1000 bytes (the agent splits long ones). The form file isn't "
                       "sent on this channel."},
    },
    "messenger": {
        "links": L_MS,
        "price": {"uz": "Bepul — Meta: «The Messenger Platform is free to use» (17.12.2026).",
                  "ru": "Бесплатно — Meta: «The Messenger Platform is free to use» (17.12.2026).",
                  "en": "Free — Meta: “The Messenger Platform is free to use” (17.12.2026)."},
        "steps": {
            "uz": ["Kompaniyangizning Facebook sahifasi (Page) bo'lishi kerak.",
                   "developers.facebook.com da «Business» turidagi ilova yarating va Messenger'ni qo'shing.",
                   "Messenger API Settings: sahifani ulang va Page access token yarating. Page ID ni nusxalang.",
                   "App settings → Basic: App Secret ni nusxalang.",
                   "Hammasini shu yerga qo'ying va «Faqat saqlash» ni bosing. Ochiq manzil (tunnel) yoqilgan bo'lsin.",
                   "Webhooks: Callback URL va Verify token ni shu yerdan qo'ying, sahifani «messages» ga obuna qiling, "
                   "keyin kanalni yoqing."],
            "ru": ["Нужна страница компании в Facebook (Page).",
                   "На developers.facebook.com создайте приложение типа «Business» и добавьте Messenger.",
                   "Messenger API Settings: подключите страницу и создайте Page access token. Скопируйте Page ID.",
                   "App settings → Basic: скопируйте App Secret.",
                   "Вставьте всё сюда и нажмите «Только сохранить». Открытый адрес (туннель) должен быть включён.",
                   "Webhooks: вставьте Callback URL и Verify token отсюда, подпишите страницу на «messages», затем "
                   "включите канал."],
            "en": ["Your company needs a Facebook Page.",
                   "At developers.facebook.com create a “Business” app and add Messenger.",
                   "Messenger API Settings: connect the Page and generate a Page access token. Copy the Page ID.",
                   "App settings → Basic: copy the App Secret.",
                   "Paste everything here and press “Save only”. The public address (tunnel) must be on.",
                   "Webhooks: paste the Callback URL and Verify token from here, subscribe the Page to “messages”, "
                   "then turn the channel on."],
        },
        "note": {"uz": "Odam birinchi yozadi, javob 24 soat ichida. Ilovada rolingiz bo'lmagan odamlarga javob berish "
                       "uchun Meta ilova tekshiruvi (App Review) talab qilishi mumkin.",
                 "ru": "Человек пишет первым, ответ — в течение 24 часов. Чтобы отвечать людям без роли в приложении, "
                       "Meta может потребовать проверку приложения (App Review).",
                 "en": "The person writes first, replies go within 24 hours. To reply to people without a role in your "
                       "app, Meta may require App Review."},
    },
    "youtube": {
        "links": L_YT,
        "price": {"uz": "Bepul — kuniga 10 000 kvota birligi. Izohlarni o'qish ≈ 1, bitta javob 50 birlik.",
                  "ru": "Бесплатно — 10 000 единиц квоты в день. Чтение комментариев ≈ 1, один ответ — 50 единиц.",
                  "en": "Free — 10,000 quota units a day. Reading comments ≈ 1, one reply costs 50 units."},
        "steps": {
            "uz": ["console.cloud.google.com da yangi loyiha yarating.",
                   "APIs & Services → Library: «YouTube Data API v3» ni yoqing.",
                   "OAuth consent screen: «External» ni tanlang va o'zingizni test foydalanuvchi qilib qo'shing.",
                   "Credentials → Create credentials → OAuth client ID → «Web application». Authorized redirect URIs "
                   "ga shu yerdagi manzilni qo'ying.",
                   "Client ID va Client Secret ni shu yerga qo'yib «Faqat saqlash» ni bosing.",
                   "«Google bilan kirish» ni bosing va kanalingiz akkauntini tanlang, keyin kanalni yoqing."],
            "ru": ["Создайте новый проект на console.cloud.google.com.",
                   "APIs & Services → Library: включите «YouTube Data API v3».",
                   "OAuth consent screen: выберите «External» и добавьте себя тестовым пользователем.",
                   "Credentials → Create credentials → OAuth client ID → «Web application». В Authorized redirect URIs "
                   "вставьте адрес отсюда.",
                   "Вставьте Client ID и Client Secret сюда и нажмите «Только сохранить».",
                   "Нажмите «Войти через Google», выберите аккаунт канала, затем включите канал."],
            "en": ["Create a new project at console.cloud.google.com.",
                   "APIs & Services → Library: enable “YouTube Data API v3”.",
                   "OAuth consent screen: choose “External” and add yourself as a test user.",
                   "Credentials → Create credentials → OAuth client ID → “Web application”. Put the address from here "
                   "into Authorized redirect URIs.",
                   "Paste the Client ID and Client Secret here and press “Save only”.",
                   "Press “Sign in with Google”, pick your channel's account, then turn the channel on."],
        },
        "note": {"uz": "Agent faqat izohlarga javob beradi (YouTube'da shaxsiy xabar yo'q). Standart: har javobni siz "
                       "tasdiqlaysiz. Loyiha «Testing» holatida bo'lsa, Google kirishi 7 kunda eskiradi — doimiy ishlash "
                       "uchun loyihani «In production» ga o'tkazing.",
                 "ru": "Агент только отвечает на комментарии (личных сообщений в YouTube нет). По умолчанию каждый "
                       "ответ подтверждаете вы. Если проект в режиме «Testing», вход Google истекает через 7 дней — для "
                       "постоянной работы переведите проект в «In production».",
                 "en": "The agent only replies to comments (YouTube has no direct messages). By default you approve "
                       "each reply. If the project is in “Testing”, the Google sign-in expires after 7 days — move the "
                       "project to “In production” for steady use."},
    },
    "email": {
        "links": L_MAIL,
        "price": {"uz": "Bepul — o'z pochta qutingizdan foydalanadi.",
                  "ru": "Бесплатно — используется ваш почтовый ящик.",
                  "en": "Free — uses your own mailbox."},
        "steps": {
            "uz": ["Vakansiyalar uchun alohida pochta qutisi oching (masalan, hr@kompaniya.uz) — tavsiya etiladi.",
                   "Gmail: Google akkauntida 2 bosqichli tasdiqlashni yoqing va «App password» (ilova paroli) yarating.",
                   "Gmail sozlamalari: IMAP — imap.gmail.com, port 993; SMTP — smtp.gmail.com, port 465. Boshqa pochta "
                   "uchun bu qiymatlarni provayderingizdan oling.",
                   "Login, manzil va ilova parolini shu yerga qo'ying, «Faqat saqlash» va «Tekshirish» ni bosing.",
                   "Kanalni yoqing. Agent har daqiqada yangi xatlarni o'qiydi va javob beradi."],
            "ru": ["Заведите отдельный ящик для вакансий (например, hr@company.uz) — рекомендуется.",
                   "Gmail: включите двухэтапную аутентификацию и создайте «App password» (пароль приложения).",
                   "Настройки Gmail: IMAP — imap.gmail.com, порт 993; SMTP — smtp.gmail.com, порт 465. Для другой почты "
                   "возьмите эти значения у провайдера.",
                   "Вставьте логин, адрес и пароль приложения сюда, нажмите «Только сохранить» и «Проверить».",
                   "Включите канал. Агент каждую минуту читает новые письма и отвечает."],
            "en": ["Open a separate mailbox for job applications (for example, hr@company.com) — recommended.",
                   "Gmail: turn on 2-Step Verification and create an “App password”.",
                   "Gmail settings: IMAP — imap.gmail.com, port 993; SMTP — smtp.gmail.com, port 465. For other mail, "
                   "get these values from your provider.",
                   "Paste the login, address and app password here, press “Save only” and “Test”.",
                   "Turn the channel on. The agent reads new mail every minute and replies."],
        },
        "note": {"uz": "Xatlar o'qilgan deb belgilanmaydi. Ulanishdan oldingi xatlar, rassilka va avtojavoblar "
                       "o'qilmaydi. Agent o'zi birinchi bo'lib hech kimga yozmaydi.",
                 "ru": "Письма не помечаются прочитанными. Письма до подключения, рассылки и автоответы не "
                       "читаются. Агент никому не пишет первым.",
                 "en": "Mail isn't marked as read. Mail from before connecting, newsletters and auto-replies are "
                       "skipped. The agent never writes to anyone first."},
    },
    "webchat": {
        "links": [],
        "price": {"uz": "Bepul.", "ru": "Бесплатно.", "en": "Free."},
        "steps": {
            "uz": ["«Sayt manzillari» maydoniga saytingiz manzilini yozing (https://… , har biri yangi qatorda).",
                   "Sarlavha, salomlashish matni, rang va tilni tanlab «Faqat saqlash» ni bosing.",
                   "«Ochiq manzil (tunnel)» bo'limida tunnelni yoqing. Doimiy ishlashi uchun «Doimiy» usul tavsiya etiladi.",
                   "Quyidagi kodni nusxalab, sayt sahifasida </body> dan oldin qo'ying.",
                   "Kanalni yoqing va saytni ochib sinab ko'ring."],
            "ru": ["В поле «Адреса сайтов» впишите адрес сайта (https://…, каждый с новой строки).",
                   "Выберите заголовок, приветствие, цвет и язык и нажмите «Только сохранить».",
                   "Включите туннель в разделе «Внешний адрес (туннель)». Для постоянной работы лучше способ «Постоянный».",
                   "Скопируйте код ниже и вставьте на страницу сайта перед </body>.",
                   "Включите канал и проверьте на сайте."],
            "en": ["Type your website address into “Website addresses” (https://…, one per line).",
                   "Choose a title, greeting, colour and language and press “Save only”.",
                   "Turn on the tunnel in the “Public address (tunnel)” section. The “Permanent” mode is best for steady use.",
                   "Copy the code below and paste it into your site's page before </body>.",
                   "Turn the channel on and try it on your site."],
        },
        "note": {"uz": "Chat faqat ko'rsatilgan saytlarda ishlaydi. Tez tunnel manzili har ishga tushganda o'zgaradi — "
                       "unda kodni saytda yangilash kerak. Anketa fayli bu kanalda yuborilmaydi.",
                 "ru": "Чат работает только на указанных сайтах. Адрес быстрого туннеля меняется при каждом запуске — "
                       "тогда код на сайте нужно обновлять. Файл анкеты в этом канале не отправляется.",
                 "en": "The chat works only on the listed sites. The quick tunnel address changes on every start — then "
                       "the code on the site must be updated. The form file isn't sent on this channel."},
    },
}

TUNNEL_GUIDE = {
    "links": L_TUN,
    "price": {"uz": "Bepul — Cloudflare Tunnel.", "ru": "Бесплатно — Cloudflare Tunnel.",
              "en": "Free — Cloudflare Tunnel."},
    "steps": {
        "uz": ["Rasmiy sahifadan cloudflared ni yuklab o'rnating (Windows uchun .msi o'rnatuvchi). Dastur uni o'zi "
               "o'rnatmaydi — faqat bor-yo'qligini tekshiradi.",
               "«Tezkor» usul: ro'yxatdan o'tmasdan ishlaydi, lekin manzil har ishga tushganda o'zgaradi — sinov uchun.",
               "«Doimiy» usul: Cloudflare akkaunti va domeningiz kerak. Cloudflare panelida tunnel "
               "yarating, unga Public hostname qo'shing (xizmat: HTTP, localhost va panel porti) va tokenni shu yerga "
               "qo'ying.",
               "«O'z manzilim»: o'zingizning https manzilingiz bo'lsa (server yoki boshqa xizmat), uni yozing.",
               "Tashqaridan faqat webhook va sayt chati manzillari ochiladi — panelning o'zi internetga ochilmaydi."],
        "ru": ["Скачайте и установите cloudflared с официальной страницы (для Windows — установщик .msi). Программа "
               "сама его не ставит — только проверяет, есть ли он.",
               "Способ «Быстрый»: работает без регистрации, но адрес меняется при каждом запуске — для проверки.",
               "Способ «Постоянный»: нужен аккаунт Cloudflare и свой домен. Создайте туннель в панели "
               "Cloudflare, добавьте Public hostname (сервис: HTTP, localhost и порт панели) и вставьте токен сюда.",
               "«Свой адрес»: если у вас есть свой https-адрес (сервер или другой сервис), впишите его.",
               "Снаружи открыты только адреса webhook и чата на сайте — сама панель в интернет не открывается."],
        "en": ["Download and install cloudflared from the official page (the .msi installer on Windows). The app doesn't "
               "install it — it only checks that it's there.",
               "“Quick” mode: no sign-up, but the address changes on every start — for testing.",
               "“Permanent” mode: needs a Cloudflare account and your own domain. Create a tunnel in "
               "the Cloudflare dashboard, add a Public hostname (service: HTTP, localhost and the panel's port) and paste "
               "the token here.",
               "“My own address”: if you have your own https address (a server or another service), type it in.",
               "Only the webhook and website chat addresses are reachable from outside — the panel itself isn't."],
    },
}

# Ulab bo'lmaydigan kanallar va sababi (panelda ochiq ko'rsatiladi)
UNAVAILABLE = [
    {"name": "Viber",
     "why": {"uz": "Viber bot ochish oyiga 115 EUR turadi — keyingi versiyalarda, talab bo'lsa.",
             "ru": "Бот Viber стоит 115 EUR в месяц — в следующих версиях, если будет спрос.",
             "en": "A Viber bot costs 115 EUR a month — in a later version if there's demand."}},
    {"name": "imo",
     "why": {"uz": "imo bizneslar uchun ochiq API bermaydi.",
             "ru": "imo не даёт открытого API для бизнеса.",
             "en": "imo has no public API for businesses."}},
    {"name": "TikTok",
     "why": {"uz": "TikTok'da shaxsiy xabarlar uchun hamma uchun ochiq API yo'q.",
             "ru": "У TikTok нет общедоступного API для личных сообщений.",
             "en": "TikTok has no generally open API for direct messages."}},
]

_KEEP_WORDS = ("WhatsApp Business Account ID", "WhatsApp Manager", "WhatsApp", "Instagram API with Instagram Login",
               "API setup with Instagram login", "Instagram user ID", "Instagram app secret", "Instagram", "Messenger",
               "Facebook", "Meta", "Business Settings", "System users", "App settings", "Basic", "App Secret",
               "App Review", "API Setup", "Phone number ID", "Configuration", "Webhooks", "Webhook", "Callback URL",
               "Verify token", "Page access token", "Page ID", "Page", "Messenger API Settings", "Business", "Creator",
               "Settings", "Messages", "Connected tools", "Allow access to messages", "Standard Access", "Telegram",
               "BotFather", "Bot API", "Start", "YouTube Data API v3", "YouTube", "Google", "APIs & Services",
               "Library", "OAuth consent screen", "External", "Credentials", "Create credentials", "OAuth client ID",
               "Web application", "Authorized redirect URIs", "Client ID", "Client Secret", "Testing", "In production",
               "Gmail", "App password", "IMAP", "SMTP", "Cloudflare Tunnel", "Cloudflare", "cloudflared",
               "Public hostname", "Windows", "Viber", "imo", "TikTok", "Rest of Asia Pacific", "API", "AI", "EUR",
               "token", "bot", "Token", "Business", "localhost", "https", "http", "utility",
               "The Messenger Platform is free to use")
_KEEP_RE = re.compile(r"(https?://\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|</?\w+>|@\w+|/\w+|\b[\w-]+(?:\.[\w-]+)+\b|[a-z]+_[a-z_]+|"
                      + "|".join(re.escape(w) + (r"\b" if w[-1].isalnum() else "") for w in
                                 sorted(set(_KEEP_WORDS), key=len, reverse=True)) + ")")


def cyr(text: str) -> str:
    from ..textutil import to_cyrillic
    return "".join(p if i % 2 else to_cyrillic(p) for i, p in enumerate(_KEEP_RE.split(text)))


def _pick(lang: str):
    base = "uz" if lang == "uz_cyrl" else (lang if lang in ("uz", "ru", "en") else "uz")
    conv = cyr if lang == "uz_cyrl" else (lambda s: s)
    return base, conv


def localized(lang: str) -> dict:
    """Panel uchun: tanlangan tildagi qo'llanmalar (uz_cyrl — lotinchadan avtomatik)."""
    base, conv = _pick(lang)

    def one(g: dict) -> dict:
        return {"links": g["links"], "checked": CHECKED, "price": conv(g["price"][base]),
                "steps": [conv(s) for s in g["steps"][base]],
                "note": conv(g["note"][base]) if g.get("note") else ""}

    return {"channels": {k: one(g) for k, g in GUIDES.items()}, "tunnel": one(TUNNEL_GUIDE),
            "unavailable": [{"name": u["name"], "why": conv(u["why"][base])} for u in UNAVAILABLE]}
