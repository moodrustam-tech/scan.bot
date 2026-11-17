"""Photo (or album / image document) -> 'Analyzing…' -> edited into the result card."""

from dataclasses import dataclass

import structlog
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import Settings
from bot.db.models import User
from bot.db.repo import AnalysisRepo
from bot.handlers.states import FixState
from bot.i18n import Translator
from bot.keyboards import premium_buy_kb, result_kb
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
                tr("limit_reached", limit=q.limit) + ("\n\n" + tr("limit_premium_hint") if offer else ""),
                reply_markup=premium_buy_kb(tr, offer.stars) if offer else None,
            )
            return
        await _analyze(message, bot, session, user, tr, settings, vision, messages, files)
    finally:
        locks.release(user.id)


def limit_footer(q: Quota, tr: Translator) -> str:
    if q.remaining is None or q.remaining > LOW_REMAINING:
        return ""
    return "\n\n" + tr("limit_left", left=q.remaining, limit=q.limit)


async def _analyze(message: Message, bot: Bot, session: AsyncSession, user: User, tr: Translator,
                   settings: Settings, vision: VisionClient, messages: list[Message],
                   files: list[IncomingFile]) -> None:
    status = await message.reply(tr("analyzing"))
    try:
        images = []
        for f in files:
            buf = await bot.download(f.file_id)  # BytesIO in memory, never on disk
            images.append(prepare_image(buf.read(), settings.max_file_mb))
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
        await session.commit()  # make it visible to button callbacks right away
        await status.edit_text(render_analysis(result, tr) + limit_footer(q, tr),
                               reply_markup=result_kb(analysis.id, tr))
    except ImageError as e:
        await status.edit_text(tr(f"err_{e.code}", mb=settings.max_file_mb))
    except VisionError as e:
        log.warning("analysis_failed", user_id=user.id, kind=e.kind)
        await status.edit_text(tr(f"err_{e.kind}"))
    except Exception:
        log.exception("analysis_crashed", user_id=user.id)
        await status.edit_text(tr("err_unavailable"))
