# FoodScan botini Render.com'ga joylash (bepul tarif)

Bot Render'da **Web Service** sifatida ishlaydi: Telegram xabarlarni **webhook** orqali
yuboradi. Kod GitHub'dan olinadi va `Dockerfile` bo'yicha yig'iladi.

## Bepul tarifda nimani bilish kerak

| Cheklov | Bu bot uchun nimani anglatadi |
|---|---|
| 15 daqiqa so'rov bo'lmasa, servis "uxlab qoladi" | Uxlab qolgandan keyin kelgan birinchi xabarga javob **30–60 soniya** kechikadi. Xabar yo'qolmaydi: Telegram uni kutib turadi, bot uyg'ongach javob beradi. |
| Disk yo'q: qayta ishga tushganda fayllar o'chadi | SQLite ishlamaydi (foydalanuvchilar, kundalik o'chib ketadi). **Tashqi PostgreSQL shart**, pastda Neon. |
| Render'ning bepul PostgreSQL'i 30 kundan keyin o'chiriladi | Shuning uchun **Neon** (neon.tech) tavsiya qilinadi: bepul bazasi muddatsiz. |
| Oyiga 750 soat | Bitta servis uchun yetadi (oyda ~730 soat). |
| Xotira: 512 MB | Bot uchun yetarli. |

> Uyg'onish kechikishini xohlamasangiz, cron-job.org kabi bepul servis orqali har 10 daqiqada
> `https://<servis-nomi>.onrender.com/healthz` manziliga so'rov yuborib turing. Bu oyiga
> 750 soatdan oshmaydi.

---

## 1-qadam. Kompyuterdagi botni to'xtatish (muhim!)

Bitta bot tokeni bilan **faqat bitta** bot ishlashi mumkin. Kompyuterdagi bot (polling)
ishga tushganda webhook'ni o'chirib yuboradi va Render'dagi bot xabar olmay qoladi.
Render'dagi bot ishga tushishidan oldin PowerShell'da:

```powershell
Stop-ScheduledTask -TaskName "FoodScan bot"
Disable-ScheduledTask -TaskName "FoodScan bot"
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'bot\.main|run_bot' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

## 2-qadam. Bepul PostgreSQL (Neon)

1. https://neon.tech saytida ro'yxatdan o'ting, **New Project** bosing.
   Hudud: **Europe (Frankfurt)** (Render servisi bilan bir joyda, tezroq ishlaydi).
2. **Connect** oynasida **Connection pooling** tugmasini **o'chiring** (pooler manzili
   `-pooler` so'zi bilan bo'ladi, u bot bilan mos emas).
3. Ko'rsatilgan manzilni nusxalang. U shunday ko'rinadi:
   `postgresql://user:parol@ep-xxxx.eu-central-1.aws.neon.tech/neondb?sslmode=require`
   Uni o'zgartirmasdan `DATABASE_URL` ga qo'yasiz: bot uni o'zi kerakli ko'rinishga keltiradi.
   Jadvallar birinchi ishga tushishda avtomatik yaratiladi.

## 3-qadam. Kodni GitHub'ga yuklash

1. GitHub'da yangi repozitoriy yarating, **Private** qilib (tavsiya). README, .gitignore
   qo'shmang: ular loyihada bor.
2. Loyiha papkasida:

```bash
git add -A
git commit -m "Render.com uchun tayyorlash"
git remote add origin https://github.com/<login>/<repo>.git
git push -u origin main
```

`.env` (token va kalitlar), `.venv`, `var/` (baza, log) GitHub'ga **tushmaydi**: ular
`.gitignore` da. Sirlar faqat Render sozlamalarida turadi.

## 4-qadam. Render'da Web Service yaratish

1. https://render.com → **New** → **Web Service** → GitHub'ni ulang va repozitoriyni tanlang.
2. Sozlamalar:
   - **Name:** masalan `foodscan-bot` (manzil `https://foodscan-bot.onrender.com` bo'ladi)
   - **Region:** Frankfurt
   - **Branch:** main
   - **Language / Runtime:** **Docker** (Dockerfile avtomatik topiladi)
   - **Instance Type:** **Free**
3. **Environment Variables** bo'limiga qo'shing:

| Kalit | Qiymat |
|---|---|
| `BOT_TOKEN` | BotFather bergan token |
| `ANTHROPIC_API_KEY` | Claude API kaliti |
| `DATABASE_URL` | 2-qadamdagi Neon manzili |
| `RUN_MODE` | `webhook` |
| `WEBHOOK_SECRET` | ixtiyoriy uzun tasodifiy matn (Render'da **Generate** tugmasi bor) |
| `ADMIN_IDS` | sizning Telegram ID'ingiz (@userinfobot aytadi) |
| `LOG_JSON` | `true` |

   `WEBHOOK_BASE_URL` va `PORT` **kerak emas**: Render ularni o'zi beradi.
   Qolgan sozlamalar (`CLAUDE_MODEL`, `FREE_DAILY_LIMIT`, `PREMIUM_PRICE_STARS`, `TIMEZONE`, ...)
   `.env.example` dagi kabi; kiritmasangiz, standart qiymatlar ishlatiladi.
4. **Advanced** → **Health Check Path:** `/healthz`
5. **Deploy Web Service** bosing.

> Muqobil yo'l: **New → Blueprint** va repozitoriyni tanlasangiz, `render.yaml` dagi
> sozlamalar avtomatik qo'llanadi; faqat `BOT_TOKEN`, `ANTHROPIC_API_KEY`, `DATABASE_URL`,
> `ADMIN_IDS` ni kiritasiz.

## 5-qadam. Tekshirish

**Logs** bo'limida shu qatorlar chiqishi kerak:

```
INFO  [alembic.runtime.migration] Running upgrade  -> 0001, initial
... "event": "webhook_set", "url": "https://foodscan-bot.onrender.com/tg/webhook"
```

So'ng brauzerda `https://foodscan-bot.onrender.com/healthz` ni oching: `ok` chiqishi kerak.
Botga `/start` yozing va ovqat rasmini yuboring.

Telegram tomonini tekshirish (tokenni o'zingiznikiga almashtiring):
`https://api.telegram.org/bot<TOKEN>/getWebhookInfo`. `url` sizning Render manzilingiz
bo'lishi, `last_error_message` bo'lmasligi kerak.

## Yangilash

Kodni o'zgartirib `git push` qilsangiz, Render avtomatik qayta yig'adi va ishga tushiradi.
Baza migratsiyalari har ishga tushishda o'zi qo'llanadi.

## Muammolar

| Belgi | Sabab va yechim |
|---|---|
| Bot javob bermaydi, `getWebhookInfo` da `url` bo'sh | Kompyuterdagi bot hali ishlayapti va webhook'ni o'chiryapti. 1-qadamni bajaring, keyin Render'da **Manual Deploy → Restart**. |
| Logda `Conflict: terminated by other getUpdates` | Xuddi shu: boshqa joyda polling bot ishlayapti. |
| Logda `RUN_MODE=webhook needs WEBHOOK_BASE_URL` | Servis Web Service emas (masalan, Background Worker). Web Service yarating. |
| Logda `prepared statement ... does not exist` | Neon'ning pooler manzili ishlatilgan. `-pooler` siz manzilni oling. |
| Birinchi javob 1 daqiqa kechikadi | Bepul tarifda servis uxlagan edi. Yuqoridagi cron-job.org maslahatiga qarang. |
| Kompyuterdagi foydalanuvchilar va kundalik Render'da yo'q | Ular kompyuterdagi SQLite'da qolgan; yangi baza bo'sh boshlanadi. |

> ⚠️ Render'da **faqat bitta** instance bo'lsin (bepul tarifda shunday). Suratlarni navbat bilan
> tahlil qilish va dialog holatlari xotirada saqlanadi; qayta ishga tushganda tugallanmagan
> "✏️ Tuzatish" bekor bo'ladi, bazadagi ma'lumotlar saqlanadi.
