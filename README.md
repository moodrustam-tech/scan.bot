# FoodScan — Telegram-бот: КБЖУ по фото еды

Пользователь присылает фото блюда. Бот отвечает, что это за блюдо, из каких ингредиентов оно состоит и сколько примерно весит порция. Он показывает калории, белки, жиры, углеводы, сахар, клетчатку и натрий, оценивает гликемическую нагрузку, пользу и риски и ставит оценку «под вашу цель» от 1 до 10.

Анализ делает Claude (Anthropic API). Калории затем перепроверяются по справочной таблице продуктов.

- 🇷🇺 🇺🇿 🇬🇧 Русский, узбекский (латиница) и английский.
- 📸 Фото, альбом до 4 фото или изображение файлом. Подпись («~300 г», «без масла») учитывается при анализе.
- ✏️ Исправить название или вес, 🔄 пересчитать на другую порцию (×0.5–×2), ➕ добавить в дневник.
- 📖 `/diary`: записи за сегодня и прогресс к дневной норме (формула Миффлина — Сан Жеора), а также последние 7 дней.
- ⏳ Бесплатный лимит анализов в день и готовое место для подключения подписки.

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
| `MAX_FILE_MB` | `10` | Максимальный размер фото |
| `DATABASE_URL` | SQLite в `var/` | Для PostgreSQL: `postgresql+asyncpg://user:pass@host:5432/foodscan` |
| `RUN_MODE` | `polling` | `polling` или `webhook` (см. ниже) |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `false` | На сервере удобнее `LOG_JSON=true` |

Имя «FoodScan» в приветствии меняется в `bot/i18n/*.json`, ключ `welcome`.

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
