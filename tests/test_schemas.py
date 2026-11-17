import pytest
from pydantic import ValidationError

from bot.services.schemas import ANALYSIS_JSON_SCHEMA, FoodAnalysis, Range
from tests.fakes import CAESAR, EMPTY_PLATE, PLOV, prompt_examples


def test_prompt_has_three_valid_examples():
    assert len(prompt_examples()) == 3
    plov = FoodAnalysis.model_validate(PLOV)
    caesar = FoodAnalysis.model_validate(CAESAR)
    empty = FoodAnalysis.model_validate(EMPTY_PLATE)
    assert plov.dish.name.startswith("Плов") and plov.glycemic_load == "high"
    assert caesar.goal_fit.score == 8
    assert empty.is_food is False and empty.dish is None


@pytest.mark.parametrize("example", [PLOV, CAESAR])
def test_examples_are_internally_consistent(example):
    a = FoodAnalysis.model_validate(example)
    grams = sum(i.grams for i in a.ingredients)
    assert abs(grams - a.portion_g.best) <= 0.05 * a.portion_g.best
    macro_kcal = 4 * a.protein_g + 9 * a.fat_g + 4 * a.carbs_g
    assert abs(macro_kcal - a.kcal.best) <= 0.10 * a.kcal.best


def test_example_keys_match_schema_exactly():
    for ex in prompt_examples():
        assert set(ex) == set(ANALYSIS_JSON_SCHEMA["properties"])


def _walk(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield schema
        for v in schema.values():
            yield from _walk(v)
    elif isinstance(schema, list):
        for v in schema:
            yield from _walk(v)


def test_json_schema_is_strict():
    objs = list(_walk(ANALYSIS_JSON_SCHEMA))
    assert len(objs) >= 5
    for o in objs:
        assert o["additionalProperties"] is False
        assert set(o["required"]) == set(o["properties"])


def test_range_is_reordered_and_non_negative():
    r = Range(min=400, max=-5, best=300)
    assert (r.min, r.best, r.max) == (0, 300, 400)


def test_values_are_clamped():
    data = dict(PLOV, dish={"name": "Плов", "confidence": 140}, goal_fit={"score": 0, "reason": "x"}, sugar_g=-3)
    a = FoodAnalysis.model_validate(data)
    assert a.dish.confidence == 100 and a.goal_fit.score == 1 and a.sugar_g == 0


def test_food_without_core_fields_is_rejected():
    with pytest.raises(ValidationError):
        FoodAnalysis.model_validate(dict(PLOV, kcal=None))


def test_invalid_enum_rejected():
    with pytest.raises(ValidationError):
        FoodAnalysis.model_validate(dict(PLOV, glycemic_load="extreme"))


def test_scaled_multiplies_everything():
    a = FoodAnalysis.model_validate(PLOV)
    b = a.scaled(2)
    assert b.portion_g.best == 700 and b.kcal.min == 1120 and b.protein_g == 52
    assert b.ingredients[0].grams == 320
    assert b.sodium_mg == 1800
    assert a.portion_g.best == 350  # original untouched
    assert a.scaled(1) == a
