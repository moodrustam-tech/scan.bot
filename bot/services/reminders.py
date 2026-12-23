"""Opt-in reminders: a morning summary of yesterday's diary and an evening "add your dinner" nudge.

The server calls `run_tick` every 10 minutes (bot/main.py); UptimeRobot keeps Render's free plan awake.
GitHub Actions also calls POST /cron/tick as a backup, but often hours late. `run_tick` sends whatever
is due in the current local hour and remembers the day, so extra or repeated calls never send twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.config import Settings
from bot.db.models import User
from bot.db.repo import DiaryRepo
from bot.i18n import Translator
from bot.services.diary import Totals, day_range_utc, to_local
from bot.services.norms import daily_norm

log = structlog.get_logger()

MORNING_HOUR = 9   # local time; sent during 09:00–11:59
EVENING_HOUR = 20  # sent during 20:00–22:59
WINDOW_HOURS = 3   # a missed cron hour is caught up within the window
DINNER_FROM = time(16, 0)  # an entry after this local time counts as dinner


@dataclass
class TickResult:
    morning: int = 0
    evening: int = 0
    skipped: int = 0
    blocked: int = 0
    errors: list[int] = field(default_factory=list)


def _in_window(hour: int, start: int) -> bool:
    return start <= hour < start + WINDOW_HOURS


def morning_text(user: User, entries: list, tr: Translator) -> str:
    if not entries:
        return tr("rem_morning_empty")
    t = Totals.of(entries)
    text = tr("rem_morning", kcal=round(t.kcal), p=round(t.protein_g), f=round(t.fat_g), c=round(t.carbs_g),
              n=t.count)
    norm = daily_norm(user.sex, user.age, user.height_cm, user.weight_kg, user.goal, user.activity)
    if norm:
        text += "\n" + tr("rem_morning_norm", pct=round(t.kcal / norm.kcal * 100), norm=norm.kcal)
    return text


async def _due_users(session: AsyncSession, flag, last_col, today) -> list[User]:
    rows = await session.scalars(
        select(User).where(flag.is_(True), or_(last_col.is_(None), last_col != today)))
    return list(rows)


async def run_tick(bot: Bot, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings,
                   now: datetime | None = None) -> TickResult:
    now_local = (now or datetime.now(UTC)).astimezone(settings.tz)
    today, hour = now_local.date(), now_local.hour
    res = TickResult()

    for kind in ("morning", "evening"):
        if not _in_window(hour, MORNING_HOUR if kind == "morning" else EVENING_HOUR):
            continue
        flag = User.remind_morning if kind == "morning" else User.remind_evening
        last = User.last_morning_on if kind == "morning" else User.last_evening_on
        async with sessionmaker() as session:
            users = await _due_users(session, flag, last, today)
            for user in users:
                tr = Translator(user.lang)
                repo = DiaryRepo(session)
                text = None
                if kind == "morning":
                    entries = await repo.list_between(user.id, *day_range_utc(today - timedelta(days=1), 1,
                                                                              settings.tz))
                    text = morning_text(user, entries, tr)
                else:
                    entries = await repo.list_between(user.id, *day_range_utc(today, 1, settings.tz))
                    if not any(to_local(e.eaten_at, settings.tz).time() >= DINNER_FROM for e in entries):
                        text = tr("rem_evening")
                # Mark first: a crash while sending must not turn into a resend loop.
                setattr(user, "last_morning_on" if kind == "morning" else "last_evening_on", today)
                await session.commit()
                if text is None:
                    res.skipped += 1
                    continue
                try:
                    await bot.send_message(user.id, text)
                    setattr(res, kind, getattr(res, kind) + 1)
                except TelegramForbiddenError:
                    user.remind_morning = user.remind_evening = False  # the user blocked the bot
                    await session.commit()
                    res.blocked += 1
                except Exception:
                    log.warning("reminder_send_failed", user_id=user.id, kind=kind, exc_info=True)
                    res.errors.append(user.id)
    log.info("cron_tick", hour=hour, morning=res.morning, evening=res.evening, skipped=res.skipped,
             blocked=res.blocked, errors=len(res.errors))
    return res
