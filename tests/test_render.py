from bot.i18n import Translator
from bot.render import MAX_LEN, render_analysis
from bot.services.corrections import apply_weight, parse_weight_only
from bot.services.schemas import FoodAnalysis
from tests.fakes import CAESAR, EMPTY_PLATE, PLOV

RU, EN, UZ = Translator("ru"), Translator("en"), Translator("uz")


def test_plov_card_ru():
    text = render_analysis(FoodAnalysis.model_validate(PLOV), RU)
    assert "🍽 <b>Плов узбекский</b> — 90% уверенности" in text
    assert "⚖️ Порция: 330–370 г" in text
    assert "🔥 630 ккал | Б 26 | Ж 35 | У 53" in text
    assert "🧂 Сахар 4 г | Клетчатка 3 г | Натрий 900 мг" in text
    assert "🎯 Для вашей цели: 4/10" in text
    assert "±20–30%" in text
    assert "❓" not in text
    assert len(text) <= MAX_LEN


def test_multiplier_card():
    text = render_analysis(FoodAnalysis.model_validate(CAESAR), EN, multiplier=1.5)
    assert "(×1.5)" in text and "🔥 740 kcal | P 60" in text


def test_low_confidence_asks_to_clarify():
    data = dict(PLOV, dish={"name": "Плов", "confidence": 45},
                alternatives=[{"name": "Ризотто", "confidence": 35}])
    text = render_analysis(FoodAnalysis.model_validate(data), RU)
    assert "❓ Это Плов или Ризотто?" in text


def test_not_food():
    assert "I don't see food" in render_analysis(FoodAnalysis.model_validate(EMPTY_PLATE), EN)


def test_long_and_hostile_text_is_escaped_and_trimmed():
    long = "<script>" + "очень длинный текст " * 20
    data = dict(PLOV, benefits=[long, long], risks=[long, long], tips=[long, long],
                goal_fit={"score": 5, "reason": long}, medical_note=long)
    text = render_analysis(FoodAnalysis.model_validate(data), UZ)
    assert "<script>" not in text and "&lt;script&gt;" in text
    assert len(text) <= MAX_LEN


def test_parse_weight_only():
    assert parse_weight_only("350 г") == 350
    assert parse_weight_only("~400g") == 400
    assert parse_weight_only("250") == 250
    assert parse_weight_only("плов, 400 г") is None
    assert parse_weight_only("5") is None
    assert parse_weight_only(None) is None


def test_apply_weight():
    a = apply_weight(FoodAnalysis.model_validate(PLOV), 175)
    assert a.portion_g.best == 175 and a.portion_g.min < 175 < a.portion_g.max
    assert a.kcal.best == 315 and a.protein_g == 13
