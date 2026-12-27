from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import Settings
from bot.db.models import User
from bot.i18n import Translator
from bot.keyboards import profile_kb
from bot.services.billing import plan_until
from bot.services.entitlements import quota
from bot.services.profile import render_profile

router = Router(name="profile")


@router.message(Command("profile"))
async def cmd_profile(message: Message, session: AsyncSession, user: User, tr: Translator,
                      settings: Settings) -> None:
    q = await quota(session, user, settings)
    usage = (tr("usage_unlimited", used=q.used) if q.limit is None
             else tr("usage_line", used=q.used, limit=q.limit))
    if q.bonus:
        usage += "\n" + tr("bonus_left", n=q.bonus)
    until = plan_until(user)
    if until:
        usage += "\n" + tr("premium_active", date=until.astimezone(settings.tz).strftime("%d.%m.%Y"))
    await message.answer(render_profile(user, tr) + "\n\n" + usage, reply_markup=profile_kb(tr))
