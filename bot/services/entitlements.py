"""What a user is allowed to do. The single place to plug a paid subscription into.

Today: `free` users get FREE_DAILY_LIMIT analyses per local day; admins (ADMIN_IDS) are unlimited.
Subscription hook: set `user.plan = "premium"` and `user.plan_until` (e.g. from a Telegram Stars
payment handler) and the limit disappears until that date. Nothing else needs to change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import Settings
from bot.db.models import User
from bot.db.repo import UsageRepo, UserRepo
from bot.services.diary import local_today

PREMIUM_PLANS = {"premium"}


@dataclass(frozen=True)
class Entitlements:
    plan: str  # free | premium | admin
    daily_limit: int | None  # None = unlimited


@dataclass(frozen=True)
class Quota:
    used: int
    limit: int | None
    bonus: int = 0  # photos earned by inviting friends, spent after the daily limit

    @property
    def allowed(self) -> bool:
        return self.limit is None or self.used < self.limit or self.bonus > 0

    @property
    def remaining(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.used)


def has_active_plan(user: User, now: datetime | None = None) -> bool:
    if user.plan not in PREMIUM_PLANS:
        return False
    if user.plan_until is None:
        return True
    until = user.plan_until if user.plan_until.tzinfo else user.plan_until.replace(tzinfo=UTC)
    return until > (now or datetime.now(UTC))


def entitlements_for(user: User, settings: Settings, now: datetime | None = None) -> Entitlements:
    if user.id in settings.admin_id_set:
        return Entitlements("admin", None)
    if has_active_plan(user, now):
        return Entitlements(user.plan, None)
    limit = settings.free_daily_limit
    return Entitlements("free", limit if limit > 0 else None)  # 0 or less disables the limit


async def quota(session: AsyncSession, user: User, settings: Settings, now: datetime | None = None) -> Quota:
    used = await UsageRepo(session).get(user.id, local_today(settings.tz, now))
    await session.refresh(user, ["bonus_scans"])  # another update may have spent or added some since loading
    return Quota(used, entitlements_for(user, settings, now).daily_limit, user.bonus_scans)


async def consume(session: AsyncSession, user: User, settings: Settings, now: datetime | None = None) -> Quota:
    """Counts one analysis. Called only after the model returned a usable answer."""
    q = await quota(session, user, settings, now)
    if q.limit is not None and q.used >= q.limit and q.bonus > 0:
        await UserRepo(session).add_bonus(user.id, -1)
        return Quota(q.used, q.limit, q.bonus - 1)
    used = await UsageRepo(session).increment(user.id, local_today(settings.tz, now))
    return Quota(used, q.limit, q.bonus)
