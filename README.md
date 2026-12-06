# Tovar ko'chirish agenti (MoySklad + Telegram)

Bolalar tovarlari do'konlari tarmog'i uchun AI agent. U har kuni ertalab bir filialda sotilmay turgan va boshqa filialda tugayotgan tovarni topadi. Keyin uni ko'chirishni Telegram'da taklif qiladi. Menejer tasdiqlasa, MoySklad'da ko'chirish hujjati yaratiladi.

Ishlatilgan texnologiyalar: Python · MoySklad JSON API 1.2 · Telegram (aiogram 3) · OpenRouter (GPT-6 Luna, tool calling) · MCP · Google Sheets · SQLite.

## Muammo

Tarmoq kattalashgani sari tovar markazdan xarid qilinib, filiallarga teng bo'linadi. Lekin filiallar bir xil sotmaydi:

- yosh oilalar ko'p yashaydigan tumanda kichik o'lchamlar, taglik va quruq sut tez ketadi;
- boshqa tumanda katta o'lchamlar va aravachalar yaxshi sotiladi;
- kichik filial umuman kam sotadi.

Natijada bir necha haftadan keyin «Kombinezon qishki 74» bir filialda tugaydi, boshqasida esa 3 oylik zaxira bo'lib turadi. Bir tomonda pul muzlaydi, ikkinchi tomonda xaridor bo'sh javonni ko'rib ketadi. Buning ustiga yangi xarid qilinadi, holbuki tovar tarmoqning o'zida bor edi.

20 dan ortiq filial va minglab artikulni har kuni qo'lda solishtirib bo'lmaydi. Agent shu ishni qiladi.

## Nima qiladi

1. **Har kuni ertalab** (masalan 09:00) MoySklad'dan har bir filial bo'yicha qoldiq va savdoni o'qiydi: oxirgi 60 va 14 kun, o'lcham darajasida (modifikatsiyalar).
2. **Hisob-kitobni Python qiladi, til modeli emas.** Agent har bir tovar uchun sotilish tezligini, zaxira necha kunga yetishini va o'lik qoldiqni hisoblaydi. Keyin ortiqcha zaxirani tugayotgan filial bilan juftlaydi.
3. **Telegram'ga kartalar yuboradi.** Har bir karta bitta yo'nalish uchun (masalan «Yakkasaroy → Sergeli»). Har bir qatorda nima uchun ko'chirish kerakligi yozilgan. Kartada uchta tugma bor: «Tasdiqlash», «Sonini o'zgartirish», «Rad etish».
4. **Tasdiqlangan taklif hujjatga aylanadi.** MoySklad'da «Перемещение» hujjati **qoralama** holida yaratiladi (`applicable: false`). Ombor tovarni haqiqatda jo'natgandan keyin uni o'tkazadi. Xohlasangiz, qator Google Sheets jurnaliga ham yoziladi.
5. **Savollarga javob beradi.** Xodim oddiy so'z bilan so'raydi, masalan «Sergelida nima sotilmay yotibdi?» yoki «Kombinezon 74 qaysi filialda bor?». Til modeli (OpenRouter orqali GPT-6 Luna) 7 ta faqat-o'qish vositasi orqali raqamlarni olib, qisqa javob beradi.
6. **MCP server.** Xuddi shu vositalar MCP orqali ham ochiq, ya'ni rahbar Claude Desktop yoki boshqa MCP mijozi ichidan qoldiq haqida so'rashi mumkin.
7. **Sifat nazorati.** Har bir taklif, qaror (tasdiq, rad, tahrir), savol, javob vaqti va 👍/👎 bahosi SQLite'ga yoziladi. Har dushanba haftalik hisobot keladi. Uni `/hisobot` buyrug'i bilan istalgan vaqtda ham olish mumkin.

## Namuna (demo ma'lumotdagi haqiqiy natija)

```
Bugungi ko'chirish takliflari (ma'lumot: 05.12.2026 08:30)
7 ta yo'nalish, 62 dona, 19 mln so'mlik tovar.

Yakkasaroy → Sergeli
29 dona · 3 995 000 so'mlik tovar

1. Taglik 4 (7-14 kg), 52 dona — 20 dona
    Sergeli: 9 dona qolgan, 6 kunga yetadi (kuniga ~1,4 dona sotiladi)
    Yakkasaroy: 33 dona, 77 kunlik zaxira
2. Quruq sut aralashmasi 1 (0-6 oy), 800 g — 7 dona
    Sergeli: 2 dona qolgan, 2 kunga yetadi (oyiga ~28 dona sotiladi)
    Yakkasaroy: 14 dona, 65 kunlik zaxira
3. Kurtka demisezon 104 — 2 dona
    Sergeli: tugagan, oyiga ~2 dona sotiladi
    Yakkasaroy: 60 kunda sotilmagan, 76 kundan beri turibdi

[✅ Tasdiqlash] [❌ Rad etish]
[✏️ Sonini o'zgartirish]
```

Demo ma'lumot to'qima: 5 filial va 53 artikuldan iborat (`scripts/make_demo.py`). Unda xaridning bir qismi teng bo'lingan, qolgani har filialga alohida buyurtma qilingan. Agent haqiqiy holatlarni oddiy holatlar orasidan topishi kerak. Qishda hech qaysi filial velosiped sotmaydi, shuning uchun velosiped ko'chirilmaydi, faqat o'lik qoldiq hisobotida ko'rinadi.

## Qoidalar

Hamma raqamlar `qoldiq/engine.py` da hisoblanadi.

| Tushuncha | Qoida (standart qiymatlar) |
|---|---|
| Sotilish tezligi | 60 kunlik va 14 kunlik o'rtachaning kattasi. Yaqinda tezlashgan tovar olib ketilmaydi. |
| Tugayapti | Zaxira 7 kundan kamga yetadi. Kerakli son: 21 kunlik savdogacha to'ldiriladi. |
| Ortiqcha | Zaxira 60 kundan ko'pga yetadi. Jo'natuvchi filial o'zining 30 kunlik savdosini olib qoladi. |
| O'lik qoldiq | 60 kunda bitta ham sotilmagan va filialda kamida 45 kundan beri turibdi. Yangi kelgan tovar o'lik hisoblanmaydi. |
| Tartib | Avval o'lik qoldiq jo'natiladi, avval eng tez tugaydigan filial oladi. |
| Mayda qatorlar | 2 donadan kam va 200 000 so'mdan arzon qator taklif qilinmaydi. |
| Takrorlanmaslik | Tasdiqlangan qator 3 kun qayta taklif qilinmaydi: qoralama o'tkazilguncha qoldiq o'zgarmaydi. |

Qiymatlarni `Params` (engine.py) da o'zgartirish mumkin.

## Nega shunday qurilgan

- **Raqamlarni model o'ylab topmaydi.** Vositalar JSON qaytaradi, tizim ko'rsatmasi esa vositada bo'lmagan raqamni yozishni taqiqlaydi. Ko'chirish miqdori to'liq Python'da hisoblanadi.
- **Model hujjat yarata olmaydi.** Uning hamma vositalari faqat o'qiydi. Hujjatni faqat odam tugma bosib yaratadi.
- **Faqat ruxsat berilgan chatlar.** `MANAGER_CHAT_IDS` da yo'q chatga bot hech narsa ko'rsatmaydi.
- **Ikki marta bosish ikkita hujjat yaratmaydi.** Taklif atomar ravishda «tasdiqlanmoqda» holatiga o'tadi. Xato bo'lsa, qayta tasdiqlash mumkin.
- **Hujjatlar qoralama.** Ombor tovarni haqiqatda jo'natmaguncha qoldiq o'zgarmaydi.
- **Model:** OpenRouter orqali `openai/gpt-6-luna`, reasoning effort `low`. Zaxira model `deepseek/deepseek-v4.1-flash-1017`: asosiy model ishlamay qolsa, limitga ursa yoki moderatsiyadan o'tmasa, OpenRouter savolni shunga beradi. Qaysi model javob bergani logga yoziladi. Tool-calling tsikli qo'lda yozilgan (OpenAI Chat Completions formati, rasmiy `openai` kutubxonasi). Vosita xatosi modelga `ERROR:` bilan qaytariladi, model o'zi to'g'rilaydi.

## O'rnatish

Python 3.13 da sinalgan. Quyidagi buyruqlar PowerShell uchun.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
```

**1. Demo rejimda sinab ko'rish** (hech qanday akkaunt kerak emas):

```powershell
.venv\Scripts\python -m qoldiq takliflar
```

**2. OpenRouter.** openrouter.ai'da kalit yarating va uni `.env` ga `OPENROUTER_API_KEY` sifatida yozing. Modellarni `QOLDIQ_MODEL` va `QOLDIQ_FALLBACK_MODEL` bilan almashtirish mumkin. Kalit faqat savollarga javob berish uchun kerak: ertalabki takliflar va tugmalar usiz ham ishlaydi. Tekshirish:

```powershell
.venv\Scripts\python -m qoldiq ask "Sergelida nima sotilmay yotibdi?"
```

**3. Telegram bot.** @BotFather'da bot yarating va tokenni `TELEGRAM_BOT_TOKEN` ga yozing. Botni ishga tushirib, unga `/start` yuboring: bot chat ID'ingizni ko'rsatadi. Uni `MANAGER_CHAT_IDS` ga yozing (bir nechta bo'lsa, vergul bilan) va botni qayta ishga tushiring.

```powershell
.venv\Scripts\python -m qoldiq bot
```

Bot buyruqlari: `/takliflar`, `/hisobot`, `/bekor`, `/help`.

**4. MoySklad.** «Настройки → Токены» bo'limida token oling va uni `MOYSKLAD_TOKEN` ga yozing. Shundan keyin agent demo o'rniga haqiqiy ma'lumot bilan ishlaydi. Yangi sinov akkauntini demo ma'lumot bilan to'ldirish mumkin: 5 ombor, 53 tovar va o'tgan sanali hujjatlar yaratiladi.

```powershell
.venv\Scripts\python scripts\seed_moysklad.py
.venv\Scripts\python scripts\seed_moysklad.py --yes
```

Birinchi buyruq faqat nima yaratilishini ko'rsatadi, ikkinchisi yozadi. Skriptni ishlab turgan akkauntda emas, faqat sinov akkauntida ishlating. Sinov akkauntida «Основной склад» bo'lsa, uni arxivlang: aks holda u ham filial sifatida ko'rinadi.

**5. Google Sheets** (ixtiyoriy). Service account yarating va JSON faylining yo'lini `GOOGLE_SERVICE_ACCOUNT_FILE` ga yozing. Jadval ID'sini `GOOGLE_SHEET_ID` ga yozing. Jadvalni service account e-mailiga muharrir sifatida ulashing. Agent «Ko'chirishlar» varag'ini o'zi yaratadi.

**6. MCP (Claude Desktop).** `claude_desktop_config.json` ga quyidagini qo'shing (yo'llarni o'zingiznikiga moslang):

```json
{
  "mcpServers": {
    "qoldiq": {
      "command": "C:\\yo'l\\moysklad-stock-transfer-agent\\.venv\\Scripts\\python.exe",
      "args": ["-m", "qoldiq", "mcp"],
      "env": { "PYTHONPATH": "C:\\yo'l\\moysklad-stock-transfer-agent" }
    }
  }
}
```

## Testlar

```powershell
.venv\Scripts\python -m pytest
```

104 ta test bor, ularning hech biri internetga chiqmaydi. Ular quyidagilarni tekshiradi:

- engine qoidalari;
- MoySklad mijozini soxta API'ga qarshi: tiyin → so'm, qaytarishlar, 429 da kutib qayta urinish, sahifalash, parallel so'rovlar, vaqt chegarasi va qoralama hujjat tanasi;
- ikki marta bosish himoyasi;
- soxta OpenRouter mijozi bilan tool-calling tsikli (zaxira model, 402 «kredit tugagan», 200 javob ichidagi xato);
- seed skripti yaratgan hujjatlar demo raqamlarini aynan qayta tiklashi;
- Make versiyasining barcha oqimlari va yig'ilgan skriptning o'zi, Make'dagidek funksiya ichida.

## Make versiyasi (serversiz)

Xuddi shu botni server ijaraga olmasdan Make'da ishlatish mumkin. Make har bir Telegram xabari kelganda shu koddan yig'ilgan bitta Python skriptni ishga tushiradi, holat esa Make Data store'da saqlanadi. Bu yo'l Make Code modulini talab qiladi, u esa faqat pullik tariflarda bor. Qadamma-qadam qo'llanma: [make/README.md](make/README.md).

## No-code avtomatlashtirishlar

Xuddi shu to'qima tarmoq uchun n8n va Make'da qurilgan ikki ish [automations/](automations/) papkasida:

- **n8n:** har kuni 09:00 da MoySklad'dan har bir filialda tugagan va kam qolgan tovarlarni Telegram'ga yuboradi.
- **Make:** Telegram buyurtma boti. Buyurtmalarni Google Sheets'ga yozadi, menejer ularni tugma bilan tasdiqlaydi.

## Cheklovlar

- O'lik qoldiq MoySklad'ning «дней на складе» (`stockDays`) ko'rsatkichiga tayanadi. Bu ko'rsatkich bo'lmasa, tovar o'lik deb hisoblanmaydi, ya'ni agent ehtiyotkorlik tomonini tanlaydi.
- Yo'l xarajati va logistika hisobga olinmaydi. Mayda qatorlar filtri shuning uchun bor.
- Savdo `profit/byvariant` hisobotidan olinadi. Bu hisobot qaytarishlarni ayirgan holda sotilgan sonni beradi.
- Bir taklifda eng ko'pi 20 qator, bir yuborishda eng ko'pi 15 yo'nalish bo'ladi. Qolganlari keyingi kuni keladi.

## Tuzilishi

```
qoldiq/
  engine.py        qoidalar va takliflar (sof Python)
  sources/         moysklad.py (JSON API), demo.py (to'qima tarmoq)
  tools.py         7 ta faqat-o'qish vositasi (agent va MCP uchun umumiy)
  agent.py         OpenRouter orqali tool-calling tsikli
  agent_http.py    o'sha tsikl oddiy HTTP orqali (Make versiyasi uchun)
  prompt.py        ikkala tsikl uchun umumiy prompt va xato matnlari
  bot.py           Telegram: kartalar, tugmalar, tahrir, savollar, kunlik jadval
  botcore.py       bot va Make versiyasi uchun umumiy matnlar, tugmalar, tahrir qoidalari
  make_app.py      Make versiyasi: bitta ishga tushirish = bitta Telegram yangilanishi
  tg.py            Telegram Bot API mijozi (Make versiyasi uchun)
  storage.py       SQLite: takliflar, qarorlar, savollar, haftalik statistika
  sheets.py        Google Sheets jurnali
  mcp_server.py    MCP server (stdio)
scripts/           make_demo.py, seed_moysklad.py
make/              Make versiyasi: yig'ilgan skript, build.py, qo'llanma
automations/       n8n workflow va Make blueprint (no-code ishlar)
tests/
```
