# Avtomatlashtirishlar: n8n va Make

Tovar ko'chirish agenti Python'da yozilgan. Bu papkada xuddi shu to'qima bolalar tovarlari tarmog'i uchun no-code vositalarda qurilgan ikki ish bor. Ular oddiyroq vazifalarni kod yozmasdan qanday yopish mumkinligini ko'rsatadi.

| Papka | Vosita | Nima qiladi |
|---|---|---|
| [n8n-kam-qoldiq](n8n-kam-qoldiq/) | n8n | Har kuni 09:00 da MoySklad'dan filiallar qoldig'ini oladi va har bir filialda tugagan yoki kam qolgan tovarlar ro'yxatini Telegram'ga yuboradi. |
| [make-buyurtma-bot](make-buyurtma-bot/) | Make | Telegram'da buyurtma qabul qiladi va uni Google Sheets'ga yozadi. Menejer buyurtmani tugma bilan tasdiqlaydi yoki rad etadi, mijoz esa holatini so'rab bilib oladi. |

## Import qilish

- **n8n:** Workflows → **Import from File** → `workflow.json`.
- **Make:** Create a new scenario → **⋯ → Import Blueprint** → `blueprint.json`.

Fayllarda token va parol yo'q: n8n faqat credential nomini, Make esa ulanish raqamini saqlaydi. Import qilgandan keyin har bir tugunga o'z ulanishingizni tanlaysiz va `YOUR_CHAT_ID` kabi joylarni o'z qiymatingiz bilan almashtirasiz.

## Qachon kod, qachon no-code

- **No-code** jadval bo'yicha ishga tushish, API'dan o'qish, Telegram va Google Sheets uchun yetarli. Bunday ishni dasturchi bo'lmagan xodim ham ko'rib, o'zgartira oladi.
- **Kod** murakkab hisob-kitob, test va til modeli bilan tool calling kerak bo'lganda yaxshiroq. Masalan, agentning ko'chirish takliflarini Make'da yig'ib bo'ladi, lekin stsenariy juda chigal bo'lib ketadi, test yozib bo'lmaydi va har bir tovar-filial juftligi alohida operatsiya bo'lib hisoblanadi.
