"""Onboarding/profile step definitions and pure helpers (no Telegram here — easy to test)."""

from dataclasses import dataclass

from bot.db.models import User
from bot.i18n import Translator
from bot.services.norms import daily_norm


@dataclass(frozen=True)
class Step:
    name: str          # step id used in callbacks / FSM
    field: str         # User attribute
    choices: tuple[str, ...] = ()
    lo: float = 0
    hi: float = 0
    integer: bool = False

    @property
    def is_choice(self) -> bool:
        return bool(self.choices)


STEPS: tuple[Step, ...] = (
    Step("sex", "sex", choices=("male", "female")),
    Step("age", "age", lo=10, hi=100, integer=True),
    Step("height", "height_cm", lo=100, hi=250),
    Step("weight", "weight_kg", lo=25, hi=350),
    Step("goal", "goal", choices=("lose", "maintain", "gain")),
    Step("activity", "activity", choices=("sedentary", "light", "moderate", "active", "very_active")),
)
STEP_BY_NAME = {s.name: s for s in STEPS}

# i18n key prefix for choice labels
CHOICE_PREFIX = {"sex": "sex_", "goal": "goal_", "activity": "act_"}


def next_step(current: str | None) -> Step | None:
    if current is None:
        return STEPS[0]
    idx = [s.name for s in STEPS].index(current)
    return STEPS[idx + 1] if idx + 1 < len(STEPS) else None


def parse_number(text: str | None, lo: float, hi: float, integer: bool = False) -> float | int | None:
    """'72,5 кг' -> 72.5. Returns None if not a number or out of range."""
    if not text:
        return None
    cleaned = "".join(ch for ch in text.replace(",", ".") if ch.isdigit() or ch == ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if not lo <= value <= hi:
        return None
    return round(value) if integer else round(value, 1)


def _fmt_num(v: float | None) -> str:
    if v is None:
        return ""
    return str(int(v)) if float(v).is_integer() else str(v)


def render_profile(user: User, tr: Translator) -> str:
    na = tr("not_set")

    def choice(step: str, value: str | None) -> str:
        return tr(CHOICE_PREFIX[step] + value) if value else na

    body = tr(
        "profile_body",
        sex=choice("sex", user.sex),
        age=user.age if user.age else na,
        height=tr("unit_cm", v=_fmt_num(user.height_cm)) if user.height_cm else na,
        weight=tr("unit_kg", v=_fmt_num(user.weight_kg)) if user.weight_kg else na,
        goal=choice("goal", user.goal),
        activity=choice("activity", user.activity),
    )
    norm = daily_norm(user.sex, user.age, user.height_cm, user.weight_kg, user.goal, user.activity)
    norm_text = (
        tr("norm_line", kcal=norm.kcal, p=norm.protein_g, f=norm.fat_g, c=norm.carbs_g)
        if norm
        else tr("norm_missing")
    )
    return f"{tr('profile_title')}\n\n{body}\n\n{norm_text}"
