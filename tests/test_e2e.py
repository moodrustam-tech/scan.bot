"""End-to-end: real Dispatcher from bot.main (routers, middlewares, DB), fake Telegram and fake Claude.

Covers the acceptance criteria: plov, salad and an empty plate are handled; invalid JSON is retried
and then reported without crashing; the daily limit stops the 4th analysis.
"""

from datetime import datetime

import pytest
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import AnswerPreCheckoutQuery, EditMessageText, GetFile, SendInvoice, SendMessage
from aiogram.types import (
    CallbackQuery,
    Chat,
    File,
    Message,
    PhotoSize,
    PreCheckoutQuery,
    SuccessfulPayment,
    Update,
)
from aiogram.types import User as TgUser

from bot.config import Settings
from bot.db.models import Base
from bot.keyboards import DiaryCb, LangCb, PremiumCb, ResCb
from bot.main import build_dispatcher
from bot.services.nutrition import NutritionTable
from bot.services.vision import VisionClient
from tests.fakes import CAESAR, EMPTY_PLATE, PLOV, FakeAnthropic, jpeg_bytes, response

CHAT = Chat(id=42, type="private")
ME = TgUser(id=42, is_bot=False, first_name="Test", language_code="ru")
JPEG = jpeg_bytes(1200, 900)


class FakeTelegram(BaseSession):
    """Records every Bot API call and returns plausible results."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list = []
        self.next_id = 1000

    async def make_request(self, bot, method, timeout=None):
        self.requests.append(method)
        if isinstance(method, SendMessage):
            self.next_id += 1
            return Message(message_id=self.next_id, date=datetime.now(), chat=CHAT, text=method.text).as_(bot)
        if isinstance(method, EditMessageText):
            return Message(message_id=method.message_id, date=datetime.now(), chat=CHAT, text=method.text).as_(bot)
        if isinstance(method, GetFile):
            return File(file_id=method.file_id, file_unique_id="x", file_path="photos/x.jpg")
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield JPEG

    async def close(self) -> None:
        pass

    def texts(self) -> list[str]:
        return [m.text for m in self.requests if isinstance(m, (SendMessage, EditMessageText))]

    def last_text(self) -> str:
        return self.texts()[-1]


@pytest.fixture
async def env(tmp_path):
    settings = Settings(bot_token="123456:TEST", database_url=f"sqlite+aiosqlite:///{tmp_path / 'e2e.db'}",
                        free_daily_limit=3, anthropic_api_key="test")
    dp = build_dispatcher(settings)
    async with dp["engine"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    claude = FakeAnthropic(response(PLOV), response(EMPTY_PLATE),
                           response("{broken"), response("{broken"), response("{broken"),
                           response(CAESAR))
    dp["vision"] = VisionClient(api_key="test", model="claude-opus-5-5", client=claude,
                                nutrition=NutritionTable.load(), backoff_base_s=0)
    tg = FakeTelegram()
    bot = Bot("123456:TEST", session=tg, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    yield dp, bot, tg, claude
    await dp["engine"].dispose()


class Feed:
    def __init__(self, dp, bot):
        self.dp, self.bot, self.n = dp, bot, 0

    async def __call__(self, **kw):
        self.n += 1
        await self.dp.feed_update(self.bot, Update(update_id=self.n, **kw))

    async def text(self, text):
        await self(message=Message(message_id=self.n + 1, date=datetime.now(), chat=CHAT, from_user=ME,
                                   text=text))

    async def photo(self, caption=None):
        size = PhotoSize(file_id=f"f{self.n}", file_unique_id=f"u{self.n}", width=1200, height=900,
                         file_size=len(JPEG))
        await self(message=Message(message_id=self.n + 1, date=datetime.now(), chat=CHAT, from_user=ME,
                                   photo=[size], caption=caption))

    async def press(self, data: str, message_id: int = 1):
        msg = Message(message_id=message_id, date=datetime.now(), chat=CHAT, text="…")
        await self(callback_query=CallbackQuery(id=str(self.n), from_user=ME, chat_instance="ci",
                                                message=msg, data=data))


async def test_full_user_journey(env):
    dp, bot, tg, claude = env
    feed = Feed(dp, bot)

    await feed.text("/start")
    assert "Выберите язык" in tg.last_text()
    await feed.press(LangCb(code="ru", after="start").pack())
    assert any("FoodScan" in t for t in tg.texts())

    # 1. Plov with a caption -> card with buttons, then the one-time invite to the channel
    await feed.photo(caption="порция ~350 г")
    texts = tg.texts()
    assert texts[-3] == "Анализирую… 🔍"
    assert "Плов узбекский" in texts[-2] and "±20–30%" in texts[-2]
    edit = tg.requests[-2]
    assert isinstance(edit, EditMessageText) and edit.reply_markup is not None
    invite = tg.requests[-1]
    assert isinstance(invite, SendMessage) and "Telegram-канале" in invite.text
    assert invite.reply_markup.inline_keyboard[0][0].url == "https://t.me/zhit_dolgo_vkusno"
    sent_to_claude = claude.calls[-1]["messages"][0]["content"]
    assert sent_to_claude[0]["type"] == "image" and "порция ~350 г" in sent_to_claude[-1]["text"]

    # Add it to the diary, then check /diary
    await feed.press(ResCb(action="diary", aid=1).pack())
    await feed.text("/diary")
    assert "Плов узбекский" in tg.last_text() and "Итого:" in tg.last_text()
    await feed.press(DiaryCb(action="week").pack())
    assert "Последние 7 дней" in tg.last_text()

    # 2. Empty plate -> "no food", nothing stored, but it counts toward the limit
    await feed.photo()
    assert "Не вижу на фото еды" in tg.last_text()

    # 3. Invalid JSON three times -> friendly error, bot keeps working, not counted
    await feed.photo()
    assert "Не получилось разобрать" in tg.last_text()
    assert len(claude.calls) == 5

    # 4. Salad -> works after the failure; this is the 3rd counted analysis
    await feed.photo()
    assert "Цезарь" in tg.last_text() and "Осталось анализов сегодня: 0 из 3" in tg.last_text()

    # 5. Limit reached: no call to Claude, but a button to buy premium
    await feed.photo()
    assert "бесплатные анализы закончились" in tg.last_text() and "/premium" in tg.last_text()
    assert len(claude.calls) == 6
    await feed.text("/profile")
    assert "Анализов сегодня: 3 из 3" in tg.last_text()

    # 6. Buy premium with Telegram Stars: invoice -> pre-checkout -> successful payment
    await feed.press(PremiumCb(action="buy").pack())
    invoice = next(m for m in reversed(tg.requests) if isinstance(m, SendInvoice))
    assert invoice.currency == "XTR" and invoice.prices[0].amount == 300
    await feed(pre_checkout_query=PreCheckoutQuery(id="pc1", from_user=ME, currency="XTR", total_amount=300,
                                                   invoice_payload=invoice.payload))
    answer = tg.requests[-1]
    assert isinstance(answer, AnswerPreCheckoutQuery) and answer.ok is True
    paid = SuccessfulPayment(currency="XTR", total_amount=300, invoice_payload=invoice.payload,
                             telegram_payment_charge_id="stars_1", provider_payment_charge_id="")
    await feed(message=Message(message_id=999, date=datetime.now(), chat=CHAT, from_user=ME, successful_payment=paid))
    assert "Спасибо! Премиум активен до" in tg.last_text()

    # Premium lifts the limit; this is the 3rd saved scan, so the Instagram invite follows the card
    await feed.photo()
    card, invite = tg.texts()[-2:]
    assert "Цезарь" in card and "Осталось" not in card
    assert "Instagram" in invite and "instagram.com" in tg.requests[-1].reply_markup.inline_keyboard[0][0].url
    assert len(claude.calls) == 7
    await feed.text("/profile")
    assert "Анализов сегодня: 4 (без ограничений)" in tg.last_text() and "Премиум активен до" in tg.last_text()

    # Plain text outside any flow -> hint
    await feed.text("привет")
    assert "Пришлите фото еды" in tg.last_text()

    # /delete_me wipes everything
    await feed.text("/delete_me")
    await feed.press("del:1")
    assert "удалены" in tg.last_text()
    await feed.text("/diary")
    assert "Записей пока нет" in tg.last_text()
