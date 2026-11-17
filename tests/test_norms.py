import pytest

from bot.services.norms import bmr_mifflin, daily_norm


def test_bmr_male_and_female():
    assert bmr_mifflin("male", 80, 180, 30) == pytest.approx(1780)
    assert bmr_mifflin("female", 60, 165, 25) == pytest.approx(1345.25)


def test_daily_norm_maintain_moderate():
    n = daily_norm("male", 30, 180, 80, "maintain", "moderate")
    assert n.kcal == round(1780 * 1.55)
    assert n.protein_g == 112
    # macros add back up to kcal (rounding tolerance)
    assert abs(n.protein_g * 4 + n.fat_g * 9 + n.carbs_g * 4 - n.kcal) < 15


def test_goal_adjusts_kcal():
    lose = daily_norm("female", 25, 165, 60, "lose", "light")
    gain = daily_norm("female", 25, 165, 60, "gain", "light")
    keep = daily_norm("female", 25, 165, 60, "maintain", "light")
    assert lose.kcal < keep.kcal < gain.kcal


def test_defaults_when_goal_activity_missing():
    n = daily_norm("female", 25, 165, 60)
    assert n.kcal == round(1345.25 * 1.375)


@pytest.mark.parametrize(
    "args",
    [(None, 30, 180, 80), ("male", None, 180, 80), ("male", 30, None, 80), ("male", 30, 180, None), ("x", 30, 180, 80)],
)
def test_missing_fields_return_none(args):
    assert daily_norm(*args) is None
