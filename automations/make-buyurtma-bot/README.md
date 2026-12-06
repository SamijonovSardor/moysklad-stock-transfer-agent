# Telegram buyurtma boti + Google Sheets (Make)

Mijoz Telegram'da buyurtma beradi va u Google Sheets jadvaliga yoziladi. Menejer buyurtmani bitta tugma bilan tasdiqlaydi yoki rad etadi. Mijoz holatni o'zi so'rab bilib oladi. Hammasi Make'ning bepul tarifida ishlaydi.

## Bot nima qiladi

| Mijoz yozadi | Bot nima qiladi |
|---|---|
| `/buyurtma Velosiped, 1, +998901112233` | Jadvalga qator qo'shadi (holati `Yangi`), mijozga buyurtma raqamini beradi, menejerga ✅ / ❌ tugmalari bor xabar yuboradi |
| Menejer ✅ yoki ❌ ni bosadi | Jadvaldagi holatni yangilaydi, mijozga xabar yuboradi, menejer xabaridan tugmalarni olib tashlaydi |
| `/holat 57` | Jadvaldan buyurtmani topib, holatini aytadi; topilmasa "topilmadi" deydi |
| Boshqa har qanday xabar | Buyurtma qanday berilishini tushuntiradi |

## Zanjir

```
Telegram Watch Updates → Router
  ├─ Buyurtma  (matn /buyurtma bilan boshlanadi va 3 qismdan iborat)
  │     → Sheets: Add a Row → Telegram (mijozga) → Telegram (menejerga, tugmalar)
  ├─ Holat     (matn /holat bilan boshlanadi)
  │     → Sheets: Search Rows → Router ─┬─ Topildi (Row number bor) → Telegram
  │                                     └─ Topilmadi (fallback)    → Telegram
  ├─ Tugma     (callback_query bor va uni menejer bosgan)
  │     → Sheets: Update a Row → Telegram (mijozga) → Telegram: Edit a Text Message
  └─ Yordam    (fallback)
        → Telegram (qanday yozish kerakligi)
```

Jadval ustunlari: `ID | Sana | Mijoz | Chat ID | Mahsulot | Soni | Telefon | Holat`.

## Muhim joylar

- **Tugma ma'lumot olib yuradi.** Har bir tugmaning `callback_data`sida `Tasdiqlandi_57_123456789_57` ko'rinishidagi matn bor: holat, jadvaldagi qator raqami, mijozning chat ID'si va buyurtma raqami. Tugma bosilganda Make bu matnni `split` bilan bo'laklarga ajratadi. Shuning uchun jadvalni qayta qidirish kerak bo'lmaydi.
- **Search Rows hech narsa topmasa ham bitta bo'sh natija qaytaradi.** Shuning uchun qidiruvdan keyin Router `Row number` maydoni borligini tekshiradi, aks holda mijozga bo'sh shablon ketib qolardi.
- **Xavfsizlik.**
  - `/holat` qidiruvi ID bilan birga mijozning Chat ID'si bo'yicha ham filtrlanadi, shuning uchun har kim faqat o'z buyurtmasini ko'radi va begona buyurtmalarni raqam terib ko'ra olmaydi.
  - Tugma yo'li faqat menejerning Telegram ID'sidan kelgan bosishni qabul qiladi.
  - Tugmalar bosilgandan keyin olib tashlanadi, shuning uchun buyurtmani ikki marta tasdiqlab bo'lmaydi.
- **Kreditlar.** Bitta xabar yoki tugma bosish taxminan 3–4 kredit oladi. Bepul tarifdagi 1 000 kredit sinov va kichik oqim uchun yetadi.

## Skrinshotlar

| Tasdiqlash | Rad etish | Holat |
|---|---|---|
| ![Tasdiqlash](img/tasdiqlash.png) | ![Rad etish](img/rad-etish.png) | ![Holat](img/holat.png) |

## Sozlash

1. Telegram'da @BotFather orqali yangi bot oching. Mavjud botni ishlatmang: Watch Updates botga webhook o'rnatadi, bitta botda esa faqat bitta webhook bo'ladi.
2. Google Sheets'da `Buyurtmalar` varag'ini yarating va 1-qatorga yuqoridagi ustunlarni yozing.
3. `blueprint.json` ni import qiling va Telegram hamda Google ulanishlarini tanlang.
4. Ikki joydagi `YOUR_CHAT_ID` ni menejerning chat ID'si bilan almashtiring: menejerga xabar yuboradigan modulda va «Tugma» yo'lining filtrida. Google Sheets modullarida o'z jadvalingizni tanlang.
5. Ssenariyni yoqing (**ON**).

## Cheklovlar

- **Buyurtma raqami Telegram'ning `message_id`si,** shuning uchun raqamlar ketma-ket emas (3, 57, 63). Ketma-ket raqam uchun Make'ning Data store'idagi hisoblagich kerak.
- **Buyurtma bitta qatorda yoziladi.** Savol-javob tarzidagi suhbat (avval mahsulot, keyin soni, keyin telefon) har bir mijozning holatini saqlashni talab qiladi.
