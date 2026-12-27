"""Photo (or album / image document) -> 'Analyzing…' -> edited into the result card."""

from dataclasses import dataclass

import structlog
import asyncio

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import Settings
from bot.db.models import User
from bot.db.repo import REFERRAL_BONUS, AnalysisRepo, UserRepo
from bot.handlers.states import FixState
from bot.i18n import Translator
from bot.keyboards import channel_kb, instagram_kb, premium_buy_kb, result_kb
from bot.services import barcode
from bot.services.billing import current_offer
from bot.middlewares.album import AlbumMiddleware
from bot.render import render_analysis
from bot.services.entitlements import Quota, consume, quota
from bot.services.image import ImageError, check_mime, check_size, prepare_image
from bot.services.locks import UserLocks
from bot.services.norms import daily_norm
from bot.services.vision import AnalysisContext, VisionClient, VisionError

log = structlog.get_logger()
router = Router(name="photo")
router.message.middleware(AlbumMiddleware())

MAX_ALBUM_PHOTOS = 4
LOW_REMAINING = 2  # show "N analyses left today" once the user is this close to the limit


@dataclass(frozen=True)
class IncomingFile:
    file_id: str
    unique_id: str


def collect_files(messages: list[Message], max_mb: int) -> list[IncomingFile]:
    """Validates size/type from Telegram metadata before anything is downloaded."""
    files: list[IncomingFile] = []
    for m in messages[:MAX_ALBUM_PHOTOS]:
        if m.photo:
            p = m.photo[-1]  # largest size
            check_size(p.file_size, max_mb)
            files.append(IncomingFile(p.file_id, p.file_unique_id))
        elif m.document:
            check_mime(m.document.mime_type)
            check_size(m.document.file_size, max_mb)
            files.append(IncomingFile(m.document.file_id, m.document.file_unique_id))
    return files


def user_context(user: User, caption: str | None) -> AnalysisContext:
    norm = daily_norm(user.sex, user.age, user.height_cm, user.weight_kg, user.goal, user.activity)
    return AnalysisContext(lang=user.lang, goal=user.goal, kcal_target=norm.kcal if norm else None, caption=caption)


@router.message(F.photo | F.document)
async def on_photo(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    tr: Translator,
    settings: Settings,
    vision: VisionClient,
    locks: UserLocks,
    album: list[Message] | None = None,
) -> None:
    if await state.get_state() == FixState.waiting.state:
        await state.clear()  # a new photo cancels a pending correction
    messages = album or [message]
    try:
        files = collect_files(messages, settings.max_file_mb)
    except ImageError as e:
        await message.reply(tr(f"err_{e.code}", mb=settings.max_file_mb))
        return
    if not files:
        return
    if not locks.acquire(user.id):
        await message.reply(tr("busy"))
        return
    try:
        # Checked under the lock, so two quick photos can't both pass the last free slot.
        q = await quota(session, user, settings)
        if not q.allowed:
            log.info("limit_reached", user_id=user.id, used=q.used, limit=q.limit)
            offer = current_offer(settings)
            await message.reply(
                tr("limit_reached", limit=q.limit) + "\n\n" + tr("limit_invite_hint", n=REFERRAL_BONUS) + ("\n\n" + tr("limit_premium_hint") if offer else ""),
                reply_markup=premium_buy_kb(tr, offer.stars, settings.channel_url) if offer
                else channel_kb(tr, settings.channel_url),
            )
            return
        await _analyze(message, bot, session, user, tr, settings, vision, messages, files)
    finally:
        locks.release(user.id)


CHANNEL_AFTER_SCANS = 3  # suggest the Telegram channel after the user's 3rd scan
INSTAGRAM_AFTER_SCANS = 5  # suggest the Instagram profile after the 5th scan


async def suggest_follow(status: Message, session: AsyncSession, user: User, tr: Translator,
                         settings: Settings) -> None:
    """After a scan (photo or barcode) is saved: one-time invites to the channel and to Instagram.

    "Scans" are the user's saved results (analyses), so the invite comes exactly once at the 3rd and 5th.
    Sent as a separate message so the result card and its buttons stay untouched.
    """
    scans = await AnalysisRepo(session).count_for_user(user.id)
    if scans == CHANNEL_AFTER_SCANS and settings.channel_url:
        text, kb = tr("follow_channel"), channel_kb(tr, settings.channel_url)
    elif scans == INSTAGRAM_AFTER_SCANS and settings.instagram_url:
        text, kb = tr("follow_instagram"), instagram_kb(tr, settings.instagram_url)
    else:
        return
    try:
        await status.answer(text, reply_markup=kb)
        log.info("follow_suggested", user_id=user.id, scans=scans)
    except Exception:  # an invite must never break the scan itself
        log.exception("follow_suggest_failed", user_id=user.id)


async def _send_barcode_result(status: Message, session: AsyncSession, user: User, tr: Translator,
                               settings: Settings, code: str, result, file_ids: str) -> None:
    analysis = await AnalysisRepo(session).create(user.id, file_ids or f"barcode:{code}", result)
    await session.commit()
    log.info("barcode_found", user_id=user.id, code=code)
    await status.edit_text(tr("res_barcode", code=code) + "\n" + render_analysis(result, tr),
                           reply_markup=result_kb(analysis, tr))
    await suggest_follow(status, session, user, tr, settings)


@router.message(StateFilter(None), F.text.regexp(barcode.BARCODE_RE.pattern))
async def on_barcode_text(message: Message, session: AsyncSession, user: User, tr: Translator,
                          settings: Settings) -> None:
    """Barcode typed as digits (e.g. when the camera can't read it)."""
    code = (message.text or "").strip()
    status = await message.reply(tr("analyzing"))
    found = await barcode.lookup(code, user.lang)
    if not found:
        await status.edit_text(tr("barcode_not_found", code=code))
        return
    await _send_barcode_result(status, session, user, tr, settings, code, found, f"barcode:{code}")


def limit_footer(q: Quota, tr: Translator) -> str:
    if q.remaining is None or q.remaining > LOW_REMAINING:
        return ""
    return ("\n\n" + tr("limit_left", left=q.remaining, limit=q.limit)
            + ("\n" + tr("bonus_left", n=q.bonus) if q.bonus else ""))


async def notify_referral(status: Message, bot: Bot, user: User, inviter: User, tr: Translator) -> None:
    log.info("referral_rewarded", user_id=user.id, inviter_id=inviter.id)
    try:
        await status.answer(tr("ref_bonus_friend", n=REFERRAL_BONUS))
        await bot.send_message(inviter.id, Translator(inviter.lang)("ref_bonus_inviter", n=REFERRAL_BONUS))
    except Exception:  # e.g. the inviter blocked the bot; the bonus itself is already saved
        log.exception("referral_notify_failed", user_id=user.id)


async def _analyze(message: Message, bot: Bot, session: AsyncSession, user: User, tr: Translator,
                   settings: Settings, vision: VisionClient, messages: list[Message],
                   files: list[IncomingFile]) -> None:
    status = await message.reply(tr("analyzing"))
    try:
        images = []
        code = None
        for f in files:
            buf = await bot.download(f.file_id)  # BytesIO in memory, never on disk
            raw = buf.read()
            if code is None:
                code = await asyncio.to_thread(barcode.decode_barcode, raw)
            images.append(prepare_image(raw, settings.max_file_mb))
        if code:
            # Packaged product: label data from Open Food Facts, no model call, doesn't use the limit.
            found = await barcode.lookup(code, user.lang)
            if found:
                del images
                await _send_barcode_result(status, session, user, tr, settings, code, found,
                                           ",".join(f.unique_id for f in files))
                return
            log.info("barcode_unknown", code=code)
        caption = next((m.caption for m in messages if m.caption), None)
        result = await vision.analyze_photos(images, user_context(user, caption))
        del images

        # Any answer from the model counts (it costs the same); failures and errors don't.
        if not result.is_food:
            q = await consume(session, user, settings)
            await session.commit()
            await status.edit_text(render_analysis(result, tr) + limit_footer(q, tr))
            return
        analysis = await AnalysisRepo(session).create(user.id, ",".join(f.unique_id for f in files), result)
        q = await consume(session, user, settings)
        inviter = await UserRepo(session).pay_referral(user)
        await session.commit()  # make it visible to button callbacks right away
        await status.edit_text(render_analysis(result, tr) + limit_footer(q, tr),
                               reply_markup=result_kb(analysis, tr))
        if inviter:
            await notify_referral(status, bot, user, inviter, tr)
        await suggest_follow(status, session, user, tr, settings)
    except ImageError as e:
        await status.edit_text(tr(f"err_{e.code}", mb=settings.max_file_mb))
    except VisionError as e:
        log.warning("analysis_failed", user_id=user.id, kind=e.kind)
        await status.edit_text(tr(f"err_{e.kind}"))
    except Exception:
        log.exception("analysis_crashed", user_id=user.id)
        await status.edit_text(tr("err_unavailable"))
