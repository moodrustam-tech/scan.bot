from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.db.models import Analysis, DiaryEntry, Payment, UsageCounter, User
from bot.services.schemas import FoodAnalysis

REFERRAL_BONUS = 3  # extra photos for both the inviter and the friend
PROFILE_FIELDS = {"sex", "age", "height_cm", "weight_kg", "goal", "activity"}


class UserRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def get(self, user_id: int) -> User | None:
        return await self.s.get(User, user_id)

    async def get_or_create(self, user_id: int, lang: str = "ru") -> tuple[User, bool]:
        user = await self.get(user_id)
        if user:
            return user, False
        user = User(id=user_id, lang=lang)
        self.s.add(user)
        await self.s.flush()
        return user, True

    async def update(self, user: User, **fields: Any) -> User:
        allowed = PROFILE_FIELDS | {"lang", "onboarded", "plan", "plan_until", "remind_morning", "remind_evening"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown user fields: {unknown}")
        for k, v in fields.items():
            setattr(user, k, v)
        await self.s.flush()
        return user

    async def set_referrer(self, user: User, inviter_id: int) -> bool:
        """Remembers who invited the user. Only for people who haven't scanned anything yet."""
        if user.referred_by and not user.referral_rewarded:
            return True  # the link was opened again before the first photo
        if (user.referred_by or inviter_id == user.id or await self.get(inviter_id) is None
                or await AnalysisRepo(self.s).count_for_user(user.id)):
            return False
        user.referred_by = inviter_id
        await self.s.flush()
        return True

    async def add_bonus(self, user_id: int, n: int) -> None:
        # Added in SQL: the inviter may be spending a bonus photo in another session right now.
        await self.s.execute(update(User).where(User.id == user_id).values(bonus_scans=User.bonus_scans + n))

    async def pay_referral(self, user: User) -> User | None:
        """Once per invited user: bonus photos to both. Returns the inviter to notify."""
        if not user.referred_by or user.referral_rewarded:
            return None
        inviter = await self.get(user.referred_by)
        if inviter is None:
            return None
        user.referral_rewarded = True
        await self.s.flush()
        await self.add_bonus(user.id, REFERRAL_BONUS)
        await self.add_bonus(inviter.id, REFERRAL_BONUS)
        return inviter

    async def delete_all(self, user_id: int) -> bool:
        """Full GDPR-style wipe. Explicit deletes so it works even without FK cascade."""
        for model in (DiaryEntry, Analysis, UsageCounter, Payment):
            await self.s.execute(delete(model).where(model.user_id == user_id))
        await self.s.execute(update(User).where(User.referred_by == user_id).values(referred_by=None))
        res = await self.s.execute(delete(User).where(User.id == user_id))
        await self.s.flush()
        return (res.rowcount or 0) > 0


def _effective_columns(result: FoodAnalysis, multiplier: float) -> dict[str, Any]:
    eff = result.scaled(multiplier)
    assert eff.dish and eff.portion_g and eff.kcal
    return {
        "dish_name": eff.dish.name[:200],
        "confidence": eff.dish.confidence,
        "portion_g": eff.portion_g.best,
        "kcal": eff.kcal.best,
        "protein_g": eff.protein_g or 0.0,
        "fat_g": eff.fat_g or 0.0,
        "carbs_g": eff.carbs_g or 0.0,
        "sugar_g": eff.sugar_g,
        "fiber_g": eff.fiber_g,
        "sodium_mg": eff.sodium_mg,
    }


class AnalysisRepo:
    """result_json keeps the base (x1) analysis; numeric columns hold the effective (x multiplier) values."""

    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def create(self, user_id: int, file_unique_id: str, result: FoodAnalysis) -> Analysis:
        """Only the result and Telegram's file_unique_id are stored: no image, no caption text."""
        a = Analysis(
            user_id=user_id,
            file_unique_id=file_unique_id[:128],
            result_json=result.model_dump(mode="json"),
            multiplier=1.0,
            **_effective_columns(result, 1.0),
        )
        self.s.add(a)
        await self.s.flush()
        return a

    async def count_for_user(self, user_id: int) -> int:
        return await self.s.scalar(select(func.count()).select_from(Analysis).where(Analysis.user_id == user_id)) or 0

    async def get_for_user(self, analysis_id: int, user_id: int) -> Analysis | None:
        a = await self.s.get(Analysis, analysis_id)
        return a if a and a.user_id == user_id else None

    async def update(self, a: Analysis, result: FoodAnalysis | None = None, multiplier: float | None = None) -> Analysis:
        if result is not None:
            a.result_json = result.model_dump(mode="json")
        if multiplier is not None:
            a.multiplier = multiplier
        for k, v in _effective_columns(base_result(a), a.multiplier).items():
            setattr(a, k, v)
        await self.s.flush()
        return a


def base_result(a: Analysis) -> FoodAnalysis:
    return FoodAnalysis.model_validate(a.result_json)


class PaymentRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def get_by_charge(self, charge_id: str) -> Payment | None:
        return await self.s.scalar(select(Payment).where(Payment.charge_id == charge_id))

    async def create(self, user_id: int, charge_id: str, currency: str, amount: int, days: int) -> Payment:
        p = Payment(user_id=user_id, charge_id=charge_id[:128], currency=currency, amount=amount, days=days)
        self.s.add(p)
        await self.s.flush()
        return p


class UsageRepo:
    """Per-user, per-local-day analysis counter (free-tier limit)."""

    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def get(self, user_id: int, day: date) -> int:
        row = await self.s.get(UsageCounter, (user_id, day))
        return row.count if row else 0

    async def increment(self, user_id: int, day: date) -> int:
        # Callers hold the per-user lock, so read-modify-write can't race within this process.
        row = await self.s.get(UsageCounter, (user_id, day))
        if row is None:
            row = UsageCounter(user_id=user_id, day=day, count=0)
            self.s.add(row)
        row.count += 1
        await self.s.flush()
        return row.count


class DiaryRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def add_from_analysis(self, a: Analysis) -> tuple[DiaryEntry, bool]:
        """Idempotent: pressing the button twice doesn't create a duplicate entry."""
        existing = await self.s.scalar(select(DiaryEntry).where(DiaryEntry.analysis_id == a.id))
        if existing:
            return existing, False
        e = DiaryEntry(
            user_id=a.user_id, analysis_id=a.id, title=a.dish_name, portion_g=a.portion_g,
            kcal=a.kcal, protein_g=a.protein_g, fat_g=a.fat_g, carbs_g=a.carbs_g,
            sugar_g=a.sugar_g, fiber_g=a.fiber_g,
        )
        self.s.add(e)
        await self.s.flush()
        return e, True

    async def list_between(self, user_id: int, start: datetime, end: datetime) -> list[DiaryEntry]:
        """Entries with start <= eaten_at < end (pass UTC-aware datetimes), oldest first."""
        rows = await self.s.scalars(
            select(DiaryEntry)
            .where(DiaryEntry.user_id == user_id, DiaryEntry.eaten_at >= start, DiaryEntry.eaten_at < end)
            .order_by(DiaryEntry.eaten_at, DiaryEntry.id)
        )
        return list(rows)

    async def delete(self, entry_id: int, user_id: int) -> bool:
        res = await self.s.execute(
            delete(DiaryEntry).where(DiaryEntry.id == entry_id, DiaryEntry.user_id == user_id))
        await self.s.flush()
        return (res.rowcount or 0) > 0
