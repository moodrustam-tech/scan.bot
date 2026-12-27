from urllib.parse import quote, urlencode

from aiogram.enums import ButtonStyle
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.db.models import Analysis
from bot.db.repo import REFERRAL_BONUS
from bot.i18n import LANGS, LOCALES, Translator
from bot.services.corrections import MULTIPLIERS
from bot.services.profile import CHOICE_PREFIX, Step


BOT_URL = "https://t.me/oshmeter_bot"


class LangCb(CallbackData, prefix="lang"):
    code: str
    after: str = "none"  # "start" -> continue with welcome/onboarding


class OnbCb(CallbackData, prefix="onb"):
    step: str   # step name, or "start"/"later"
    value: str  # choice value or "skip"


class DeleteCb(CallbackData, prefix="del"):
    confirm: bool


class ResCb(CallbackData, prefix="res"):
    action: str  # fix | diary | portion | mult | back
    aid: int
    m: float = 1.0


class RemCb(CallbackData, prefix="rem"):
    kind: str  # morning | evening


def reminders_kb(tr: Translator, morning: bool, evening: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=("✅ " if morning else "☐ ") + tr("btn_rem_morning"), callback_data=RemCb(kind="morning"))
    kb.button(text=("✅ " if evening else "☐ ") + tr("btn_rem_evening"), callback_data=RemCb(kind="evening"))
    kb.adjust(1)
    return kb.as_markup()


class PremiumCb(CallbackData, prefix="prem"):
    action: str  # buy | info


def premium_buy_kb(tr: Translator, stars: int, channel_url: str = "") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_buy", price=stars), callback_data=PremiumCb(action="buy"), style=ButtonStyle.PRIMARY)
    if channel_url:
        kb.button(text=tr("btn_channel"), url=channel_url)
    kb.adjust(1)
    return kb.as_markup()


def channel_kb(tr: Translator, channel_url: str) -> InlineKeyboardMarkup | None:
    if not channel_url:
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_channel"), url=channel_url)
    return kb.as_markup()


def instagram_kb(tr: Translator, instagram_url: str) -> InlineKeyboardMarkup | None:
    if not instagram_url:
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_instagram"), url=instagram_url)
    return kb.as_markup()


def premium_info_kb(tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_premium"), callback_data=PremiumCb(action="info"))
    return kb.as_markup()


class DiaryCb(CallbackData, prefix="diary"):
    action: str  # today | week | delmenu | del
    eid: int = 0


DEL_MENU_MAX = 10


def diary_today_kb(tr: Translator, has_entries: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_week"), callback_data=DiaryCb(action="week"))
    if has_entries:
        kb.button(text=tr("btn_del_menu"), callback_data=DiaryCb(action="delmenu"))
    kb.adjust(2)
    return kb.as_markup()


def diary_week_kb(tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_today"), callback_data=DiaryCb(action="today"))
    return kb.as_markup()


def diary_delete_kb(items: list[tuple[int, str]], tr: Translator) -> InlineKeyboardMarkup:
    """items: (entry_id, label), newest last; only the last DEL_MENU_MAX are offered."""
    kb = InlineKeyboardBuilder()
    for eid, label in items[-DEL_MENU_MAX:]:
        kb.button(text=f"❌ {label}", callback_data=DiaryCb(action="del", eid=eid))
    kb.button(text=tr("btn_back"), callback_data=DiaryCb(action="today"))
    kb.adjust(1)
    return kb.as_markup()


def share_url(a: Analysis, tr: Translator) -> str:
    """Telegram's own "send to a chat" window with the result and the user's invite link."""
    text = tr("share_text", dish=a.dish_name[:60], kcal=round(a.kcal), n=REFERRAL_BONUS)
    return "https://t.me/share/url?" + urlencode(
        {"url": f"{BOT_URL}?start=ref_{a.user_id}", "text": text}, quote_via=quote)


def result_kb(a: Analysis, tr: Translator) -> InlineKeyboardMarkup:
    aid = a.id
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_fix"), callback_data=ResCb(action="fix", aid=aid))
    kb.button(text=tr("btn_diary"), callback_data=ResCb(action="diary", aid=aid), style=ButtonStyle.SUCCESS)
    kb.button(text=tr("btn_portion"), callback_data=ResCb(action="portion", aid=aid))
    kb.button(text=tr("btn_share", n=REFERRAL_BONUS), url=share_url(a, tr))
    kb.adjust(2, 1, 1)
    return kb.as_markup()


def portion_kb(aid: int, current: float, tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for m in MULTIPLIERS:
        label = f"×{m:g}" + (" ✓" if m == current else "")
        kb.button(text=label, callback_data=ResCb(action="mult", aid=aid, m=m))
    kb.button(text=tr("btn_back"), callback_data=ResCb(action="back", aid=aid))
    kb.adjust(len(MULTIPLIERS), 1)
    return kb.as_markup()


def lang_kb(after: str = "none") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code in LANGS:
        kb.button(text=LOCALES[code]["lang_name"], callback_data=LangCb(code=code, after=after))
    kb.adjust(3)
    return kb.as_markup()


def onb_offer_kb(tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_onb_start"), callback_data=OnbCb(step="start", value="-"), style=ButtonStyle.PRIMARY)
    kb.button(text=tr("btn_onb_later"), callback_data=OnbCb(step="later", value="-"))
    kb.adjust(2)
    return kb.as_markup()


def step_kb(step: Step, tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for value in step.choices:
        kb.button(text=tr(CHOICE_PREFIX[step.name] + value), callback_data=OnbCb(step=step.name, value=value))
    kb.button(text=tr("btn_skip"), callback_data=OnbCb(step=step.name, value="skip"))
    kb.adjust(2 if step.name == "sex" else 1)
    return kb.as_markup()


def profile_kb(tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_profile_edit"), callback_data=OnbCb(step="start", value="-"))
    return kb.as_markup()


def delete_kb(tr: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=tr("btn_delete_yes"), callback_data=DeleteCb(confirm=True), style=ButtonStyle.DANGER)
    kb.button(text=tr("btn_cancel"), callback_data=DeleteCb(confirm=False))
    kb.adjust(1)
    return kb.as_markup()
