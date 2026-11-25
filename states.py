from aiogram.fsm.state import State, StatesGroup


class RegistrationStates(StatesGroup):
    waiting_for_first_name = State()
    waiting_for_last_name = State()


class ProfileStates(StatesGroup):
    editing_first_name = State()
    editing_last_name = State()


class TicketStates(StatesGroup):
    composing_ticket = State()
