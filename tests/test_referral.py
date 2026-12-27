from urllib.parse import parse_qs, urlparse

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject

from bot.config import Settings
from bot.db.repo import AnalysisRepo
from bot.handlers import common, photo
from bot.i18n import Translator
from bot.keyboards import LangCb, result_kb
from bot.services.entitlements import consume, quota
from bot.services.locks import UserLocks
from bot.services.schemas import FoodAnalysis
from tests.conftest import make_call, make_message
from tests.fakes import EMPTY_PLATE, PLOV
from tests.test_handlers_photo import fake_bot, fake_vision, photo_message

TR = Translator("ru")
S = Settings(bot_token="1:x", free_daily_limit=2)


@pytest.fixture
async def friend(repo):
    u, _ = await repo.get_or_create(77, "ru")
    return u


async def start(user, repo, state, args):
    msg = make_message()
    await common.cmd_start(msg, state, TR, CommandObject(command="start", args=args), user, repo)
    return [c.args[0] for c in msg.answer.call_args_list]


async def scan(session, user, state, result=PLOV):
    msg, status = photo_message()
    bot = fake_bot()
    bot.send_message = photo_message()[0].answer
    vision = fake_vision(FoodAnalysis.model_validate(result))
    await photo.on_photo(msg, bot, state, session, user, TR, S, vision, UserLocks())
    return msg, status, bot, vision


async def test_share_button_carries_result_and_invite_link(session, user):
    result = FoodAnalysis.model_validate(PLOV)
    a = await AnalysisRepo(session).create(user.id, "f", result)
    a.dish_name = "Плов & «чай» " * 20
    button = result_kb(a, TR).inline_keyboard[-1][0]
    q = parse_qs(urlparse(button.url).query)
    assert button.text == "📤 Поделиться (+3 фото)"
    assert q["url"] == ["https://t.me/oshmeter_bot?start=ref_42"]
    assert "Плов & «чай»" in q["text"][0] and "630 ккал" in q["text"][0]
    assert len(button.url) < 2048


async def test_both_get_bonus_once_after_friends_first_food_photo(session, repo, user, friend, state):
    assert "пригласил друг" in (await start(friend, repo, state, "ref_42"))[0]
    await scan(session, friend, state, EMPTY_PLATE)
    assert friend.bonus_scans == user.bonus_scans == 0  # not food: no bonus yet

    _, status, bot, _ = await scan(session, friend, state)
    await session.refresh(user)
    await session.refresh(friend)
    assert friend.bonus_scans == user.bonus_scans == 3
    assert "по +3 фото" in status.answer.call_args.args[0]
    assert bot.send_message.call_args.args[0] == 42

    _, _, bot, _ = await scan(session, friend, state)  # already over the limit: spends one bonus photo
    await session.refresh(user)
    assert (friend.bonus_scans, user.bonus_scans) == (2, 3)
    bot.send_message.assert_not_awaited()


@pytest.mark.parametrize("args", ["ref_abc", "ref_" + "9" * 40, "hello", None])
async def test_bad_links_are_ignored(repo, friend, state, args):
    texts = await start(friend, repo, state, args)
    assert len(texts) == 1 and friend.referred_by is None


@pytest.mark.parametrize("args", ["ref_77", "ref_999"])  # own link, unknown inviter
async def test_unusable_link_is_explained(repo, friend, state, args):
    texts = await start(friend, repo, state, args)
    assert "не начислится" in texts[0] and friend.referred_by is None


async def test_link_opened_twice_still_counts(repo, user, friend, state):
    for _ in range(2):
        assert "пригласил друг" in (await start(friend, repo, state, "ref_42"))[0]


async def test_double_tap_on_language_is_quiet(repo, friend):
    call = make_call()
    call.message.edit_text.side_effect = TelegramBadRequest(method=None, message="message is not modified")
    await common.on_lang(call, LangCb(code="ru", after="start"), friend, repo)
    call.message.answer.assert_not_awaited()


async def test_existing_user_cannot_become_a_referral(session, repo, user, friend, state):
    await AnalysisRepo(session).create(friend.id, "f", FoodAnalysis.model_validate(PLOV))
    assert "не начислится" in (await start(friend, repo, state, "ref_42"))[0]
    assert friend.referred_by is None


async def test_bonus_is_spent_after_the_daily_limit_and_then_blocks(session, repo, user, state):
    await repo.add_bonus(user.id, 1)
    for left in (1, 0):
        q = await consume(session, user, S)
        assert (q.remaining, q.bonus) == (left, 1)
    assert (await quota(session, user, S)).allowed
    _, status, _, vision = await scan(session, user, state)
    vision.analyze_photos.assert_awaited_once()
    msg, _, _, vision = await scan(session, user, state)
    vision.analyze_photos.assert_not_awaited()
    assert "нажмите «Поделиться»" in msg.reply.call_args.args[0]
    q = await quota(session, user, S)
    assert (q.used, q.bonus) == (2, 0)


async def test_bonus_is_not_spent_while_unlimited(session, repo, user):
    await repo.add_bonus(user.id, 3)
    for _ in range(3):
        await consume(session, user, Settings(bot_token="1:x", free_daily_limit=1, admin_ids="42"))
    assert user.bonus_scans == 3


async def test_blocked_inviter_does_not_break_the_scan(session, repo, user, friend, state):
    await start(friend, repo, state, "ref_42")
    msg, status = photo_message()
    bot = fake_bot()
    bot.send_message.side_effect = RuntimeError("bot was blocked by the user")
    await photo.on_photo(msg, bot, state, session, friend, TR, S,
                         fake_vision(FoodAnalysis.model_validate(PLOV)), UserLocks())
    assert "Плов" in status.edit_text.call_args.args[0]
    await session.refresh(user)
    assert user.bonus_scans == 3


async def test_deleting_inviter_erases_their_id_from_friends(session, repo, user, friend, state):
    await start(friend, repo, state, "ref_42")
    await repo.delete_all(user.id)
    await session.refresh(friend)
    assert friend.referred_by is None
