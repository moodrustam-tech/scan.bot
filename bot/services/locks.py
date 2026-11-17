"""Anti-spam: at most one running analysis per user (single-process bot)."""


class UserLocks:
    def __init__(self) -> None:
        self._busy: set[int] = set()

    def acquire(self, user_id: int) -> bool:
        if user_id in self._busy:
            return False
        self._busy.add(user_id)
        return True

    def release(self, user_id: int) -> None:
        self._busy.discard(user_id)
