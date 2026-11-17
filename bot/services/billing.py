"""Premium via Telegram Stars (currency XTR): invoice payload, validation, granting and revoking time.

Purchases are one-off periods (e.g. 30 days) that stack: buying again before expiry adds days.
Entitlements (services/entitlements.py) read `user.plan` / `user.plan_until`; nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from bot.config import Settings
from bot.db.models import User
from bot.services.entitlements import has_active_plan

CURRENCY = "XTR"
PREMIUM = "premium"
PAYLOAD_PREFIX = "premium"


@dataclass(frozen=True)
class Offer:
    stars: int
    days: int


def current_offer(settings: Settings) -> Offer | None:
    if settings.premium_price_stars <= 0 or settings.premium_days <= 0:
        return None
    return Offer(settings.premium_price_stars, settings.premium_days)


def make_payload(user_id: int, offer: Offer) -> str:
    # Price is part of the payload so a stale invoice can't be paid after the price changes.
    return f"{PAYLOAD_PREFIX}:{user_id}:{offer.days}:{offer.stars}"


def parse_payload(payload: str) -> tuple[int, Offer] | None:
    parts = payload.split(":")
    if len(parts) != 4 or parts[0] != PAYLOAD_PREFIX or not all(p.isdigit() for p in parts[1:]):
        return None
    return int(parts[1]), Offer(stars=int(parts[3]), days=int(parts[2]))


def validate_checkout(payload: str, payer_id: int, currency: str, amount: int, settings: Settings) -> bool:
    """The invoice must be ours, for this payer, at today's price, paid in Stars."""
    parsed = parse_payload(payload)
    offer = current_offer(settings)
    if parsed is None or offer is None:
        return False
    user_id, paid_offer = parsed
    return user_id == payer_id and currency == CURRENCY and paid_offer == offer and amount == offer.stars


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def plan_until(user: User, now: datetime | None = None) -> datetime | None:
    """End of an active premium period, or None if the user is not premium right now."""
    if not has_active_plan(user, now) or user.plan_until is None:
        return None
    return _aware(user.plan_until)


def grant_days(user: User, days: int, now: datetime | None = None) -> datetime:
    """Adds days on top of an active period, otherwise starts from now. Returns the new end."""
    now = now or datetime.now(UTC)
    start = plan_until(user, now) or now
    user.plan = PREMIUM
    user.plan_until = start + timedelta(days=days)
    return user.plan_until


def revoke_days(user: User, days: int, now: datetime | None = None) -> datetime | None:
    """After a refund: removes the purchased days. Returns the remaining end, or None if nothing is left."""
    now = now or datetime.now(UTC)
    current = plan_until(user, now)
    if current is None:
        return None
    new_end = current - timedelta(days=days)
    if new_end <= now:
        user.plan, user.plan_until = "free", None
        return None
    user.plan_until = new_end
    return new_end
