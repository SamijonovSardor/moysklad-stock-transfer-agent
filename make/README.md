# Tovar ko'chirish agenti: Make versiyasi

Bu xuddi o'sha bot, faqat serversiz: kod Make'da ishlaydi. Telegram'dan har bir xabar yoki tugma bosilishi kelganda Make bitta Python skriptni ishga tushiradi. Skript MoySklad, OpenRouter va Telegram bilan o'zi gaplashadi. Botning holati (takliflar, qarorlar, savollar statistikasi) Make Data store'da saqlanadi.

Skript (`qoldiq_make.py`) qo'lda yozilmagan. Uni `build.py` botning testdan o'tgan modullaridan yig'adi. Shuning uchun hisob-kitob, kartalar matni, tugmalar, sonni tahrirlash qoidalari va AI promptlari botdagidan farq qilmaydi.

## Qanday ishlaydi

```
Telegram ──► [1] Webhook ──► [2] Data store: o'qish ──► [3] Make Code: qoldiq_make.py ──► [4] Data store: yozish
                                                              │
                                                              ├─ MoySklad API: qoldiq, savdo, qoralama hujjat
                                                              ├─ OpenRouter: savollarga javob (tool calling)
                                                              └─ Telegram API: kartalar, javoblar, tugmalar

Har kuni 09:00: «Qoldiq — jadval» stsenariysi ──► HTTP so'rov ──► o'sha webhook ──► takliflar (dushanba: + haftalik hisobot)
```

Hammasi bo'lib ikkita stsenariy bor: asosiy stsenariyda 4 ta modul, jadval stsenariysida 1 ta.

| Botda (server)                          | Make versiyasida                                                                      |
|-----------------------------------------|---------------------------------------------------------------------------------------|
| SQLite bazasi                           | Data store'dagi bitta yozuv (`main`), maydonlari `state` va `snapshot`                |
| Xotiradagi 15 daqiqalik snapshot keshi  | `snapshot` maydoni, o'sha 15 daqiqa                                                   |
| Ikki marta bosishdan himoya (`claim`)   | Sequential processing: yangilanishlar bittadan, navbat bilan ishlanadi               |
| `daily_loop` (09:00)                    | Jadval stsenariysi webhook'ni chaqiradi                                               |
| aiogram, `openai` kutubxonasi           | Telegram va OpenRouter oddiy HTTP orqali (`tg.py`, `agent_http.py`)                   |

Make'ga xos ikki qo'shimcha himoya bor:

- **Vaqt chegarasi.** Make Code moduli 30 soniyadan ortiq ishlay olmaydi (Core/Pro/Teams). Skript esa 25-soniyada o'zi to'xtaydi va foydalanuvchiga tushunarli javob qaytaradi.
- **Hujjat takrorlanmasligi.** MoySklad'dagi har bir ko'chirish hujjatiga `externalCode` yoziladi. Agar ishga tushirish hujjat yaratilgandan keyin uzilib qolsa, «Tasdiqlash» qayta bosilganda yangi hujjat ochilmaydi, avvalgisi topiladi.

## Nima kerak

1. **Make'ning pullik tarifi.** Make Code faqat pullik tariflarda bor (hozircha open beta).
2. **Yangi Telegram bot.** @BotFather → `/newbot` → token. Python botining tokenini ishlatmang: Make webhook orqali ishlaydi, Python bot esa polling orqali, va Telegram bitta tokenda ikkalasiga birdaniga ruxsat bermaydi. Faqat Make qolsa, Python botni to'xtatib, eski tokenni ishlatsa ham bo'ladi.
3. **MoySklad tokeni, OpenRouter kaliti, menejerlarning chat ID'lari.** `.env`dagi qiymatlarning o'zi.
4. **Jadval uchun maxfiy so'z.** Begona odam webhook'ni chaqirib, takliflarni yubortira olmasligi uchun kerak. Bu buyruq tasodifiy qator yaratib beradi:

```powershell
[guid]::NewGuid().ToString("N")
```

## 1-qadam. Data store

1. Make → **Data stores** → **Add data store**.
2. Nomi: `qoldiq`.
3. **Data structure** → **Add**: nomi `qoldiq_holat`, ikkita maydon qo'shing:
   - `state`, turi **Text**;
   - `snapshot`, turi **Text**.
4. Hajmi: sinov hisobi uchun 1 MB yetadi, 21 filialli tarmoq uchun 3–5 MB qo'ying (tarif ruxsat bergancha).
5. Saqlang. Keyin data store'ni oching → **Add** (yangi yozuv): **Key** = `main`, maydonlar bo'sh qolsin → **Save**.

Yozuvni oldindan yaratish shart. Busiz birinchi ishga tushirishda «Get a record» hech narsa qaytarmaydi va keyingi modullar ishlamaydi.

## 2-qadam. Asosiy stsenariy «Qoldiq — bot»

**Create a new scenario** bosing va modullarni shu tartibda qo'shing.

### [1] Webhooks → Custom webhook

1. **Add** → nomi `qoldiq-telegram`.
2. **Show advanced settings** → **JSON pass-through** = **Yes**. Shunda Telegram yuborgan JSON maydonlarga bo'linmaydi, bitta matn bo'lib keladi.
3. **Save** → webhook manzilini nusxalab oling (`https://hook.eu…make.com/…`). U 4- va 6-qadamda kerak bo'ladi.

### [2] Data store → Get a record

- **Data store:** `qoldiq`
- **Key:** `main`

### [3] Make Code → Run code

- **Language:** Python.
- **Code:** `make/qoldiq_make.py` faylining butun matnini qo'ying. Agar Make uni hajmi uchun qabul qilmasa, `make/qoldiq_make_min.py`ni qo'ying: kod aynan o'sha, faqat siqilgan (45 KB, asosiysi 85 KB).
- **Input:** quyidagi kalitlarni qo'shing.

| Kalit                | Qiymat                                       | Izoh                                                         |
|----------------------|----------------------------------------------|--------------------------------------------------------------|
| `update`             | 1-modulning `value` maydoni                  | Telegram yuborgan xom JSON                                   |
| `state`              | 2-modulning `state` maydoni                  |                                                              |
| `snapshot`           | 2-modulning `snapshot` maydoni               |                                                              |
| `telegram_token`     | yangi botning tokeni                         |                                                              |
| `moysklad_token`     | MoySklad tokeni                              |                                                              |
| `openrouter_api_key` | OpenRouter kaliti                            |                                                              |
| `manager_chat_ids`   | masalan `111111111,-100222222222`            | vergul bilan; guruh ID'si minus bilan boshlanadi             |
| `cron_secret`        | yuqorida yaratgan maxfiy so'z                |                                                              |
| `model`              | *(ixtiyoriy)* `openai/gpt-6-luna`            | bo'sh qolsa shu                                              |
| `fallback_model`     | *(ixtiyoriy)* `deepseek/deepseek-v4.1-flash-1017` | `off` yozilsa zaxira model o'chadi                      |
| `effort`             | *(ixtiyoriy)* `low`                          |                                                              |
| `time_limit_s`       | *(ixtiyoriy)* `25`                           | Enterprise tarifida (300 s) `290` qo'ysa bo'ladi             |
| `workers`            | *(ixtiyoriy)* `4`                            | MoySklad'ga bir vaqtdagi so'rovlar; MoySklad chegarasi 5     |
| `moysklad_org_id`    | *(ixtiyoriy)*                                | bo'sh qolsa, birinchi yuridik shaxs olinadi va eslab qolinadi |

Skript qaytaradigan natija:

| Maydon       | Ma'nosi                                                                     |
|--------------|-----------------------------------------------------------------------------|
| `state`      | yangilangan holat: 4-modulda data store'ga yoziladi                         |
| `snapshot`   | MoySklad keshi: o'sha yerga yoziladi                                        |
| `sheet_rows` | tasdiqlangan qatorlar: ixtiyoriy Google Sheets qadami uchun                 |
| `log`        | nima bo'lgani: buyruq, model, chaqirilgan vositalar, MoySklad'dan olish vaqti |
| `error`      | bo'sh bo'lsa, hammasi joyida                                                |
| `seconds`    | skript necha soniya ishlagani                                               |

### [4] Data store → Add/replace a record

- **Data store:** `qoldiq`
- **Key:** `main`
- **state:** 3-modul natijasidagi `state`
- **snapshot:** 3-modul natijasidagi `snapshot`
- Agar **Overwrite an existing record** degan katak chiqsa, **Yes** qo'ying.

Make 3-modulning natija maydonlarini u kamida bir marta ishlagandan keyingina ko'rsatadi. Shuning uchun 4-modulni 6-qadamdagi birinchi sinovdan keyin sozlash qulay.

### Xato ishlov beruvchilari

3-modulni o'ng tugma bilan bosing → **Add error handler** → **Ignore**. Skript xatoni o'zi ushlaydi va xato bilan tugamaydi. Lekin Make uni 30 soniyada majburan to'xtatsa, bu ishlov beruvchi stsenariyning o'chib qolishiga yo'l qo'ymaydi. Bunday holatda 4-modul ishlamaydi va holat o'zgarmasdan qoladi. Bu to'g'ri xatti-harakat.

## 3-qadam. Stsenariy sozlamalari

Pastdagi ⚙ (**Scenario settings**):

- **Sequential processing:** yoqing. Bu majburiy, holat faqat shunda to'g'ri saqlanadi.
- **Allow storing of incomplete executions:** o'chiring. Aks holda bitta xato butun navbatni to'xtatib qo'yadi.
- **Data is confidential:** sinovlar tugagach yoqing (tavsiya). Shunda tokenlar va xabarlar Make tarixida saqlanmaydi. Sinov paytida o'chiq qoldiring, aks holda tarixda `log` va `error` ham ko'rinmaydi.

Stsenariyni saqlang va pastdagi **Immediately as data arrives** (ON) tugmasini yoqing.

## 4-qadam. Telegram'ni webhook'ga ulash

PowerShell'da tokenni va 1-moduldagi manzilni o'zgaruvchiga yozing:

```powershell
$token = "YANGI_BOT_TOKENI"
```

```powershell
$hook = "MAKE_WEBHOOK_MANZILI"
```

Telegram'ga xabar va tugma bosilishlarini shu manzilga yuborishni ayting:

```powershell
Invoke-RestMethod -Method Post -Uri "https://api.telegram.org/bot$token/setWebhook" -ContentType "application/json" -Body (@{ url = $hook; allowed_updates = @("message", "callback_query"); drop_pending_updates = $true } | ConvertTo-Json)
```

Natijada `ok: True` chiqishi kerak. Holatni tekshirish:

```powershell
Invoke-RestMethod "https://api.telegram.org/bot$token/getWebhookInfo"
```

## 5-qadam. Jadval stsenariysi «Qoldiq — jadval»

1. Yangi stsenariy oching. Unga bitta modul qo'shing: **HTTP → Make a request**.
2. Sozlamalari:
   - **URL:** webhook manzili (1-moduldagi);
   - **Method:** POST;
   - **Body type:** Raw, **Content type:** JSON (application/json);
   - **Request content:** `{"qoldiq": "daily", "secret": "MAXFIY_SO'Z"}`.
3. Pastdagi soat belgisini bosing → **Every day** → **09:00** → stsenariyni yoqing.
4. Make jadvalni profil va tashkilot sozlamalaridagi vaqt mintaqasi bo'yicha ishlatadi. U yerda **Asia/Tashkent** turganini tekshiring.

Dushanba kunlari skript takliflardan keyin haftalik hisobotni ham o'zi yuboradi.

## 6-qadam. Sinov

1. Asosiy stsenariyda **Run once** bosing va botga `/start` yozing. Yordam matni kelishi kerak. Endi 3-modul natijasi ko'rinadi: 4-modulni sozlang (2-qadamga qarang) va saqlang.
2. `/takliflar` buyrug'ini yuboring. Sarlavha va kartalar kelishi kerak: sinov hisobida 8 ta yo'nalish, 62 dona. Bu Python bot bergan natijaning o'zi.
3. Kartada ✅ bosing. MoySklad'da «Перемещение» qoralama holida paydo bo'lishi kerak, karta esa havola bilan yangilanadi. ✅ ni yana bossangiz, «allaqachon tasdiqlangan» degan javob keladi.
4. Boshqa kartada ✏️ bosing va `1=2` yozing. Karta yangi son bilan qayta chizilishi kerak.
5. Savol bering, masalan «Sergelida nima sotilmay yotibdi?». Javob 👍/👎 tugmalari bilan kelishi kerak.
6. Jadval stsenariysida **Run once** bosing. Takliflar barcha menejerlarga borishi kerak.
7. Har bir ishga tushirishdan keyin Make tarixida 3-modulning natijasini oching. `error` bo'sh bo'lishi kerak, `log`da nima bo'lgani yoziladi.

## Cheklovlar

**Vaqt.** O'lchovlar sinov hisobida (6 filial, 53 tovar) skriptning o'zi bilan, Make'dagidek `requests` orqali qilingan:

| Rejim                                    | MoySklad'dan olish |
|------------------------------------------|--------------------|
| Ketma-ket so'rovlar                      | 7,9 s              |
| 4 ta parallel so'rov (`workers`, standart) | 3,7 s            |

21 filialda so'rovlar soni taxminan 3,5 barobar ko'payadi (19 tadan 64 taga). Har bir filialning hisoboti 1–2 sahifaga sig'sa, 4 ta parallel so'rov bilan bu taxminan 10–15 soniya bo'ladi. Katalog katta bo'lsa, sahifalar ko'payadi va vaqt ham oshadi. Haqiqiy vaqt `log`da ko'rinadi: `snapshot: … stores, … products, X s`. Agar X 18 soniyaga yaqinlashsa, uchta yo'l bor:

- `workers` = 5 qo'yish;
- Make Enterprise tarifiga o'tish (300 s);
- Python botni serverda ishlatish.

**Navbat.** Yangilanishlar bittadan ishlanadi. Bot savolga javob berayotganda (5–20 s) boshqa tugma bosilishi navbatda kutib turadi.

**Kesh hajmi.** Sinov hisobida snapshot 11 KB. Juda katta katalogda u 2 MB dan oshsa, keshlanmaydi: har bir savol MoySklad'dan yangidan o'qiydi, bu esa sekinroq va qimmatroq.

**Xarajat.** Make Code har bir soniya ishlashi uchun 2 kredit oladi. Boshqa modullar har biri taxminan 1 kreditdan, ya'ni har bir ishga tushirishga yana 3 kredit qo'shiladi. Taxminiy hisob:

| Harakat                    | Skript vaqti | Kredit (taxminan) |
|----------------------------|--------------|-------------------|
| Tugma (✅, ❌, ✏️, 👍)        | 1–3 s        | 5–9               |
| Savol                      | 5–15 s       | 13–33             |
| Ertalabki takliflar        | ~6 s         | ~16               |

Masalan, oyiga 30 ta ertalabki ishga tushirish, kuniga 20 ta savol va 15 ta tugma bosilishi taxminan 16 000 kredit bo'ladi. Ularning ko'pini savollar oladi. Narxni make.com/pricing sahifasida tekshiring. OpenRouter xarajati bunga nisbatan juda kichik: GPT-6 Luna'da bitta savol taxminan $0.001 turadi.

**Xavfsizlik.**

- Webhook manzili maxfiy: uni hech kimga bermang.
- Bot faqat `manager_chat_ids`dagi chatlarga javob beradi.
- Jadval chaqiruvi faqat to'g'ri `cron_secret` bilan ishlaydi.
- Tokenlar 3-modul sozlamasida turadi, ya'ni stsenariyni tahrirlay oladigan har bir kishi ularni ko'radi.

## Kodni yangilash

Kod `qoldiq/` papkasida o'zgartiriladi, Make'dagi skript qo'lda tahrirlanmaydi. Testlarni ishga tushiring:

```powershell
.venv\Scripts\python -m pytest
```

Skriptlarni qayta yig'ing:

```powershell
.venv\Scripts\python make\build.py
```

Keyin yangi `make/qoldiq_make.py`ni 3-modulga qo'ying. Testlar skript eskirib qolganini o'zi aniqlaydi: `build.py` qayta yig'ilmasa, `test_bundle_is_up_to_date` testi yiqiladi.

## Make'da o'zingiz tekshirishingiz kerak bo'lgan joylar

Bularni Make hujjatlari va jamoa forumlaridan aniqladim, lekin Make interfeysida o'zim sinab ko'rmaganman:

- JSON pass-through yoqilganda webhook natijasidagi matn maydonining nomi (odatda `value`). Agar maydon chiqmasa yoki JSON baribir maydonlarga bo'linib kelsa, quyidagini qiling:
  1. Pass-through'ni o'chiring.
  2. Webhook'da **Redetermine data structure** bosing.
  3. Botga oddiy xabar yozing, kartadagi tugmani bosing va jadval stsenariysini bir marta ishga tushiring. Shunda Make barcha maydonlarni taniydi.
  4. 3-modulda `update` o'rniga to'rtta kalit qo'shing: `message`, `callback_query`, `qoldiq`, `secret`. Har biriga 1-modulning shu nomdagi maydonini bering.

  Skript yangilanishni ikkala ko'rinishda ham qabul qiladi, bu testlarda tekshirilgan.
- 3-modul natijasining xaritalash panelidagi ko'rinishi (masalan `result → state`).
- Make Code maydoni 85 KB lik skriptni qabul qilishi. Qabul qilmasa, `qoldiq_make_min.py` bor.
- Tarifingizdagi Make Code vaqt chegarasi. Hujjatlarga ko'ra Core/Pro/Teams'da 30 s; `time_limit_s` shundan 5 soniya kam bo'lishi kerak.

## Fayllar

```
make/
  qoldiq_make.py      Make Code'ga qo'yiladigan skript (yig'ilgan, qo'lda o'zgartirilmaydi)
  qoldiq_make_min.py  o'sha skript, siqilgan
  build.py            skriptlarni qoldiq/ modullaridan yig'adi
qoldiq/
  make_app.py         bitta ishga tushirish = bitta Telegram yangilanishi; holat, kesh, haftalik hisobot
  agent_http.py       agent.py'dagi tool-calling tsiklining o'zi, oddiy HTTP orqali
  tg.py               Telegram Bot API mijozi
  botcore.py          bot va Make versiyasi uchun umumiy matnlar, tugmalar, limitlar, tahrir qoidalari
  prompt.py           ikkala agent uchun umumiy prompt, vositalar va xato matnlari
tests/
  test_make_app.py    Make oqimlari: takliflar, tasdiq, tahrir, rad etish, savol, kesh, hisobot
  test_make_bundle.py yig'ilgan skript Make'dagidek, funksiya ichida, soxta MoySklad va Telegram bilan
  test_agent_http.py  HTTP agent: vositalar, zaxira model, xatolar, vaqt chegarasi
```
