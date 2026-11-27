import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import Settings  # noqa: E402

# Tests must never see the real .env (tokens, API key, ADMIN_IDS) or the shell's settings:
# results would depend on the developer's machine, and a real key could be used by accident.
Settings.model_config["env_file"] = None
for _name in Settings.model_fields:
    os.environ.pop(_name.upper(), None)
for _name in ("PORT", "RENDER_EXTERNAL_URL"):  # aliases Render sets
    os.environ.pop(_name, None)
os.environ["BOT_TOKEN"] = "123456:TEST"

from bot.db.models import Base  # noqa: E402
from bot.db.repo import UserRepo  # noqa: E402
from bot.db.session import make_engine, make_sessionmaker  # noqa: E402


@pytest.fixture
async def session(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with make_sessionmaker(engine)() as s:
        yield s
    await engine.dispose()


@pytest.fixture
def repo(session):
    return UserRepo(session)


@pytest.fixture
async def user(repo):
    u, _ = await repo.get_or_create(42, "ru")
    return u


@pytest.fixture
def state():
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=42, user_id=42))


def make_message(text: str | None = None) -> MagicMock:
    msg = MagicMock()
    msg.text = text
    msg.answer = AsyncMock()
    msg.edit_text = AsyncMock()
    msg.edit_reply_markup = AsyncMock()
    return msg


def make_call(message: MagicMock | None = None) -> MagicMock:
    call = MagicMock()
    call.message = message or make_message()
    call.answer = AsyncMock()
    return call
