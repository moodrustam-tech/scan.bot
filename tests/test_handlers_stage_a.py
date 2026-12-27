from aiogram.filters import CommandObject

from bot.handlers import common, onboarding, profile
from bot.handlers.onboarding import Onboarding
from bot.i18n import Translator
from bot.keyboards import DeleteCb, LangCb, OnbCb
from tests.conftest import make_call, make_message

TR = Translator("ru")


async def test_start_shows_language_picker(state, user, repo):
    await state.set_state(Onboarding.waiting)
    msg = make_message("/start")
    await common.cmd_start(msg, state, TR, CommandObject(command="start"), user, repo)
    assert await state.get_state() is None
    text = msg.answer.call_args.args[0]
    assert "Choose language" in text


async def test_language_choice_after_start_offers_onboarding(user, repo):
    call = make_call()
    await common.on_lang(call, LangCb(code="en", after="start"), user, repo)
    assert user.lang == "en"
    call.message.edit_text.assert_awaited_with("Language: English ✅")
    sent = [c.args[0] for c in call.message.answer.call_args_list]
    assert any("OshMetr" in t for t in sent)
    assert any("Set up your profile" in t for t in sent)


async def test_lang_command_does_not_offer_onboarding(user, repo):
    call = make_call()
    await common.on_lang(call, LangCb(code="uz", after="none"), user, repo)
    assert user.lang == "uz"
    call.message.answer.assert_not_awaited()


async def test_full_onboarding_flow(state, user, repo):
    # start
    call = make_call()
    await onboarding.on_start(call, state, user, repo, TR)
    assert (await state.get_data())["step"] == "sex"

    # sex via button
    call = make_call()
    await onboarding.on_step_button(call, OnbCb(step="sex", value="female"), state, user, repo, TR)
    assert user.sex == "female"

    # age: invalid then valid
    msg = make_message("сто")
    await onboarding.on_step_text(msg, state, user, repo, TR)
    assert "Введите число от 10 до 100" in msg.answer.call_args.args[0]
    assert (await state.get_data())["step"] == "age"
    await onboarding.on_step_text(make_message("28"), state, user, repo, TR)
    assert user.age == 28

    # height skipped, weight typed
    await onboarding.on_step_button(make_call(), OnbCb(step="height", value="skip"), state, user, repo, TR)
    assert user.height_cm is None
    await onboarding.on_step_text(make_message("61,5"), state, user, repo, TR)
    assert user.weight_kg == 61.5

    # goal; then text instead of a button re-asks the activity question
    await onboarding.on_step_button(make_call(), OnbCb(step="goal", value="lose"), state, user, repo, TR)
    msg = make_message("много")
    await onboarding.on_step_text(msg, state, user, repo, TR)
    assert "Уровень активности" in msg.answer.call_args.args[0]

    # last step finishes
    call = make_call()
    await onboarding.on_step_button(call, OnbCb(step="activity", value="light"), state, user, repo, TR)
    assert await state.get_state() is None
    assert user.onboarded is True and user.activity == "light"
    final = call.message.answer.call_args.args[0]
    assert "Профиль сохранён" in final and "укажите пол, возраст, рост и вес" in final  # height skipped


async def test_stale_and_invalid_buttons_are_ignored(state, user, repo):
    await onboarding.on_start(make_call(), state, user, repo, TR)  # current step: sex
    call = make_call()
    await onboarding.on_step_button(call, OnbCb(step="goal", value="lose"), state, user, repo, TR)
    assert user.goal is None
    await onboarding.on_step_button(call, OnbCb(step="sex", value="robot"), state, user, repo, TR)
    assert user.sex is None
    assert (await state.get_data())["step"] == "sex"
    await onboarding.on_stale_button(call)


async def test_later_marks_onboarded(user, repo):
    call = make_call()
    await onboarding.on_later(call, user, repo, TR)
    assert user.onboarded is True
    assert "/profile" in call.message.edit_text.call_args.args[0]


async def test_profile_command(session, user):
    from bot.config import Settings
    msg = make_message("/profile")
    await profile.cmd_profile(msg, session, user, TR, Settings(bot_token="1:x", free_daily_limit=5))
    text = msg.answer.call_args.args[0]
    assert "Ваш профиль" in text and "Анализов сегодня: 0 из 5" in text


async def test_simple_commands(state):
    for handler, needle in ((common.cmd_help, "Как пользоваться"), (common.cmd_privacy, "/delete_me"),
                            (common.cmd_delete_me, "Удалить")):
        msg = make_message()
        await handler(msg, TR)
        assert needle in msg.answer.call_args.args[0]
    msg = make_message()
    await common.cmd_lang(msg, TR)
    msg.answer.assert_awaited()
    await state.set_state(Onboarding.waiting)
    await common.cmd_cancel(msg, state, TR)
    assert await state.get_state() is None


async def test_delete_cancel_and_confirm(session, state, user, repo):
    call = make_call()
    await common.on_delete(call, DeleteCb(confirm=False), state, user, repo, TR)
    assert await repo.get(42) is not None

    call = make_call()
    await common.on_delete(call, DeleteCb(confirm=True), state, user, repo, TR)
    await session.commit()
    session.expunge_all()
    assert await repo.get(42) is None
    assert "удалены" in call.message.edit_text.call_args.args[0]
