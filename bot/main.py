import asyncio
import hashlib
import re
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
from bot.services.locks import UserLocks
from bot.services.nutrition import NutritionTable
from bot.services.vision import VisionClient

if TYPE_CHECKING:
    from aiohttp import web

log = structlog.get_logger()

COMMANDS = ("start", "diary", "profile", "reminders", "premium", "lang", "help", "privacy", "paysupport")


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

    async def cron_tick(request: "web.Request") -> "web.Response":
        import hmac

        from bot.db.session import make_sessionmaker
        from bot.services.reminders import run_tick

        given = request.headers.get("X-Cron-Secret", "")
        if not cron_secret or not hmac.compare_digest(given, cron_secret):
            return web.Response(status=401, text="unauthorized")
        res = await run_tick(bot, make_sessionmaker(dp["engine"]), settings)
        return web.json_response({"morning": res.morning, "evening": res.evening, "skipped": res.skipped,
                                  "blocked": res.blocked, "errors": len(res.errors)})

    dp.startup.register(on_startup)
    app = web.Application()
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


async def run_polling(bot: Bot, dp: Dispatcher) -> None:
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
    else:
        asyncio.run(run_polling(bot, dp))


if __name__ == "__main__":
    main()
