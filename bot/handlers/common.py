import re

import structlog
from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.db.models import User
from bot.db.repo import REFERRAL_BONUS, UserRepo
from bot.i18n import Translator
from bot.config import Settings
from bot.keyboards import DeleteCb, LangCb, channel_kb, delete_kb, lang_kb, onb_offer_kb

log = structlog.get_logger()
router = Router(name="common")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, tr: Translator, command: CommandObject, user: User,
                    repo: UserRepo) -> None:
    await state.clear()
    ref = re.fullmatch(r"ref_([0-9]{1,15})", command.args or "")
    if ref:
        accepted = await repo.set_referrer(user, int(ref[1]))
        log.info("referral_opened", user_id=user.id, inviter_id=int(ref[1]), accepted=accepted)
        await message.answer(tr("ref_welcome" if accepted else "ref_not_new", n=REFERRAL_BONUS))
    await message.answer(tr("lang_choose"), reply_markup=lang_kb(after="start"))


@router.message(Command("lang"))
async def cmd_lang(message: Message, tr: Translator) -> None:
    await message.answer(tr("lang_choose"), reply_markup=lang_kb(after="none"))


@router.callback_query(LangCb.filter())
async def on_lang(call: CallbackQuery, callback_data: LangCb, user: User, repo: UserRepo,
                  settings: Settings | None = None) -> None:
    await repo.update(user, lang=callback_data.code)
    tr = Translator(callback_data.code)
    await call.answer()
    if call.message:
        try:
            await call.message.edit_text(tr("lang_set"))
        except TelegramBadRequest:  # double tap: the first tap has already done everything
            return
        if callback_data.after == "start":
            await call.message.answer(tr("welcome"), reply_markup=channel_kb(tr, settings.channel_url if settings else ""))
            if not user.onboarded:
                await call.message.answer(tr("onb_offer"), reply_markup=onb_offer_kb(tr))


@router.message(Command("help"))
async def cmd_help(message: Message, tr: Translator, settings: Settings | None = None) -> None:
    await message.answer(tr("help"), reply_markup=channel_kb(tr, settings.channel_url if settings else ""))


@router.message(Command("privacy"))
async def cmd_privacy(message: Message, tr: Translator) -> None:
    await message.answer(tr("privacy"))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, tr: Translator) -> None:
    await state.clear()
    await message.answer(tr("cancelled"))


@router.message(Command("delete_me"))
async def cmd_delete_me(message: Message, tr: Translator) -> None:
    await message.answer(tr("delete_confirm"), reply_markup=delete_kb(tr))


@router.callback_query(DeleteCb.filter())
async def on_delete(
    call: CallbackQuery, callback_data: DeleteCb, state: FSMContext, user: User, repo: UserRepo, tr: Translator
) -> None:
    await call.answer()
    if not callback_data.confirm:
        if call.message:
            await call.message.edit_text(tr("cancelled"))
        return
    await state.clear()
    await repo.delete_all(user.id)
    log.info("user_deleted", user_id=user.id)
    if call.message:
        await call.message.edit_text(tr("deleted"))
