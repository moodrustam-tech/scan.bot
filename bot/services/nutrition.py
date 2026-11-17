"""Normalization layer: recompute energy and macros from the ingredient list using a reference table.

The model estimates ingredient grams fairly well, but its arithmetic for calories can drift.
For every ingredient with a known `key` we take per-100 g values from data/nutrition_basic.json.
Ingredients without a key are filled in at the dish's own energy density as reported by the model.
If the table total differs from the model by more than 25% (and by a meaningful absolute amount),
the table value wins and the divergence is logged.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import structlog
from pydantic import BaseModel

from bot.services.schemas import FoodAnalysis, Range

log = structlog.get_logger()

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "nutrition_basic.json"

DIVERGENCE = 0.25  # relative difference that triggers replacement
MIN_COVERAGE = 0.5  # share of the portion's grams that must be known to trust the table
# Below these absolute differences a mismatch is noise (e.g. 2 g vs 3 g of protein is 50%).
ABS_FLOOR = {"kcal": 30.0, "protein_g": 3.0, "fat_g": 3.0, "carbs_g": 3.0}
CORE = ("kcal", "protein_g", "fat_g", "carbs_g")
EXTRAS = ("sugar_g", "fiber_g", "sodium_mg")


class Food(BaseModel):
    ru: str
    kcal: float
    protein_g: float
    fat_g: float
    carbs_g: float
    sugar_g: float
    fiber_g: float
    sodium_mg: float


@dataclass(frozen=True)
class Normalization:
    coverage: float = 0.0  # share of portion grams covered by known table keys
    table: dict[str, float] = field(default_factory=dict)  # table-based totals for the portion
    replaced: tuple[str, ...] = ()
    unknown_keys: tuple[str, ...] = ()


class NutritionTable:
    def __init__(self, foods: dict[str, Food]) -> None:
        self.foods = foods

    @classmethod
    def load(cls, path: Path = DATA_PATH) -> NutritionTable:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls({k: Food.model_validate(v) for k, v in raw["foods"].items()})

    def keys(self) -> list[str]:
        return sorted(self.foods)

    def __len__(self) -> int:
        return len(self.foods)

    def normalize(self, analysis: FoodAnalysis) -> tuple[FoodAnalysis, Normalization]:
        if not analysis.is_food or not analysis.ingredients or not analysis.portion_g or not analysis.kcal:
            return analysis, Normalization()

        unknown_keys = tuple(i.key for i in analysis.ingredients if i.key and i.key not in self.foods)
        if unknown_keys:
            log.info("nutrition_unknown_key", keys=list(unknown_keys))
        ingredients = [
            i if i.key is None or i.key in self.foods else i.model_copy(update={"key": None})
            for i in analysis.ingredients
        ]

        total_g = sum(i.grams for i in ingredients)
        portion = analysis.portion_g.best
        if total_g <= 0 or portion <= 0:
            return analysis, Normalization(unknown_keys=unknown_keys)
        # Treat the ingredient list as proportions of the stated portion.
        scale = portion / total_g

        known_g = 0.0
        sums = dict.fromkeys(CORE + EXTRAS, 0.0)
        for ing in ingredients:
            food = self.foods.get(ing.key) if ing.key else None
            if food is None:
                continue
            g = ing.grams * scale
            known_g += g
            for f in sums:
                sums[f] += getattr(food, f) * g / 100
        coverage = known_g / portion
        unknown_g = portion - known_g

        model = {"kcal": analysis.kcal.best, **{f: getattr(analysis, f) for f in CORE[1:] + EXTRAS}}
        table: dict[str, float] = {}
        for f in CORE:
            # Unknown ingredients are assumed to have the dish's average density per the model.
            table[f] = round(sums[f] + (model[f] or 0) * unknown_g / portion, 1)
        for f in EXTRAS:
            if coverage >= 0.999:
                table[f] = round(sums[f], 1)

        result_update: dict[str, object] = {"ingredients": ingredients}
        if coverage < MIN_COVERAGE:
            log.info("nutrition_low_coverage", dish=_dish(analysis), coverage=round(coverage, 2))
            return analysis.model_copy(update=result_update), Normalization(
                coverage=coverage, table=table, unknown_keys=unknown_keys)

        replaced: list[str] = []
        for f in CORE:
            m, t = model[f] or 0.0, table[f]
            diff = abs(t - m)
            if diff < ABS_FLOOR[f] or (m > 0 and diff / m <= DIVERGENCE):
                continue
            replaced.append(f)
            log.warning("nutrition_divergence", dish=_dish(analysis), field=f, model=round(m, 1), table=t,
                        ratio=round(t / m, 2) if m else None, coverage=round(coverage, 2))
            if f == "kcal":
                result_update["kcal"] = (analysis.kcal.scaled(t / m) if m > 0
                                         else Range(min=t * 0.85, max=t * 1.15, best=t))
            else:
                result_update[f] = t
        for f in EXTRAS:  # fill gaps only; added salt/sugar make table values a lower bound
            if model[f] is None and f in table:
                result_update[f] = table[f]
                replaced.append(f)

        return analysis.model_copy(update=result_update), Normalization(
            coverage=coverage, table=table, replaced=tuple(replaced), unknown_keys=unknown_keys)


def _dish(a: FoodAnalysis) -> str | None:
    return a.dish.name if a.dish else None
