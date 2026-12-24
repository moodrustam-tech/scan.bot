from unittest.mock import AsyncMock, MagicMock

import anthropic
import pytest

import bot.main as m
from bot.config import Settings
from bot.services.vision import AnalysisContext, VisionClient, VisionError, account_problem
from tests.fakes import FakeAnthropic, http_response

S = Settings(bot_token="1:x", admin_ids="7,8")


@pytest.mark.parametrize("status,message,needle", [
    (401, "invalid x-api-key", "ключ API недействителен"),
    (400, "Your credit balance is too low to access the Anthropic API", "закончились деньги"),
    (400, "You have reached your specified API usage limits", "лимит расходов"),
    (403, "forbidden", "нет доступа"),
    (404, "model: claude-x", "CLAUDE_MODEL"),
])
def test_problems_only_the_owner_can_fix(status, message, needle):
    assert needle in account_problem(status, message)


def test_other_errors_do_not_alert():
    assert account_problem(400, "Could not process image") is None
    assert account_problem(413, "request too large") is None


async def test_rejected_key_reaches_admins_once(monkeypatch):
    bot = MagicMock(send_message=AsyncMock())
    err = anthropic.AuthenticationError("invalid x-api-key", response=http_response(401), body=None)
    vision = VisionClient(api_key="t", model="m", client=FakeAnthropic(err), backoff_base_s=0)
    vision.on_account_problem = m.admin_alerter(bot, S)
    for _ in range(2):
        with pytest.raises(VisionError) as e:
            await vision.analyze_photos([b"x"], AnalysisContext())
        assert e.value.kind == "unavailable"
    assert sorted(c.args[0] for c in bot.send_message.call_args_list) == [7, 8]
    assert "ключ API" in bot.send_message.call_args.args[1]

    monkeypatch.setattr(m, "ALERT_EVERY_S", 0)  # hours later: remind again
    with pytest.raises(VisionError):
        await vision.analyze_photos([b"x"], AnalysisContext())
    assert bot.send_message.await_count == 4


async def test_undelivered_alert_is_retried_and_never_raises():
    bot = MagicMock(send_message=AsyncMock(side_effect=RuntimeError("telegram down")))
    alert = m.admin_alerter(bot, S)
    await alert("x")
    await alert("x")
    assert bot.send_message.await_count == 4


def test_server_wires_the_alert():
    s = Settings(bot_token="1:x", run_mode="webhook", webhook_base_url="https://x.example",
                 database_url="sqlite+aiosqlite:///:memory:")
    dp = m.build_dispatcher(s)
    m.build_webhook_app(MagicMock(), dp, s)
    assert dp["vision"].on_account_problem is not None
