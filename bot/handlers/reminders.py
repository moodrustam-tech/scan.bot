"""/reminders: toggle the morning summary and the evening dinner nudge."""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bot.db.models import User
from bot.db.repo import UserRepo
from bot.i18n import Translator
from bot.keyboards import RemCb, reminders_kb

router = Router(name="reminders")


@router.message(Command("reminders"))
async def cmd_reminders(message: Message, user: User, tr: Translator) -> None:
    await message.answer(tr("rem_title"), reply_markup=reminders_kb(tr, user.remind_morning, user.remind_evening))


@router.callback_query(RemCb.filter())
async def on_toggle(call: CallbackQuery, callback_data: RemCb, user: User, repo: UserRepo, tr: Translator) -> None:
    if callback_data.kind == "morning":
        await repo.update(user, remind_morning=not user.remind_morning)
        on = user.remind_morning
    else:
        await repo.update(user, remind_evening=not user.remind_evening)
        on = user.remind_evening
    await call.answer(tr("rem_on" if on else "rem_off"))
    if call.message:
        await call.message.edit_reply_markup(
            reply_markup=reminders_kb(tr, user.remind_morning, user.remind_evening))
