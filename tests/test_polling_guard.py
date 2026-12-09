"""The bot must not start polling on a computer while it runs on the server (webhook set)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from structlog.testing import capture_logs

import bot.main as m
from bot.config import RunMode, Settings

SERVER = "https://scan-bot-g1vv.onrender.com/tg/webhook"


def fake_bot(webhook_url: str = "") -> MagicMock:
    b = MagicMock()
    b.get_webhook_info = AsyncMock(return_value=SimpleNamespace(url=webhook_url))
    b.delete_webhook = AsyncMock()
    b.set_my_commands = AsyncMock()
    b.session.close = AsyncMock()
    return b


async def test_refuses_while_webhook_is_set():
    b, dp = fake_bot(SERVER), MagicMock(start_polling=AsyncMock())
    with pytest.raises(m.WebhookActiveError) as e:
        await m.run_polling(b, dp)
    assert e.value.url == SERVER
    b.delete_webhook.assert_not_awaited()  # the server keeps getting messages
    dp.start_polling.assert_not_awaited()
    b.session.close.assert_awaited()


async def test_starts_when_no_webhook():
    b, dp = fake_bot(""), MagicMock(start_polling=AsyncMock())
    await m.run_polling(b, dp)
    b.delete_webhook.assert_awaited_once()
    dp.start_polling.assert_awaited_once_with(b)


async def test_force_takes_over_on_purpose():
    b, dp = fake_bot(SERVER), MagicMock(start_polling=AsyncMock())
    with capture_logs() as logs:
        await m.run_polling(b, dp, force=True)
    b.delete_webhook.assert_awaited_once()
    assert any(e["event"] == "polling_forced_webhook_removed" for e in logs)


async def test_no_answer_from_telegram_means_no_start():
    b, dp = fake_bot(), MagicMock(start_polling=AsyncMock())
    b.get_webhook_info = AsyncMock(side_effect=ConnectionError("offline"))
    with pytest.raises(ConnectionError):
        await m.run_polling(b, dp)
    b.delete_webhook.assert_not_awaited()


def test_main_exits_with_code_3(monkeypatch, capsys):
    settings = Settings(bot_token="123456:TEST", run_mode=RunMode.POLLING)
    monkeypatch.setattr(m, "get_settings", lambda: settings)
    monkeypatch.setattr(m, "build_dispatcher", lambda s: MagicMock())

    async def refuse(bot, dp, force=False):
        assert force is False
        raise m.WebhookActiveError(SERVER)

    monkeypatch.setattr(m, "run_polling", refuse)
    with pytest.raises(SystemExit) as e:
        m.main()
    assert e.value.code == m.WEBHOOK_ACTIVE_EXIT == 3
    assert "уже работает на сервере" in capsys.readouterr().err


def test_force_polling_setting():
    assert Settings(bot_token="1:x").force_polling is False
    assert Settings(bot_token="1:x", force_polling=True).force_polling is True
