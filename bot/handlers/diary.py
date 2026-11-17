from contextlib import suppress
from datetime import timedelta

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import Settings
from bot.db.models import DiaryEntry, User
from bot.db.repo import DiaryRepo
from bot.i18n import Translator
from bot.keyboards import DiaryCb, diary_delete_kb, diary_today_kb, diary_week_kb
from bot.services.diary import (
    WEEK_DAYS,
    day_range_utc,
    local_today,
    render_today,
    render_week,
    short_title,
    to_local,
)
from bot.services.norms import DailyNorm, daily_norm

router = Router(name="diary")


def user_norm(user: User) -> DailyNorm | None:
    return daily_norm(user.sex, user.age, user.height_cm, user.weight_kg, user.goal, user.activity)


async def _today_entries(session: AsyncSession, user: User, settings: Settings) -> list[DiaryEntry]:
    today = local_today(settings.tz)
    return await DiaryRepo(session).list_between(user.id, *day_range_utc(today, 1, settings.tz))


async def today_view(session: AsyncSession, user: User, tr: Translator,
                     settings: Settings) -> tuple[str, InlineKeyboardMarkup]:
    entries = await _today_entries(session, user, settings)
    text = render_today(entries, user_norm(user), tr, settings.tz, local_today(settings.tz))
    return text, diary_today_kb(tr, has_entries=bool(entries))


async def week_view(session: AsyncSession, user: User, tr: Translator,
                    settings: Settings) -> tuple[str, InlineKeyboardMarkup]:
    today = local_today(settings.tz)
    first = today - timedelta(days=WEEK_DAYS - 1)
    entries = await DiaryRepo(session).list_between(user.id, *day_range_utc(first, WEEK_DAYS, settings.tz))
    return render_week(entries, user_norm(user), tr, settings.tz, today), diary_week_kb(tr)


@router.message(Command("diary"))
async def cmd_diary(message: Message, session: AsyncSession, user: User, tr: Translator,
                    settings: Settings) -> None:
    text, kb = await today_view(session, user, tr, settings)
    await message.answer(text, reply_markup=kb)


@router.callback_query(DiaryCb.filter(F.action.in_({"today", "week"})))
async def on_view(call: CallbackQuery, callback_data: DiaryCb, session: AsyncSession, user: User,
                  tr: Translator, settings: Settings) -> None:
    view = today_view if callback_data.action == "today" else week_view
    text, kb = await view(session, user, tr, settings)
    with suppress(TelegramBadRequest):  # "message is not modified" when nothing changed
        await call.message.edit_text(text, reply_markup=kb)
    await call.answer()


@router.callback_query(DiaryCb.filter(F.action == "delmenu"))
async def on_delete_menu(call: CallbackQuery, session: AsyncSession, user: User, tr: Translator,
                         settings: Settings) -> None:
    entries = await _today_entries(session, user, settings)
    if not entries:
        text, kb = await today_view(session, user, tr, settings)
        with suppress(TelegramBadRequest):
            await call.message.edit_text(text, reply_markup=kb)
        await call.answer()
        return
    items = [(e.id, f"{to_local(e.eaten_at, settings.tz):%H:%M} {short_title(e.title)} · {round(e.kcal)}")
             for e in entries]
    await call.message.edit_reply_markup(reply_markup=diary_delete_kb(items, tr))
    await call.answer(tr("diary_del_prompt"))


@router.callback_query(DiaryCb.filter(F.action == "del"))
async def on_delete(call: CallbackQuery, callback_data: DiaryCb, session: AsyncSession, user: User,
                    tr: Translator, settings: Settings) -> None:
    deleted = await DiaryRepo(session).delete(callback_data.eid, user.id)
    await session.commit()
    text, kb = await today_view(session, user, tr, settings)
    with suppress(TelegramBadRequest):
        await call.message.edit_text(text, reply_markup=kb)
    await call.answer(tr("diary_deleted") if deleted else tr("err_gone"))
