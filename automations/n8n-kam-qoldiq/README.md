# Kam qolgan tovarlar ogohlantirishi (n8n)

Har kuni ertalab filial mudirlari va xarid bo'limi qaysi filialda nima tugagani va nima tugash arafasida ekanini bitta Telegram xabarida oladi. MoySklad'da buni ko'rish uchun har bir filial hisobotini alohida ochish kerak bo'lardi.

## Zanjir

```
Schedule (09:00, Asia/Tashkent)
  → Qoldiq    HTTP GET /report/stock/bystore?filter=stockMode=positiveOnly
  → Tovarlar  HTTP GET /entity/product
  → Xabar     Code (JavaScript): filial bo'yicha guruhlash va matn
  → Telegram  Send a text message (HTML)
```

- **Nega ikkita so'rov.** `report/stock/bystore` bitta so'rovda har bir tovarning har bir filialdagi qoldig'ini beradi, lekin tovar nomini bermaydi. Nomlar `entity/product` dan olinadi va Code tugunida id bo'yicha birlashtiriladi.
- **Filtr so'rovning o'zida.** `stockMode=positiveOnly` filtri tarmoqning hech bir joyida qoldig'i yo'q tovarlarni va bo'sh omborlarni MoySklad tomonida olib tashlaydi.
- **Nega `report/stock/all` emas.** U filial bo'yicha qoldiqni beradi, lekin qoldig'i 0 bo'lgan qatorlarni qaytarmaydi, hatto `stockMode=all` bilan ham. "Tugagan" tovarni aynan shu nol qatorlardan bilamiz.

## Natija namunasi

Demo MoySklad akkauntidagi haqiqiy natija (5 filial, 53 artikul), qisqartirilgan:

```
📦 Kam qolgan tovarlar (07.12.2026)

🏬 Chilonzor: 11 ta tugagan, 13 ta kam qolgan
🔴 Avtokreslo 0-13 kg: tugagan
🔴 Kombinezon qishki 68: tugagan
🔴 Kombinezon qishki 74: tugagan
🔴 Kurtka demisezon 110: tugagan
🔴 Kurtka demisezon 98: tugagan
… va yana 19 ta

🏬 Yakkasaroy: 1 ta tugagan, 20 ta kam qolgan
🔴 Qo'g'irchoq uyi: tugagan
🟠 Termos bolalar, 350 ml: 1 dona
🟠 Bolalar karavoti: 1 dona
🟠 Ovqatlantirish stulchasi: 1 dona
🟠 Yurgizgich: 1 dona
… va yana 16 ta
```

## Sozlash

1. **Credentials** bo'limida ikkita credential yarating:
   - `MoySklad`, turi **Bearer Auth**: MoySklad tokeni (Настройки → Токены).
   - Telegram bot tokeni bilan **Telegram API** credential.
2. `workflow.json` ni import qiling va ikkala HTTP tuguniga `MoySklad`, Telegram tuguniga esa bot credential'ini tanlang.
3. Telegram tugunidagi `YOUR_CHAT_ID` ni xabar oladigan chat ID'si bilan almashtiring. Shu chatdan botga oldin `/start` yuborilgan bo'lishi kerak.
4. Workflow **Settings → Timezone** `Asia/Tashkent` ekanini tekshiring.
5. Ikkala HTTP tugunida ham `Accept-Encoding: gzip` sarlavhasi bor. MoySklad API usiz so'rovni rad etadi.

Code tugunidagi ikki sozlama:
- `KAM = 2`: shu sondan kam yoki teng qoldiq "kam qolgan" deb hisoblanadi;
- `KORSATISH = 5`: har bir filialdan nechta tovar ko'rsatiladi.

## Cheklovlar

- **Chegara qat'iy son.** 2 dona aravacha uchun ko'p, taglik uchun juda kam. Aniqroq usul sotuv tezligiga qarab zaxira necha kunga yetishini hisoblash. Repodagi tovar ko'chirish agenti shuni qiladi.
- **"Tugagan" har doim ham tugagan degani emas.** Bu filialda qoldiq 0 degani, shuning uchun u yerda umuman sotilmaydigan tovar ham ro'yxatga kirib qolishi mumkin. Buni savdo tarixi bilan ajratish mumkin.
- **n8n'ning o'zi ishlab turishi kerak.** Lokal n8n'da ogohlantirish faqat kompyuter yoniq bo'lsa keladi. Doimiy ishlashi uchun n8n'ni serverda yoki n8n Cloud'da yuritish kerak.
