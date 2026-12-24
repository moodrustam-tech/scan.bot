import asyncio
import sys
import hashlib
import re
import time
from typing import TYPE_CHECKING

import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from bot.config import RunMode, Settings, get_settings
from bot.db.session import make_engine, make_sessionmaker
from bot.handlers import build_router
from bot.i18n import LANGS, LOCALES
from bot.log_setup import setup_logging
from bot.middlewares import DbSessionMiddleware, UserMiddleware
from bot.services import reminders
from bot.services.locks import UserLocks
from bot.services.nutrition import NutritionTable
from bot.services.vision import VisionClient

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from aiohttp import web

log = structlog.get_logger()

COMMANDS = ("start", "diary", "profile", "reminders", "premium", "lang", "help", "privacy", "paysupport")

# GitHub's hourly cron really fires every 4-8 h, so the server checks for due reminders itself.
REMINDER_EVERY_S = 600
ALERT_EVERY_S = 6 * 3600  # the same Claude account problem is reported to the admins this often


def admin_alerter(bot: Bot, settings: Settings) -> "Callable[[str], Awaitable[None]]":
    sent_at: dict[str, float] = {}

    async def alert(problem: str) -> None:
        now = time.monotonic()
        if problem in sent_at and now - sent_at[problem] < ALERT_EVERY_S:
            return
        sent_at[problem] = now  # before sending: parallel failures must not send copies
        delivered = False
        for admin_id in settings.admin_id_set:
            try:
                await bot.send_message(admin_id, f"🚨 Анализ фото не работает: {problem}", request_timeout=10)
                delivered = True
            except Exception:  # an alert must never break the reply to the user
                log.warning("admin_alert_failed", admin_id=admin_id, exc_info=True)
        if not delivered:
            del sent_at[problem]  # try again on the next failure

    return alert


def build_dispatcher(settings: Settings) -> Dispatcher:
    engine = make_engine(settings.database_url)
    if not settings.anthropic_api_key.get_secret_value():
        log.warning("anthropic_api_key_missing", hint="set ANTHROPIC_API_KEY in .env; photo analysis will fail")
    if settings.premium_price_stars > 0 and not settings.admin_id_set:
        log.warning("admin_ids_missing", hint="set ADMIN_IDS: /paysupport requests and /refund need an admin")
    vision = VisionClient(
        api_key=settings.anthropic_api_key.get_secret_value(),
        model=settings.claude_model,
        timeout_s=settings.vision_timeout_s,
        retries=settings.vision_retries,
        effort=settings.claude_effort,
        refusal_fallback=settings.claude_refusal_fallback,
        nutrition=NutritionTable.load(),
    )
    dp = Dispatcher(storage=MemoryStorage(), settings=settings, engine=engine, vision=vision, locks=UserLocks())
    dp.update.middleware(DbSessionMiddleware(make_sessionmaker(engine)))
    dp.update.middleware(UserMiddleware())
    dp.include_router(build_router())

    async def _on_shutdown() -> None:
        await engine.dispose()

    dp.shutdown.register(_on_shutdown)
    return dp


async def set_commands(bot: Bot) -> None:
    for code in LANGS:
        cmds = [BotCommand(command=c, description=LOCALES[code][f"cmd_{c}"]) for c in COMMANDS]
        await bot.set_my_commands(cmds, language_code=code)
    await bot.set_my_commands(
        [BotCommand(command=c, description=LOCALES["en"][f"cmd_{c}"]) for c in COMMANDS]
    )


_TG_SECRET_OK = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def telegram_secret(raw: str) -> str | None:
    """Telegram allows only A-Z a-z 0-9 _ - in secret_token (Render's generated values are
    base64 with + / =), so anything else is hashed into an allowed form."""
    if not raw:
        return None
    return raw if _TG_SECRET_OK.match(raw) else hashlib.sha256(raw.encode()).hexdigest()


def build_webhook_app(bot: Bot, dp: Dispatcher, settings: Settings) -> "web.Application":
    from aiohttp import web
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

    if not settings.webhook_base_url:
        raise SystemExit("RUN_MODE=webhook needs WEBHOOK_BASE_URL (on Render it comes from RENDER_EXTERNAL_URL)")
    secret = telegram_secret(settings.webhook_secret.get_secret_value())
    dp["vision"].on_account_problem = admin_alerter(bot, settings)

    async def on_startup(bot: Bot) -> None:
        await set_commands(bot)
        url = settings.webhook_base_url.rstrip("/") + settings.webhook_path
        # Keep pending updates: on Render's free plan the service sleeps when idle, and the
        # message that wakes it up is waiting in that queue.
        await bot.set_webhook(url, secret_token=secret, drop_pending_updates=False,
                              allowed_updates=dp.resolve_used_update_types())
        log.info("webhook_set", url=url)

    async def health(_request: "web.Request") -> "web.Response":
        return web.Response(text="ok")

    cron_secret = settings.cron_secret.get_secret_value()

    tick_lock = asyncio.Lock()  # the timer and /cron/tick must not send the same reminder twice

    async def tick() -> "reminders.TickResult":
        async with tick_lock:
            return await reminders.run_tick(bot, make_sessionmaker(dp["engine"]), settings)

    async def reminder_loop() -> None:
        while True:
            try:
                await tick()
            except Exception:
                log.exception("reminder_tick_failed")
            await asyncio.sleep(REMINDER_EVERY_S)

    async def reminder_timer(_app: "web.Application") -> "AsyncIterator[None]":
        task = asyncio.create_task(reminder_loop())
        yield
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def cron_tick(request: "web.Request") -> "web.Response":
        import hmac

        given = request.headers.get("X-Cron-Secret", "")
        if not cron_secret or not hmac.compare_digest(given, cron_secret):
            return web.Response(status=401, text="unauthorized")
        res = await tick()
        return web.json_response({"morning": res.morning, "evening": res.evening, "skipped": res.skipped,
                                  "blocked": res.blocked, "errors": len(res.errors)})

    dp.startup.register(on_startup)
    app = web.Application()
    app.cleanup_ctx.append(reminder_timer)
    app.router.add_post("/cron/tick", cron_tick)
    app.router.add_get("/", health)
    app.router.add_get("/healthz", health)
    # handle_in_background (default): Telegram gets 200 at once, the photo is analysed afterwards.
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=settings.webhook_path)
    setup_application(app, dp, bot=bot)
    return app


def run_webhook(bot: Bot, dp: Dispatcher, settings: Settings) -> None:
    from aiohttp import web

    app = build_webhook_app(bot, dp, settings)
    log.info("webhook_listening", host=settings.web_host, port=settings.web_port)
    web.run_app(app, host=settings.web_host, port=settings.web_port, print=None)


# Exit code when polling is refused because the bot already runs on the server (webhook set).
# run_bot.ps1 stops restarting on this code.
WEBHOOK_ACTIVE_EXIT = 3


class WebhookActiveError(RuntimeError):
    """Polling would delete the server's webhook: the production bot would stop getting messages."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self.url = url


async def ensure_no_webhook(bot: Bot, force: bool = False) -> None:
    """Refuse polling while a webhook is set (the bot runs on Render).

    Polling starts with delete_webhook, which silently takes messages away from the server;
    this is how the bot went quiet on 2026-11-29. If Telegram can't be asked, we don't start either.
    """
    info = await bot.get_webhook_info()
    if info.url and not force:
        raise WebhookActiveError(info.url)
    if info.url:
        log.warning("polling_forced_webhook_removed", webhook=info.url)


async def run_polling(bot: Bot, dp: Dispatcher, force: bool = False) -> None:
    try:
        await ensure_no_webhook(bot, force)
    except BaseException:
        await bot.session.close()
        raise
    await bot.delete_webhook(drop_pending_updates=False)
    await set_commands(bot)
    log.info("polling_started")
    await dp.start_polling(bot)


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_json)
    bot = Bot(
        settings.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = build_dispatcher(settings)
    if settings.run_mode == RunMode.WEBHOOK:
        run_webhook(bot, dp, settings)
        return
    try:
        asyncio.run(run_polling(bot, dp, force=settings.force_polling))
    except WebhookActiveError as e:
        log.error("polling_refused_webhook_active", webhook=e.url,
                  hint="the bot runs on the server; do not start it on this computer "
                       "(set FORCE_POLLING=true only to move the bot off the server on purpose)")
        print(f"Бот НЕ запущен: он уже работает на сервере ({e.url}). "
              "Запуск на этом компьютере отключил бы сервер. "
              "Если вы сознательно переносите бота с сервера, поставьте FORCE_POLLING=true.",
              file=sys.stderr)
        sys.exit(WEBHOOK_ACTIVE_EXIT)


if __name__ == "__main__":
    main()
