"""Hosting glue: Render's environment variables, hosted Postgres URLs, webhook app."""

from aiohttp.test_utils import TestClient, TestServer

from bot.config import RunMode, Settings
from bot.db.session import normalize_db_url
from bot.main import build_dispatcher, build_webhook_app, telegram_secret


def test_render_port_and_url(monkeypatch):
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://foodscan.onrender.com")
    s = Settings()
    assert s.web_port == 10000
    assert s.webhook_base_url == "https://foodscan.onrender.com"


def test_explicit_webhook_url_wins_over_render(monkeypatch):
    monkeypatch.setenv("WEBHOOK_BASE_URL", "https://bot.example.com")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://foodscan.onrender.com")
    assert Settings().webhook_base_url == "https://bot.example.com"


def test_defaults_without_render():
    s = Settings()
    assert s.web_port == 8080 and s.webhook_base_url == ""
    assert Settings(web_port=9000).web_port == 9000  # field name still works in code


def test_hosted_postgres_url_is_made_asyncpg_friendly():
    u, args = normalize_db_url("postgres://u:p@ep-x.neon.tech/db?sslmode=require&channel_binding=require")
    assert u.drivername == "postgresql+asyncpg"
    assert dict(u.query) == {}
    assert args == {"ssl": "require"}
    assert u.password == "p" and u.host == "ep-x.neon.tech" and u.database == "db"


def test_render_internal_postgres_url():
    u, args = normalize_db_url("postgresql://u:p@dpg-abc-a/foodscan")
    assert u.drivername == "postgresql+asyncpg" and args == {}


def test_sqlite_url_untouched():
    u, args = normalize_db_url("sqlite+aiosqlite:///./var/foodscan.db")
    assert u.drivername == "sqlite+aiosqlite" and args == {}


def test_telegram_secret():
    assert telegram_secret("") is None
    assert telegram_secret("abc_DEF-123") == "abc_DEF-123"
    hashed = telegram_secret("a+b/c==")
    assert hashed and len(hashed) == 64 and hashed.isalnum()


async def test_webhook_app_health_and_secret(tmp_path):
    settings = Settings(
        run_mode=RunMode.WEBHOOK,
        webhook_base_url="https://foodscan.onrender.com",
        webhook_secret="s3cret",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'w.db'}",
    )
    from aiogram import Bot

    bot = Bot("123456:TEST")
    dp = build_dispatcher(settings)
    app = build_webhook_app(bot, dp, settings)
    app.on_startup.clear()  # don't call Telegram (set_webhook) in tests
    app.on_shutdown.clear()
    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/healthz")).status == 200
        assert await (await client.get("/")).text() == "ok"
        # Wrong secret header is rejected before any update processing.
        r = await client.post(settings.webhook_path, json={"update_id": 1},
                              headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
        assert r.status == 401
    await bot.session.close()
