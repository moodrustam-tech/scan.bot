"""Render FoodAnalysis into a compact HTML message (<= ~900 chars)."""

from html import escape

from bot.i18n import Translator
from bot.services.schemas import FoodAnalysis

MAX_LEN = 900
LOW_CONFIDENCE = 60
ITEM_MAX = 90


def _g(v: float) -> int:
    """Grams: round to 5."""
    return int(5 * round(v / 5))


def _kcal(v: float) -> int:
    return int(10 * round(v / 10))


def _n(v: float | None) -> int:
    return int(round(v or 0))


def _fmt_mult(m: float) -> str:
    return f"{m:g}"


def _e(text: str, limit: int = ITEM_MAX) -> str:
    text = text.strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return escape(text, quote=False)


def render_not_food(result: FoodAnalysis, tr: Translator) -> str:
    return tr("not_food", reason=_e(result.not_food_reason or "—", 200))


def render_analysis(base: FoodAnalysis, tr: Translator, multiplier: float = 1.0) -> str:
    if not base.is_food:
        return render_not_food(base, tr)
    r = base.scaled(multiplier)
    assert r.dish and r.portion_g and r.kcal

    def build(compact: int) -> str:
        """compact: 0 = full, 1 = no ingredients/GL, 2 = one item per list, 3 = shorter items."""
        item_limit = 60 if compact >= 3 else ITEM_MAX
        n_items = 1 if compact >= 2 else 2
        label = r.source == "label"
        if label:
            lines = [tr("res_title_label", name=_e(r.dish.name, 80))]
            portion = tr("res_portion_label", g=_n(r.portion_g.best))
        else:
            lines = [tr("res_title", name=_e(r.dish.name, 80), conf=r.dish.confidence)]
            portion = tr("res_portion", min=_g(r.portion_g.min), max=_g(r.portion_g.max))
        if multiplier != 1:
            portion += tr("res_multiplier", m=_fmt_mult(multiplier))
        lines.append(portion)
        lines.append(tr("res_energy", kcal=_n(r.kcal.best) if label else _kcal(r.kcal.best), p=_n(r.protein_g), f=_n(r.fat_g), c=_n(r.carbs_g)))
        extras = []
        if r.sugar_g is not None:
            extras.append(tr("res_sugar", v=_n(r.sugar_g)))
        if r.fiber_g is not None:
            extras.append(tr("res_fiber", v=_n(r.fiber_g)))
        if r.sodium_mg is not None:
            extras.append(tr("res_sodium", v=_n(r.sodium_mg)))
        if extras:
            lines.append("🧂 " + " | ".join(extras))
        if compact == 0:
            if r.glycemic_load:
                lines.append(tr("res_gl", v=tr(f"gl_{r.glycemic_load}")))
            if r.ingredients:
                items = ", ".join(f"{_e(i.name, 30)} ~{_g(i.grams)} г" if tr.lang == "ru"
                                  else f"{_e(i.name, 30)} ~{_g(i.grams)} g" for i in r.ingredients[:5])
                lines.append(tr("res_ingredients", v=items))
        if r.benefits:
            lines.append(tr("res_benefits", v="; ".join(_e(b, item_limit) for b in r.benefits[:n_items])))
        if r.risks:
            lines.append(tr("res_risks", v="; ".join(_e(x, item_limit) for x in r.risks[:n_items])))
        if r.goal_fit:
            lines.append(tr("res_goal", score=r.goal_fit.score, reason=_e(r.goal_fit.reason, item_limit)))
        if r.tips:
            lines.append(tr("res_tip", v="; ".join(_e(t, item_limit) for t in r.tips[:n_items])))
        if r.medical_note:
            lines.append(tr("res_medical", v=_e(r.medical_note, 150)))
        if r.dish.confidence < LOW_CONFIDENCE and not label:
            names = [r.dish.name] + [a.name for a in r.alternatives[:2]]
            options = f" {tr('res_or')} ".join(_e(n, 40) for n in names)
            lines.append(tr("res_clarify", options=options))
        lines.append("")
        lines.append(tr("res_disclaimer_label" if label else "res_disclaimer"))
        return "\n".join(lines)

    text = build(0)
    for level in (1, 2, 3):
        if len(text) <= MAX_LEN:
            break
        text = build(level)
    return text
