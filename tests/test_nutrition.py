import pytest
from structlog.testing import capture_logs

from bot.services.nutrition import NutritionTable
from bot.services.schemas import FoodAnalysis
from bot.services.vision import AnalysisContext, VisionClient
from tests.fakes import CAESAR, EMPTY_PLATE, PLOV, FakeAnthropic, response

TABLE = NutritionTable.load()


def analysis(base=PLOV, **over) -> FoodAnalysis:
    return FoodAnalysis.model_validate({**base, **over})


def test_table_size_and_sanity():
    assert 50 <= len(TABLE) <= 100
    for key, f in TABLE.foods.items():
        atwater = 4 * f.protein_g + 9 * f.fat_g + 4 * f.carbs_g
        assert abs(atwater - f.kcal) <= max(0.2 * f.kcal, 10), key
        assert f.sugar_g <= f.carbs_g + 0.01 and f.fiber_g <= f.carbs_g + 0.01, key


def test_prompt_example_keys_exist_in_table():
    for example in (PLOV, CAESAR):
        for ing in example["ingredients"]:
            assert ing["key"] in TABLE.foods, ing["key"]


@pytest.mark.parametrize("example", [PLOV, CAESAR])
def test_consistent_examples_are_left_alone(example):
    a = analysis(example)
    out, rep = TABLE.normalize(a)
    assert rep.coverage == pytest.approx(1.0) and rep.replaced == ()
    assert out.kcal == a.kcal and out.fat_g == a.fat_g
    assert abs(rep.table["kcal"] - a.kcal.best) / a.kcal.best < 0.1


def test_underestimated_kcal_is_replaced_and_logged():
    a = analysis(kcal={"min": 350, "max": 450, "best": 400}, fat_g=15)
    with capture_logs() as logs:
        out, rep = TABLE.normalize(a)
    assert set(rep.replaced) == {"kcal", "fat_g"}
    assert out.kcal.best == pytest.approx(rep.table["kcal"]) and 640 < out.kcal.best < 700
    assert out.kcal.min < out.kcal.best < out.kcal.max  # range width preserved
    assert out.fat_g == rep.table["fat_g"]
    assert out.protein_g == a.protein_g  # within 25%: model value kept
    events = [e for e in logs if e["event"] == "nutrition_divergence"]
    assert {e["field"] for e in events} == {"kcal", "fat_g"}
    assert events[0]["dish"] == "Плов узбекский"


def test_small_absolute_difference_is_noise():
    a = analysis(CAESAR, carbs_g=17)  # table ~22.5 g: +32% and 5.5 g apart -> replaced
    _, rep = TABLE.normalize(a)
    assert "carbs_g" in rep.replaced
    b = analysis(CAESAR, carbs_g=20.5)  # 2 g apart: below the 3 g floor
    assert TABLE.normalize(b)[1].replaced == ()


def test_zero_model_value_replaced_when_table_is_significant():
    a = analysis(protein_g=0)
    out, rep = TABLE.normalize(a)
    assert "protein_g" in rep.replaced and out.protein_g > 20


def test_ingredients_treated_as_proportions_of_portion():
    a = analysis(PLOV).scaled(2)
    halved = [i.model_copy(update={"grams": i.grams / 2}) for i in a.ingredients]
    out, rep = TABLE.normalize(a.model_copy(update={"ingredients": halved}))
    assert rep.replaced == () and abs(rep.table["kcal"] - a.kcal.best) / a.kcal.best < 0.1


def test_unknown_ingredients_use_model_density():
    ings = [dict(i) for i in PLOV["ingredients"]]
    ings[1] = {"name": "мясо", "key": "kazy_special", "grams": 85}  # unknown key
    with capture_logs() as logs:
        out, rep = TABLE.normalize(analysis(ingredients=ings))
    assert rep.unknown_keys == ("kazy_special",) and out.ingredients[1].key is None
    assert 0.7 < rep.coverage < 0.8
    assert any(e["event"] == "nutrition_unknown_key" for e in logs)
    assert "sugar_g" not in rep.table  # extras need full coverage


def test_soup_is_covered_when_broth_is_listed():
    borsch = {
        **PLOV,
        "dish": {"name": "Борщ", "confidence": 85},
        "portion_g": {"min": 300, "max": 400, "best": 350},
        "kcal": {"min": 150, "max": 230, "best": 190},
        "protein_g": 10, "fat_g": 9, "carbs_g": 17,
        "ingredients": [
            {"name": "бульон", "key": "broth_meat", "grams": 190},
            {"name": "свёкла", "key": "beet_boiled", "grams": 40},
            {"name": "капуста", "key": "cabbage_raw", "grams": 40},
            {"name": "картофель", "key": "potato_boiled", "grams": 30},
            {"name": "говядина", "key": "beef_cooked", "grams": 25},
            {"name": "морковь", "key": "carrot_raw", "grams": 10},
            {"name": "томатная паста", "key": "tomato_paste", "grams": 5},
            {"name": "сметана", "key": "sour_cream_20", "grams": 10},
        ],
    }
    out, rep = TABLE.normalize(analysis(borsch))
    assert rep.coverage == pytest.approx(1.0)
    assert 120 < rep.table["kcal"] < 230 and "kcal" not in rep.replaced


def test_low_coverage_never_replaces():
    ings = [{"name": n, "key": None, "grams": g} for n, g in (("a", 150), ("b", 150))]
    ings.append({"name": "масло", "key": "vegetable_oil", "grams": 50})
    out, rep = TABLE.normalize(analysis(ingredients=ings, kcal={"min": 90, "max": 110, "best": 100}))
    assert rep.coverage < 0.5 and rep.replaced == () and out.kcal.best == 100


def test_missing_extras_filled_from_table():
    out, rep = TABLE.normalize(analysis(CAESAR, sugar_g=None, sodium_mg=None))
    assert {"sugar_g", "sodium_mg"} <= set(rep.replaced)
    assert out.sodium_mg > 500 and out.sugar_g > 0


def test_not_food_and_empty_ingredients_untouched():
    a = analysis(EMPTY_PLATE)
    assert TABLE.normalize(a)[0] is a
    b = analysis(ingredients=[])
    assert TABLE.normalize(b)[0] is b
    c = analysis(ingredients=[{"name": "x", "key": None, "grams": 0}])
    assert TABLE.normalize(c)[1].coverage == 0


async def test_vision_client_normalizes_and_lists_keys():
    bad = {**PLOV, "kcal": {"min": 350, "max": 450, "best": 400}}
    fake = FakeAnthropic(response(bad), response(bad))
    client = VisionClient(api_key="t", model="m", client=fake, nutrition=TABLE, backoff_base_s=0)
    assert "rice_white_cooked" in client.system_prompt and "mung_bean_cooked" in client.system_prompt
    out = await client.analyze_photos([b"x"], AnalysisContext())
    assert out.kcal.best > 600
    out = await client.recalculate(analysis(), "300 г", AnalysisContext())
    assert out.kcal.best > 600
