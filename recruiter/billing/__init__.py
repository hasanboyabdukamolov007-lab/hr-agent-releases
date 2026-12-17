"""2.14.0: tariflar, oflayn litsenziya va to'lov havolalari (Payme, Click).

  plans.py    — tariflar shabloni (sotuvchi panelda tahrirlaydi)
  license.py  — Ed25519 bilan imzolangan litsenziya kaliti; dastur faqat ichiga qo'yilgan ochiq kalitga ishonadi
  pay.py      — Payme va Click to'lov havolasi, buyurtmalar ro'yxati
  limits.py   — amaldagi cheklovlar va ulardan foydalanish (rollar, kanallar, oylik AI so'rovlari, telefon)

Ishonch asosi — `vendor_keys.txt` (dastur bilan birga yig'iladi). U bo'sh bo'lsa dastur «ochiq» rejimda: hech qanday
cheklov yo'q (2.13.0 gacha bo'lgan xatti-harakat). Sotuvchi o'z ochiq kalitini shu faylga yozib, dasturni yig'adi.
"""
