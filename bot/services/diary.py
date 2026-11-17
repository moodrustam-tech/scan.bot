"""Diary: day boundaries in the bot's time zone, totals, and the /diary texts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from html import escape

from bot.db.models import DiaryEntry
from bot.i18n import Translator
from bot.services.norms import DailyNorm

BAR_LEN = 10
MAX_ITEMS = 20  # entries listed in the "today" view; the rest are summarized as "…and N more"
WEEK_DAYS = 7
TITLE_MAX = 40


@dataclass(frozen=True)
class Totals:
    kcal: float = 0.0
    protein_g: float = 0.0
    fat_g: float = 0.0
    carbs_g: float = 0.0
    count: int = 0

    @classmethod
    def of(cls, entries: Iterable[DiaryEntry]) -> Totals:
        t = cls()
        for e in entries:
            t = cls(t.kcal + e.kcal, t.protein_g + e.protein_g, t.fat_g + e.fat_g, t.carbs_g + e.carbs_g,
                    t.count + 1)
        return t


def local_today(tz: tzinfo, now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(tz).date()


def day_range_utc(first: date, days: int, tz: tzinfo) -> tuple[datetime, datetime]:
    """UTC bounds [start, end) covering `days` local calendar days starting at `first`."""
    start = datetime.combine(first, time.min, tzinfo=tz)
    end = datetime.combine(first + timedelta(days=days), time.min, tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def to_local(dt: datetime, tz: tzinfo) -> datetime:
    # SQLite returns naive datetimes; we always store UTC.
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(tz)


def bar(value: float, target: float) -> str:
    filled = max(0, min(BAR_LEN, round(value / target * BAR_LEN))) if target > 0 else 0
    return "▓" * filled + "░" * (BAR_LEN - filled)


def short_title(title: str) -> str:
    return title if len(title) <= TITLE_MAX else title[: TITLE_MAX - 1] + "…"


def _energy(tr: Translator, t: Totals) -> str:
    return tr("diary_total", kcal=round(t.kcal), p=round(t.protein_g), f=round(t.fat_g), c=round(t.carbs_g))


def _progress(tr: Translator, t: Totals, norm: DailyNorm) -> list[str]:
    lines = [
        tr("diary_progress", eaten=round(t.kcal), norm=norm.kcal),
        f"{bar(t.kcal, norm.kcal)} {round(t.kcal / norm.kcal * 100)}%",
        tr("diary_macros", p=round(t.protein_g), np=norm.protein_g, f=round(t.fat_g), nf=norm.fat_g,
           c=round(t.carbs_g), nc=norm.carbs_g),
    ]
    left = norm.kcal - round(t.kcal)
    lines.append(tr("diary_left", kcal=left) if left >= 0 else tr("diary_over", kcal=-left))
    return lines


def render_today(entries: list[DiaryEntry], norm: DailyNorm | None, tr: Translator, tz: tzinfo,
                 today: date) -> str:
    parts = [tr("diary_today_title", date=today.strftime("%d.%m"))]
    if not entries:
        parts.append(tr("diary_empty"))
        if norm:
            parts.append(tr("norm_line", kcal=norm.kcal, p=norm.protein_g, f=norm.fat_g, c=norm.carbs_g))
        else:
            parts.append(tr("diary_norm_hint"))
        return "\n\n".join(parts)

    items = [
        tr("diary_item", time=to_local(e.eaten_at, tz).strftime("%H:%M"), title=escape(short_title(e.title)),
           kcal=round(e.kcal))
        for e in entries[:MAX_ITEMS]
    ]
    if len(entries) > MAX_ITEMS:
        items.append(tr("diary_more", n=len(entries) - MAX_ITEMS))
    parts.append("\n".join(items))

    totals = Totals.of(entries)
    parts.append(_energy(tr, totals))
    parts.append("\n".join(_progress(tr, totals, norm)) if norm else tr("diary_norm_hint"))
    parts.append(tr("diary_note"))
    return "\n\n".join(parts)


def render_week(entries: list[DiaryEntry], norm: DailyNorm | None, tr: Translator, tz: tzinfo,
                today: date) -> str:
    first = today - timedelta(days=WEEK_DAYS - 1)
    by_day: dict[date, list[DiaryEntry]] = defaultdict(list)
    for e in entries:
        by_day[to_local(e.eaten_at, tz).date()].append(e)

    title = tr("diary_week_title", start=first.strftime("%d.%m"), end=today.strftime("%d.%m"))
    if not by_day:
        return "\n\n".join([title, tr("diary_week_empty")])

    rows = []
    for i in range(WEEK_DAYS):
        d = first + timedelta(days=i)
        label = f"{tr(f'wd_{d.weekday()}')} {d.strftime('%d.%m')}"
        day_entries = by_day.get(d)
        if not day_entries:
            rows.append(tr("diary_week_day_empty", day=label))
            continue
        kcal = Totals.of(day_entries).kcal
        suffix = f" {bar(kcal, norm.kcal)}" if norm else ""
        rows.append(tr("diary_week_day", day=label, kcal=round(kcal)) + suffix)

    days_logged = len(by_day)
    total = Totals.of(entries)
    avg = Totals(total.kcal / days_logged, total.protein_g / days_logged, total.fat_g / days_logged,
                 total.carbs_g / days_logged, days_logged)
    parts = [title, "\n".join(rows), tr("diary_week_avg", n=days_logged) + "\n" + _energy(tr, avg)]
    if norm:
        parts.append(tr("diary_week_norm", kcal=norm.kcal, pct=round(avg.kcal / norm.kcal * 100)))
    else:
        parts.append(tr("diary_norm_hint"))
    parts.append(tr("diary_note"))
    return "\n\n".join(parts)
