# ОшМетр (FoodScan) — Telegram-бот: КБЖУ по фото еды

Пользователь присылает фото блюда. Бот отвечает, что это за блюдо, из каких ингредиентов оно состоит и сколько примерно весит порция. Он показывает калории, белки, жиры, углеводы, сахар, клетчатку и натрий, оценивает гликемическую нагрузку, пользу и риски и ставит оценку «под вашу цель» от 1 до 10.

Анализ делает Claude (Anthropic API). Калории затем перепроверяются по справочной таблице продуктов.

- 🇷🇺 🇺🇿 🇬🇧 Русский, узбекский (латиница) и английский.
- 📸 Фото, альбом до 4 фото или изображение файлом. Подпись («~300 г», «без масла») учитывается при анализе.
- ✏️ Исправить название или вес, 🔄 пересчитать на другую порцию (×0.5–×2), ➕ добавить в дневник.
- 📖 `/diary`: записи за сегодня и прогресс к дневной норме (формула Миффлина — Сан Жеора), а также последние 7 дней.
- ⏳ Бесплатный лимит анализов в день и готовое место для подключения подписки.
- 📤 Кнопка «Поделиться» под результатом: когда приглашённый друг пришлёт первое фото еды, оба получают +3 фото сверх лимита.

---

## Быстрый старт за 5 минут

### 1. Токен бота
1. Откройте в Telegram [@BotFather](https://t.me/BotFather) и отправьте `/newbot`.
2. Введите отображаемое имя, например `Ош-метр · КБЖУ по фото`.
3. Введите username: латиница, цифры и `_`, обязательно с окончанием `bot`, например `oshmeter_bot`.
4. BotFather пришлёт токен вида `123456789:AA...`. Это пароль от бота, никому его не показывайте.

### 2. Ключ Claude API
1. Зайдите на [console.anthropic.com](https://console.anthropic.com), откройте **API Keys** и нажмите **Create Key**.
2. В разделе **Billing** пополните баланс и **сразу задайте месячный лимит расходов**.

### 3. Настройка
Скопируйте шаблон:

```bash
cp .env.example .env
```

На Windows вместо `cp` используйте `copy .env.example .env`.

Откройте `.env` и заполните как минимум:

```ini
BOT_TOKEN=123456789:AA...
ANTHROPIC_API_KEY=sk-ant-...
ADMIN_IDS=ваш_telegram_id   # узнать у @userinfobot; для вас лимит не действует
```

### 4. Запуск

**Через Docker (рекомендуется):**
```bash
docker compose up -d --build
docker compose logs -f
```

**Без Docker (Python 3.12):**

Linux / macOS:
```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python -m bot.main
```

Windows (PowerShell):
```bash
py -3.12 -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m bot.main
```

Напишите боту `/start` и пришлите фото еды.

---

## Настройки (`.env`)

| Переменная | По умолчанию | Что делает |
|---|---|---|
| `BOT_TOKEN` | — | Токен от @BotFather (обязательно) |
| `ANTHROPIC_API_KEY` | — | Ключ Claude API (обязательно) |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Модель. `claude-sonnet-5-5` дешевле примерно вдвое, `claude-haiku-5-5` ещё дешевле, но менее точна |
| `CLAUDE_EFFORT` | `low` | `low`, `medium` или `high`. Чем выше, тем глубже анализ, но дольше ответ и дороже |
| `CLAUDE_REFUSAL_FALLBACK` | `true` | Если модель откажется отвечать, API повторит запрос на запасной модели. Для haiku ставьте `false` |
| `VISION_TIMEOUT_S` / `VISION_RETRIES` | `45` / `2` | Таймаут одного запроса и число повторов (паузы 1 с, затем 2 с) |
| `FREE_DAILY_LIMIT` | `5` | Бесплатных анализов в день; `0` отключает лимит |
| `ADMIN_IDS` | пусто | Telegram ID без лимита, через запятую |
| `TIMEZONE` | `Asia/Tashkent` | Часовой пояс, по которому считается «сегодня» в дневнике и лимите |
| `PREMIUM_PRICE_STARS` / `PREMIUM_DAYS` | `300` / `30` | Цена премиума в Telegram Stars за период; `0` выключает премиум |
| `MAX_FILE_MB` | `10` | Максимальный размер фото |
| `DATABASE_URL` | SQLite в `var/` | Для PostgreSQL: `postgresql+asyncpg://user:pass@host:5432/foodscan` |
| `RUN_MODE` | `polling` | `polling` или `webhook` (см. ниже) |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `false` | На сервере удобнее `LOG_JSON=true` |

Имя «ОшМетр» в приветствии меняется в `bot/i18n/*.json`, ключ `welcome`. Имя и описания профиля в Telegram: `docs/brand/telegram-profile.json`.

---

## Премиум за Telegram Stars

Telegram требует оплачивать цифровые услуги в ботах звёздами (валюта `XTR`). Платёжный провайдер и договор с банком не нужны.

- **Как покупает пользователь.** `/premium` → кнопка «⭐ Оформить» → Telegram показывает счёт → оплата. Бот проверяет счёт перед списанием: плательщик, цена и валюта должны совпадать. После оплаты бот продлевает `plan_until` на `PREMIUM_DAYS` дней.
- **Продление.** Автоматического продления нет. Повторная покупка до окончания срока добавляет дни к текущему сроку.
- **Где ещё есть кнопка.** Когда бесплатный лимит исчерпан, бот сразу предлагает оформить премиум.
- **Повторы от Telegram.** Каждый платёж сохраняется в таблице `payments` с уникальным `charge_id`, поэтому если Telegram пришлёт одно и то же обновление дважды, срок не продлится второй раз.
- **`/paysupport <текст>`** — обращение по оплате; по правилам Telegram эта команда обязательна для ботов, которые продают за Stars. Обращение приходит всем `ADMIN_IDS`. Администратор отвечает командой `/answer <user_id> <текст>`.
- **`/refund <charge_id>`** (только для администраторов) возвращает звёзды через Telegram и снимает купленные дни. `charge_id` есть в логе `payment_ok`.
- **Вывод звёзд:** @BotFather → ваш бот → Bot Settings → Monetization / Fragment. Курс и комиссии смотрите в правилах Telegram.

---

## Постоянная работа на Windows

Скрипт `run_bot.ps1` применяет миграции, запускает бота и перезапускает его через 10 секунд после любого падения. Лог пишется в `var\bot.log`; когда файл вырастает больше 5 МБ, старый лог переименовывается в `bot.log.1`. Скрипт не даст запустить вторую копию бота.

Скрипт запускает задача **«FoodScan bot»** в Планировщике заданий Windows: при входе в систему, скрыто, без ограничения по времени. Кроме того, задача срабатывает каждые 5 минут: если скрипт работает, повторный запуск ничего не делает; если скрипт завершился вместе с ботом (например, его окно консоли закрылось), бот поднимется в течение 5 минут.

Пересоздать задачу (PowerShell, из папки проекта):
```bash
$u="$env:USERDOMAIN\$env:USERNAME"; $d=(Get-Location).Path; Register-ScheduledTask -TaskName "FoodScan bot" -Force -Action (New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$d\run_bot.ps1`"" -WorkingDirectory $d) -Trigger @((New-ScheduledTaskTrigger -AtLogOn -User $u), (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5))) -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -MultipleInstances IgnoreNew -StartWhenAvailable) -Principal (New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive)
```

Управление (PowerShell):

```bash
Get-ScheduledTask -TaskName "FoodScan bot"
```

```bash
Start-ScheduledTask -TaskName "FoodScan bot"
```

Остановка: сначала задача, потом процесс бота.
```bash
Stop-ScheduledTask -TaskName "FoodScan bot"; Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? CommandLine -like '*-m bot.main*' | % { Stop-Process -Id $_.ProcessId -Force }
```

Удалить автозапуск:
```bash
Unregister-ScheduledTask -TaskName "FoodScan bot" -Confirm:$false
```

После изменения `.env` или кода бота нужно перезапустить: остановите и снова запустите задачу.

> Бот работает, только пока компьютер включён, не спит и подключён к интернету. Чтобы бот был доступен 24/7, разверните его на VPS (ниже).

---

## Деплой на Render.com (бесплатно, через GitHub)

Пошаговая инструкция на узбекском: [docs/deploy-render.md](docs/deploy-render.md). Коротко: бот работает как Web Service в режиме webhook (`RUN_MODE=webhook`), собирается из `Dockerfile`, порт и адрес берёт из `PORT` и `RENDER_EXTERNAL_URL`, а данные хранит во внешнем PostgreSQL (на бесплатном тарифе нет диска). Готовый Blueprint: [render.yaml](render.yaml).

---

## Деплой на VPS (Ubuntu 22.04/24.04)

Хватит самого маленького сервера: 1 vCPU и 1 ГБ RAM.

```bash
# 1. Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER && newgrp docker

# 2. Код: через git или копированием папки (без .venv и var)
scp -r foodscan user@SERVER:~/foodscan     # команда для вашего компьютера
cd ~/foodscan

# 3. Секреты
cp .env.example .env && nano .env && chmod 600 .env

# 4. Запуск. restart: unless-stopped поднимет бота после перезагрузки сервера
docker compose up -d --build
docker compose logs -f --tail=100
```

**Обновление:** скопируйте новый код и выполните `docker compose up -d --build`. Миграции БД применяются автоматически при старте (`alembic upgrade head`).

**Резервная копия SQLite.** База лежит в docker-томе `foodscan-data`:
```bash
docker compose exec bot python -c "import sqlite3; sqlite3.connect('var/foodscan.db').backup(sqlite3.connect('var/backup.db'))"
docker compose cp bot:/app/var/backup.db ./backup-$(date +%F).db
```

**Webhook вместо polling** (необязательно, нужен домен и HTTPS):
1. В `.env` задайте `RUN_MODE=webhook`, `WEBHOOK_BASE_URL=https://bot.example.com` и длинный случайный `WEBHOOK_SECRET`.
2. В `docker-compose.yml` раскомментируйте `ports: "8080:8080"`.
3. Поставьте перед ботом Caddy или nginx с TLS. Для Caddy достаточно строки `bot.example.com { reverse_proxy localhost:8080 }`.

> ⚠️ Запускайте **ровно один экземпляр** бота. Блокировка «один анализ за раз», сборка альбомов и состояния диалогов (FSM) хранятся в памяти процесса. После перезапуска незавершённое «✏️ Исправить» сбрасывается, данные в БД сохраняются.

---

## Как устроено

```
bot/
  main.py              запуск: polling или webhook, сборка Dispatcher
  config.py            настройки из .env (pydantic-settings)
  handlers/            common (/start, /help, /privacy, /delete_me), profile, onboarding,
                       diary, photo (анализ), results (кнопки под карточкой, исправления)
  middlewares/         сессия БД на апдейт, загрузка пользователя и переводчика, сборка альбомов
  services/
    vision.py          запрос к Claude: строгая JSON-схема, таймаут, повторы, отказы
    nutrition.py       сверка КБЖУ по data/nutrition_basic.json (правило 25%)
    image.py           проверка, сжатие до 1568 px, удаление EXIF
    entitlements.py    лимиты и тарифы (сюда подключается подписка)
    diary.py, norms.py, profile.py, corrections.py, schemas.py
  db/                  модели SQLAlchemy 2.0 и репозитории
  i18n/                ru.json, uz.json, en.json
prompts/analyze_food.md   системный промпт со схемой и примерами
data/nutrition_basic.json  90 продуктов: значения на 100 г
migrations/                Alembic
```

**Точность.**
- Модель возвращает диапазоны веса порции и калорий, а не одно число. В каждой карточке есть дисклеймер о погрешности ±20–30%.
- При уверенности ниже 60% бот спрашивает, какое из похожих блюд на фото.
- Калории, белки, жиры и углеводы пересчитываются по таблице продуктов. Если таблица расходится с моделью больше чем на 25%, берётся табличное значение, а в лог пишется `nutrition_divergence`.
- Записи `nutrition_unknown_key` в логе подсказывают, какие продукты добавить в таблицу.

**Безопасность и приватность.**
- Секреты хранятся только в `.env`.
- Фото обрабатываются в памяти и не сохраняются. EXIF и геолокация удаляются до отправки.
- В БД попадают только результат анализа и `file_unique_id`.
- Подпись к фото передаётся модели как данные внутри отдельного блока, а не как инструкция.
- `/delete_me` удаляет все данные пользователя.

---

## Тесты

Запуск на Linux / macOS:
```bash
pip install -r requirements-dev.txt
pytest --cov=bot
```

Запуск на Windows:
```bash
.\.venv\Scripts\python.exe -m pytest --cov=bot
```

Claude и Telegram в тестах заменены заглушками: тесты ничего не стоят и не требуют ключей. `tests/test_e2e.py` проходит весь путь пользователя через настоящий Dispatcher:
1. `/start` и выбор языка.
2. Плов, добавление в дневник, `/diary`.
3. Пустая тарелка.
4. Трижды битый JSON: бот сообщает об ошибке и продолжает работать.
5. Салат, затем срабатывание лимита.
6. `/delete_me`.

---

- [Чек-лист перед запуском](docs/launch-checklist.md)
- [Идеи для v2](docs/roadmap-v2.md)
