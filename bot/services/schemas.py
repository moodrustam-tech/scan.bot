"""Response contract for the vision model.

`FoodAnalysis` (Pydantic) validates and normalizes whatever the model returns.
`ANALYSIS_JSON_SCHEMA` is the strict JSON schema sent to the API via
`output_config.format`, so the model is constrained to the same shape.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

GlycemicLoad = Literal["low", "medium", "high"]


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class Range(BaseModel):
    min: float
    max: float
    best: float

    @model_validator(mode="after")
    def _order(self) -> Range:
        lo, mid, hi = sorted(max(0.0, x) for x in (self.min, self.best, self.max))
        self.min, self.best, self.max = lo, mid, hi
        return self

    def scaled(self, k: float) -> Range:
        return Range(min=self.min * k, max=self.max * k, best=self.best * k)


class Hypothesis(BaseModel):
    name: str = Field(min_length=1)
    confidence: int

    @field_validator("confidence", mode="before")
    @classmethod
    def _conf(cls, v: Any) -> int:
        return int(_clamp(round(float(v)), 0, 100))


class Ingredient(BaseModel):
    name: str = Field(min_length=1)
    key: str | None = None  # id in data/nutrition_basic.json, if known
    grams: float

    @field_validator("grams")
    @classmethod
    def _grams(cls, v: float) -> float:
        return max(0.0, v)


class GoalFit(BaseModel):
    score: int
    reason: str

    @field_validator("score", mode="before")
    @classmethod
    def _score(cls, v: Any) -> int:
        return int(_clamp(round(float(v)), 1, 10))


class FoodAnalysis(BaseModel):
    is_food: bool
    not_food_reason: str | None = None
    dish: Hypothesis | None = None
    alternatives: list[Hypothesis] = Field(default_factory=list)
    ingredients: list[Ingredient] = Field(default_factory=list)
    portion_g: Range | None = None
    kcal: Range | None = None
    protein_g: float | None = None
    fat_g: float | None = None
    carbs_g: float | None = None
    sugar_g: float | None = None
    fiber_g: float | None = None
    sodium_mg: float | None = None
    glycemic_load: GlycemicLoad | None = None
    benefits: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    goal_fit: GoalFit | None = None
    tips: list[str] = Field(default_factory=list)
    medical_note: str | None = None
    # "label" = exact data from the package (barcode / Open Food Facts), not a photo estimate
    source: Literal["label"] | None = None

    @field_validator("protein_g", "fat_g", "carbs_g", "sugar_g", "fiber_g", "sodium_mg")
    @classmethod
    def _non_negative(cls, v: float | None) -> float | None:
        return None if v is None else max(0.0, v)

    @model_validator(mode="after")
    def _food_requires_core_fields(self) -> FoodAnalysis:
        if self.is_food:
            missing = [
                f for f in ("dish", "portion_g", "kcal", "protein_g", "fat_g", "carbs_g")
                if getattr(self, f) is None
            ]
            if missing:
                raise ValueError(f"is_food=true but missing: {missing}")
        return self

    def scaled(self, k: float) -> FoodAnalysis:
        """Same dish, portion multiplied by k (grams, energy and nutrients scale linearly)."""
        if not self.is_food or k == 1:
            return self.model_copy(deep=True)

        def mul(v: float | None) -> float | None:
            return None if v is None else v * k

        return self.model_copy(
            deep=True,
            update={
                "ingredients": [i.model_copy(update={"grams": i.grams * k}) for i in self.ingredients],
                "portion_g": self.portion_g.scaled(k) if self.portion_g else None,
                "kcal": self.kcal.scaled(k) if self.kcal else None,
                **{f: mul(getattr(self, f)) for f in
                   ("protein_g", "fat_g", "carbs_g", "sugar_g", "fiber_g", "sodium_mg")},
            },
        )


# ---------- strict JSON schema for output_config.format ----------

def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_NUM = {"type": "number"}
_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}
_RANGE = _obj({"min": _NUM, "max": _NUM, "best": _NUM})
_HYP = _obj({"name": _STR, "confidence": {"type": "integer"}})

ANALYSIS_JSON_SCHEMA: dict[str, Any] = _obj(
    {
        "is_food": {"type": "boolean"},
        "not_food_reason": _nullable(_STR),
        "dish": _nullable(_HYP),
        "alternatives": {"type": "array", "items": _HYP},
        "ingredients": {
            "type": "array",
            "items": _obj({"name": _STR, "key": _nullable(_STR), "grams": _NUM}),
        },
        "portion_g": _nullable(_RANGE),
        "kcal": _nullable(_RANGE),
        "protein_g": _nullable(_NUM),
        "fat_g": _nullable(_NUM),
        "carbs_g": _nullable(_NUM),
        "sugar_g": _nullable(_NUM),
        "fiber_g": _nullable(_NUM),
        "sodium_mg": _nullable(_NUM),
        "glycemic_load": _nullable({"type": "string", "enum": ["low", "medium", "high"]}),
        "benefits": _STRS,
        "risks": _STRS,
        "goal_fit": _nullable(_obj({"score": {"type": "integer"}, "reason": _STR})),
        "tips": _STRS,
        "medical_note": _nullable(_STR),
    }
)
