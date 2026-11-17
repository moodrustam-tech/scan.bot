import pytest

from bot.db.models import User
from bot.i18n import Translator
from bot.services.profile import STEPS, next_step, parse_number, render_profile


@pytest.mark.parametrize(
    "text,lo,hi,integer,expected",
    [
        ("72,5", 25, 350, False, 72.5),
        ("72.5 кг", 25, 350, False, 72.5),
        ("180см", 100, 250, False, 180),
        ("30", 10, 100, True, 30),
        ("29.6", 10, 100, True, 30),
        ("abc", 10, 100, True, None),
        ("", 10, 100, True, None),
        (None, 10, 100, True, None),
        ("5", 10, 100, True, None),
        ("1.2.3", 10, 100, False, None),
    ],
)
def test_parse_number(text, lo, hi, integer, expected):
    assert parse_number(text, lo, hi, integer) == expected


def test_next_step_walks_all_steps():
    names, cur = [], None
    while (s := next_step(cur)) is not None:
        names.append(s.name)
        cur = s.name
    assert names == [s.name for s in STEPS]


def test_render_profile_full_shows_norm():
    u = User(id=1, lang="ru", sex="male", age=30, height_cm=180.0, weight_kg=80.5, goal="lose", activity="light")
    text = render_profile(u, Translator("ru"))
    assert "Мужской" in text and "180 см" in text and "80.5 кг" in text
    assert "Дневная норма" in text


def test_render_profile_empty_asks_to_fill():
    text = render_profile(User(id=1, lang="en"), Translator("en"))
    assert "To calculate your daily target" in text
    assert "Sex: —" in text
