"""Buttons under a result: correct, add to diary, other portion."""

import contextlib

import structlog
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.db.models import User
from bot.db.repo import AnalysisRepo, DiaryRepo, base_result
from bot.handlers.photo import user_context
from bot.handlers.states import FixState
from bot.i18n import Translator
from bot.keyboards import ResCb, portion_kb, result_kb
from bot.render import render_analysis
from bot.services.corrections import MULTIPLIERS, apply_weight, parse_weight_only
from bot.services.locks import UserLocks
from bot.services.vision import VisionClient, VisionError

log = structlog.get_logger()
router = Router(name="results")


@router.callback_query(ResCb.filter())
async def on_result_button(
    call: CallbackQuery, callback_data: ResCb, state: FSMContext, session: AsyncSession, user: User, tr: Translator
) -> None:
    repo = AnalysisRepo(session)
    a = await repo.get_for_user(callback_data.aid, user.id)
    if a is None or call.message is None:
        await call.answer(tr("err_gone"), show_alert=True)
        return
    action = callback_data.action

    if action == "portion":
        await call.message.edit_reply_markup(reply_markup=portion_kb(a.id, a.multiplier, tr))
    elif action == "back":
        await call.message.edit_reply_markup(reply_markup=result_kb(a.id, tr))
    elif action == "mult":
        if callback_data.m not in MULTIPLIERS:
            await call.answer()
            return
        if callback_data.m != a.multiplier:
            await repo.update(a, multiplier=callback_data.m)
            await call.message.edit_text(render_analysis(base_result(a), tr, a.multiplier),
                                         reply_markup=result_kb(a.id, tr))
        else:
            await call.message.edit_reply_markup(reply_markup=result_kb(a.id, tr))
    elif action == "diary":
        _, created = await DiaryRepo(session).add_from_analysis(a)
        await call.answer(tr("diary_added" if created else "diary_exists"))
        return
    elif action == "fix":
        await state.set_state(FixState.waiting)
        await state.update_data(aid=a.id, msg_id=call.message.message_id)
        await call.message.answer(tr("fix_prompt"))
    await call.answer()


@router.message(FixState.waiting, F.text)
async def on_fix_text(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    tr: Translator,
    vision: VisionClient,
    locks: UserLocks,
) -> None:
    data = await state.get_data()
    repo = AnalysisRepo(session)
    a = await repo.get_for_user(int(data.get("aid", 0)), user.id)
    if a is None:
        await state.clear()
        await message.answer(tr("err_gone"))
        return
    if not locks.acquire(user.id):
        await message.answer(tr("busy"))
        return

    status = await message.answer(tr("recalculating"))
    try:
        current = base_result(a).scaled(a.multiplier)
        grams = parse_weight_only(message.text)
        if grams is not None and current.portion_g and current.portion_g.best > 0:
            new = apply_weight(current, grams)
        else:
            new = await vision.recalculate(current, message.text or "", user_context(user, None))
        if not new.is_food:
            await status.edit_text(render_analysis(new, tr))
            return
        await repo.update(a, result=new, multiplier=1.0)
        await session.commit()
        await state.clear()
        await status.edit_text(render_analysis(new, tr), reply_markup=result_kb(a.id, tr))
        with contextlib.suppress(TelegramBadRequest):  # retire buttons on the outdated card
            await bot.edit_message_reply_markup(chat_id=message.chat.id, message_id=data["msg_id"], reply_markup=None)
    except VisionError as e:
        await status.edit_text(tr(f"err_{e.kind}"))
    except Exception:
        log.exception("fix_crashed", user_id=user.id)
        await status.edit_text(tr("err_unavailable"))
    finally:
        locks.release(user.id)


@router.message(F.text)
async def on_any_text(message: Message, tr: Translator) -> None:
    """Fallback for plain text outside any flow."""
    await message.answer(tr("text_hint"))
