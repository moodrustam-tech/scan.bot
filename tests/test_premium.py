from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject
from aiogram.methods import RefundStarPayment
from sqlalchemy import func, select

from bot.config import Settings
from bot.db.models import Payment
from bot.db.repo import PaymentRepo
from bot.handlers import premium as h
from bot.i18n import Translator
from bot.services.billing import (
    Offer,
    current_offer,
    grant_days,
    make_payload,
    parse_payload,
    plan_until,
    revoke_days,
    validate_checkout,
)
from bot.services.entitlements import entitlements_for
from tests.conftest import make_call, make_message

TR = Translator("ru")
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
S = Settings(bot_token="1:x", premium_price_stars=300, premium_days=30, admin_ids="777")


def cmd(args=None, name="x"):
    return CommandObject(prefix="/", command=name, args=args)


# ---------- billing ----------

def test_offer_and_payload_roundtrip():
    offer = current_offer(S)
    assert offer == Offer(300, 30)
    assert parse_payload(make_payload(42, offer)) == (42, offer)
    assert current_offer(Settings(bot_token="1:x", premium_price_stars=0)) is None
    for bad in ("", "premium:42:30", "other:42:30:300", "premium:x:30:300"):
        assert parse_payload(bad) is None


@pytest.mark.parametrize("payload,payer,currency,amount,ok", [
    ("premium:42:30:300", 42, "XTR", 300, True),
    ("premium:42:30:300", 43, "XTR", 300, False),   # someone else's invoice
    ("premium:42:30:300", 42, "USD", 300, False),
    ("premium:42:30:300", 42, "XTR", 1, False),     # tampered amount
    ("premium:42:30:250", 42, "XTR", 250, False),   # stale price
    ("garbage", 42, "XTR", 300, False),
])
def test_validate_checkout(payload, payer, currency, amount, ok):
    assert validate_checkout(payload, payer, currency, amount, S) is ok


def test_grant_stacks_and_revoke():
    u = SimpleNamespace(id=1, plan="free", plan_until=None)
    assert grant_days(u, 30, NOW) == NOW + timedelta(days=30)
    assert grant_days(u, 30, NOW + timedelta(days=10)) == NOW + timedelta(days=60)  # adds on top
    assert plan_until(u, NOW) == NOW + timedelta(days=60)
    assert revoke_days(u, 30, NOW) == NOW + timedelta(days=30)
    assert revoke_days(u, 30, NOW) is None and u.plan == "free" and u.plan_until is None
    assert revoke_days(u, 30, NOW) is None  # nothing to revoke


def test_expired_premium_restarts_from_now():
    u = SimpleNamespace(id=1, plan="premium", plan_until=NOW - timedelta(days=5))
    assert grant_days(u, 30, NOW) == NOW + timedelta(days=30)


def test_premium_lifts_limit():
    u = SimpleNamespace(id=1, plan="free", plan_until=None)
    grant_days(u, 30, NOW)
    assert entitlements_for(u, S, NOW).daily_limit is None
    assert entitlements_for(u, S, NOW + timedelta(days=31)).daily_limit == S.free_daily_limit


# ---------- /premium, invoice, checkout ----------

async def test_premium_command_shows_offer(user):
    msg = make_message("/premium")
    await h.cmd_premium(msg, user, TR, S)
    text = msg.answer.call_args.args[0]
    assert "300 ⭐ Stars за 30 дней" in text and "/paysupport" in text
    kb = msg.answer.call_args.kwargs["reply_markup"]
    assert kb.inline_keyboard[0][0].text == "⭐ Оформить за 300 Stars"


async def test_premium_command_for_active_admin_and_disabled(user):
    grant_days(user, 30)
    msg = make_message("/premium")
    await h.cmd_premium(msg, user, TR, S)
    assert "Премиум активен до" in msg.answer.call_args.args[0]

    admin = SimpleNamespace(id=777, plan="free", plan_until=None)
    await h.cmd_premium(msg, admin, TR, S)
    assert "администратора" in msg.answer.call_args.args[0]
    assert msg.answer.call_args.kwargs["reply_markup"] is None

    off = Settings(bot_token="1:x", premium_price_stars=0)
    await h.cmd_premium(msg, SimpleNamespace(id=5, plan="free", plan_until=None), TR, off)
    assert "недоступен" in msg.answer.call_args.args[0]


async def test_buy_sends_stars_invoice(user):
    call = make_call()
    call.message.answer_invoice = AsyncMock()
    await h.on_buy(call, user, TR, S)
    kw = call.message.answer_invoice.call_args.kwargs
    assert kw["currency"] == "XTR" and kw["prices"][0].amount == 300
    assert kw["payload"] == "premium:42:30:300"
    assert "provider_token" not in kw  # Stars need no payment provider

    call = make_call()
    await h.on_buy(call, user, TR, Settings(bot_token="1:x", premium_price_stars=0))
    assert call.answer.call_args.kwargs["show_alert"] is True


async def test_info_button(user):
    call = make_call()
    await h.on_info(call, user, TR, S)
    assert "Премиум" in call.message.answer.call_args.args[0]


def checkout(payload="premium:42:30:300", payer=42, currency="XTR", amount=300):
    return SimpleNamespace(invoice_payload=payload, from_user=SimpleNamespace(id=payer), currency=currency,
                           total_amount=amount, answer=AsyncMock())


async def test_pre_checkout():
    q = checkout()
    await h.on_pre_checkout(q, TR, S)
    q.answer.assert_awaited_with(ok=True)
    q = checkout(amount=1)
    await h.on_pre_checkout(q, TR, S)
    assert q.answer.call_args.kwargs["ok"] is False and "/premium" in q.answer.call_args.kwargs["error_message"]


def paid_message(charge="ch_1", payload="premium:42:30:300", amount=300):
    msg = make_message()
    msg.successful_payment = SimpleNamespace(currency="XTR", total_amount=amount, invoice_payload=payload,
                                             telegram_payment_charge_id=charge)
    return msg


async def count_payments(session):
    return await session.scalar(select(func.count()).select_from(Payment))


async def test_successful_payment_grants_once(session, user):
    msg = paid_message()
    await h.on_paid(msg, session, user, TR, S)
    assert "Спасибо! Премиум активен до" in msg.answer.call_args.args[0]
    first_until = plan_until(user)
    assert first_until and first_until - datetime.now(UTC) > timedelta(days=29)

    dup = paid_message()  # Telegram redelivered the same update
    await h.on_paid(dup, session, user, TR, S)
    dup.answer.assert_not_awaited()
    assert plan_until(user) == first_until and await count_payments(session) == 1

    await h.on_paid(paid_message("ch_2"), session, user, TR, S)  # second purchase stacks
    assert plan_until(user) - first_until == timedelta(days=30)


async def test_payment_honours_paid_offer_after_price_change(session, user):
    await h.on_paid(paid_message(payload="premium:42:7:100", amount=100), session, user, TR, S)
    p = await PaymentRepo(session).get_by_charge("ch_1")
    assert p.days == 7 and p.amount == 100


# ---------- support & admin ----------

async def test_paysupport_forwards_to_admins(user):
    bot = MagicMock(send_message=AsyncMock())
    msg = make_message("/paysupport")
    msg.from_user = SimpleNamespace(username="buyer")
    await h.cmd_paysupport(msg, cmd(), bot, user, TR, S)
    assert "/paysupport" in msg.answer.call_args.args[0]
    bot.send_message.assert_not_awaited()

    await h.cmd_paysupport(msg, cmd("не включился <b>премиум</b>"), bot, user, TR, S)
    admin_id, note = bot.send_message.call_args.args
    assert admin_id == 777 and "@buyer" in note and "&lt;b&gt;" in note and "/answer 42" in note
    assert "передано" in msg.answer.call_args.args[0]

    await h.cmd_paysupport(msg, cmd("help"), bot, user, TR, Settings(bot_token="1:x"))
    assert "недоступна" in msg.answer.call_args.args[0]


async def test_answer_is_admin_only():
    bot = MagicMock(send_message=AsyncMock())
    msg = make_message()
    await h.cmd_answer(msg, cmd("42 привет"), bot, SimpleNamespace(id=1), S)
    bot.send_message.assert_not_awaited()
    await h.cmd_answer(msg, cmd("42 привет"), bot, SimpleNamespace(id=777), S)
    bot.send_message.assert_awaited_with(42, "💬 привет")
    await h.cmd_answer(msg, cmd("oops"), bot, SimpleNamespace(id=777), S)
    assert "Формат" in msg.answer.call_args.args[0]


async def test_refund_flow(session, user):
    await h.on_paid(paid_message(), session, user, TR, S)
    bot = MagicMock(send_message=AsyncMock(), refund_star_payment=AsyncMock(return_value=True))
    admin = SimpleNamespace(id=777)
    msg = make_message()

    await h.cmd_refund(msg, cmd("ch_1"), bot, session, SimpleNamespace(id=1), S)  # not an admin
    bot.refund_star_payment.assert_not_awaited()

    await h.cmd_refund(msg, cmd("nope"), bot, session, admin, S)
    assert "не найден" in msg.answer.call_args.args[0]

    await h.cmd_refund(msg, cmd("ch_1"), bot, session, admin, S)
    bot.refund_star_payment.assert_awaited_with(user_id=42, telegram_payment_charge_id="ch_1")
    assert "Возвращено 300" in msg.answer.call_args.args[0]
    assert user.plan == "free" and plan_until(user) is None
    assert "Возврат 300 ⭐" in bot.send_message.call_args.args[1]

    await h.cmd_refund(msg, cmd("ch_1"), bot, session, admin, S)
    assert "уже возвращён" in msg.answer.call_args.args[0]


async def test_refund_rejected_by_telegram(session, user):
    await h.on_paid(paid_message(), session, user, TR, S)
    err = TelegramBadRequest(method=RefundStarPayment(user_id=42, telegram_payment_charge_id="ch_1"),
                             message="CHARGE_ALREADY_REFUNDED")
    bot = MagicMock(refund_star_payment=AsyncMock(side_effect=err))
    msg = make_message()
    await h.cmd_refund(msg, cmd("ch_1"), bot, session, SimpleNamespace(id=777), S)
    assert "отказал" in msg.answer.call_args.args[0]
    assert user.plan == "premium"


async def test_delete_me_removes_payments(session, user, repo):
    await h.on_paid(paid_message(), session, user, TR, S)
    await repo.delete_all(user.id)
    assert await count_payments(session) == 0
