from aiogram import Router

from bot.handlers import common, diary, onboarding, photo, premium, profile, reminders, results


def build_router() -> Router:
    root = Router(name="root")
    # Order matters: commands first (work in any FSM state), plain-text fallback last (in results).
    routers = (common.router, profile.router, premium.router, diary.router, reminders.router, onboarding.router, photo.router,
               results.router)
    for r in routers:
        # Module-level routers can belong to one parent only; detach so a dispatcher can be rebuilt
        # in the same process (tests build several).
        r._parent_router = None
    root.include_routers(*routers)
    return root
