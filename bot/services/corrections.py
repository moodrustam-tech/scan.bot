"""Local corrections that don't need the model: weight-only fixes and portion multipliers."""

import re

from bot.services.schemas import FoodAnalysis, Range

MULTIPLIERS = (0.5, 1.0, 1.5, 2.0)

_WEIGHT_ONLY = re.compile(
    r"^\s*~?\s*(\d{2,4}(?:[.,]\d+)?)\s*(г|гр|грамм|грамма|граммов|g|gr|gram|grams|gramm)?\.?\s*$",
    re.IGNORECASE,
)


def parse_weight_only(text: str | None) -> float | None:
    """'350 г' / '~350g' / '350' -> 350.0. Anything with a dish name -> None (needs the model)."""
    m = _WEIGHT_ONLY.match(text or "")
    if not m:
        return None
    grams = float(m.group(1).replace(",", "."))
    return grams if 10 <= grams <= 3000 else None


def apply_weight(base: FoodAnalysis, grams: float) -> FoodAnalysis:
    """User stated the weight: scale everything and narrow the portion range around it."""
    assert base.portion_g and base.portion_g.best > 0
    result = base.scaled(grams / base.portion_g.best)
    result.portion_g = Range(min=grams * 0.95, max=grams * 1.05, best=grams)
    if result.kcal:
        best = result.kcal.best
        result.kcal = Range(min=best * 0.85, max=best * 1.15, best=best)  # composition is still estimated
    return result
