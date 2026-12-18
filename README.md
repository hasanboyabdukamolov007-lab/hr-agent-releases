# HR-Agent 3.0 — istalgan kompaniya uchun universal AI xodim

HR-Agent kompaniya nomidan mijozlar va nomzodlar bilan gaplashadi: kadr topadi va saralaydi (HR roli), savdo, kotib, qo‘llab-quvvatlash, nazoratchi va boshqa rollarda ishlaydi. Telegram, WhatsApp, Instagram, Messenger, YouTube izohlari, e-pochta, sayt chati va oddiy telefon qo‘ng‘irog‘i orqali yozishadi, natijani panelda bir joyga yig‘adi. Rahbar hammasini panel orqali boshqaradi.

Agent hamma ishni o‘zi hal qilmaydi: e’lon qo‘yish, notanish odamga birinchi bo‘lib yozish, CRM’ga yozish va chiquvchi qo‘ng‘iroq faqat panelda tasdiqlangandan keyin bo‘ladi.

## 3.0 da nima yangi

To‘liq ro‘yxat — [CHANGELOG.md](CHANGELOG.md). Qisqasi:

- **«Ustoz»** — birinchi kuni agentni 5 qadamda ishga tushiradi: kompaniya → rollar → AI kaliti → kanal → sinov xabari. Har qadam ma’lumot haqiqatan saqlangandagina ✓ bo‘ladi.
- **Kontaktlar** — bitta odamning barcha kanallardagi yozishmalari, rol suhbatlari va qo‘ng‘iroqlari bitta kartada (telefon raqami bo‘yicha birlashadi).
- **Istalgan AI provayder** — Gemini, OpenAI, Claude, DeepSeek, Mistral, xAI, Groq, OpenRouter yoki o‘z serveringiz; agent har ish uchun eng arzon mos modelni tanlaydi, xarajat chegarasi bor, kalitlar shifrlangan.
- **Cheksiz rollar**, **skillar** (API’siz shablon rejimi bilan), **videodan skill**, **plaginlar**, **MCP konnektorlar** (yozish rahbar tasdig‘i bilan).
- **Aloqa kanallari** va **haqiqiy telefon qo‘ng‘iroqlari** — har biriga qadamma-qadam yo‘riqnoma, rasmiy narx va manba havolasi.
- **«Qo‘llanma»** — 41 ta oddiy yo‘riqnoma 4 tilda, ovozli va video variant bilan.
- **Tarif va litsenziya** — tahrirlanadigan tariflar, oflayn imzoli litsenziya, Payme va Click to‘lov havolasi.

2.x dan yangilansa barcha ma’lumotlar (foydalanuvchilar, nomzodlar, yozishmalar, sozlamalar) saqlanadi; buni haqiqiy 2.6.5 ma’lumot papkasi ustidagi test tekshiradi.

## O‘rnatish (Windows)

1. `HR-Agent-Setup-3.0.0.exe` ni ishga tushiring. Administrator huquqi kerak emas.
2. Birinchi ochilishda hisob yarating: ism, login, parol, kompaniya nomi. Shablon ixtiyoriy: bo‘sh profil yoki tayyor namuna (masalan, poligrafiya uchun **reklama-poligrafiya**).
3. Bosh sahifada **«Ustoz bilan sozlash»** ni bosing — u keyingi qadamlarni birma-bir ochadi. Yoki qo‘lda: **Sozlamalar → AI**: tanlagan AI xizmatingizdan olingan API kalitni kiriting (Gemini uchun Google AI Studio) va «Saqlash va tekshirish»ni bosing. Panel kalitni Google'ning modellar ro'yxati orqali sinaydi va har bir tanlangan model kalitingizda bor-yo'qligini ko'rsatadi. Xato bo'lsa, sababi (noto'g'ri kalit, hudud, limit, proksi/SSL, internet) va Google'ning asl javobi chiqadi.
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

Namuna sifatida poligrafiya kompaniyasi shabloni (**reklama-poligrafiya**) bor, unda 8 ta vakansiya tayyor: harf yasovchi, harf o‘rnatuvchi, pechatnik, grafik dizayner, sotuv menejeri, nazoratchi, buxgalter, rekruter.

## Rahbar topshiriqlari (reja bilan)

Rahbar agentga topshiriqni oddiy so‘z bilan beradi: Telegramda (matn yoki ovozli xabar), panelda (**Topshiriqlar → Rahbar topshiriqlari**) yoki jonli qo‘ng‘iroqda. Masalan: «Ertaga kechgacha 2 ta pechatnik topib, eng yaxshi 5 tasini menga yubor».

1. Agent topshiriqni qanday tushunganini aytadi va bosqichma-bosqich reja tuzadi (12 qadamgacha). Biror narsa noaniq bo‘lsa, avval savol beradi.
2. Odamlarga yozadigan yoki qo‘ng‘iroq qiladigan qadamlar 🔒 bilan belgilanadi. Bunday reja siz tasdiqlamaguningizcha boshlanmaydi: Telegramda `/reja_ok`, panelda «Tasdiqlash va boshlash». Qolgan rejalar darhol boshlanadi.
3. Agent qadamlarni ish vaqtida birma-bir bajaradi, natijasini rejaga yozadi. Kutish kerak bo‘lsa (masalan, nomzodlar javob berishi), keyinroq qaytib tekshiradi. Xato bo‘lsa 3 martagacha qayta urinadi, keyin to‘xtab sizdan qaror so‘raydi.
4. Hammasi tugagach, yakuniy hisobotni Telegramda yuboradi.

Telegram buyruqlari: `/rejalar` — faol rejalar, `/reja 3` — 3-reja tafsiloti, `/reja_ok`, `/reja_bekor`, `/reja_pauza`, `/reja_davom`. Rejani o‘zgartirish uchun shunchaki javob yozing.

## Claude Desktop bilan ishlash (3.1.0)

Agent katta yozma yoki tahliliy ishni Claude'ga topshira oladi: u prompt yozadi, Claude Desktop bajaradi, javob sizga qaytadi.

1. Ulash (bir marta): o'rnatishda **«Claude Desktop'ga ulash (MCP)»** ni belgilang yoki Boshlash menyusidan **«Connect HR-Agent to Claude Desktop»** ni bosing. Keyin Claude Desktop'ni to'liq yoping (soat yonidagi belgi → Quit) va qayta oching.
2. Agentga yozing: «Pechatnik vakansiyasi uchun Claude'ga 10 ta intervyu savoli tayyorlat». Agent Claude uchun prompt yozib, navbatga qo'yadi.
3. Claude Desktop'da yozing: **«HR-Agent topshiriqlarini ol»**. Claude promptni oladi, bajaradi va javobni HR-Agent'ga qaytaradi.
4. Javob bir daqiqa ichida topshiriq berilgan joyga keladi (panel suhbati yoki Telegram). To'liq javobni so'rash: «Claude javobi #1».

Claude faqat agent yozgan promptlarni ko'radi; bazaga boshqa kirish yo'q. Promptga shaxsiy ma'lumot faqat ish uchun zarur bo'lsa qo'shiladi.

## Keraksiz chatlarni tozalash

**Sozlamalar → Hisobim → Chatlarni tozalash** (faqat admin). Tozalanadigan chatlar: bosqichi «rad etildi», «nomzod emas», «oʻzi voz kechdi» yoki «javob bermadi» boʻlgan va oxirgi xabardan beri belgilangan kun (standart 7) oʻtgan odamlar. Rahbar va qoʻngʻirogʻi rejalashtirilgan odamlar kirmaydi.

- Telegramdagi chat faqat agent akkauntida oʻchadi (odamda yozishma qoladi) va bazadagi yozishma tarixi oʻchadi.
- Nomzod kartasi, ball, xulosa va HR eslatmalari panelda qoladi.
- Hech narsa oʻzi oʻchmaydi: sozlama yoqilsa, agent kuniga bir marta roʻyxatni Telegramda yuboradi, `/tozalash` deb tasdiqlasangiz oʻchiradi. Panelda ham belgilab oʻchirish mumkin.

Rad etilgan nomzodlar: agent ularning qoʻngʻirogʻini koʻtarmaydi, ularga oʻzi yozmaydi, taklif yubormaydi va qoʻngʻiroq qilmaydi. Ular yozsa, matnli javob beradi.

## Saralash tartibi (2.4.0)

**Sozlamalar → Saralash**. Maqsad: AI (API) sarfini tejash va nomzodni bosqichma-bosqich filtrlash.

- **Avval matn.** Saralash bosqichida agent faqat yozishmada ishlaydi: ovozli xabar yubormaydi, qoʻngʻiroq taklif qilmaydi. Nomzod qoʻngʻiroq qilsa, standart boʻyicha saralashdan oʻtganlarnikini koʻtaradi, qolganlarga bir marta qisqa matn yozadi (AIʼsiz).
- **Anketa.** Vakansiya aniqlangach, agent yuklangan ishga qabul anketasini yuboradi va toʻldirib qaytarishni soʻraydi. Anketa faylini Sozlamalarda yuklang (repozitoriyda saqlanmaydi). Toʻldirilgan anketa faqat kompyuterdagi nomzod kartasida saqlanadi va AIʼga yuborilmaydi. Bunday shaxsiy maʼlumotlarni yigʻish va saqlash qonun boʻyicha kompaniya masʼuliyatida.
- **Onlayn testlar.** Keyin agent Mensa IQ Challenge va 16Personalities testlaridan oʻtib, natija skrinshotini yoki havolasini yuborishni soʻraydi va testlar nega kerakligini tushuntiradi. Testlar roʻyxati va havolalari tahrirlanadi.
- **Vakansiya filtri.** Har bir vakansiya uchun eng kam IQ va mos shaxsiyat turlari (masalan `ENTJ`, `xNTx`, `E`). Natija toʻgʻri kelmasa, baholashda nomzod rad etiladi. Natija yoʻq boʻlsa, «aniqlash kerak» deb yoziladi.
- **Mavzudan chetga chiqish.** Agent belgilangan marta muloyim uzr soʻrab mavzuga qaytaradi, keyin rad etilishi mumkinligini jiddiy ogohlantiradi va rahbarga xabar beradi. Rad etishni rahbar oʻzi qiladi.
- **Mos boʻlmaganlar.** Rad etilgan va nomzod boʻlmaganlarning xabarlari oʻqilmaydi, fayllari yuklanmaydi, javob berilmaydi. Chatlari tozalash roʻyxatiga tushadi va faqat tasdiq bilan oʻchadi.
- **Eslatma qoʻngʻirogʻi.** Mos nomzod belgilangan soat (standart 48) javob bermasa, agent bir marta qoʻngʻiroq qilib eslatadi. Jonli qoʻngʻiroqlar yoqilgan boʻlishi kerak.
- **Bosqichlar tartibi (2.4.6).** Standart: anketa → onlayn testlar → birlamchi savollar. «Birlamchi savollar → onlayn testlar → anketa» tanlansa, agent avval majburiy talablar va skrining savollarini soʻraydi, oʻtganlardan testlarni, keyin anketani soʻraydi.

### Sozlama paketi (2.4.6)

**Vakansiyalar → Paketdan yuklash** tayyor `.yaml` paketni (saralash tartibi, ish tartibi qoidalari, vakansiyalar, barcha vakansiyalar uchun IQ/shaxsiyat filtri, bilimlar bazasi) AIʼsiz oʻqiydi. Paket darhol saqlanmaydi: Vakansiyalar sahifasida taklif boʻlib chiqadi, «Tasdiqlash» bosilgach kuchga kiradi, avvalgi holat tarixda qoladi. Bor vakansiyada faqat paketda berilgan maydonlar oʻzgaradi, yangi vakansiya uchun kamida bitta baholash mezoni kerak. Format `recruiter/pack.py` boshida yozilgan. Anketa fayli paketdan oʻzgarmaydi, uni Sozlamalar → Saralashʼda yuklang.

### API tejash (2.4.7)

- **Kunlik chegara.** **Sozlamalar → AI → Kunlik AI chegarasi ($)**. Bugungi taxminiy xarajat shu summaga yetsa, AI (yozishma, ovoz, qoʻngʻiroqlar) ertagacha toʻxtaydi. Nomzodlarning xabarlari saqlanadi, chegara yangilangach (Toshkentda soat 05:00) javob beriladi. Boʻsh qoldirilsa, chegara yoʻq.
- **Nimaga sarflandi.** Bosh sahifadagi AI xarajati kartasida shu oy qaysi ishlarga qancha ketgani koʻrinadi.
- **Keraksiz takroriy soʻrovlar yoʻq.** Agent javob bermaslikni tanlagan xabar (masalan, «rahmat») har daqiqada qayta AIʼga yuborilmaydi, javob yetkazilmasa qayta urinish 30 daqiqada bir. Reja «kutish» qadami hech narsa oʻzgarmasa AIʼni chaqirmaydi (3 soatda bir baribir tekshiradi). Kanallardagi tanish muallif posti va boshqa guruhlarga tarqatilgan bir xil post qayta tahlil qilinmaydi.

### Tezlik, aniqlik va samaradorlik (2.5.0)

- **Tezroq baza.** Koʻp soʻraladigan ustunlarga indekslar qoʻshildi, fon vazifasi har daqiqada butun bazani emas, faqat kerakli nomzodlarni oʻqiydi (javobsiz xabar, eslatma vaqti kelgan, chala baholash).
- **Uzun suhbat arzonroq.** AIʼga suhbatning oxirgi 50 ta xabari yuboriladi, undan oldingi faktlar va test javoblari nomzod holatida baribir bor.
- **Fayl va ovoz qayta oʻqilmaydi.** Bir xil rezyume yoki ovozli xabar qayta kelsa, avvalgi natija olinadi (AI chaqirilmaydi).
- **Javob yoʻqolmaydi.** Tarmoq uzilsa xabar 3 martagacha qayta yuboriladi. Baribir ketmasa, tayyor javob saqlanadi va keyingi urinishda AIʼni qayta chaqirmay oʻsha yuboriladi.
- **Aniqroq baholash.** Nomzod soʻzidan dalil keltirilmagan yuqori ball «maʼlumot yoʻq» darajasida hisoblanadi va kartochkada «dalilsiz» deb belgilanadi. AI ishonchi past boʻlib saralangan nomzodda «HR koʻrib chiqsin» izohi chiqadi. Baholash izohlari endi kartochkada koʻrinadi.
- **Takroriy nomzod.** Telefon raqami bazadagi boshqa nomzodniki bilan bir xil boʻlsa, kartochkada «2×» belgisi va izoh chiqadi, rahbarga bir marta xabar boriladi.
- **Kontakt yuborsa telefon darhol yoziladi.** Nomzod Telegramʼda oʻz kontaktini yuborsa, raqam AIʼsiz, aniq saqlanadi.
- **AI javobidagi kichik xato tuzatiladi.** Gemini JSONʼni kod bloki ichida yoki izoh bilan qaytarsa, qayta (pullik) soʻrov yubormay tuzatib oʻqiladi.
- **Samaradorlik.** Bosh sahifada 30 kunlik voronka (kelgan → suhbatlashgan → baholangan → saralangan → ishga olingan), agent javobining oʻrtacha vaqti, baholashgacha vaqt va eng yaxshi manbalar. Kunlik hisobotga 7 kunlik qisqa xulosa qoʻshildi. AI ishlatilmaydi.
- **Nazorat va zaxira.** Fon vazifasi 10 daqiqadan koʻp ishlamasa, bosh sahifada ogohlantirish chiqadi. Baza har kuni `data/backups` papkasiga nusxalanadi, oxirgi 7 kunlik nusxa saqlanadi.

### Pauza haqiqatan to'xtatadi (2.6.5)

- «AI pauzada» holatida agent AI'ni umuman chaqirmaydi: nomzodlarga javob, eslatmalar, muddatlar, baholash, qo'ng'iroqlar, e'lon kanallari adminlari bilan yozishma, kanallarni kuzatish, ovozni matnga o'girish va ovozli javob to'xtaydi.
- Nomzodlarning xabarlari va fayllari saqlanadi, AI yoqilgach javob beriladi. Pauza vaqtida kelgan ovozli xabar keyin matnga o'girilmaydi: agent nomzoddan javobini yozib yuborishini so'raydi.
- AI'siz ishlaydigan buyruqlar (/holat, /saralangan, /excel, /suhbatlar, /kanallar, /yordam va paneldagi «Buyruqlar» tugmalari) ishlashda davom etadi. Erkin matn yoki ovozga agent pauzada ekanini aytadi.
- Panel chatida pauza haqida ogohlantirish va «AIni yoqish» tugmasi chiqadi; pauzada ovoz yozish o'chiriladi.

### Eslatmalar faqat bazadagi holatdan (2.6.4)

- Javob bermagan nomzodga yuboriladigan eslatma faqat bazada qayd etilgan holatdan quriladi. Anketa yuborilmagan boʻlsa, agent anketa haqida gapirmaydi. Test soʻralmagan boʻlsa testni, qoʻngʻiroq boʻlmagan boʻlsa qoʻngʻiroqni, nomzod hech narsa yubormagan boʻlsa «yuborgan edingiz» degan gapni tilga olmaydi.
- AI shunday toʻqima gap yozsa, eslatma oʻrniga tayyor shablon ketadi: vakansiya nomi va (boʻlsa) oxirgi yozma savol. API kaliti boʻlmasa ham shu shablon ishlatiladi.
- Eslatma anketa faylini yubormaydi va testlarni soʻralgan deb belgilamaydi.
- AI har bir xabarda nomzod bilan nima boʻlganini (anketa, testlar, qoʻngʻiroqlar, fayllar) bazadan koʻradi va boʻlmagan voqeani aytmaslik qoidasiga amal qiladi.

### Eʼlon havolasidagi kod (2.6.3)

- Eʼlondagi «Ariza» havolasi (`#P7` kabi kod bilan) har doim shu eʼlon vakansiyasini tanlaydi. Avval boshqa vakansiya boʻyicha yozgan odam yangi eʼlon orqali yozsa ham, suhbat yangi vakansiya boʻyicha boshlanadi (suhbat belgilangan yoki ishga olingan nomzod bundan mustasno).
- Vakansiya eʼlon kodidan aniq boʻlsa, AI uni oʻzicha boshqasiga almashtirmaydi. Faqat nomzodning oʻzi boshqa vakansiyani aytsa almashtiradi.
- Kod hech bir vakansiyaga mos kelmasa (eʼlon oʻchirilgan yoki vakansiya sozlamalarda yoʻq), agent taxmin qilmaydi: nomzoddan qaysi vakansiya qiziqtirishini soʻraydi, sizga esa bir marta ogohlantirish keladi.
- Eʼlon vakansiyasi toʻxtatilgan boʻlsa ham, agent uning tavsifini biladi.

### Eʼlon adminlari bilan yozishma (2.6.2)

- Agent yozgan kanal admini hech qachon nomzod deb qabul qilinmaydi, muzokara tugagan boʻlsa ham. Oldin xato nomzod boʻlib qolgan admin «Nomzod emas» bosqichiga oʻtadi.
- Admin ketma-ket bir nechta xabar yozsa (tariflar, karta, izoh), agent hammasini oʻqib bitta javob beradi. Bir xil javobni qayta yozmaydi.
- Toʻlov soʻrovida admin yuborgan karta raqami, karta egasi va chek (skrinshot) haqidagi izohi koʻrsatiladi. Rekvizit soʻrovdan keyin kelsa, HR menejeriga alohida yetkaziladi.
- Toʻlov soʻrovi HRʼda turganda agent adminga faqat bir marta «HR menejerimiz koʻrib chiqyapti» deb yozadi, keyin qarorgacha jim turadi. `/tolamaymiz` dan keyin adminga boshqa javob yozilmaydi. Agent adminga oʻzi eslatma yubormaydi.

### Buyruqlar bosilganda nusxalanadi (2.6.1)

Agent sizga yoki bosh HRʼga buyruq yozishni taklif qilganda (`/kanal_ok 1`, `/kanal_yoq 1`, `/suhbat 12 ertaga 15:00`, `/tasdiq` va h.k.), buyruq Telegramʼda monospace shriftda chiqadi: ustiga bossangiz nusxalanadi, keyin raqamini almashtirib yuborasiz. AI ishlatilmaydi.

### Halol saralash, muddatlar va oflayn suhbat (2.6.0)

Hammasi **Sozlamalar → Saralash** boʻlimida yoqiladi va tahrirlanadi («Halollik va muddatlar», «Oflayn suhbat va bosh HR»).

- **Halollik.** Anketa va testlarni soʻraganda agent nomzodga samimiy tushuntiradi: testlarni oʻzi, AI yoki tashqi yordamsiz yechishi, maʼlumotlar rost boʻlishi kerak, notoʻgʻri maʼlumot rad etishga sabab boʻladi. Shubhali belgilar AIʼsiz kuzatiladi: IQ testi juda tez (10 daqiqadan kam) yechilgan, natija isbotsiz (skrinshot yoki havolasiz) yuborilgan, juda yuqori IQ, AI uslubidagi uzun javob, juda tez yozilgan uzun matn. Kuchli shubhada agent nomzodni ayblamaydi, bir marta muloyim tasdiqlash soʻraydi (masalan, testni qayta yechish yoki qisqa savolga oʻz soʻzi bilan javob). Tasdiqlanmagan IQ natijasi IQ filtridan oʻtgan deb hisoblanmaydi.
- **Halol baholash.** Baholashda AI nomzod javoblari va natijalarning ishonchliligini «ishonchli / shubhali / halol emas» deb belgilaydi. «Shubhali» −5, «halol emas» −15 ball va bunday nomzod saralanganlarga kirmaydi (zaxirada qoladi). Kartochkada izoh koʻrinadi, HR yakuniy qarorni oʻzi chiqaradi.
- **Muddatlar.** Anketa va testlarni soʻraganda agent nomzod bilan aniq muddat kelishadi: odatda 6 soatdan oshmaydi, sababli holda 1–3 kun. Kech kirgan soʻrov uchun muddat ertasi kuni ertalabga suriladi. Vaqtida yuborgan nomzod «punktual» (+2 ball). Muddat oʻtib ketsa va nomzod oldindan ogohlantirmagan boʻlsa, bitta minus «vaʼdaga xilof» (−5 ball) va ish vaqtida nomzodga muloyim eslatma (AIʼsiz). Muddat oʻtmasdan sababini aytib yangi muddat soʻragan nomzod «ogohlantirgan» deb hisobga olinadi va minus olmaydi.
- **Bosh HRʼga xabar.** Saralangan nomzod kartochkasi (ball, intizom va halollik belgilari bilan) bosh HR menejeriga Telegramʼda yuboriladi. Kontakt kiritilmagan boʻlsa, xabar sizga keladi.
- **Suhbat vaqtini kelishish.** Bosh HR yoki siz agentga `/suhbat 12 ertaga 15:00` deb yozasiz (12 — nomzod raqami). Agent nomzodni taklif qiladi va vaqt toʻgʻri kelishini soʻraydi. Nomzod tasdiqlasa yoki boshqa vaqt soʻrasa, bosh HRʼga darhol xabar boriladi. `/suhbatlar` — yaqin suhbatlar roʻyxati.
- **Eslatmalar.** Suhbatdan 1 kun oldin nomzodga ham, bosh HRʼga ham eslatma yuboriladi (shablon matn, AI ishlatilmaydi). Suhbat 1 kundan kam vaqt qolganda belgilansa, 3 soat oldin eslatiladi. Tunda eslatma yuborilmaydi.
- **API tejaladi.** Muddat, eslatma va halollik belgilarining hammasi kodda hisoblanadi, har daqiqada AI chaqirilmaydi.

### Eʼlon kanallari va toʻlovlar (2.6.0)

**Sozlamalar → Kanallar → «Pullik eʼlon kanallari»** boʻlimida yoqiladi.

- **Faol kanallarni topish.** Ish vaqtida kuniga bir marta agent vakansiya nomlari (yoki siz yozgan soʻzlar) boʻyicha ochiq kanal va guruhlarni qidiradi, har birining aʼzolari, kuniga postlar soni va ish eʼlonlari ulushini hisoblaydi. Topilganlar roʻyxati sizga Telegramʼda va panelda koʻrinadi.
- **Adminga faqat ruxsat bilan.** `/kanal_ok 5` (yoki paneldagi «Adminga yozish») — agent shu kanal adminiga muloyim yozib, vakansiya eʼloni narxi va shartlarini soʻraydi. `/kanal_yoq 5` — kerak emas. Kuniga nechta adminga yozish sozlanadi (standart 5, oraliq 10 daqiqa).
- **Toʻlov HR menejerda.** Admin narx aytsa, agent bosh HR menejeriga (kiritilmagan boʻlsa sizga) toʻlov nima uchunligini (qaysi kanal, qaysi vakansiya, kanal statistikasi, adminning soʻzi) yozib, toʻlab berishni iltimos qiladi. Agent oʻzi hech qachon toʻlamaydi, karta raqamini soʻramaydi va bermaydi. Toʻlangach HR `/tolandi 5` yozadi: agent adminga eʼlon matnini ariza havolasi bilan yuboradi. `/tolamaymiz 5` — adminga muloyim rad javobi.
- **Samaradorlik va tavsiya.** Har bir eʼlondagi havola orqali kelgan nomzodlar hisoblanadi: nechta nomzod, nechta saralangan, bitta saralangan nomzod necha pulga tushdi. Har dushanba rahbarga eng samarali va natija bermagan kanallar boʻyicha tavsiya keladi (AIʼsiz). `/reklama` — hozirgi hisobot, `/kanallar` — roʻyxat.
- **Telegram cheklovlari.** Faqat ochiq (username bor) kanal va guruhlar topiladi, yopiq guruhlar qidiruvda chiqmaydi. Admin kontakti kanal tavsifidagi @username yoki guruhning koʻrinadigan adminlaridan olinadi, topilmasa sizga aytiladi. Notanish odamlarga koʻp yozish Telegram cheklovini keltirib chiqaradi, shuning uchun kunlik chegara bor va cheklov kelsa agent 24 soat toʻxtaydi.
- **API.** AI faqat admin javobini tushunish uchun (tez model, bitta kanalga 8 tagacha javob) va eʼlon matni boʻlmasa uni yozish uchun ishlatiladi.

## 24/7 ishlash

### 1-variant: o‘z kompyuteringizda (Windows)

- Oyna yopilsa agent to‘xtamaydi: soat yonida HR-Agent belgisi qoladi. Belgini bosish — panel ochiladi, menyudagi «Chiqish» — agent to‘liq to‘xtaydi.
- **Sozlamalar → Hisobim → 24/7 ishlash** (faqat admin):
  - «Windows bilan birga fonda ishga tushsin» — kompyuter yoqilib, Windowsga kirganingizda agent oynasiz ishga tushadi.
  - «Ilova ishlaganda kompyuter uyquga ketmasin» — ekran o‘chadi, lekin tizim uxlamaydi.
- Noutbukda: Windows sozlamalari → Quvvat → «Qopqoq yopilganda: hech narsa qilma» (zaryadga ulangan holatda).
- Server qismi kutilmaganda to‘xtasa, o‘zi qayta ishga tushadi. Telegram aloqasi uzilsa, agent 1–30 daqiqa oralig‘ida o‘zi qayta ulanadi.
- Yangilanish o‘rnatilgach, ilova oynasiz qaytadi va ishlashda davom etadi.

Kompyuter o‘chsa, internet uzilsa yoki Windows qayta ishga tushib, hech kim tizimga kirmasa, agent ishlamaydi.

### 2-variant: serverda (VPS, Linux)

Agent doim yoqiq turadigan serverda `serve` rejimida ishlaydi, panel brauzerda ochiladi.

```
sudo useradd -m hragent
sudo -u hragent git clone https://github.com/hasanboyabdukamolov007-lab/hr-agent-releases.git /home/hragent/app
cd /home/hragent/app && sudo -u hragent python3 -m venv .venv && sudo -u hragent .venv/bin/pip install -r requirements.txt
sudo cp packaging/linux/hr-agent.service /etc/systemd/system/
sudo systemctl enable --now hr-agent
```

Panel faqat serverning o‘zida (127.0.0.1:8765) ochiladi. Kompyuteringizdan kirish uchun SSH tunnel: `ssh -L 8765:127.0.0.1:8765 hragent@SERVER`, keyin brauzerda `http://127.0.0.1:8765`. Panelni internetga ochmoqchi bo‘lsangiz, HTTPS beruvchi reverse proxy (masalan, Caddy) orqali oching; `--host 0.0.0.0` ni shifrlashsiz ishlatmang.

Ma’lumotlar `/home/hragent/.local/share/hr-agent` (yoki `HR_AGENT_DATA` muhit o‘zgaruvchisi) papkasida. Kompyuterdagi bazani ko‘chirish uchun shu papkani nusxalang.

Yangilash: `cd /home/hragent/app && sudo -u hragent git pull && sudo -u hragent .venv/bin/pip install -r requirements.txt && sudo systemctl restart hr-agent`.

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
4. Tayyor bo‘lgach papka o‘zi ochiladi: `HR-Agent-Setup-X.Y.Z.exe` (versiya `recruiter/__init__.py` dan). Nusxasi loyihaning `dist` papkasiga ham qo‘yiladi.

Xato bo‘lsa oyna yopilmaydi: oxirgi qatorlarni nusxalab yuboring.

Agar winget bo‘lmasa: python.org’dan **Python 3.12** (3.13/3.14 emas) va jrsoftware.org’dan **Inno Setup 6** ni qo‘lda o‘rnatib, faylni qayta ishga tushiring.

GitHub’ga yuklasangiz, `.github/workflows/build-windows.yml` o‘rnatuvchini avtomatik yig‘adi (Actions → «Windows o‘rnatuvchi» → Run workflow).

**Reliz chiqarish (buyruqsiz):** `recruiter/__init__.py` dagi versiyani oshiring va main’ga qo‘shing. Keyin GitHub’da Actions → «Windows o‘rnatuvchi» → **Run workflow** → tarmoq `main`, «Reliz chiqarish» belgisini qo‘ying → **Run workflow**. Testlar o‘tsa, o‘rnatuvchi yig‘iladi va `vX.Y.Z` reliz (exe va sha256) chiqadi; o‘rnatilgan ilovalar uni o‘zi yuklab oladi. Bu versiya avval chiqarilgan bo‘lsa, ish to‘xtaydi va hech narsa o‘zgarmaydi.

Dasturchilar uchun: `python -m recruiter` — ish stoli oynasi (`--background` — oynasiz, faqat belgi), `python -m recruiter serve --port 8765` — faqat server (brauzerda ochiladi), `python -m pytest tests` — testlar.

## Tekshirilishi kerak

- Namunaviy shablondagi manzil, ish vaqti va maosh matnlari namunaviy. Sozlamalar → Kompaniya va Vakansiyalar bo‘limida to‘g‘rilang.
- Setup.exe Windows kompyuterda yig‘iladi va hali haqiqiy Windows’da sinalmagan (Linux’da xuddi shu sozlama bilan yig‘ilgan ilova ishladi).
- Haqiqiy Telegram akkaunt va Gemini kalit bilan jonli sinov o‘tkazilmagan.
- 3.0 ning yangi qismlari (boshqa AI provayderlar, WhatsApp/Instagram/Messenger/YouTube/e-pochta, Twilio/SIP qo‘ng‘iroqlari, ElevenLabs ovozi, MCP konnektorlar, Payme/Click to‘lovi) haqiqiy akkauntlar bilan sinalmagan — faqat avtomatik testlar va rasmiy hujjatlar bo‘yicha.
- Maxfiylik siyosati va foydalanuvchi bilan kelishuv matnini yurist bilan tasdiqlash — kompaniyaning qadami.

## Litsenziyalar

- Panel shrifti: IBM Plex Sans, SIL Open Font License 1.1 (`recruiter/web/static/fonts/OFL.txt`).
