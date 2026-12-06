"""Packaged products by barcode: decode it from the photo (zxing-cpp, locally) and take the
composition and nutrition facts from Open Food Facts. No model call, so it is free and exact.

`decode_barcode(image_bytes)` -> EAN/UPC digits or None.
`lookup(code)` -> FoodAnalysis built from the label (portion = package weight, or 100 g), or None.
"""

from __future__ import annotations

import io
import re
from typing import Any

import structlog

from bot.services.schemas import FoodAnalysis, Hypothesis, Range

log = structlog.get_logger()

OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
# product_quantity disappears from the answer when nutriments is requested too, so "quantity" (text) is parsed.
OFF_FIELDS = "product_name,product_name_ru,product_name_uz,product_name_en,brands,quantity,product_quantity,nutriments"
QTY_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|кг|g|gr|г|гр|ml|мл|cl|l|л)\b", re.I)
_UNIT_G = {"kg": 1000, "кг": 1000, "g": 1, "gr": 1, "г": 1, "гр": 1, "ml": 1, "мл": 1, "cl": 10, "l": 1000, "л": 1000}
USER_AGENT = "FoodScanBot/1.0 (Telegram nutrition bot)"
BARCODE_RE = re.compile(r"^\d{8,14}$")
DEFAULT_PORTION_G = 100.0
MAX_PORTION_G = 1000.0  # bigger packages are rarely eaten at once: show per 100 g instead

# Per 100 g thresholds (UK FSA "high" traffic light) for the risks line.
HIGH_SUGAR = 22.5
HIGH_SAT_FAT = 5.0
HIGH_SALT = 1.5
HIGH_FIBER = 6.0
HIGH_PROTEIN = 12.0

_TEXTS = {
    "ru": {
        "sugar": "много сахара ({v:g} г на 100 г)",
        "satfat": "много насыщенных жиров ({v:g} г на 100 г)",
        "salt": "много соли ({v:g} г на 100 г)",
        "fiber": "много клетчатки ({v:g} г на 100 г)",
        "protein": "хороший источник белка ({v:g} г на 100 г)",
        "source": "Данные с упаковки (Open Food Facts). Порция = вес упаковки, поменяйте кнопкой «Порция».",
        "source100": "Данные с упаковки (Open Food Facts), расчёт на 100 г. Поменяйте кнопкой «Порция».",
    },
    "uz": {
        "sugar": "shakar ko'p (100 g da {v:g} g)",
        "satfat": "to'yingan yog' ko'p (100 g da {v:g} g)",
        "salt": "tuz ko'p (100 g da {v:g} g)",
        "fiber": "kletchatka ko'p (100 g da {v:g} g)",
        "protein": "yaxshi oqsil manbai (100 g da {v:g} g)",
        "source": "Qadoqdagi ma'lumot (Open Food Facts). Porsiya = qadoq og'irligi, «Porsiya» tugmasi bilan o'zgartiring.",
        "source100": "Qadoqdagi ma'lumot (Open Food Facts), 100 g uchun. «Porsiya» tugmasi bilan o'zgartiring.",
    },
    "en": {
        "sugar": "high in sugar ({v:g} g per 100 g)",
        "satfat": "high in saturated fat ({v:g} g per 100 g)",
        "salt": "high in salt ({v:g} g per 100 g)",
        "fiber": "high in fibre ({v:g} g per 100 g)",
        "protein": "good source of protein ({v:g} g per 100 g)",
        "source": "Label data (Open Food Facts). Portion = package weight; change it with “Portion”.",
        "source100": "Label data (Open Food Facts), per 100 g; change it with “Portion”.",
    },
}


def decode_barcode(image_bytes: bytes) -> str | None:
    """First EAN/UPC barcode found in the image, or None. Never raises."""
    try:
        import zxingcpp
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes))
        img.load()
        formats = [zxingcpp.BarcodeFormat.EAN13, zxingcpp.BarcodeFormat.EAN8,
                   zxingcpp.BarcodeFormat.UPCA, zxingcpp.BarcodeFormat.UPCE]
        for res in zxingcpp.read_barcodes(img, formats=formats):
            text = (res.text or "").strip()
            if BARCODE_RE.match(text):
                return text
    except Exception:
        log.warning("barcode_decode_failed", exc_info=True)
    return None


def _num(n: dict[str, Any], key: str) -> float | None:
    v = n.get(key)
    try:
        return None if v is None or v == "" else max(0.0, float(v))
    except (TypeError, ValueError):
        return None


def package_grams(p: dict[str, Any]) -> float | None:
    """Net weight/volume of one unit in grams (ml ~ g). "6 x 330 ml" -> 330."""
    v = _num(p, "product_quantity")
    if v:
        return v
    m = QTY_RE.findall(str(p.get("quantity") or ""))
    if not m:
        return None
    num, unit = m[-1]
    try:
        return float(num.replace(",", ".")) * _UNIT_G[unit.lower()]
    except (ValueError, KeyError):
        return None


def _name(p: dict[str, Any], lang: str) -> str:
    name = (p.get(f"product_name_{lang}") or p.get("product_name") or p.get("product_name_ru")
            or p.get("product_name_en") or "").strip()
    brand = (p.get("brands") or "").split(",")[0].strip()
    if brand and brand.lower() not in name.lower():
        name = f"{name} ({brand})" if name else brand
    return name


def analysis_from_off(product: dict[str, Any], lang: str) -> FoodAnalysis | None:
    """Builds a FoodAnalysis from an Open Food Facts product; None if there is no energy value."""
    n = product.get("nutriments") or {}
    kcal100 = _num(n, "energy-kcal_100g")
    if kcal100 is None and _num(n, "energy_100g") is not None:
        kcal100 = _num(n, "energy_100g") / 4.184  # kJ -> kcal
    name = _name(product, lang)
    if kcal100 is None or not name:
        return None

    package = package_grams(product)
    portion = package if package and 0 < package <= MAX_PORTION_G else DEFAULT_PORTION_G
    k = portion / 100.0

    def per(key: str) -> float | None:
        v = _num(n, key)
        return None if v is None else v * k

    sodium100 = _num(n, "sodium_100g")
    if sodium100 is None and _num(n, "salt_100g") is not None:
        sodium100 = _num(n, "salt_100g") / 2.5
    t = _TEXTS.get(lang, _TEXTS["ru"])

    risks, benefits = [], []
    for key, limit, text in (("sugars_100g", HIGH_SUGAR, "sugar"), ("saturated-fat_100g", HIGH_SAT_FAT, "satfat"),
                             ("salt_100g", HIGH_SALT, "salt")):
        v = _num(n, key)
        if v is not None and v > limit:
            risks.append(t[text].format(v=round(v, 1)))
    for key, limit, text in (("fiber_100g", HIGH_FIBER, "fiber"), ("proteins_100g", HIGH_PROTEIN, "protein")):
        v = _num(n, key)
        if v is not None and v >= limit:
            benefits.append(t[text].format(v=round(v, 1)))

    kcal = kcal100 * k
    return FoodAnalysis(
        is_food=True,
        dish=Hypothesis(name=name[:200], confidence=99),
        portion_g=Range(min=portion, max=portion, best=portion),
        kcal=Range(min=kcal, max=kcal, best=kcal),
        protein_g=per("proteins_100g") or 0.0,
        fat_g=per("fat_100g") or 0.0,
        carbs_g=per("carbohydrates_100g") or 0.0,
        sugar_g=per("sugars_100g"),
        fiber_g=per("fiber_100g"),
        sodium_mg=None if sodium100 is None else sodium100 * 1000 * k,
        benefits=benefits,
        risks=risks,
        tips=[t["source"] if package and 0 < package <= MAX_PORTION_G else t["source100"]],
        source="label",
    )


async def lookup(code: str, lang: str, timeout_s: float = 10.0) -> FoodAnalysis | None:
    """Open Food Facts lookup. None if the product is unknown, has no nutrition facts, or the API fails."""
    if not BARCODE_RE.match(code):
        return None
    import aiohttp

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s),
                                         headers={"User-Agent": USER_AGENT}) as http:
            async with http.get(OFF_URL.format(code=code), params={"fields": OFF_FIELDS}) as r:
                if r.status != 200:
                    log.info("off_not_found", code=code, status=r.status)
                    return None
                data = await r.json(content_type=None)
    except Exception:
        log.warning("off_lookup_failed", code=code, exc_info=True)
        return None
    if data.get("status") != 1 or not data.get("product"):
        return None
    return analysis_from_off(data["product"], lang)
