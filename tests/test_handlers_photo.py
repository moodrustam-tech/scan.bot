import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import func, select

from bot.config import Settings
from bot.db.models import Analysis, DiaryEntry
from bot.db.repo import AnalysisRepo
from bot.handlers import photo, results
from bot.handlers.states import FixState
from bot.i18n import Translator
from bot.keyboards import ResCb
from bot.middlewares.album import AlbumMiddleware
from bot.services.locks import UserLocks
from bot.services.schemas import FoodAnalysis
from bot.services.vision import VisionError
from tests.conftest import make_call, make_message
from tests.fakes import CAESAR, EMPTY_PLATE, PLOV, jpeg_bytes

TR = Translator("ru")
SETTINGS = Settings(bot_token="1:x", max_file_mb=10)


def photo_message(caption=None, uid="u1", size=1000, document=None):
    msg = make_message()
    status = make_message()
    msg.reply = AsyncMock(return_value=status)
    msg.caption = caption
    msg.media_group_id = None
    msg.chat = SimpleNamespace(id=42)
    msg.photo = None if document else [SimpleNamespace(file_id="small", file_unique_id="s", file_size=10),
                                       SimpleNamespace(file_id="big", file_unique_id=uid, file_size=size)]
    msg.document = document
    return msg, status


def fake_bot():
    bot = MagicMock()
    bot.download = AsyncMock(side_effect=lambda *_: BytesIO(jpeg_bytes(2000, 1500)))
    bot.edit_message_reply_markup = AsyncMock()
    return bot


def fake_vision(result=None, error=None):
    v = MagicMock()
    v.analyze_photos = AsyncMock(return_value=result, side_effect=error)
    v.recalculate = AsyncMock(return_value=result, side_effect=error)
    return v


async def run_photo(msg, state, session, user, vision, locks=None, bot=None, album=None):
    await photo.on_photo(msg, bot or fake_bot(), state, session, user, TR, SETTINGS, vision,
                         locks or UserLocks(), album=album)


async def count(session, model):
    return await session.scalar(select(func.count()).select_from(model))


async def test_plov_photo_happy_path(state, session, user):
    msg, status = photo_message(caption="порция ~350 г")
    vision = fake_vision(FoodAnalysis.model_validate(PLOV))
    bot = fake_bot()
    await run_photo(msg, state, session, user, vision, bot=bot)

    msg.reply.assert_awaited_with("Анализирую… 🔍")
    bot.download.assert_awaited_once_with("big")  # largest size only
    images, ctx = vision.analyze_photos.call_args.args
    assert len(images) == 1 and images[0][:2] == b"\xff\xd8"
    assert ctx.caption == "порция ~350 г" and ctx.lang == "ru"
    text = status.edit_text.call_args.args[0]
    assert "Плов узбекский" in text
    assert status.edit_text.call_args.kwargs["reply_markup"] is not None
    a = (await session.scalars(select(Analysis))).one()
    assert a.file_unique_id == "u1" and a.kcal == 630 and a.result_json["dish"]["confidence"] == 90


async def test_empty_plate_reports_no_food_and_stores_nothing(state, session, user):
    msg, status = photo_message()
    await run_photo(msg, state, session, user, fake_vision(FoodAnalysis.model_validate(EMPTY_PLATE)))
    assert "Не вижу на фото еды" in status.edit_text.call_args.args[0]
    assert await count(session, Analysis) == 0


@pytest.mark.parametrize("kind,needle", [("invalid", "Не получилось разобрать"),
                                         ("unavailable", "не отвечает"), ("refused", "Не могу")])
async def test_vision_errors_show_friendly_message(state, session, user, kind, needle):
    msg, status = photo_message()
    locks = UserLocks()
    await run_photo(msg, state, session, user, fake_vision(error=VisionError(kind)), locks=locks)
    assert needle in status.edit_text.call_args.args[0]
    assert locks.acquire(user.id)  # lock released after failure


async def test_unexpected_crash_is_contained(state, session, user):
    msg, status = photo_message()
    await run_photo(msg, state, session, user, fake_vision(error=RuntimeError("boom")))
    assert "не отвечает" in status.edit_text.call_args.args[0]


async def test_busy_user_gets_wait_message(state, session, user):
    msg, _ = photo_message()
    locks = UserLocks()
    locks.acquire(user.id)
    vision = fake_vision(FoodAnalysis.model_validate(PLOV))
    await run_photo(msg, state, session, user, vision, locks=locks)
    assert "Ещё анализирую" in msg.reply.call_args.args[0]
    vision.analyze_photos.assert_not_awaited()


async def test_too_large_and_bad_document_rejected_before_download(state, session, user):
    bot = fake_bot()
    msg, _ = photo_message(size=11 * 1024 * 1024)
    await run_photo(msg, state, session, user, fake_vision(), bot=bot)
    assert "Максимум 10 МБ" in msg.reply.call_args.args[0]
    doc = SimpleNamespace(file_id="d", file_unique_id="d", file_size=100, mime_type="application/pdf")
    msg, _ = photo_message(document=doc)
    await run_photo(msg, state, session, user, fake_vision(), bot=bot)
    assert "JPG, PNG или WEBP" in msg.reply.call_args.args[0]
    bot.download.assert_not_awaited()


async def test_corrupted_download_reported(state, session, user):
    bot = fake_bot()
    bot.download = AsyncMock(return_value=BytesIO(b"garbage"))
    msg, status = photo_message()
    await run_photo(msg, state, session, user, fake_vision(), bot=bot)
    assert "JPG, PNG или WEBP" in status.edit_text.call_args.args[0]


async def test_album_sends_all_photos_in_one_request(state, session, user):
    m1, status = photo_message(uid="a1")
    m2, _ = photo_message(uid="a2", caption="без масла")
    vision = fake_vision(FoodAnalysis.model_validate(CAESAR))
    await run_photo(m1, state, session, user, vision, album=[m1, m2])
    images, ctx = vision.analyze_photos.call_args.args
    assert len(images) == 2 and ctx.caption == "без масла"
    assert (await session.scalars(select(Analysis))).one().file_unique_id == "a1,a2"


async def test_album_middleware_groups_messages():
    mw = AlbumMiddleware(latency_s=0.05)
    handler = AsyncMock(return_value="done")
    from aiogram.types import Chat, Message
    def m(i):
        return Message(message_id=i, date=0, chat=Chat(id=1, type="private"), media_group_id="g1")
    results_ = await asyncio.gather(mw(handler, m(1), {}), mw(handler, m(2), {}), mw(handler, m(3), {}))
    assert handler.await_count == 1
    assert [x.message_id for x in handler.call_args.args[1]["album"]] == [1, 2, 3]
    assert results_.count("done") == 1
    single = Message(message_id=9, date=0, chat=Chat(id=1, type="private"))
    await mw(handler, single, {})
    assert "album" not in handler.call_args.args[1]


# ---------- result buttons ----------

async def make_analysis(session, user, data=PLOV):
    a = await AnalysisRepo(session).create(user.id, "u1", FoodAnalysis.model_validate(data))
    await session.commit()
    return a


async def press(action, a, state, session, user, m=1.0):
    call = make_call()
    call.message.message_id = 777
    await results.on_result_button(call, ResCb(action=action, aid=a.id, m=m), state, session, user, TR)
    return call


async def test_portion_menu_and_multiplier(state, session, user):
    a = await make_analysis(session, user)
    call = await press("portion", a, state, session, user)
    kb = call.message.edit_reply_markup.call_args.kwargs["reply_markup"]
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert "×1 ✓" in labels and "×0.5" in labels

    call = await press("mult", a, state, session, user, m=2.0)
    assert "(×2)" in call.message.edit_text.call_args.args[0]
    assert a.multiplier == 2.0 and a.kcal == 1260

    call = await press("mult", a, state, session, user, m=2.0)  # same value: just restore buttons
    call.message.edit_text.assert_not_awaited()
    call = await press("mult", a, state, session, user, m=7.0)  # forged value ignored
    assert a.multiplier == 2.0
    call = await press("back", a, state, session, user)
    call.message.edit_reply_markup.assert_awaited()


async def test_add_to_diary_is_idempotent(state, session, user):
    a = await make_analysis(session, user)
    call = await press("diary", a, state, session, user)
    call.answer.assert_awaited_with("➕ Добавлено в дневник")
    call = await press("diary", a, state, session, user)
    call.answer.assert_awaited_with("Уже в дневнике ✅")
    assert await count(session, DiaryEntry) == 1


async def test_foreign_or_missing_analysis_is_gone(state, session, user, repo):
    a = await make_analysis(session, user)
    stranger, _ = await repo.get_or_create(1000)
    call = make_call()
    await results.on_result_button(call, ResCb(action="diary", aid=a.id), state, session, stranger, TR)
    assert call.answer.call_args.kwargs.get("show_alert") is True


async def test_fix_by_weight_is_local(state, session, user):
    a = await make_analysis(session, user)
    await press("mult", a, state, session, user, m=2.0)
    call = await press("fix", a, state, session, user)
    assert await state.get_state() == FixState.waiting.state
    assert "правильное название" in call.message.answer.call_args.args[0]

    msg = make_message("175 г")
    status = make_message()
    msg.answer = AsyncMock(return_value=status)
    msg.chat = SimpleNamespace(id=42)
    vision, bot = fake_vision(), fake_bot()
    await results.on_fix_text(msg, bot, state, session, user, TR, vision, UserLocks())
    vision.recalculate.assert_not_awaited()
    assert a.multiplier == 1.0 and a.portion_g == 175 and a.kcal == 315
    assert "Порция: 165–185 г" in status.edit_text.call_args.args[0]
    bot.edit_message_reply_markup.assert_awaited_with(chat_id=42, message_id=777, reply_markup=None)
    assert await state.get_state() is None


async def test_fix_by_dish_calls_model(state, session, user):
    a = await make_analysis(session, user)
    await press("fix", a, state, session, user)
    msg = make_message("это салат цезарь")
    status = make_message()
    msg.answer = AsyncMock(return_value=status)
    msg.chat = SimpleNamespace(id=42)
    vision = fake_vision(FoodAnalysis.model_validate(CAESAR))
    await results.on_fix_text(msg, fake_bot(), state, session, user, TR, vision, UserLocks())
    prev, correction, _ = vision.recalculate.call_args.args
    assert prev.dish.name == "Плов узбекский" and correction == "это салат цезарь"
    assert a.dish_name == "Салат Цезарь с курицей"


async def test_fix_error_keeps_state_for_retry(state, session, user):
    a = await make_analysis(session, user)
    await press("fix", a, state, session, user)
    msg = make_message("это манты")
    status = make_message()
    msg.answer = AsyncMock(return_value=status)
    msg.chat = SimpleNamespace(id=42)
    await results.on_fix_text(msg, fake_bot(), state, session, user, TR,
                              fake_vision(error=VisionError("unavailable")), UserLocks())
    assert "не отвечает" in status.edit_text.call_args.args[0]
    assert await state.get_state() == FixState.waiting.state


async def test_fix_for_missing_analysis(state, session, user):
    await state.set_state(FixState.waiting)
    await state.update_data(aid=999, msg_id=1)
    msg = make_message("300 г")
    await results.on_fix_text(msg, fake_bot(), state, session, user, TR, fake_vision(), UserLocks())
    assert "недоступен" in msg.answer.call_args.args[0]


async def test_new_photo_cancels_pending_fix(state, session, user):
    await state.set_state(FixState.waiting)
    msg, _ = photo_message()
    await run_photo(msg, state, session, user, fake_vision(FoodAnalysis.model_validate(PLOV)))
    assert await state.get_state() is None


async def test_plain_text_hint():
    msg = make_message("привет")
    await results.on_any_text(msg, TR)
    assert "Пришлите фото еды" in msg.answer.call_args.args[0]
