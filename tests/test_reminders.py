from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

from bot.config import Settings
from bot.db.models import Base, DiaryEntry, User
from bot.db.repo import UserRepo
from bot.db.session import make_engine, make_sessionmaker
from bot.handlers import reminders as rem_handlers
from bot.i18n import Translator
from bot.keyboards import RemCb
from bot.services.reminders import run_tick
from tests.conftest import make_call, make_message

SETTINGS = Settings(bot_token="1:x", timezone="Asia/Tashkent")  # UTC+5
TR = Translator("ru")


def at(hour_local: int, day: int = 6) -> datetime:
    return datetime(2026, 12, day, hour_local - 5, 0, tzinfo=UTC)


@pytest.fixture
async def maker(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'r.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield make_sessionmaker(engine)
    await engine.dispose()


async def add_user(maker, uid, morning=False, evening=False, **kw):
    async with maker() as s:
        s.add(User(id=uid, lang="ru", remind_morning=morning, remind_evening=evening, **kw))
        await s.commit()


async def add_entry(maker, uid, when, kcal=500):
    async with maker() as s:
        s.add(DiaryEntry(user_id=uid, title="Плов", eaten_at=when, portion_g=300, kcal=kcal,
                         protein_g=20, fat_g=25, carbs_g=50))
        await s.commit()


def fake_bot():
    bot = MagicMock()
    bot.send_message = AsyncMock()
    return bot


async def test_morning_summary_once_per_day(maker):
    await add_user(maker, 1, morning=True)
    await add_user(maker, 2)  # not subscribed
    await add_entry(maker, 1, at(13, day=5))
    await add_entry(maker, 1, at(19, day=5), kcal=700)
    bot = fake_bot()
    res = await run_tick(bot, maker, SETTINGS, now=at(9))
    assert res.morning == 1
    uid, text = bot.send_message.call_args.args
    assert uid == 1 and "1200 ккал" in text and "записей: 2" in text
    await run_tick(bot, maker, SETTINGS, now=at(10))  # later hourly call the same day
    assert bot.send_message.call_count == 1


async def test_morning_empty_diary_and_norm_line(maker):
    await add_user(maker, 1, morning=True)
    await add_user(maker, 3, morning=True, sex="male", age=30, height_cm=180, weight_kg=80, goal="lose",
                   activity="moderate")
    await add_entry(maker, 3, at(13, day=5))
    bot = fake_bot()
    await run_tick(bot, maker, SETTINGS, now=at(9))
    texts = {c.args[0]: c.args[1] for c in bot.send_message.call_args_list}
    assert "не было записей" in texts[1]
    assert "от вашей нормы" in texts[3]


async def test_nothing_outside_windows(maker):
    await add_user(maker, 1, morning=True, evening=True)
    bot = fake_bot()
    for h in (7, 8, 12, 15, 19, 23):
        await run_tick(bot, maker, SETTINGS, now=at(h))
    bot.send_message.assert_not_called()


async def test_evening_only_without_dinner(maker):
    await add_user(maker, 1, evening=True)
    await add_user(maker, 2, evening=True)
    await add_entry(maker, 1, at(13))  # lunch only
    await add_entry(maker, 2, at(18))  # dinner logged
    bot = fake_bot()
    res = await run_tick(bot, maker, SETTINGS, now=at(20))
    assert res.evening == 1 and res.skipped == 1
    assert bot.send_message.call_args.args[0] == 1


async def test_blocked_user_gets_reminders_disabled(maker):
    await add_user(maker, 1, morning=True, evening=True)
    bot = fake_bot()
    bot.send_message.side_effect = TelegramForbiddenError(SendMessage(chat_id=1, text="x"), "blocked")
    res = await run_tick(bot, maker, SETTINGS, now=at(9))
    assert res.blocked == 1
    async with maker() as s:
        u = await s.get(User, 1)
        assert not u.remind_morning and not u.remind_evening


async def test_toggle_command(session, user):
    repo = UserRepo(session)
    msg = make_message()
    await rem_handlers.cmd_reminders(msg, user, TR)
    kb = msg.answer.call_args.kwargs["reply_markup"]
    assert kb.inline_keyboard[0][0].text.startswith("☐")

    call = make_call()
    await rem_handlers.on_toggle(call, RemCb(kind="morning"), user, repo, TR)
    assert user.remind_morning is True and user.remind_evening is False
    kb = call.message.edit_reply_markup.call_args.kwargs["reply_markup"]
    assert kb.inline_keyboard[0][0].text.startswith("✅")
    await rem_handlers.on_toggle(call, RemCb(kind="morning"), user, repo, TR)
    assert user.remind_morning is False


async def test_cron_endpoint_requires_secret(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import main

    calls = []

    async def fake_tick(bot, maker, settings, now=None):
        calls.append(1)
        from bot.services.reminders import TickResult
        return TickResult(morning=2)

    monkeypatch.setattr("bot.services.reminders.run_tick", fake_tick)
    settings = Settings(bot_token="1:x", run_mode="webhook", webhook_base_url="https://x.example",
                        cron_secret="s3cret", database_url="sqlite+aiosqlite:///:memory:")
    dp = main.build_dispatcher(settings)
    app = main.build_webhook_app(MagicMock(), dp, settings)
    app.on_startup.clear()
    app.on_shutdown.clear()
    async with TestClient(TestServer(app)) as client:
        assert (await client.post("/cron/tick")).status == 401
        assert (await client.post("/cron/tick", headers={"X-Cron-Secret": "wrong"})).status == 401
        r = await client.post("/cron/tick", headers={"X-Cron-Secret": "s3cret"})
        assert r.status == 200 and (await r.json())["morning"] == 2
    assert calls == [1]


async def test_server_timer_ticks_by_itself_and_survives_errors(monkeypatch):
    import asyncio

    from bot import main

    calls, enough = [], asyncio.Event()

    async def flaky_tick(bot, maker, settings, now=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db is waking up")
        enough.set()

    monkeypatch.setattr("bot.services.reminders.run_tick", flaky_tick)
    monkeypatch.setattr(main, "REMINDER_EVERY_S", 0.01)
    settings = Settings(bot_token="1:x", run_mode="webhook", webhook_base_url="https://x.example",
                        database_url="sqlite+aiosqlite:///:memory:")
    app = main.build_webhook_app(MagicMock(), main.build_dispatcher(settings), settings)
    timer = app.cleanup_ctx[0](app)
    await anext(timer)
    await asyncio.wait_for(enough.wait(), 5)
    await anext(timer, None)  # shutdown cancels the timer
    stopped_at = len(calls)
    await asyncio.sleep(0.05)
    assert len(calls) == stopped_at
