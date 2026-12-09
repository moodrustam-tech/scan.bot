from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

import pytest
import zxingcpp
from PIL import Image
from sqlalchemy import func, select

from bot.db.models import Analysis, UsageCounter
from bot.handlers import photo
from bot.services import barcode
from bot.services.barcode import analysis_from_off, decode_barcode
from tests.test_handlers_photo import SETTINGS, TR, fake_vision, photo_message, run_photo

NUTELLA = {
    "product_name": "Nutella",
    "brands": "Ferrero,Nutella",
    "product_quantity": 400,
    "nutriments": {"energy-kcal_100g": 539, "proteins_100g": 6.3, "fat_100g": 30.9,
                   "carbohydrates_100g": 57.5, "sugars_100g": 56.3, "fiber_100g": 0,
                   "salt_100g": 0.107, "saturated-fat_100g": 10.6},
}


def barcode_jpeg(code: str = "3017620422003") -> bytes:
    bc = zxingcpp.write_barcode(zxingcpp.BarcodeFormat.EAN13, code, width=600, height=300)
    img = Image.fromarray(bc).convert("RGB")
    canvas = Image.new("RGB", (900, 600), "white")
    canvas.paste(img, (150, 150))
    out = BytesIO()
    canvas.save(out, "JPEG", quality=95)
    return out.getvalue()


def test_decode_barcode_from_photo():
    assert decode_barcode(barcode_jpeg()) == "3017620422003"


def test_decode_returns_none_for_plain_photo_and_garbage():
    plain = BytesIO()
    Image.new("RGB", (400, 300), (200, 120, 40)).save(plain, "JPEG")
    assert decode_barcode(plain.getvalue()) is None
    assert decode_barcode(b"not an image") is None


def test_analysis_from_off_uses_package_weight_and_flags_risks():
    r = analysis_from_off(NUTELLA, "ru")
    assert r.is_food and r.dish.name == "Nutella (Ferrero)" and r.dish.confidence == 99
    assert r.portion_g.best == 400
    assert round(r.kcal.best) == 2156
    assert round(r.sugar_g) == 225
    assert any("сахара" in x for x in r.risks) and any("насыщенных" in x for x in r.risks)
    assert r.tips and "Open Food Facts" in r.tips[0]


def test_analysis_from_off_big_package_falls_back_to_100g():
    r = analysis_from_off({**NUTELLA, "product_quantity": 5000}, "en")
    assert r.portion_g.best == 100 and round(r.kcal.best) == 539
    assert "per 100 g" in r.tips[0]


def test_analysis_from_off_without_energy_is_none():
    assert analysis_from_off({"product_name": "X", "nutriments": {}}, "ru") is None


async def test_barcode_photo_skips_model_and_limit(session, user, state, monkeypatch):
    monkeypatch.setattr(barcode, "lookup", AsyncMock(return_value=analysis_from_off(NUTELLA, "ru")))
    msg, status = photo_message()
    bot = MagicMock()
    bot.download = AsyncMock(side_effect=lambda *_: BytesIO(barcode_jpeg()))
    vision = fake_vision()
    await run_photo(msg, state, session, user, vision, bot=bot)

    vision.analyze_photos.assert_not_called()
    text = status.edit_text.call_args.args[0]
    assert "Штрихкод 3017620422003" in text and "Nutella" in text
    assert await session.scalar(select(func.count()).select_from(Analysis)) == 1
    assert await session.scalar(select(func.count()).select_from(UsageCounter)) == 0


async def test_unknown_barcode_falls_back_to_model(session, user, state, monkeypatch):
    from tests.fakes import PLOV
    from bot.services.schemas import FoodAnalysis

    monkeypatch.setattr(barcode, "lookup", AsyncMock(return_value=None))
    msg, _ = photo_message()
    bot = MagicMock()
    bot.download = AsyncMock(side_effect=lambda *_: BytesIO(barcode_jpeg()))
    vision = fake_vision(FoodAnalysis.model_validate(PLOV))
    await run_photo(msg, state, session, user, vision, bot=bot)
    vision.analyze_photos.assert_called_once()


@pytest.mark.parametrize("found", [True, False])
async def test_barcode_typed_as_digits(session, user, found, monkeypatch):
    monkeypatch.setattr(barcode, "lookup",
                        AsyncMock(return_value=analysis_from_off(NUTELLA, "ru") if found else None))
    msg, status = photo_message()
    msg.text = "3017620422003"
    await photo.on_barcode_text(msg, session, user, TR, SETTINGS)
    text = status.edit_text.call_args.args[0]
    assert ("Nutella" in text) if found else ("не найден" in text)
