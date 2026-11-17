from aiogram.fsm.state import State, StatesGroup


class FixState(StatesGroup):
    waiting = State()  # data: aid, msg_id (the result message to retire)
