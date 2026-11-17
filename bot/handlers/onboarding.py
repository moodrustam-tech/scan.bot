"""Profile onboarding: 6 steps, each can be skipped. Values are saved immediately,
so skipping keeps the previous value (that's how /profile -> "Edit" works too)."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.db.models import User
from bot.db.repo import UserRepo
from bot.i18n import Translator
from bot.keyboards import OnbCb, step_kb
from bot.services.profile import STEP_BY_NAME, Step, next_step, parse_number, render_profile

router = Router(name="onboarding")


class Onboarding(StatesGroup):
    waiting = State()


async def ask(message: Message, step: Step, state: FSMContext, tr: Translator) -> None:
    await state.set_state(Onboarding.waiting)
    await state.update_data(step=step.name)
    await message.answer(tr(f"q_{step.name}"), reply_markup=step_kb(step, tr))


async def advance(
    message: Message, current: str | None, state: FSMContext, user: User, repo: UserRepo, tr: Translator
) -> None:
    nxt = next_step(current)
    if nxt is not None:
        await ask(message, nxt, state, tr)
        return
    await state.clear()
    await repo.update(user, onboarded=True)
    await message.answer(tr("onb_done", profile=render_profile(user, tr)))


@router.callback_query(OnbCb.filter(F.step == "start"))
async def on_start(call: CallbackQuery, state: FSMContext, user: User, repo: UserRepo, tr: Translator) -> None:
    await call.answer()
    if call.message:
        await call.message.edit_reply_markup(reply_markup=None)
        await advance(call.message, None, state, user, repo, tr)


@router.callback_query(OnbCb.filter(F.step == "later"))
async def on_later(call: CallbackQuery, user: User, repo: UserRepo, tr: Translator) -> None:
    await call.answer()
    await repo.update(user, onboarded=True)
    if call.message:
        await call.message.edit_text(tr("onb_later"))


@router.callback_query(Onboarding.waiting, OnbCb.filter())
async def on_step_button(
    call: CallbackQuery, callback_data: OnbCb, state: FSMContext, user: User, repo: UserRepo, tr: Translator
) -> None:
    current = (await state.get_data()).get("step")
    step = STEP_BY_NAME.get(callback_data.step)
    if step is None or step.name != current:
        await call.answer()  # stale button from an earlier question
        return
    if callback_data.value != "skip":
        if callback_data.value not in step.choices:
            await call.answer()
            return
        await repo.update(user, **{step.field: callback_data.value})
    await call.answer()
    if call.message:
        await call.message.edit_reply_markup(reply_markup=None)
        await advance(call.message, step.name, state, user, repo, tr)


@router.callback_query(OnbCb.filter())
async def on_stale_button(call: CallbackQuery) -> None:
    """Onboarding button pressed outside the flow (e.g. after /cancel)."""
    await call.answer()


@router.message(Onboarding.waiting, F.text)
async def on_step_text(message: Message, state: FSMContext, user: User, repo: UserRepo, tr: Translator) -> None:
    step = STEP_BY_NAME[(await state.get_data())["step"]]
    if step.is_choice:
        await ask(message, step, state, tr)  # user typed instead of tapping: re-ask
        return
    value = parse_number(message.text, step.lo, step.hi, step.integer)
    if value is None:
        await message.answer(tr("err_number", lo=int(step.lo), hi=int(step.hi)), reply_markup=step_kb(step, tr))
        return
    await repo.update(user, **{step.field: value})
    await advance(message, step.name, state, user, repo, tr)
