from datetime import UTC, datetime, timedelta

import pytest

from bot.config import Settings
from bot.db.models import User
from bot.db.repo import UsageRepo
from bot.handlers import photo
from bot.i18n import Translator
from bot.services.entitlements import Quota, consume, entitlements_for, has_active_plan, quota
from bot.services.locks import UserLocks
from bot.services.schemas import FoodAnalysis
from bot.services.vision import VisionError
from tests.fakes import EMPTY_PLATE, PLOV
from tests.test_handlers_photo import fake_bot, fake_vision, photo_message

TR = Translator("ru")
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)


def settings(**kw) -> Settings:
    return Settings(bot_token="1:x", **{"free_daily_limit": 3, **kw})


# ---------- plans ----------

def test_free_user_gets_daily_limit():
    e = entitlements_for(User(id=1, plan="free"), settings(), NOW)
    assert (e.plan, e.daily_limit) == ("free", 3)


def test_zero_limit_means_unlimited():
    assert entitlements_for(User(id=1, plan="free"), settings(free_daily_limit=0)).daily_limit is None


def test_admins_are_unlimited():
    s = settings(admin_ids=" 1, 2 ")
    assert s.admin_id_set == {1, 2}
    assert entitlements_for(User(id=2, plan="free"), s).plan == "admin"
    with pytest.raises(ValueError):
        settings(admin_ids="1,abc")


@pytest.mark.parametrize("until,active", [
    (None, True),
    (NOW + timedelta(days=1), True),
    (NOW - timedelta(seconds=1), False),
    ((NOW + timedelta(days=1)).replace(tzinfo=None), True),  # SQLite returns naive UTC
])
def test_premium_subscription_hook(until, active):
    u = User(id=1, plan="premium", plan_until=until)
    assert has_active_plan(u, NOW) is active
    assert (entitlements_for(u, settings(), NOW).daily_limit is None) is active


def test_unknown_plan_is_free():
    assert has_active_plan(User(id=1, plan="gold"), NOW) is False


def test_quota_properties():
    assert Quota(2, 3).allowed and Quota(2, 3).remaining == 1
    assert not Quota(3, 3).allowed and Quota(5, 3).remaining == 0
    assert Quota(99, None).allowed and Quota(99, None).remaining is None


# ---------- counter ----------

async def test_counter_is_per_local_day(session, user):
    s = settings()
    late = datetime(2026, 11, 16, 18, 30, tzinfo=UTC)  # 23:30 in Tashkent
    after_midnight = datetime(2026, 11, 16, 19, 30, tzinfo=UTC)  # 00:30 next day
    await consume(session, user, s, late)
    await consume(session, user, s, late)
    assert (await quota(session, user, s, late)).used == 2
    q = await quota(session, user, s, after_midnight)
    assert q.used == 0 and q.allowed


async def test_usage_repo(session, user):
    r = UsageRepo(session)
    day = NOW.date()
    assert await r.get(user.id, day) == 0
    assert await r.increment(user.id, day) == 1
    assert await r.increment(user.id, day) == 2


# ---------- photo handler ----------

async def run(msg, state, session, user, vision, s, locks=None):
    await photo.on_photo(msg, fake_bot(), state, session, user, TR, s, vision, locks or UserLocks())


async def test_limit_blocks_before_any_work(state, session, user):
    s = settings(free_daily_limit=2)
    for _ in range(2):
        await consume(session, user, s)
    msg, _ = photo_message()
    vision, locks = fake_vision(FoodAnalysis.model_validate(PLOV)), UserLocks()
    await run(msg, state, session, user, vision, s, locks)
    assert "бесплатные анализы закончились (2 в день)" in msg.reply.call_args.args[0]
    vision.analyze_photos.assert_not_awaited()
    assert locks.acquire(user.id)  # lock released


@pytest.mark.parametrize("result", [PLOV, EMPTY_PLATE])
async def test_successful_answers_are_counted(state, session, user, result):
    s = settings(free_daily_limit=10)
    msg, status = photo_message()
    await run(msg, state, session, user, fake_vision(FoodAnalysis.model_validate(result)), s)
    assert (await quota(session, user, s)).used == 1
    assert "Осталось анализов" not in status.edit_text.call_args.args[0]  # plenty left: no nagging


async def test_failures_are_not_counted(state, session, user):
    s = settings()
    msg, _ = photo_message()
    await run(msg, state, session, user, fake_vision(error=VisionError("unavailable")), s)
    assert (await quota(session, user, s)).used == 0


async def test_footer_when_few_left_and_unlimited_admin(state, session, user):
    s = settings(free_daily_limit=3)
    msg, status = photo_message()
    await run(msg, state, session, user, fake_vision(FoodAnalysis.model_validate(PLOV)), s)
    assert "Осталось анализов сегодня: 2 из 3" in status.edit_text.call_args.args[0]

    admin = settings(free_daily_limit=1, admin_ids=str(user.id))
    for _ in range(3):
        msg, status = photo_message()
        await run(msg, state, session, user, fake_vision(FoodAnalysis.model_validate(PLOV)), admin)
        assert "Осталось" not in status.edit_text.call_args.args[0]
    assert (await quota(session, user, admin)).used == 4  # still counted, for stats
