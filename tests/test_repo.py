from datetime import date

import pytest
from sqlalchemy import func, select

from bot.db.models import Analysis, DiaryEntry, UsageCounter, User


async def test_get_or_create_is_idempotent(repo):
    u1, created1 = await repo.get_or_create(7, "uz")
    u2, created2 = await repo.get_or_create(7, "en")
    assert created1 and not created2
    assert u1 is u2 and u2.lang == "uz"
    assert u1.plan == "free" and u1.onboarded is False


async def test_update_rejects_unknown_fields(repo, user):
    await repo.update(user, age=30, goal="lose")
    assert user.age == 30
    with pytest.raises(ValueError):
        await repo.update(user, id=1)


async def test_delete_all_wipes_everything(session, repo, user):
    a = Analysis(
        user_id=user.id, file_unique_id="f1", result_json={}, dish_name="Плов", confidence=80,
        portion_g=300, kcal=500, protein_g=20, fat_g=20, carbs_g=60,
    )
    session.add(a)
    await session.flush()
    session.add(DiaryEntry(user_id=user.id, analysis_id=a.id, title="Плов", portion_g=300,
                           kcal=500, protein_g=20, fat_g=20, carbs_g=60))
    session.add(UsageCounter(user_id=user.id, day=date.today(), count=3))
    other, _ = await repo.get_or_create(99)
    await session.commit()

    assert await repo.delete_all(user.id) is True
    await session.commit()

    for model in (Analysis, DiaryEntry, UsageCounter):
        n = await session.scalar(select(func.count()).select_from(model).where(model.user_id == user.id))
        assert n == 0, model
    assert await session.get(User, other.id) is not None
    assert await repo.delete_all(12345) is False
