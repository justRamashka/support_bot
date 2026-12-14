from aiogram.filters.callback_data import CallbackData


class LangCallback(CallbackData, prefix="lang"):
    code: str     # "en" | "sk"
    source: str   # "start" | "profile"


class MenuCallback(CallbackData, prefix="menu"):
    action: str   # "new_ticket" | "profile" | "guides" | "links" | "back_menu"


class ProfileCallback(CallbackData, prefix="profile"):
    action: str   # "language" | "edit_name" | "last_ticket" | "back_profile"


class TicketCardCallback(CallbackData, prefix="tcard"):
    ticket_id: int
    action: str   # "take" | "give" | "close" | "open"


class UserTicketCallback(CallbackData, prefix="uticket"):
    ticket_id: int
    action: str   # "confirm_resolved" | "cancel_ticket" | "cancel_draft" | "reopen"


class HistoryCallback(CallbackData, prefix="hist"):
    action: str          # "open" | "page" | "close" | "noop"
    target_user_id: int
    page: int
    ticket_id: int = 0


class HistoryPreviewCallback(CallbackData, prefix="hprev"):
    action: str          # "delete"
    ticket_id: int
