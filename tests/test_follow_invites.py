from unittest.mock import AsyncMock

from bot.config import Settings
from bot.handlers import photo
from bot.services import barcode
from bot.services.barcode import analysis_from_off
from bot.services.schemas import FoodAnalysis
from tests.fakes import CAESAR, EMPTY_PLATE, PLOV
from tests.test_barcode import NUTELLA
from tests.test_handlers_photo import TR, fake_bot, fake_vision, photo_message

CHANNEL = "https://t.me/zhit_dolgo_vkusno"
INSTA = "https://www.instagram.com/lets_lose_weight_with_pleasure/"
S = Settings(bot_token="1:x", channel_url=CHANNEL, instagram_url=INSTA)


async def scan(state, session, user, result, settings=S):
    msg, status = photo_message()
    await photo.on_photo(msg, fake_bot(), state, session, user, TR, settings,
                         fake_vision(FoodAnalysis.model_validate(result)), photo.UserLocks())
    return status


def invite(status):
    """(text, button url) of the invite sent after the result card, or None."""
    if not status.answer.await_count:
        return None
    call = status.answer.call_args
    button = call.kwargs["reply_markup"].inline_keyboard[0][0]
    return call.args[0], button.url


async def test_channel_after_third_and_instagram_after_fifth(state, session, user):
    invites = [invite(await scan(state, session, user, PLOV)) for _ in range(6)]
    assert [i and i[1] for i in invites] == [None, None, CHANNEL, None, INSTA, None]
    assert "Telegram-канале" in invites[2][0] and "Instagram" in invites[4][0]


async def test_not_food_is_not_a_scan(state, session, user):
    for result in (PLOV, CAESAR, EMPTY_PLATE):
        assert invite(await scan(state, session, user, result)) is None
    assert invite(await scan(state, session, user, PLOV))[1] == CHANNEL  # third real scan


async def test_barcode_counts_as_a_scan(state, session, user, monkeypatch):
    for _ in range(2):
        await scan(state, session, user, PLOV)
    monkeypatch.setattr(barcode, "lookup", AsyncMock(return_value=analysis_from_off(NUTELLA, "ru")))
    msg, status = photo_message()
    msg.text = "3017620422003"
    await photo.on_barcode_text(msg, session, user, TR, S)
    assert invite(status)[1] == CHANNEL


async def test_disabled_links_send_nothing(state, session, user):
    off = Settings(bot_token="1:x", channel_url="", instagram_url="")
    for _ in range(5):
        assert invite(await scan(state, session, user, PLOV, off)) is None


async def test_invite_failure_does_not_break_the_scan(state, session, user):
    for _ in range(2):
        await scan(state, session, user, PLOV)
    msg, status = photo_message()
    status.answer = AsyncMock(side_effect=RuntimeError("telegram down"))
    await photo.on_photo(msg, fake_bot(), state, session, user, TR, S,
                         fake_vision(FoodAnalysis.model_validate(PLOV)), photo.UserLocks())
    assert "Плов узбекский" in status.edit_text.call_args.args[0]
    assert "не отвечает" not in status.edit_text.call_args.args[0]
