# O'zgarishlar tarixi

Har bir versiya GitHub'da alohida PR bo'lib qo'shilgan. To'liq tafsilot — `docs/PLAN-3.0.md` va PR tavsiflarida.

## 3.13.0 — Agent tezroq va tabiiyroq gapiradi (ElevenLabs'siz ham)

- Sozlamalar → Ovoz → «Gapirish tezligi»: Sekin / Odatiy / Tez (standart — Tez). Ovozli javoblar, paneldagi jonli suhbat va Telegram qo'ng'iroqlariga ta'sir qiladi. Namunani tanlangan tezlikda tinglab ko'rish mumkin.
- Gemini ovozida tezlik parametri yo'q, shuning uchun tayyor ovoz dasturning o'zida tezlatiladi (Tez — 1.15×, Sekin — 0.9×). Ovoz tembri o'zgarmaydi. Ovozli javoblardagi uzun jimliklar ham qisqartiriladi.
- ElevenLabs ovozida tezlikni ElevenLabs'ning o'zi qiladi (voice_settings.speed).
- Telegram qo'ng'irog'i: javobdan oldingi pauzaning standarti 1000 → 700 ms (saqlangan 1000 bir marta 700 ga o'tadi, o'zingiz tanlagan boshqa qiymat o'zgarmaydi). Ulangandan keyin agent 1.2 s kutib salomlashadi (avval 2 s). Qo'ng'iroq ko'rsatmasidagi yozishma 40 xabardan 16 xabar va 3000 belgigacha qisqartirildi. ElevenLabs ovozida har javobning birinchi gapi tezroq boshlanadi (avval faqat qo'ng'iroqning eng birinchi javobida).
- «Sekin» tanlansa, qo'ng'iroqdagi «tez gapir» ko'rsatmasi bekor qilinadi.

## 3.12.1 — Telegram qo'ng'irog'ida ElevenLabs ovozi o'z-o'zidan

- 3.11.0 da qo'ng'iroq ovozi alohida tanlanmaguncha Gemini ovozida qolardi, «Barcha ovozli javoblar ElevenLabs ovozida» yoqilgan bo'lsa ham. Endi «Qo'ng'iroqdagi ovoz»ning standarti «Avtomatik»: kalit bor va shu tugma yoqilgan bo'lsa, qo'ng'iroqlar ham ElevenLabs ovozida bo'ladi. «Gemini Live ovozi» yoki «ElevenLabs ovozi»ni aniq tanlash ham mumkin.
- Panel hozir qo'ng'iroqlar qaysi ovozda bo'lishini yozadi. Oxirgi qo'ng'iroqda ElevenLabs ishlamagan bo'lsa, sababi va vaqti ko'rinadi.

## 3.12.0 — Ovozda nomlarni to'g'ri aytish

- Sozlamalar → Ovoz → «Talaffuz»: har agent uchun «yozilishi → aytilishi» ro'yxati (masalan Rocket → Roket). Faqat ovozga ta'sir qiladi: Gemini ovozi, ElevenLabs ovozi, jonli Telegram qo'ng'iroqlari va telefon agenti. Yozma xabarlar o'zgarmaydi.
- Yangi agentda ro'yxat bo'sh; kompaniya, agent yoki panel nomida noto'g'ri o'qilishi mumkin bo'lgan so'z bo'lsa (c, w, x, qu), panel bir bosishda qo'shiladigan taklif ko'rsatadi.
- Gemini ovozi o'zbekcha va ruscha matnda til ko'rsatmasini oladi; model uni qabul qilmasa, ko'rsatmasiz o'qiydi.

## 3.11.0 — Telegram qo'ng'iroqlarida ElevenLabs ovozi

- Sozlamalar → Ovoz → Jonli qo'ng'iroqlar'da «Qo'ng'iroqdagi ovoz» tanlovi: «Gemini Live ovozi» (standart, avvalgidek) yoki «ElevenLabs ovozi».
- ElevenLabs ovozida Gemini Live avvalgidek tinglaydi, tushunadi va buyruqlarni bajaradi; javob matni gap-gap bo'lib ElevenLabs'ga oqim bilan yuboriladi va «Qo'ng'iroqlar» sahifasida tanlangan ovozda eshittiriladi.
- Suhbatdosh gapni bo'lsa, aytilmagan gaplar tashlanadi; aks-sadoga qarshi himoya, pauza, vaqt chegarasi va suhbat yozuvi avvalgidek ishlaydi.
- ElevenLabs qo'ng'iroq paytida ishlamay qolsa, agent Gemini ovozida davom etadi va rahbarga sababi bilan xabar boradi. Kalit kiritilmagan bo'lsa, qo'ng'iroqlar Gemini ovozida bo'ladi.
- Panelda ogohlantirish: har javobdan oldin 1–2 soniya ko'proq kutish va ElevenLabs kreditlari sarfi.

## 3.10.1 — ElevenLabs ruxsatlari aniq ko'rsatiladi

- ElevenLabs kalitida biror ruxsat yoqilmagan bo'lsa, panel endi «kalit noto'g'ri» demaydi, qaysi ruxsat yetishmasligini aytadi (masalan «Voices — Read») va uni qayerda yoqishni yozadi.
- «Tekshirish va saqlash» kalitni saqlaydi va Text to Speech, Voices — Read, ElevenAgents — Write, User — Read, Models ruxsatlarini tekshiradi; yoqilmaganlari ro'yxat bo'lib ko'rinadi. Tekshiruv hech narsa yaratmaydi va kredit sarflamaydi.
- Kompyuter yangi yoqilganda telefon qo'ng'iroqlari birinchi daqiqalarda o'qilmay qolardi, tuzatildi.

## 3.10.0 — Universal agent paneli: har agent alohida

- Agentlar endi bitta kompaniyaga bog'lanmaydi. Yangi agent o'z bo'sh profili bilan boshlanadi: «Kim nomidan ishlaydi»
  maydoniga nom yoziladi, qolgani Sozlamalar → Kompaniya bo'limida. Asosiy agentning vakansiyalari, bilimlari, panel nomi va
  logosi ko'chmaydi (xohlasangiz «nusxa olish» belgisi bor). Til, vaqt mintaqasi, ish vaqti va ovoz olinadi.
- Har agentning paneli o'z roliga mos: HR roli yoqilmagan agentda Nomzodlar, Vakansiyalar, Topshiriqlar, Saralash va
  Kanallar ko'rinmaydi; Tabriklar bo'limi faqat tabrik rollarida. Rol yoqilsa yoki o'chirilsa menyu darhol yangilanadi.
- Tabrikchi kompaniya, xizmatlar, banklar yoki boshqa tashkilotlar haqida gapirmaydi: unga kompaniya faktlari va bilimlar
  bazasi berilmaydi, tabrik matni va rahbar bilan suhbatda reklama taqiqlangan.
- Namuna profillar umumiy qilindi: «Namuna Reklama» (reklama-poligrafiya) va «Namuna Sovg'alar» (korporativ-sovgalar).
  Kodda aniq kompaniya nomi qolmadi; eski shablon nomlari ham ishlayveradi.
- Bir kompyuterda bir nechta alohida agent dasturi: agent arxividagi o'rnatuvchi (yonida .hragent paketi bilan) yoki
  `/INSTANCE=<kod>` bilan o'rnatilgan nusxa o'z papkasi, ma'lumotlari (%LOCALAPPDATA%\HR-Agent-<kod>), porti, belgisi,
  «Windows bilan birga» yozuvi va yangilanishiga ega. Yangilanishda faqat o'z nusxasi yopiladi. Oddiy o'rnatish avvalgidek.

## 3.9.2 — Prompt tugmasi kompyuterdagi AI ilovasini ochadi

- «Claude'da ochish» va «ChatGPT'da ochish» endi avval kompyuterga o'rnatilgan ilovani ochadi, prompt yozish maydonida turadi:
  - Claude Desktop — rasmiy `claude://claude.ai/new?q=...` havolasi (Anthropic yordam maqolasi «Open Claude Desktop with a link»: Windows, macOS, Linux; matn ~14 000 belgigacha; o'zi yubormaydi).
  - ChatGPT ilovasi — rasmiy `codex://threads/new?prompt=...` havolasi (OpenAI: ChatGPT desktop app → Commands; maydonni to'ldiradi, yubormaydi).
- Gemini Windows ilovasiga havola orqali matn berib bo'lmaydi: matn nusxalanadi, oynada «Alt+Space → Ctrl+V → Enter» va «Brauzerda ochish» tugmasi chiqadi.
- Ilova topilmasa — brauzerda ochiladi va bu ochiq aytiladi («ilova topilmadi, brauzer oynasiga qarang»).
- Har safar aniq oyna chiqadi: nima ochildi va qaysi tugmani bosish kerak (tekshiring → Enter, yoki Ctrl+V → Enter).
- Panel shu kompyuterda ochilgan bo'lsa, ilovani dastur o'zi ochadi; internet (tunnel) orqali kirilganda dastur hech narsa ochmaydi, oynada «ilovada ochish» va «brauzerda ochish» havolalari bo'ladi.
- Hech narsa o'zi yuborilmaydi: Enter/«Yuborish»ni foydalanuvchi bosadi.

## 3.9.1 — Dizayner maketni mijozga o'zi yuboradi

- Dizayner agent maket tayyorlagach, «Tasdiqlash» da ruxsat bersangiz, panelda «Maketni mijozga yuborish» oynasi ochiladi:
  maket rasmi katta ko'rinadi, kimga ketishi (mijoz ismi va kanali) yoziladi, fayl bilan ketadigan matnni o'zgartirish mumkin.
- «Mijozga yuborish» ni bosganingizda fayl (PNG, JPG yoki PDF) agentning o'z Telegrami yoki kanalidan maket so'ralgan
  suhbatga ketadi. Siz bosmaguningizcha hech narsa yuborilmaydi; agentning o'zi fayl yubora olmaydi.
- Yuborilgan maket belgilanadi, tasodifan ikki marta ketmaydi; kerak bo'lsa «Qayta yuborish» bor. Keyinroq «Konnektorlar» →
  tarixdan ham yuborish mumkin.
- Yuborilgach agent buni biladi va mijoz fikrini kutadi; mijoz o'zgartirish so'rasa, yangi variant tayyorlaydi.

## 3.9.0 — Tabrikchi agent, telefon orqali tabrik va tezroq javob

- Yangi «Tabrikchi» roli: siz qo'shgan kontaktlarni O'zbekiston bayramlari (Navro'z, 8-mart, hayitlar, Yangi yil va boshqalar) va tug'ilgan kunlarida o'z Telegrami orqali tabriklaydi, javob bersa odamdek iliq suhbatlashadi. Har kontakt uchun til, ohang va munosabat; AI kaliti bo'lmasa tayyor shablonlar ishlatiladi.
- Panelda «Tabriklar» sahifasi: navbat (tasdiqlash/tahrirlash), kontaktlar (ro'yxatdan import), bayramlar taqvimi va sozlamalar. Standart rejim — har tabrik siz tasdiqlagandan keyin ketadi.
- Telegram bot orqali tabrik buyurtmasi: mijoz kimni, qaysi raqamga, qaysi munosabat bilan va qachon tabriklashni yozadi, agent 3 ta variant beradi, mijoz tanlaydi. Belgilangan vaqtda agent o'sha raqamga qo'ng'iroq qilib (ElevenLabs) tabrikni o'qib beradi. Buyurtmalar «Tabriklar → Buyurtmalar»da tasdiqlanadi; qo'ng'iroq oynasi, kunlik va mijoz bo'yicha cheklovlar bor, «qo'ng'iroq qilmang» ro'yxati doim hurmat qilinadi.
- Tezroq javob: rollar suhbatida tezkor model, suhbat va administrator uchun kam o'ylash, javobdan oldingi kutish (4 s gacha) va «yozmoqda» vaqti (4 s gacha) qisqartirildi.

## 3.8.3 — Berilgan agentda rol o'zgarmaydi

- Berilgan (topshirilgan) dasturda agentning roli paketdagidek qoladi: agent oynasida rol faqat ko'rinadi, tanlab bo'lmaydi.
- «Rollar» sahifasi menyudan olib tashlandi; server ham rol qo'shish, tahrirlash, yoqish, o'chirish va yo'naltirishni rad etadi.
- Ism, kayfiyat va ko'rinishni o'zgartirish avvalgidek ishlaydi.

## 3.8.2 — Jonli suhbatda tugma bilan gapirish

- Jonli suhbatda «Tugma bilan» rejimi: tugma (standart 0) bosib turilganda agent tinglaydi, qo'yib yuborilganda tinglash o'chadi va agent o'ylab javob beradi.
- Javobdan keyin tinglash o'z-o'zidan yoqilmaydi. Mikrofon tugmasini sichqoncha bilan bosib turish ham mumkin.
- Tugmani jonli suhbat oynasida o'zgartirish mumkin; tanlangan rejim eslab qolinadi.

## 3.8.1 — Panel nomi va logo

- Sozlamalar → Interfeys: panel nomini o'zgartirish va kompaniya logosini (PNG, JPG, WEBP) yuklash.
- Nom va logo yon panelda, oyna sarlavhasida, brauzer belgisida va kirish oynasida ko'rinadi.
- Har bir kompaniya (ish maydoni) o'z nomi va logosini saqlaydi.

## 3.8.0 — Qora oynalar yo'q, berilgan dasturlardan hisobot

- Qora oynalar yo'q: ovozni o'girish (ffmpeg), ochiq manzil (cloudflared) va boshqa yordamchi dasturlar endi
  Windows'da oynasiz ishga tushadi. Ilgari agent ishlayotganda qora oyna bir lahzaga ochilib yopilardi.
- «Foydalanuvchilar» (Agentlar oynasi): kimga dastur berganingiz ro'yxati (agent, kompaniya, sana, kalit/ma'lumot).
- Hisobot boti: o'z Telegram botingizni ulaysiz; shundan keyin yig'ilgan arxivdan o'rnatilgan har bir dastur sizga
  bitta xabar yuboradi va uni har 6 soatda yangilaydi (kompaniya, agent, versiya, oxirgi faollik, nomzodlar soni,
  litsenziya). Nomzodlarning ismi, telefoni va yozishmalari yuborilmaydi; bu haqda arxivdagi yo'riqnomada yozilgan.
- Onlayn anketa: «Har bir dasturni qanchalik bilasiz (foizda)?» savolida dasturlar ro'yxati o'rniga
  «[object HTMLDivElement]» yozuvi chiqardi. Endi har bir dastur o'z surgichi bilan ko'rinadi.

## 3.7.1 — Dastur oynasida yuklab olish ishlaydi

- **Yuklab olish tuzatildi**: dastur oynasida yuklab olish havolalari (agent arxivi, nomzod anketasining Word fayli, skill natijasi, eksportlar) bosilganda hech narsa bo'lmasdi: oyna yuklab olishni jimgina bekor qilardi. Endi Windows «Saqlash» oynasi chiqadi va faylni qayerga saqlashni tanlaysiz.
- **Anketani oldindan ko'rish tuzatildi**: Sozlamalar → Saralash → Anketa'dagi «Oldindan ko'rish» sahifani tashqi brauzerda ochardi va u yerda panelga kirilmagani uchun «auth» xatosi chiqardi. Endi sahifa dastur ichida, alohida oynada ochiladi.
- **«Papkada ko'rsatish»**: agent arxivi tayyor bo'lgach, uning yonidagi tugma arxiv turgan papkani ochadi va faylni belgilab ko'rsatadi. Uni flesh yoki Telegram'ga sudrab o'tkazish mumkin.

## 3.7.0 — Agentni alohida dastur qilib topshirish

- **«Alohida dastur qilish»**: «Jamoa» menyusida har bir agent yonida yuklab olish belgisi. U agentni boshqa kompyuterga topshirish uchun bitta arxiv yig'adi: HR-Agent o'rnatuvchisi, agent paketi (.hragent) va o'zbek va rus tilidagi yo'riqnoma. Arxivni flesh yoki Telegram orqali berasiz.
- **Faqat shu agentning paneli**: yangi kompyuterda arxiv ochilib o'rnatuvchi ishga tushirilsa, dastur shu agent bilan ochiladi. Oyna va belgi agent nomida. Rahbar faqat ism, login va parol kiritadi. Panelda faqat shu agent bo'ladi: yangi agent yaratib ham, boshqa agentlarni ko'rib ham, qayta eksport qilib ham bo'lmaydi. Yangi versiyalar odatdagidek o'zi o'rnatiladi.
- **Nima ko'chadi**: agent sozlamalari, rollar, vakansiyalar, skillar, shaxsiyati va 3D ko'rinishi. Belgilasangiz, nomzodlar bazasi, yozishmalar va fayllar ham. Belgilasangiz, AI va kanal kalitlari ham (umumiy sozlamadagi AI kaliti ham qo'shiladi; yangi kompyuterda qayta shifrlanadi). Telegram akkaunti xavfsizlik uchun hech qachon ko'chmaydi: yangi kompyuterda qayta ulanadi.
- **Topshirishdan oldin tekshiruv**: oyna «Ustoz»ning bajarilmagan qadamlarini va yangi kompyuterda qayta qilinadigan ishlarni (Telegram'ni ulash, vakansiyalar, onlayn anketa uchun ochiq manzil) ko'rsatadi.
- **Qo'lda ochish**: o'rnatuvchi paketni topmasa (masalan, arxiv ochilmasdan o'rnatilgan bo'lsa), ro'yxatdan o'tish oynasidagi «Agent paketini ochish» tugmasi bilan paketni tanlash mumkin. Paket faqat hali hisob ochilmagan dasturda ochiladi, mavjud ma'lumotlar ustiga yozilmaydi. Buzuq yoki yangiroq versiyadagi paket qabul qilinmaydi.

## 3.6.0 — Onlayn anketa: nomzod savollarga sahifada javob beradi

- **Anketa endi havola**: anketa bosqichida agent nomzodga shaxsiy havola beradi (havolani tizim o'zi qo'shadi, AI to'qimaydi). Nomzod telefonida savollarga birma-bir javob beradi: Word yoki qog'oz kerak emas. Savollar sizning ishga olish anketangiz asosida: lavozim, shaxsiy ma'lumot, ma'lumoti, ish joylari, xizmat safarlari, oilasi, qo'shimcha ma'lumot, tillar, kompyuter dasturlari, kompaniya haqida, maosh va ish sharoitlari.
- **Nomzod uchun qulay**: o'zbek (lotin va kirill) va rus tilida; javoblar avtomatik saqlanadi, nomzod keyin davom ettira oladi; jadvallar (ish joylari, oila) qator qo'shib to'ldiriladi; tillar va dasturlar darajasi tugmalar bilan. Oxirida barcha javoblar ko'rsatiladi, nomzod ma'lumotlar to'g'riligini va roziligini o'zi belgilaydi, ism-familiyasini yozadi va «Anketani yuborish»ni bosadi.
- **Tizim anketani o'zi tuzadi**: yuborilgach nomzod kartasida tayyor Word hujjat (sizning anketa tartibida, imzo va «idora to'ldiradi» qismi bilan) paydo bo'ladi, sizga Telegram'da xabar va hujjat boradi, agent nomzodga rahmat aytib keyingi bosqichga o'tadi.
- **Halol baholash (AI'siz)**: 100 ballik baho — to'liqligi, ish tajribasi, maosh vakansiyaga mosligi, tayyorlik (qo'shimcha ish, jamoa), tillar va dasturlar (vakansiyada so'ralganlari alohida), halollik belgilari (uzun javoblarga nusxa qo'yish, juda tez to'ldirish, ko'p boshqa oynaga o'tish, sanalardagi nomuvofiqlik). Millati, oilasi, sog'lig'i, sudlanganligi kabi javoblar bahoga kirmaydi, AI'ga yuborilmaydi va faqat HR uchun hujjatda saqlanadi.
- **Panelda**: nomzod kartasida «Anketa» oynasi — holati (yuborilgan, ochilgan, to'ldirilmoqda, yuborilgan), baho va izohlar, javoblar, Word hujjat va havolani nusxalash. Sozlamalar → Saralash → Anketa: usul (onlayn yoki fayl), keraksiz bo'limlarni o'chirish va nomzod ko'radigan sahifani oldindan ko'rish.
- Havola ishlashi uchun ochiq manzil (Sozlamalar → Kanallar → Ochiq manzil) yoqilgan bo'lishi kerak; doimiy havola uchun nomli tunnel tavsiya etiladi. Ochiq manzil o'chiq bo'lsa yoki ovozli kanalda eski usul (fayl yuborish) ishlaydi.

## 3.5.1 — Jonli suhbatda probel panelda ovoz yozmaydi

- **Ikki joyda javob berish tuzatildi**: jonli ovozli suhbat ochiq turganda probel (ovoz tugmasi) panel suhbatida ham ovoz yozishni boshlab, agent bir vaqtda ikki joyda javob berardi. Endi jonli suhbat paytida panel tugmalari ishlamaydi, panel ovozi yozilmaydi.
- Jonli suhbatda ovoz tugmasi mikrofonni o'chiradi yoki yoqadi va «Tugatish» tugmasini tasodifan bosib yubormaydi. Bu oynaning pastida yozib qo'yilgan.

## 3.5.0 — Sozlanadigan 3D agentlar, AI kalitini o'chirish tuzatildi

- **Odamga o'xshagan avatar o'rniga 3D agent**: har bir agent endi haqiqiy 3D personaj (WebGL, internetsiz ishlaydi). 8 ta model — Yadro, Robot, Kapsula, Kristall, Jele, Mushuk-bot, Gologramma, Sayyora — va 7 ta uslub: yaltiroq, mat, metall, shisha, multfilm, neon, loy.
- **Ko'rinish muharriri**: agent oynasida «3D ko'rinish» bo'limi. 12 ta tayyor ko'rinish; model va uslub kichik rasmlar bilan tanlanadi; 12 ta rang to'plami yoki o'z ranglaringiz (tana, urg'u, nur); ko'z (6 xil), og'iz (4 xil) va ko'z kattaligi; 3 tagacha bezak (antenna, quloqchin, halqa, shlyapa, ko'zoynak, toj); kattaligi, yumaloqligi, nur kuchi, harakatchanligi, tezligi va orqa fon (shaffof, yorug'lik, to'r, yulduzlar). O'zgarish darhol jonli ko'rinishda chiqadi: sichqoncha bilan aylantirasiz, «Gapirib ko'rish», «Tasodifiy», «Asliga qaytarish».
- **O'z modelingiz**: mavjud agentga .glb fayl (25 MB gacha, masalan Blender'dan) yuklash mumkin. Faylda jawOpen va eyeBlink morflari bo'lsa, gapirganda og'zi ochiladi va ko'zini pirpiratadi; animatsiyasi bo'lsa o'ynaydi. Fayl agent papkasida saqlanadi, noto'g'ri fayl qabul qilinmaydi.
- **Jonli suhbatda**: agent tinglaganda, o'ylaganda va gapirganda turlicha harakat qiladi, og'zi ovoz balandligiga qarab ochiladi, kayfiyati ko'z va rangda ko'rinadi (quvnoq — kulib turadi, jahldor — qizg'ish, g'amgin — ko'kish). Jamoa kartochkalari va agent tanlagichida ham agentning 3D ko'rinishi. Kompyuterda WebGL o'chiq bo'lsa — bosh harflari yozilgan rangli belgi.
- **AI kalitini o'chirish**: «Kalitni o'chirish» bosilganda panel «o'chirildi» der edi, lekin kalit umumiy sozlamada yoki kompyuterdagi muhit o'zgaruvchisida (masalan, ANTHROPIC_API_KEY) bo'lsa, qolib ketardi. Endi o'chirilgan kalit bu agentda umuman ishlatilmaydi; yangi kalit kiritilsa yana ishlaydi. Kalit qayerdan olinayotgani yonida yoziladi.
- three.js r187 (MIT litsenziyasi) ilova ichida keladi; tashqi saytga murojaat yo'q.

## 3.4.0 — Dizayner agent kompyuterda ishlaydi, promptni ChatGPT/Claude'da ochish

- **«Kompyuter» konnektori**: Skillar → Konnektorlar → «Kompyuter (Photoshop, Illustrator, CorelDRAW)». HR-Agent ilovasi o'rnatilgan Windows kompyuterdagi dasturlar bilan ishlaydi, tashqi xizmat va yangi kutubxona kerak emas. Asboblar: `list_apps` (qaysi dasturlar bor), `design_create` (yangi maket: o'lcham mm'da, chetga qo'shimcha, CMYK/RGB, fon rangi, matnlar; fayl .psd/.ai/.cdr bo'lib saqlanadi va PDF/JPG/PNG eksport qilinadi), `run_script` (rahbar `kompyuter/skriptlar` papkasiga qo'ygan .jsx/.js skriptlar — boshqa har qanday COM dasturini ham shu yo'l bilan ulash mumkin), `open_file` (natijani ochib ko'rsatish).
- **Dizayner agent**: «Grafik dizayner yordamchisi» roli Telegram'da mijozdan TZ yig'adi, Kompyuter asboblari yoqilgan bo'lsa maket qoralamasini dasturda tayyorlaydi va mijozga dizayner ko'rib chiqib yuborishini aytadi. Faylni mijozga o'zi yubormaydi, «tayyor» demaydi.
- **Xavfsizlik**: maket, skript va fayl ochish faqat rahbar «Tasdiq kutmoqda» da tasdiqlagandan keyin bajariladi. Agent o'zi kod yoza olmaydi — maket faqat tekshirilgan parametrlardan quriladi, matnlar kod sifatida emas, oddiy matn sifatida beriladi. Fayl ochish faqat natijalar papkasi (`dizayn`) ichida, .exe/.bat/.js kabi fayllarsiz. Tasdiqlangandan keyin natija (papka va fayllar) panelda darhol ko'rinadi.
- **Promptni ChatGPT/Claude'da ochish**: panel suhbatida agent prompt yozsa («ChatGPT uchun prompt yoz», «buni Claude'ga ber»), javob ostida «ChatGPT'da ochish», «Claude'da ochish», «Gemini'da ochish» tugmalari chiqadi. ChatGPT va Claude prompt maydonga yozilgan holda ochiladi — faqat Enter bosasiz. Gemini va juda uzun promptlar nusxalanadi va ilova ochiladi — joylab yuborasiz. Tugmalar suhbat tarixida saqlanadi; Claude Desktop orqali olish ham avvalgidek ishlaydi.
- Testlar: maket parametrlari, skript generatsiyasi (Node'da soxta COM bilan ishga tushirib), papkadan chiqib ketmaslik, tasdiqsiz ishga tushmaslik va prompt havolalari uchun yangi testlar.

## 3.3.0 — Yangi panel dizayni, jonli ovozli suhbat, avatar

- **Yangi dizayn**: menyu to'rt guruhga bo'lindi — Ish, Odamlar, Sozlash, Yordam. Har guruhning o'z rangi bor (bosmaxona bo'yoqlari: havorang, pushti, sariq, qora); qaysi bo'limda tursangiz, tugmalar, belgilar va sarlavha ostidagi rangli chiziq o'sha rangga o'tadi. Yorug' va qorong'i mavzuda ham ishlaydi.
- **Bosh sahifada jamoa**: barcha agentlar kartochkada — ism, rol, Telegram holati, eng kuchli ikki kayfiyati. Har kartochkadan bir bosishda o'sha agent bilan «Suhbat» yoki «Jonli suhbat» ochiladi (agent o'zi tanlanadi). Har bir agentning panel suhbati alohida.
- **Jonli ovozli suhbat**: Suhbat sahifasida va jamoa kartochkasida «Jonli suhbat». Tugma bosib turish shart emas: gapirasiz, jim qolganingizda agent ovoz bilan javob beradi va yana tinglaydi. Agent gapirayotganda gap boshlasangiz, u to'xtaydi. Mikrofonni vaqtincha o'chirish mumkin. Xarajati oddiy ovozli xabar bilan bir xil (ovoz → matn → javob → ovoz), doimiy ochiq ulanish yo'q. ElevenLabs ulangan bo'lsa, javob o'sha ovozda. AI pauzada bo'lsa ochilmaydi.
- **Jonli avatar**: jonli suhbatda agentning 3D uslubidagi boshi — sekin harakatlanadi, ko'zini pirpiratadi, gapirganda og'zi ovoz balandligiga qarab ochiladi. Qosh va tabassum agent kayfiyatidan olinadi (quvnoq — kulib turadi, jahldor — qoshi chimirilgan, g'amgin — ma'yus). Rang agentga, soch turmagi jinsiga mos. Harakatni kamaytirish sozlamasi yoqilgan kompyuterda avatar qimirlamaydi.
- **Telefonda**: 640 px dan tor ekranda menyu pastki qatorga o'tadi.

## 3.2.0 — Alohida agentlar, kayfiyat, ElevenLabs ovozi

- **Rol xatosi tuzatildi**: agentda bitta HR bo'lmagan rol (masalan, faqat «Savdo menejeri») yoqilgan bo'lsa ham, yangi suhbatlar HR oqimiga tushib, agent o'zini HR menejer deb tanishtirardi. Endi suhbat o'sha rolga boradi, rahbar bilan suhbatda ham agent o'zini o'z roli bo'yicha tanishtiradi.
- **Alohida agentlar**: panelning chap yuqorisida agent tanlagichi. «Yangi agent» — ism, rol, jins va kayfiyat bilan. Har bir agentning o'z Telegram akkaunti, kanallari, bazasi, chati va sozlamalari bor; HR agentning Telegram akkaunti faqat HR ishiga ishlaydi, boshqa agentlarga ko'chmaydi. Yangi agent kompaniya ma'lumotlari va AI kalitlarini asosiy agentdan oladi. Agent o'chirilsa, yozishmalari diskda saqlanib qoladi. Tarifdagi rollar chegarasi barcha agentlar bo'yicha jami hisoblanadi.
- **Shaxs va kayfiyat**: har bir agentga ism, jins (ovoz shunga mos tanlanadi) va 12 ta kayfiyat slayderi (quvnoq, samimiy, jur'atli, jiddiy, jahldor, xafa, g'amgin va boshqalar, 0–100%). Kayfiyat gapirish uslubiga ta'sir qiladi; salbiy kayfiyatda ham agent haqorat va qo'pollik qilmaydi.
- **ElevenLabs ovozi sukut bo'yicha**: ElevenLabs kaliti ulangan bo'lsa, barcha ovozli javoblar (Telegram, panel) ElevenLabs ovozida chiqadi. Ovoz tanlanmagan bo'lsa, agent jinsiga mos ovoz o'zi tanlanadi. Sozlamalar → Qo'ng'iroqlar'da o'chirish mumkin; kalit yoki tarmoq bo'lmasa Gemini ovozi ishlaydi.

## 3.1.0 — Claude Desktop bilan ishlash (MCP)

- **Agent Claude uchun prompt yozadi**: rahbar «buni Claude'ga ber», «Claude uchun prompt yoz» desa, agent topshiriqni tushunib, Claude uchun mustaqil to'liq prompt yozadi (`ask_claude`) va uni navbatga qo'yadi. Noaniq joyi bo'lsa avval rahbardan so'raydi.
- **HR-Agent MCP serveri** (`HR-Agent-MCP.exe`, manbadan `python -m recruiter mcp`): Claude Desktop'da «HR-Agent topshiriqlarini ol» deyilsa, Claude `list_tasks` → `get_task` bilan promptni oladi, bajaradi va `submit_answer` bilan natijani qaytaradi. Server faqat lokal bazani ishlatadi, tarmoqqa chiqmaydi, ilova yopiq bo'lsa ham ishlaydi; bir nechta agent bo'lsa `workspace` bilan tanlanadi.
- **Javob rahbarga o'zi keladi**: fon vazifasi Claude javobini prompt yozilgan joyga — panel suhbatiga yoki Telegram'ga — yuboradi (AI'siz, pauzada ham) va agent xotirasiga yozadi, shuning uchun keyingi ishda («shu javob asosida e'lon qil») undan foydalanadi. To'liq javob — `claude_answers` («Claude javobi #3»).
- **Claude Desktop'ga ulash**: o'rnatuvchida «Claude Desktop'ga ulash (MCP)» belgisi, Boshlash menyusida «Connect HR-Agent to Claude Desktop» yorlig'i yoki `HR-Agent-MCP.exe --install-claude`. `claude_desktop_config.json` ga faqat `hr-agent` yozuvi qo'shiladi (boshqa serverlar o'zgarmaydi, avvalgi fayl `.bak-…` nusxada qoladi); dastur o'chirilganda yozuv olib tashlanadi.

## 3.0.0 — Universal agent

- **«Ustoz»** (faqat admin): agentni 5 qadamda ishga tushirish — kompaniya (nom, soha, manzil), rollar, AI kaliti (tekshirib saqlanadi), kanal (Telegram yoki boshqa), sinov xabari. Qadam faqat ma'lumot haqiqatan saqlanganda ✓ bo'ladi. Yangi o'rnatishda bosh sahifadan bir marta o'zi ochiladi, «Keyinroq» bosilsa ochilmaydi.
- **Kontaktlar**: barcha kanallardagi nomzodlar, rol suhbatlari va telefon qo'ng'iroqlari bitta odam kartasiga yig'iladi (telefon raqamining oxirgi 9 raqami, kanal va qo'ng'iroq bog'lanishi bo'yicha). Qidiruv va kanal filtri, umumiy yozishma tarixi, nomzod kartasi va suhbatga o'tish. Qo'ng'iroqlar faqat adminga ko'rinadi.
- 41 ta yo'riqnoma: «Ustoz» va «Kontaktlar» qo'llanmalari 4 tilda.
- 2.6.5 dan ko'chish testi: haqiqiy 2.6.5 kodi yaratgan ma'lumot papkasi (`tests/fixtures/data_265.zip`) ustida login, kompaniya, nomzodlar va yozishmalar saqlanishi tekshiriladi.
- README 3.0 ga yangilandi, ushbu fayl qo'shildi.

## 2.14.0 — Tarif va litsenziya

Tahrirlanadigan tariflar (Start, Biznes, Korporativ), oflayn Ed25519 litsenziya, 14 kun sinov + 7 kun qo'shimcha muddat, Payme va Click to'lov havolasi, sotuvchi rejimi va `python -m recruiter.billing.cli`. Ochiq kalit bo'lmasa hech qanday cheklov yo'q.

## 2.13.0 — «Qo'llanma»

38 ta yo'riqnoma 4 tilda (havola, qadamlar, narx, tekshirilgan sana), qidiruv, «?» tugmalari, admin bosganda ovozli va video variant (o'z kaliti bilan, narx oldindan).

## 2.12.0 — Telefon qo'ng'iroqlari

ElevenLabs ovozli agenti orqali kiruvchi qo'ng'iroqqa javob va rozilik bergan nomzodga chiquvchi qo'ng'iroq; Twilio/Telnyx/Zadarma yo'riqnomalari; qo'ng'iroq xulosasi nomzod kartasiga.

## 2.11.0 — Aloqa kanallari

Telegram bot, WhatsApp, Instagram Direct, Messenger, YouTube izohlari, e-pochta, sayt chati; Cloudflare Tunnel; webhook imzolari tekshiriladi.

## 2.10.0 — Konnektorlar va videodan skill

MCP konnektorlar (Notion, HubSpot, Google Sheets/Drive, Bitrix24, amoCRM yoki istalgan MCP), yozish rahbar tasdig'i bilan; videodan skill qoralamasi; skill fayllarini tahrirlash.

## 2.9.0 — Skillar va plaginlar

SKILL.md yuklash (admin tasdig'i bilan), API'siz shablon skillar (Word/Excel), ChatGPT/Claude/Gemini'ga tayyor matn bilan o'tish, `.hrplugin` import/eksport, chop etish fayli tekshiruvi.

## 2.8.0 — Cheksiz rollar

12 ta tayyor rol, o'z rolingizni tavsif yoki YAML'dan yaratish, kanal/kalit so'z/AI bo'yicha yo'naltirish, «Yozuvlar», suhbatni rahbarga uzatish.

## 2.7.0 — Istalgan AI provayder

Gemini, OpenAI, Claude, DeepSeek, Mistral, xAI, Groq, OpenRouter va OpenAI'ga mos server; eng arzon mos model, rasmiy narxlar, bitta ish uchun xarajat chegarasi, shifrlangan kalitlar.

## 2.6.5 va oldingilar

`.github/workflows/build-windows.yml` dagi reliz izohida va README bo'limlarida.
