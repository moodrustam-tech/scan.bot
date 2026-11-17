from types import SimpleNamespace

import pytest

from bot.config import Settings
from bot.db.models import Base, User
from bot.db.session import make_engine, make_sessionmaker
from bot.main import COMMANDS, build_dispatcher
from bot.i18n import LANGS, LOCALES
from bot.middlewares import DbSessionMiddleware, UserMiddleware


@pytest.fixture
async def sessionmaker(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'mw.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield make_sessionmaker(engine)
    await engine.dispose()


async def _chain(sm, data):
    db_mw, user_mw = DbSessionMiddleware(sm), UserMiddleware()

    async def inner(event, d):
        return await user_mw(final, event, d)

    async def final(event, d):
        data.update(d)
        return "ok"

    return await db_mw(inner, object(), data)


async def test_user_created_with_detected_lang_and_committed(sessionmaker):
    data = {"event_from_user": SimpleNamespace(id=5, is_bot=False, language_code="uz")}
    assert await _chain(sessionmaker, data) == "ok"
    assert data["tr"].lang == "uz" and data["user"].id == 5
    async with sessionmaker() as s:
        assert (await s.get(User, 5)).lang == "uz"


async def test_no_user_passes_through(sessionmaker):
    data = {}
    assert await _chain(sessionmaker, data) == "ok"
    assert "user" not in data


async def test_rollback_on_error(sessionmaker):
    db_mw, user_mw = DbSessionMiddleware(sessionmaker), UserMiddleware()

    async def boom(event, d):
        raise RuntimeError("x")

    async def inner(event, d):
        return await user_mw(boom, event, d)

    data = {"event_from_user": SimpleNamespace(id=6, is_bot=False, language_code="en")}
    with pytest.raises(RuntimeError):
        await db_mw(inner, object(), data)
    async with sessionmaker() as s:
        assert await s.get(User, 6) is None


def test_every_command_has_description():
    for code in LANGS:
        for c in COMMANDS:
            assert LOCALES[code][f"cmd_{c}"]


def test_tests_do_not_read_real_env(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("ADMIN_IDS=1\nANTHROPIC_API_KEY=sk-ant-real\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    s = Settings()
    assert s.admin_id_set == frozenset() and s.anthropic_api_key.get_secret_value() == ""


async def test_build_dispatcher(tmp_path):
    settings = Settings(bot_token="1:x", database_url=f"sqlite+aiosqlite:///{tmp_path / 'd.db'}")
    dp = build_dispatcher(settings)
    assert dp.sub_routers and dp["engine"] is not None
    await dp["engine"].dispose()
