# HR-Agent 2.0 — ALCANA uchun HR-rekruter yordamchisi

HR-Agent kerakli kadrlarni topadi, ular bilan Telegramda yozishadi (matn va ovoz), ballar bilan baholaydi, filtrlardan o‘tkazadi va eng saralarini barcha ma’lumotlari va fayllari bilan HR rahbariga tayyor ro‘yxat qilib topshiradi. HR rahbari hammasini panel orqali boshqaradi.

Agent hamma ishni o‘zi hal qilmaydi: kanalga e’lon qo‘yish va notanish odamga birinchi bo‘lib yozish faqat panelda tasdiqlangandan keyin bo‘ladi.

## O‘rnatish (Windows)

1. `HR-Agent-Setup-2.0.0.exe` ni ishga tushiring. Administrator huquqi kerak emas.
2. Birinchi ochilishda hisob yarating: ism, login, parol, kompaniya nomi, shablon **alcana**.
3. **Sozlamalar → AI (Gemini)**: Google AI Studio saytidan olingan API kalitni kiriting va «Saqlash va tekshirish»ni bosing. Panel kalitni Google'ning modellar ro'yxati orqali sinaydi va har bir tanlangan model kalitingizda bor-yo'qligini ko'rsatadi. Xato bo'lsa, sababi (noto'g'ri kalit, hudud, limit, proksi/SSL, internet) va Google'ning asl javobi chiqadi.
4. **Sozlamalar → Telegram akkaunt**: agent uchun alohida Telegram raqam oching, `my.telegram.org → API development tools` dan API ID va API Hash oling, raqamni kiriting, Telegram yuborgan kodni va (bo‘lsa) ikki bosqichli parolni kiriting.
5. **Sozlamalar → Kanallar**: e’lonlar qo‘yiladigan Telegram kanal/guruhlarni qo‘shing.

Ma’lumotlar `%LOCALAPPDATA%\HR-Agent` papkasida saqlanadi (baza, nomzod fayllari, loglar). Dasturni o‘chirganda ular o‘chmaydi.

Har bir foydalanuvchining o‘z agenti, o‘z Telegram akkaunti va o‘z bazasi bor. Yangi foydalanuvchini **Sozlamalar → Foydalanuvchilar** bo‘limida admin qo‘shadi.

## Ish tartibi

- **Bosh sahifa** — bugungi raqamlar, faol topshiriqlar va sizni kutayotgan ishlar.
- **Topshiriqlar** — lavozim, necha kishi, dedlayn va muhimlik. Agent shu reja bo‘yicha ishlaydi, panel nechta nomzod saralangani va qancha vaqt qolganini ko‘rsatadi. «Topshirish» saralangan ro‘yxatni Excel/Word ko‘rinishida beradi.
- **Nomzodlar** — bosqichlar bo‘yicha saralangan ro‘yxat: ball, xulosa, yozishma, ovozli xabarlar, rezyume va boshqa fayllar.
- **Tasdiqlar** — agent tayyorlagan e’lonlar va topilgan nomzodlarga birinchi xabarlar. Siz tasdiqlamaguningizcha hech narsa yuborilmaydi.
- **Vakansiyalar** — har bir lavozim uchun savollar, baholash mezonlari, testlar va o‘tish ballari. Agent kompaniya ma’lumoti, soha va hududga qarab yangi vakansiya taklif qiladi, siz tasdiqlaysiz.
- **Sozlamalar** — Gemini, ovoz, Telegram, kanallar, kompaniya, interfeys tili va tugmalar, foydalanuvchilar.

ALCANA shablonida 8 ta vakansiya tayyor: harf yasovchi, harf o‘rnatuvchi, pechatnik, grafik dizayner, sotuv menejeri, nazoratchi, buxgalter, rekruter.

## Klaviatura tugmalari

| Tugma | Vazifa |
|---|---|
| Probel | Buyruq qatori: «pechatnik uchun 2 kishi, 25-dekabrgacha», «bugun kimlar saralandi?» |
| 0 | Agentni pauza qilish / yoqish |
| 1 | Nomzodni saralash · topilgan nomzodni tasdiqlash |
| 2 | Suhbatga taklif qilish |
| 3 | Rad etish · o‘tkazib yuborish |
| J / K | Keyingi / oldingi nomzod |
| / | Qidiruv |
| ? | Tugmalar ro‘yxati |

Tugmalarni **Sozlamalar → Interfeys** bo‘limida o‘zgartirish mumkin.

## Tillar

Panel: o‘zbek (lotin), o‘zbek (kirill), rus, ingliz. Agent nomzod qaysi tilda yozsa, shu tilda javob beradi.

## Gemini modellari (standart)

| Vazifa | Model |
|---|---|
| Baholash, e’lon, tahlil | gemini-3.8-flash |
| Nomzod bilan yozishma | gemini-3.5-flash-lite |
| Ovozni matnga aylantirish | gemini-3.5-flash-lite |
| Ovozli javob | gemini-3.8-flash-tts (30 ta ovoz, Sozlamalarda tanlanadi) |

Modellarni Sozlamalarda almashtirish mumkin. Xarajat bosh sahifada ko‘rinadi.

## Setup.exe yig‘ish (Windows)

1. Zipni istalgan joyga oching. Google Drive yoki OneDrive papkasi ham bo‘ladi: fayl yig‘ishni o‘zi `%LOCALAPPDATA%\HR-Agent-build` papkasida qiladi.
2. `packaging` papkasidagi `build_windows.bat` ni ikki marta bosing.
3. Kuting: Python 3.12 va Inno Setup kompyuterda bo‘lmasa, fayl ularni winget orqali o‘zi o‘rnatadi. Birinchi marta 10–15 daqiqa oladi, internet kerak.
4. Tayyor bo‘lgach papka o‘zi ochiladi: `HR-Agent-Setup-2.0.0.exe`. Nusxasi loyihaning `dist` papkasiga ham qo‘yiladi.

Xato bo‘lsa oyna yopilmaydi: oxirgi qatorlarni nusxalab yuboring.

Agar winget bo‘lmasa: python.org’dan **Python 3.12** (3.13/3.14 emas) va jrsoftware.org’dan **Inno Setup 6** ni qo‘lda o‘rnatib, faylni qayta ishga tushiring.

GitHub’ga yuklasangiz, `.github/workflows/build-windows.yml` o‘rnatuvchini avtomatik yig‘adi (Actions → «Windows o‘rnatuvchi» → Run workflow).

Dasturchilar uchun: `python -m recruiter` — ish stoli oynasi, `python -m recruiter serve --port 8765` — faqat server (brauzerda ochiladi), `python -m pytest tests` — testlar.

## Tekshirilishi kerak

- ALCANA shablonidagi manzil, ish vaqti va maosh matnlari namunaviy. Sozlamalar → Kompaniya va Vakansiyalar bo‘limida to‘g‘rilang.
- Setup.exe Windows kompyuterda yig‘iladi va hali haqiqiy Windows’da sinalmagan (Linux’da xuddi shu sozlama bilan yig‘ilgan ilova ishladi).
- Haqiqiy Telegram akkaunt va Gemini kalit bilan jonli sinov o‘tkazilmagan.

## Litsenziyalar

- Panel shrifti: IBM Plex Sans, SIL Open Font License 1.1 (`recruiter/web/static/fonts/OFL.txt`).
