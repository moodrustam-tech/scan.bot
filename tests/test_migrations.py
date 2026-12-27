import sqlite3
from argparse import Namespace
from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[1]


def test_alembic_upgrade_and_downgrade(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    db = tmp_path / "m.db"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.cmd_opts = Namespace(x=[f"url=sqlite+aiosqlite:///{db.as_posix()}"])

    command.upgrade(cfg, "0003")
    con = sqlite3.connect(db)
    con.execute("insert into users (id, lang, plan, onboarded, created_at, updated_at) "
                "values (1, 'ru', 'free', 0, '2026-12-01', '2026-12-01')")
    con.commit()
    command.upgrade(cfg, "head")
    # people who joined before the invitations existed start with no bonus
    assert con.execute("select referred_by, referral_rewarded, bonus_scans from users").fetchall() == [(None, 0, 0)]
    con.close()
    tables = {r[0] for r in sqlite3.connect(db).execute("select name from sqlite_master where type='table'")}
    assert {"users", "analyses", "diary_entries", "usage_counters", "payments"} <= tables

    command.downgrade(cfg, "base")
    tables = {r[0] for r in sqlite3.connect(db).execute("select name from sqlite_master where type='table'")}
    assert "users" not in tables
