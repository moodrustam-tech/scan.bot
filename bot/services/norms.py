"""Daily energy / macro targets: Mifflin–St Jeor BMR x activity factor, adjusted for goal."""

from dataclasses import dataclass

ACTIVITY_FACTORS: dict[str, float] = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}
GOAL_ADJUST: dict[str, float] = {"lose": 0.85, "maintain": 1.0, "gain": 1.10}
PROTEIN_G_PER_KG: dict[str, float] = {"lose": 1.8, "maintain": 1.4, "gain": 1.7}
FAT_SHARE = 0.30


@dataclass(frozen=True)
class DailyNorm:
    kcal: int
    protein_g: int
    fat_g: int
    carbs_g: int


def bmr_mifflin(sex: str, weight_kg: float, height_cm: float, age: int) -> float:
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    return base + 5 if sex == "male" else base - 161


def daily_norm(
    sex: str | None,
    age: int | None,
    height_cm: float | None,
    weight_kg: float | None,
    goal: str | None = None,
    activity: str | None = None,
) -> DailyNorm | None:
    """Returns None if the minimum fields (sex, age, height, weight) are missing."""
    if sex not in ("male", "female") or not (age and height_cm and weight_kg):
        return None
    goal = goal if goal in GOAL_ADJUST else "maintain"
    factor = ACTIVITY_FACTORS.get(activity or "", ACTIVITY_FACTORS["light"])
    kcal = bmr_mifflin(sex, weight_kg, height_cm, age) * factor * GOAL_ADJUST[goal]
    protein = weight_kg * PROTEIN_G_PER_KG[goal]
    fat = kcal * FAT_SHARE / 9
    carbs = max(0.0, (kcal - protein * 4 - fat * 9) / 4)
    return DailyNorm(round(kcal), round(protein), round(fat), round(carbs))
