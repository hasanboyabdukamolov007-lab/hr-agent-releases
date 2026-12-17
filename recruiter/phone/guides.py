"""2.12.0: «Telefon raqamini qanday ulayman?» — 4 tilda bosqichma-bosqich qo'llanma, havolalar va narxlar.

Narxlar rasmiy sahifalardan olingan, manba va tekshirilgan sana panelda ko'rsatiladi. Narx o'zgarishi mumkin —
shuning uchun har birida «manba» havolasi bor. uz_cyrl — lotinchadan avtomatik (brend va texnik nomlar o'zgarmaydi).
"""
from __future__ import annotations

import re

CHECKED = "2026-12-17"
ELEVEN_SIP = "sip.rtc.elevenlabs.io"

PLANS = [  # https://elevenlabs.io/pricing/agents — agent daqiqalari oyiga
    {"plan": "Free", "price": "$0", "minutes": "15"},
    {"plan": "Starter", "price": "$6 (1-oy $1)", "minutes": "75"},
    {"plan": "Creator", "price": "$22 (1-oy $11)", "minutes": "275"},
    {"plan": "Pro", "price": "$99", "minutes": "1 238"},
    {"plan": "Scale", "price": "$299", "minutes": "3 738"},
    {"plan": "Business", "price": "$990", "minutes": "12 375"},
]

KEY = {
    "links": [{"title": "ElevenLabs", "url": "https://elevenlabs.io/app/sign-up"},
              {"title": "API keys", "url": "https://elevenlabs.io/app/settings/api-keys"},
              {"title": {"uz": "Narxlar", "ru": "Цены", "en": "Pricing"}, "url": "https://elevenlabs.io/pricing/agents"}],
    "price": {
        "uz": "Agent daqiqalari tarifga kiradi (jadvalga qarang). Tarifdan oshgan har daqiqa — $0.080. Telefon "
              "aloqasi narxi alohida — raqam provayderi tarifi bo'yicha.",
        "ru": "Минуты агента входят в тариф (см. таблицу). Каждая минута сверх тарифа — $0.080. Телефонная связь "
              "оплачивается отдельно — по тарифу провайдера номера.",
        "en": "Agent minutes are included in the plan (see the table). Each extra minute is $0.080. Telephony is "
              "billed separately by your number provider.",
    },
    "steps": {
        "uz": [
            "elevenlabs.io saytida ro'yxatdan o'ting (Google hisobi bilan ham bo'ladi).",
            "Chap pastdagi menyudan API keys sahifasini oching va «Create API key» ni bosing.",
            "Nom bering (masalan «HR-Agent»). Ruxsatlar: Agents — yozish, Text to Speech, Voices — o'qish, "
            "User — o'qish.",
            "Kalitni nusxalang va shu sahifadagi «ElevenLabs kaliti» maydoniga qo'yib, «Saqlash» ni bosing.",
            "Panel kalitni tekshiradi, hisobingiz tarifini ko'rsatadi va ElevenLabs'da agentni o'zi yaratadi.",
        ],
        "ru": [
            "Зарегистрируйтесь на elevenlabs.io (можно через Google).",
            "В меню слева внизу откройте API keys и нажмите «Create API key».",
            "Дайте имя (например «HR-Agent»). Права: Agents — запись, Text to Speech, Voices — чтение, "
            "User — чтение.",
            "Скопируйте ключ, вставьте его в поле «Ключ ElevenLabs» на этой странице и нажмите «Сохранить».",
            "Панель проверит ключ, покажет ваш тариф и сама создаст агента в ElevenLabs.",
        ],
        "en": [
            "Sign up at elevenlabs.io (Google sign-in works too).",
            "Open API keys from the bottom-left menu and click «Create API key».",
            "Name it (for example «HR-Agent»). Permissions: Agents — write, Text to Speech, Voices — read, "
            "User — read.",
            "Copy the key, paste it into the «ElevenLabs key» field on this page and click «Save».",
            "The panel checks the key, shows your plan and creates the agent in ElevenLabs for you.",
        ],
    },
}

OPTIONS = [
    {
        "id": "twilio",
        "name": "Twilio",
        "links": [{"title": "Twilio", "url": "https://www.twilio.com/try-twilio"},
                  {"title": {"uz": "Narx (O'zbekiston)", "ru": "Цена (Узбекистан)", "en": "Price (Uzbekistan)"}, "url": "https://www.twilio.com/en-us/voice/pricing/uz"}],
        "best": {"uz": "Eng tez yo'l: 10 daqiqada ishlaydi, kiruvchi va chiquvchi qo'ng'iroq.",
                 "ru": "Самый быстрый путь: работает за 10 минут, входящие и исходящие звонки.",
                 "en": "Fastest way: works in 10 minutes, inbound and outbound calls."},
        "price": {
            "uz": "Xalqaro raqam — oyiga $1.15 dan. O'zbekistonga qo'ng'iroq: mobil $0.1972/daq, Toshkent shahar "
                  "$0.1982/daq. Twilio'da O'zbekiston raqami yo'q — raqam chet el (masalan AQSh) raqami bo'ladi.",
            "ru": "Международный номер — от $1.15 в месяц. Звонки в Узбекистан: мобильные $0.1972/мин, Ташкент "
                  "городской $0.1982/мин. Узбекских номеров у Twilio нет — номер будет зарубежным (например, США).",
            "en": "International number from $1.15/month. Calls to Uzbekistan: mobile $0.1972/min, Tashkent "
                  "landline $0.1982/min. Twilio has no Uzbek numbers — the number will be foreign (e.g. US).",
        },
        "steps": {
            "uz": [
                "twilio.com da ro'yxatdan o'ting, telefon va emailingizni tasdiqlang, balansni to'ldiring.",
                "Console → Phone Numbers → Buy a number: «Voice» belgisi bor raqamni tanlang va sotib oling.",
                "Console bosh sahifasidan Account SID va Auth Token ni nusxalang.",
                "Shu sahifada «Raqam ulash» → Twilio: raqamni (+ bilan), Account SID va Auth Token ni kiriting.",
                "O'zbekistonga qo'ng'iroq uchun Twilio'da Voice → Settings → Geo permissions bo'limida "
                "Uzbekistan ni yoqing.",
            ],
            "ru": [
                "Зарегистрируйтесь на twilio.com, подтвердите телефон и email, пополните баланс.",
                "Console → Phone Numbers → Buy a number: выберите номер с отметкой «Voice» и купите.",
                "На главной странице Console скопируйте Account SID и Auth Token.",
                "На этой странице «Подключить номер» → Twilio: введите номер (с +), Account SID и Auth Token.",
                "Для звонков в Узбекистан включите Uzbekistan в Twilio: Voice → Settings → Geo permissions.",
            ],
            "en": [
                "Sign up at twilio.com, verify your phone and email, top up the balance.",
                "Console → Phone Numbers → Buy a number: pick a number marked «Voice» and buy it.",
                "Copy the Account SID and Auth Token from the Console home page.",
                "On this page, «Connect a number» → Twilio: enter the number (with +), Account SID and Auth Token.",
                "To call Uzbekistan, enable Uzbekistan in Twilio: Voice → Settings → Geo permissions.",
            ],
        },
    },
    {
        "id": "zadarma",
        "name": "Zadarma",
        "links": [{"title": "Zadarma", "url": "https://zadarma.com/en/"},
                  {"title": {"uz": "Narx (Toshkent)", "ru": "Цена (Ташкент)", "en": "Price (Tashkent)"},
                   "url": "https://zadarma.com/en/tariffs/numbers/uzbekistan/tashkent"},
                  {"title": "Zadarma + ElevenLabs", "url": "https://zadarma.com/en/support/instructions/elevenlabs/"}],
        "best": {"uz": "Toshkent shahar raqami (+998 71) — mijozlar mahalliy raqamga qo'ng'iroq qiladi.",
                 "ru": "Городской номер Ташкента (+998 71) — клиенты звонят на местный номер.",
                 "en": "Tashkent city number (+998 71) — customers call a local number."},
        "price": {
            "uz": "Ulash $33 + oyiga $33 (soliqlar bilan). Kiruvchi qo'ng'iroqlar bepul. Bu raqamdan chiquvchi "
                  "qo'ng'iroq qilib bo'lmaydi. Hujjatlar va O'zbekistondagi manzil talab qilinadi.",
            "ru": "Подключение $33 + $33 в месяц (с налогами). Входящие звонки бесплатно. Исходящие с этого номера "
                  "невозможны. Нужны документы и адрес в Узбекистане.",
            "en": "Setup $33 + $33/month (taxes included). Incoming calls are free. This number can't make "
                  "outgoing calls. Documents and an address in Uzbekistan are required.",
        },
        "steps": {
            "uz": [
                "zadarma.com da ro'yxatdan o'ting va Toshkent raqamini buyurtma qiling (hujjatlarni yuklang).",
                "My PBX → Extensions: ichki raqam yarating va uning SIP parolini oling.",
                "Shu ichki raqamda «Call forwarding» → «External server (SIP URI)»: "
                "+998XXXXXXXXX@sip.rtc.elevenlabs.io:5060;transport=tcp (o'rniga o'z raqamingiz).",
                "Shu sahifada «Raqam ulash» → SIP trunk: raqam (+998…), manzil pbx.zadarma.com, transport TCP, "
                "shifrlash «o'chiq», login — ichki raqam, parol — uning SIP paroli.",
                "Chiquvchi qo'ng'iroq kerak bo'lsa — Zadarma'da chiquvchi qo'ng'iroqqa ruxsat bor raqam oling "
                "yoki chiquvchi uchun Twilio'dan foydalaning.",
            ],
            "ru": [
                "Зарегистрируйтесь на zadarma.com и закажите номер Ташкента (загрузите документы).",
                "My PBX → Extensions: создайте внутренний номер и получите его SIP-пароль.",
                "В этом внутреннем номере «Call forwarding» → «External server (SIP URI)»: "
                "+998XXXXXXXXX@sip.rtc.elevenlabs.io:5060;transport=tcp (подставьте свой номер).",
                "На этой странице «Подключить номер» → SIP trunk: номер (+998…), адрес pbx.zadarma.com, транспорт "
                "TCP, шифрование «выкл.», логин — внутренний номер, пароль — его SIP-пароль.",
                "Если нужны исходящие — возьмите в Zadarma номер с исходящими звонками или используйте Twilio.",
            ],
            "en": [
                "Sign up at zadarma.com and order a Tashkent number (upload the documents).",
                "My PBX → Extensions: create an extension and get its SIP password.",
                "On that extension, «Call forwarding» → «External server (SIP URI)»: "
                "+998XXXXXXXXX@sip.rtc.elevenlabs.io:5060;transport=tcp (use your own number).",
                "On this page, «Connect a number» → SIP trunk: number (+998…), address pbx.zadarma.com, transport TCP, "
                "encryption «off», username — the extension, password — its SIP password.",
                "For outgoing calls, get a Zadarma number that allows them or use Twilio for outbound.",
            ],
        },
    },
    {
        "id": "telnyx",
        "name": "Telnyx",
        "links": [{"title": "Telnyx", "url": "https://telnyx.com/"},
                  {"title": {"uz": "Narx (O'zbekiston)", "ru": "Цена (Узбекистан)", "en": "Price (Uzbekistan)"}, "url": "https://telnyx.com/phone-numbers/uzbekistan"},
                  {"title": "Telnyx + ElevenLabs",
                   "url": "https://elevenlabs.io/docs/agents-platform/phone-numbers/telephony/telnyx"}],
        "best": {"uz": "O'zbekiston raqami SIP trunk orqali, kiruvchi va chiquvchi.",
                 "ru": "Узбекский номер через SIP trunk, входящие и исходящие.",
                 "en": "Uzbek number over a SIP trunk, inbound and outbound."},
        "price": {
            "uz": "O'zbekiston shahar raqami — oyiga $50 dan; daqiqa narxi Telnyx sahifasida.",
            "ru": "Городской номер Узбекистана — от $50 в месяц; цена минуты на странице Telnyx.",
            "en": "Uzbek local number from $50/month; per-minute rates on the Telnyx page.",
        },
        "steps": {
            "uz": [
                "telnyx.com da ro'yxatdan o'ting va hisobni tasdiqlang (KYC). Numbers bo'limida Uzbekistan raqamini "
                "oling.",
                "Voice → SIP Trunking → «Create SIP Connection», turi FQDN. «Add FQDN»: sip.rtc.elevenlabs.io.",
                "Outbound Calls Authentication: Credentials — login va parol bering. Inbound: Destination Number "
                "Format +E.164, transport TCP. Outbound Voice Profile tanlang, Numbers'da raqamni biriktiring.",
                "Shu sahifada «Raqam ulash» → SIP trunk: raqam, manzil sip.telnyx.com (Telnyx ko'rsatgan manzil), "
                "transport TCP, o'sha login va parol.",
            ],
            "ru": [
                "Зарегистрируйтесь на telnyx.com, пройдите проверку (KYC). В разделе Numbers купите номер "
                "Uzbekistan.",
                "Voice → SIP Trunking → «Create SIP Connection», тип FQDN. «Add FQDN»: sip.rtc.elevenlabs.io.",
                "Outbound Calls Authentication: Credentials — задайте логин и пароль. Inbound: Destination Number "
                "Format +E.164, транспорт TCP. Выберите Outbound Voice Profile, в Numbers привяжите номер.",
                "На этой странице «Подключить номер» → SIP trunk: номер, адрес sip.telnyx.com (адрес из Telnyx), "
                "транспорт TCP, те же логин и пароль.",
            ],
            "en": [
                "Sign up at telnyx.com and complete verification (KYC). Buy a Uzbekistan number under Numbers.",
                "Voice → SIP Trunking → «Create SIP Connection», type FQDN. «Add FQDN»: sip.rtc.elevenlabs.io.",
                "Outbound Calls Authentication: Credentials — set a username and password. Inbound: Destination "
                "Number Format +E.164, transport TCP. Pick an Outbound Voice Profile and assign the number in Numbers.",
                "On this page, «Connect a number» → SIP trunk: number, address sip.telnyx.com (the address Telnyx "
                "shows), transport TCP, the same username and password.",
            ],
        },
    },
    {
        "id": "local",
        "name": "Uztelecom / SIP",
        "links": [{"title": "Uztelecom", "url": "https://uztelecom.uz/"}],
        "best": {"uz": "Kompaniyangizning hozirgi raqami — operator bilan SIP trunk shartnomasi orqali.",
                 "ru": "Текущий номер вашей компании — через договор SIP trunk с оператором.",
                 "en": "Your company's existing number — through a SIP trunk contract with the operator."},
        "price": {
            "uz": "Narx so'rov bo'yicha; yuridik shaxs bilan shartnoma tuziladi.",
            "ru": "Цена по запросу; договор заключается с юрлицом.",
            "en": "Price on request; the contract is with a legal entity.",
        },
        "steps": {
            "uz": [
                "Operatorga murojaat qiling: «raqamimiz uchun SIP trunk kerak, TCP yoki TLS, G.711 yoki G.722 "
                "kodek» deng.",
                "Kiruvchi qo'ng'iroqlarni +998XXXXXXXXX@sip.rtc.elevenlabs.io:5060;transport=tcp manziliga "
                "yo'naltirishni so'rang.",
                "Operator bergan SIP manzil, login va parolni shu sahifadagi «Raqam ulash» → SIP trunk ga kiriting.",
            ],
            "ru": [
                "Обратитесь к оператору: «нужен SIP trunk для нашего номера, TCP или TLS, кодек G.711 или G.722».",
                "Попросите направлять входящие на +998XXXXXXXXX@sip.rtc.elevenlabs.io:5060;transport=tcp.",
                "Введите SIP-адрес, логин и пароль от оператора в «Подключить номер» → SIP trunk на этой странице.",
            ],
            "en": [
                "Contact the operator: «we need a SIP trunk for our number, TCP or TLS, G.711 or G.722 codec».",
                "Ask them to route inbound calls to +998XXXXXXXXX@sip.rtc.elevenlabs.io:5060;transport=tcp.",
                "Enter the SIP address, username and password they give you in «Connect a number» → SIP trunk here.",
            ],
        },
    },
]

WEBHOOK = {
    "uz": [
        "Ixtiyoriy: natija 3 daqiqa o'rniga darhol kelishi uchun. Buning uchun panel internetga ochiq bo'lishi "
        "kerak (Aloqa kanallari → Cloudflare Tunnel).",
        "ElevenLabs → Agents → Settings → Post-call webhook: quyidagi manzilni kiriting.",
        "ElevenLabs bergan «secret» ni shu yerdagi «Webhook siri» maydoniga qo'ying.",
    ],
    "ru": [
        "Необязательно: чтобы итог приходил сразу, а не через 3 минуты. Панель должна быть доступна из интернета "
        "(Каналы связи → Cloudflare Tunnel).",
        "ElevenLabs → Agents → Settings → Post-call webhook: укажите адрес ниже.",
        "Вставьте «secret» от ElevenLabs в поле «Секрет webhook» здесь.",
    ],
    "en": [
        "Optional: results arrive instantly instead of within 3 minutes. The panel must be reachable from the "
        "internet (Channels → Cloudflare Tunnel).",
        "ElevenLabs → Agents → Settings → Post-call webhook: enter the address below.",
        "Paste the «secret» ElevenLabs gives you into the «Webhook secret» field here.",
    ],
}

LEGAL = {
    "uz": [
        "Har qo'ng'iroq boshida agent o'zi AI ekanini va suhbat yozib olinishini aytadi — bu gapni o'chirib "
        "bo'lmaydi.",
        "Chiquvchi qo'ng'iroq faqat roziligi borlarga: nomzod (raqamini o'zi qoldirgan), avval o'zi qo'ng'iroq "
        "qilgan yoki siz «rozilik bor» deb belgilagan raqam. Reklama uchun ommaviy qo'ng'iroq qilmang.",
        "«Qo'ng'iroq qilmang» degan odam avtomatik ro'yxatga tushadi va unga boshqa qo'ng'iroq qilinmaydi.",
        "Qo'ng'iroqlar faqat ish vaqtida va kunlik limit ichida qilinadi.",
        "Yozuvlar panelda belgilangan muddatdan keyin o'chiriladi. ElevenLabs serverlari chet elda: O'zbekiston "
        "fuqarolarining shaxsiy ma'lumotlarini mamlakat ichida saqlash talabi bor («Shaxsga doir ma'lumotlar "
        "to'g'risida»gi qonun) — ishga tushirishdan oldin yuristingiz bilan maslahatlashing va ElevenLabs'da "
        "suhbatlarni saqlash muddatini qisqartiring.",
    ],
    "ru": [
        "В начале каждого звонка агент сообщает, что он ИИ и что разговор записывается, — это нельзя отключить.",
        "Исходящие звонки только тем, кто согласен: кандидат (сам оставил номер), тот, кто сам звонил, или номер, "
        "который вы отметили «согласие есть». Не используйте для массовых рекламных обзвонов.",
        "Кто сказал «не звоните», автоматически попадает в список, и ему больше не звонят.",
        "Звонки — только в рабочее время и в пределах дневного лимита.",
        "Записи удаляются после срока, заданного в панели. Серверы ElevenLabs за рубежом: в Узбекистане есть "
        "требование хранить персональные данные граждан внутри страны (Закон «О персональных данных») — "
        "проконсультируйтесь с юристом перед запуском и сократите срок хранения разговоров в ElevenLabs.",
    ],
    "en": [
        "At the start of every call the agent says it is an AI and that the call is recorded — this can't be "
        "turned off.",
        "Outbound calls only to people who agreed: a candidate (left their number), someone who called you, or a "
        "number you marked «Has consent». Don't use it for mass sales calls.",
        "Anyone who says «don't call» is added to the do-not-call list automatically.",
        "Calls are made only during working hours and within the daily limit.",
        "Records are deleted after the period set in the panel. ElevenLabs servers are abroad: Uzbekistan requires "
        "citizens' personal data to be stored in the country (Law «On personal data») — talk to your lawyer before "
        "launch and shorten conversation retention in ElevenLabs.",
    ],
}

_KEEP_WORDS = ("ElevenLabs", "Twilio", "Zadarma", "Telnyx", "Uztelecom", "Cloudflare Tunnel", "Cloudflare", "Google",
               "API keys", "Create API key", "Agents", "Text to Speech", "Voices", "User", "Console", "Phone Numbers",
               "Buy a number", "Buy numbers", "Numbers", "Voice", "Settings", "Geo permissions", "Uzbekistan",
               "Account SID", "Auth Token", "My PBX", "Extensions", "Call forwarding", "External server (SIP URI)",
               "SIP Connections", "SIP Trunking", "Create SIP Connection", "FQDN", "Add FQDN", "Outbound Calls Authentication", "Inbound", "Destination Number Format", "Outbound Voice Profile", "E.164", "Credentials", "SIP trunk", "SIP", "TCP", "TLS", "KYC", "Post-call webhook",
               "Webhook", "webhook", "secret", "HR-Agent", "G.711", "G.722", "AI", "Free", "Starter", "Creator", "Pro", "Scale",
               "Business")
_KEEP_RE = re.compile(r"(https?://\S+|\S+@\S+|\+?\d(?:[\d X]*[\dX])?[\d.,:%]*|\b[\w-]+(?:\.[\w-]+)+\b|"
                      + "|".join(re.escape(w) + (r"\b" if w[-1].isalnum() else "")
                                 for w in sorted(set(_KEEP_WORDS), key=len, reverse=True)) + ")")


def cyr(text: str) -> str:
    from ..textutil import to_cyrillic
    out = "".join(p if i % 2 else to_cyrillic(p) for i, p in enumerate(_KEEP_RE.split(text)))
    return out.replace("AQSh", "АҚШ")


def localized(lang: str) -> dict:
    base = "uz" if lang == "uz_cyrl" else (lang if lang in ("uz", "ru", "en") else "uz")
    conv = cyr if lang == "uz_cyrl" else (lambda s: s)

    month = {"uz": "1-oy", "ru": "1-й мес.", "en": "1st month"}[base]
    if lang == "uz_cyrl":
        month = "1-ой"

    def plan(p: dict) -> dict:
        return {**p, "price": p["price"].replace("1-oy", month)}

    def links(items: list[dict]) -> list[dict]:
        out = []
        for x in items:
            title = x["title"]
            if isinstance(title, dict):
                title = conv(title[base])
            out.append({"title": title, "url": x["url"]})
        return out

    return {
        "checked": CHECKED,
        "sip_host": ELEVEN_SIP,
        "plans": [plan(p) for p in PLANS],
        "key": {"links": links(KEY["links"]), "price": conv(KEY["price"][base]),
                "steps": [conv(s) for s in KEY["steps"][base]]},
        "options": [{"id": o["id"], "name": o["name"], "links": links(o["links"]), "best": conv(o["best"][base]),
                     "price": conv(o["price"][base]), "steps": [conv(s) for s in o["steps"][base]]}
                    for o in OPTIONS],
        "webhook": [conv(s) for s in WEBHOOK[base]],
        "legal": [conv(s) for s in LEGAL[base]],
    }
