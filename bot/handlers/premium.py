"""Premium for Telegram Stars: /premium -> invoice -> pre_checkout -> successful_payment.

Also /paysupport (required by Telegram for bots that sell in Stars) and admin-only /refund, /answer.
"""

from contextlib import suppress
from html import escape

import structlog
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import Settings
from bot.db.models import User
from bot.db.repo import PaymentRepo, UserRepo
from bot.i18n import Translator
from bot.keyboards import PremiumCb, premium_buy_kb
from bot.services.billing import (
    CURRENCY,
    current_offer,
    grant_days,
    make_payload,
    parse_payload,
    plan_until,
    revoke_days,
    validate_checkout,
)

log = structlog.get_logger()
router = Router(name="premium")

SUPPORT_MAX_CHARS = 1000


def _date(dt, settings: Settings) -> str:
    return dt.astimezone(settings.tz).strftime("%d.%m.%Y")


def premium_text(user: User, tr: Translator, settings: Settings) -> str:
    offer = current_offer(settings)
    if user.id in settings.admin_id_set:
        return tr("premium_admin")
    until = plan_until(user)
    parts = [tr("premium_info", price=offer.stars, days=offer.days) if offer else tr("premium_off")]
    if until:
        parts.insert(0, tr("premium_active", date=_date(until, settings)))
    return "\n\n".join(parts)


@router.message(Command("premium"))
async def cmd_premium(message: Message, user: User, tr: Translator, settings: Settings) -> None:
    offer = current_offer(settings)
    kb = premium_buy_kb(tr, offer.stars) if offer and user.id not in settings.admin_id_set else None
    await message.answer(premium_text(user, tr, settings), reply_markup=kb)


@router.callback_query(PremiumCb.filter(F.action == "info"))
async def on_info(call: CallbackQuery, user: User, tr: Translator, settings: Settings) -> None:
    offer = current_offer(settings)
    kb = premium_buy_kb(tr, offer.stars) if offer and user.id not in settings.admin_id_set else None
    await call.message.answer(premium_text(user, tr, settings), reply_markup=kb)
    await call.answer()


@router.callback_query(PremiumCb.filter(F.action == "buy"))
async def on_buy(call: CallbackQuery, user: User, tr: Translator, settings: Settings) -> None:
    offer = current_offer(settings)
    if offer is None:
        await call.answer(tr("premium_off"), show_alert=True)
        return
    await call.message.answer_invoice(
        title=tr("invoice_title", days=offer.days),
        description=tr("invoice_desc", days=offer.days),
        payload=make_payload(user.id, offer),
        currency=CURRENCY,
        prices=[LabeledPrice(label=tr("invoice_label", days=offer.days), amount=offer.stars)],
    )
    await call.answer()
    log.info("invoice_sent", user_id=user.id, stars=offer.stars, days=offer.days)


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery, tr: Translator, settings: Settings) -> None:
    ok = validate_checkout(query.invoice_payload, query.from_user.id, query.currency, query.total_amount, settings)
    if ok:
        await query.answer(ok=True)
    else:
        log.warning("checkout_rejected", user_id=query.from_user.id, payload=query.invoice_payload,
                    currency=query.currency, amount=query.total_amount)
        await query.answer(ok=False, error_message=tr("pay_stale"))


@router.message(F.successful_payment)
async def on_paid(message: Message, session: AsyncSession, user: User, tr: Translator, settings: Settings) -> None:
    sp = message.successful_payment
    repo = PaymentRepo(session)
    if await repo.get_by_charge(sp.telegram_payment_charge_id):
        log.info("payment_duplicate", charge_id=sp.telegram_payment_charge_id)
        return
    parsed = parse_payload(sp.invoice_payload)
    # Telegram already took the money: honour the paid offer even if the price changed meanwhile.
    days = parsed[1].days if parsed else settings.premium_days
    await repo.create(user.id, sp.telegram_payment_charge_id, sp.currency, sp.total_amount, days)
    until = grant_days(user, days)
    await session.commit()
    log.info("payment_ok", user_id=user.id, stars=sp.total_amount, days=days, charge_id=sp.telegram_payment_charge_id)
    await message.answer(tr("pay_success", date=_date(until, settings)))


# ---------- support & admin ----------

@router.message(Command("paysupport"))
async def cmd_paysupport(message: Message, command: CommandObject, bot: Bot, user: User, tr: Translator,
                         settings: Settings) -> None:
    text = (command.args or "").strip()
    if not text:
        await message.answer(tr("paysupport_prompt"))
        return
    admins = settings.admin_id_set
    if not admins:
        log.error("paysupport_no_admins", user_id=user.id)
        await message.answer(tr("paysupport_unavailable"))
        return
    who = message.from_user
    handle = f"@{who.username}" if who and who.username else "—"
    note = (f"🆘 /paysupport от <code>{user.id}</code> ({escape(handle)})\n\n{escape(text[:SUPPORT_MAX_CHARS])}"
            f"\n\nОтветить: <code>/answer {user.id} текст</code>")
    for admin_id in admins:
        with suppress(TelegramAPIError):
            await bot.send_message(admin_id, note)
    log.info("paysupport", user_id=user.id)
    await message.answer(tr("paysupport_sent"))


@router.message(Command("answer"))
async def cmd_answer(message: Message, command: CommandObject, bot: Bot, user: User,
                     settings: Settings) -> None:
    if user.id not in settings.admin_id_set:
        return
    target, _, text = (command.args or "").partition(" ")
    if not target.isdigit() or not text.strip():
        await message.answer("Формат: /answer <user_id> <текст>")
        return
    try:
        await bot.send_message(int(target), "💬 " + escape(text.strip()))
        await message.answer("✅ Отправлено")
    except TelegramAPIError as e:
        await message.answer(f"❌ Не удалось отправить: {escape(str(e))}")


@router.message(Command("refund"))
async def cmd_refund(message: Message, command: CommandObject, bot: Bot, session: AsyncSession, user: User,
                     settings: Settings) -> None:
    """Admin only: /refund <charge_id>. Returns the Stars and removes the purchased days."""
    if user.id not in settings.admin_id_set:
        return
    charge_id = (command.args or "").strip()
    payment = await PaymentRepo(session).get_by_charge(charge_id) if charge_id else None
    if payment is None:
        await message.answer("Платёж не найден. Формат: /refund <charge_id> (charge_id есть в логе payment_ok)")
        return
    if payment.refunded:
        await message.answer("Этот платёж уже возвращён.")
        return
    try:
        await bot.refund_star_payment(user_id=payment.user_id, telegram_payment_charge_id=charge_id)
    except TelegramBadRequest as e:
        await message.answer(f"❌ Telegram отказал в возврате: {escape(e.message)}")
        return
    payment.refunded = True
    buyer = await UserRepo(session).get(payment.user_id)
    left = revoke_days(buyer, payment.days) if buyer else None
    await session.commit()
    log.info("payment_refunded", user_id=payment.user_id, charge_id=charge_id, stars=payment.amount)
    await message.answer(f"✅ Возвращено {payment.amount} ⭐ пользователю {payment.user_id}.")
    if buyer:
        tr = Translator(buyer.lang)
        with suppress(TelegramAPIError):
            await bot.send_message(buyer.id, tr("pay_refunded", amount=payment.amount) + (
                "\n" + tr("premium_active", date=_date(left, settings)) if left else ""))
