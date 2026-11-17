from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from sqlalchemy import func, select

from bot.config import Settings
from bot.db.models import DiaryEntry
from bot.db.repo import DiaryRepo
from bot.handlers import diary as h
from bot.i18n import Translator
from bot.keyboards import DiaryCb
from bot.services.diary import (
    MAX_ITEMS,
    Totals,
    bar,
    day_range_utc,
    local_today,
    render_today,
    render_week,
    to_local,
)
from bot.services.norms import DailyNorm
from tests.conftest import make_call, make_message

TZ = ZoneInfo("Asia/Tashkent")  # UTC+5, no DST
RU, EN, UZ = Translator("ru"), Translator("en"), Translator("uz")
NORM = DailyNorm(kcal=2000, protein_g=100, fat_g=67, carbs_g=250)
SETTINGS = Settings(bot_token="1:x")
TODAY = date(2026, 11, 17)  # Tuesday


def entry(title="Плов", kcal=630.0, at=None, p=26.0, f=35.0, c=53.0, eid=None, user_id=42):
    return DiaryEntry(id=eid, user_id=user_id, title=title, kcal=kcal, protein_g=p, fat_g=f, carbs_g=c,
                      portion_g=350, eaten_at=at or datetime(2026, 11, 17, 8, 0, tzinfo=UTC))


# ---------- pure helpers ----------

def test_day_boundaries_follow_local_time():
    start, end = day_range_utc(TODAY, 1, TZ)
    assert start == datetime(2026, 11, 16, 19, 0, tzinfo=UTC)
    assert end - start == timedelta(days=1)
    assert local_today(TZ, datetime(2026, 11, 16, 19, 30, tzinfo=UTC)) == TODAY  # 00:30 in Tashkent
    assert local_today(TZ, datetime(2026, 11, 16, 18, 59, tzinfo=UTC)) == TODAY - timedelta(days=1)


def test_to_local_treats_naive_as_utc():
    assert to_local(datetime(2026, 11, 17, 3, 0), TZ).hour == 8


@pytest.mark.parametrize("value,target,filled", [(0, 100, 0), (50, 100, 5), (300, 100, 10), (10, 0, 0)])
def test_bar(value, target, filled):
    b = bar(value, target)
    assert len(b) == 10 and b.count("▓") == filled


def test_totals():
    t = Totals.of([entry(), entry(kcal=370, p=4, f=5, c=47)])
    assert (t.kcal, t.protein_g, t.count) == (1000, 30, 2)


# ---------- rendering ----------

def test_today_empty_with_and_without_norm():
    text = render_today([], None, RU, TZ, TODAY)
    assert "17.11" in text and "Записей пока нет" in text and "/profile" in text
    assert "Дневная норма: ~2000 ккал" in render_today([], NORM, RU, TZ, TODAY)


def test_today_with_entries_and_progress():
    entries = [entry(at=datetime(2026, 11, 17, 3, 15, tzinfo=UTC)),
               entry("Салат <b>", 370, datetime(2026, 11, 17, 9, 0, tzinfo=UTC), 4, 5, 47)]
    text = render_today(entries, NORM, RU, TZ, TODAY)
    assert "08:15 · Плов — 630 ккал" in text
    assert "Салат &lt;b&gt;" in text  # model-provided titles are escaped
    assert "Итого: 1000 ккал | Б 30 | Ж 40 | У 100" in text
    assert "🔥 1000 из 2000 ккал" in text and "▓▓▓▓▓░░░░░ 50%" in text
    assert "Б 30/100 г · Ж 40/67 г · У 100/250 г" in text
    assert "Осталось: 1000 ккал" in text and "±20–30%" in text


def test_today_over_norm_and_no_norm_hint():
    big = [entry(kcal=2300)]
    assert "Сверх нормы: 300 ккал" in render_today(big, NORM, RU, TZ, TODAY)
    assert "Over target by 300 kcal" in render_today(big, NORM, EN, TZ, TODAY)
    assert "/profile" in render_today(big, None, UZ, TZ, TODAY)


def test_today_long_list_is_truncated():
    entries = [entry(title="очень длинное название блюда " * 3) for _ in range(MAX_ITEMS + 3)]
    text = render_today(entries, NORM, RU, TZ, TODAY)
    assert "…и ещё 3" in text and len(text) < 4096


def test_week_view():
    entries = [
        entry(at=datetime(2026, 11, 11, 7, 0, tzinfo=UTC), kcal=1800),  # Wed 11.11
        entry(at=datetime(2026, 11, 17, 7, 0, tzinfo=UTC), kcal=1000),  # Tue 17.11
        entry(at=datetime(2026, 11, 17, 10, 0, tzinfo=UTC), kcal=1200),
    ]
    text = render_week(entries, NORM, RU, TZ, TODAY)
    assert "Последние 7 дней</b> · 11.11–17.11" in text
    assert "Ср 11.11 — 1800 ккал ▓▓▓▓▓▓▓▓▓░" in text
    assert "Вт 17.11 — 2200 ккал ▓▓▓▓▓▓▓▓▓▓" in text
    assert "Чт 12.11 — нет записей" in text
    assert "дней с записями: 2" in text and "Итого: 2000 ккал" in text
    assert "в среднем выходит 100%" in text
    assert "Mon 16.11 — no entries" in render_week(entries, None, EN, TZ, TODAY)
    assert "/profile" in render_week(entries, None, EN, TZ, TODAY)


def test_week_empty():
    assert "записей нет" in render_week([], NORM, RU, TZ, TODAY)


# ---------- repository ----------

async def test_list_between_and_delete(session, user, repo):
    other, _ = await repo.get_or_create(7)
    session.add_all([
        entry("вчера", at=datetime(2026, 11, 16, 18, 59, tzinfo=UTC)),
        entry("полночь", at=datetime(2026, 11, 16, 19, 0, tzinfo=UTC)),
        entry("обед", at=datetime(2026, 11, 17, 8, 0, tzinfo=UTC)),
        entry("чужое", at=datetime(2026, 11, 17, 8, 0, tzinfo=UTC), user_id=other.id),
    ])
    await session.flush()
    dr = DiaryRepo(session)
    rows = await dr.list_between(user.id, *day_range_utc(TODAY, 1, TZ))
    assert [r.title for r in rows] == ["полночь", "обед"]

    assert await dr.delete(rows[0].id, other.id) is False  # can't delete someone else's entry
    assert await dr.delete(rows[0].id, user.id) is True
    assert await session.scalar(select(func.count()).select_from(DiaryEntry)) == 3


# ---------- handlers ----------

async def add_now(session, user, n=2):
    session.add_all([entry(f"блюдо {i}", at=datetime.now(UTC), user_id=user.id) for i in range(n)])
    await session.commit()


async def test_cmd_diary(session, user, repo):
    await repo.update(user, sex="male", age=30, height_cm=180, weight_kg=80)
    await add_now(session, user)
    msg = make_message("/diary")
    await h.cmd_diary(msg, session, user, RU, SETTINGS)
    text = msg.answer.call_args.args[0]
    assert "блюдо 0" in text and "Итого: 1260 ккал" in text and "🔥 1260 из" in text
    labels = [b.text for row in msg.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
    assert labels == ["📅 Неделя", "🗑 Удалить запись"]


async def test_empty_diary_has_only_week_button(session, user):
    msg = make_message("/diary")
    await h.cmd_diary(msg, session, user, RU, SETTINGS)
    kb = msg.answer.call_args.kwargs["reply_markup"]
    assert [b.text for row in kb.inline_keyboard for b in row] == ["📅 Неделя"]


async def test_switch_views_and_not_modified_is_ignored(session, user):
    await add_now(session, user, 1)
    call = make_call()
    await h.on_view(call, DiaryCb(action="week"), session, user, RU, SETTINGS)
    assert "Последние 7 дней" in call.message.edit_text.call_args.args[0]
    call.answer.assert_awaited()

    call = make_call()
    call.message.edit_text.side_effect = TelegramBadRequest(
        method=EditMessageText(text="x"), message="message is not modified")
    await h.on_view(call, DiaryCb(action="today"), session, user, RU, SETTINGS)
    call.answer.assert_awaited()


async def test_delete_flow(session, user, repo):
    await add_now(session, user, 2)
    call = make_call()
    await h.on_delete_menu(call, session, user, RU, SETTINGS)
    kb = call.message.edit_reply_markup.call_args.kwargs["reply_markup"]
    buttons = [b for row in kb.inline_keyboard for b in row]
    assert buttons[0].text.startswith("❌ ") and "блюдо 0 · 630" in buttons[0].text
    assert buttons[-1].text == "← Назад"

    eid = DiaryCb.unpack(buttons[0].callback_data).eid
    call = make_call()
    await h.on_delete(call, DiaryCb(action="del", eid=eid), session, user, RU, SETTINGS)
    call.answer.assert_awaited_with("🗑 Запись удалена")
    assert "блюдо 0" not in call.message.edit_text.call_args.args[0]

    call = make_call()  # pressing a stale button again
    await h.on_delete(call, DiaryCb(action="del", eid=eid), session, user, RU, SETTINGS)
    assert "недоступен" in call.answer.call_args.args[0]


async def test_delete_menu_when_nothing_left(session, user):
    call = make_call()
    await h.on_delete_menu(call, session, user, RU, SETTINGS)
    assert "Записей пока нет" in call.message.edit_text.call_args.args[0]
    call.message.edit_reply_markup.assert_not_awaited()


def test_settings_timezone_validated():
    assert Settings(bot_token="1:x", timezone="Europe/Moscow").tz.key == "Europe/Moscow"
    with pytest.raises(ValueError):
        Settings(bot_token="1:x", timezone="Mars/Olympus")
