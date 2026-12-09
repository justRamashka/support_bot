import os
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import TelegramObject

from config import SUPPORT_GROUP_ID
from handlers import support, user_auth, user_menu, user_tickets


def _parse_extra_staff_ids() -> set[int]:
    raw = os.getenv("SUPPORT_STAFF_IDS", "")
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


EXTRA_STAFF_IDS = _parse_extra_staff_ids()


class SupportStaffFilter(BaseFilter):
    """Дозволяє дії в SUPPORT_GROUP_ID лише адміністраторам групи або ID із SUPPORT_STAFF_IDS."""

    def __init__(self, ttl: float = 60.0) -> None:
        self.ttl = ttl
        self._cache: dict[int, tuple[bool, float]] = {}

    async def __call__(self, event: TelegramObject, bot: Bot) -> bool:
        sender_chat = getattr(event, "sender_chat", None) or getattr(event, "actor_chat", None)
        if sender_chat and sender_chat.id == SUPPORT_GROUP_ID:
            return True

        user = getattr(event, "from_user", None) or getattr(event, "user", None)
        if not user or user.is_bot:
            return False

        if user.id in EXTRA_STAFF_IDS:
            return True

        now = time.monotonic()
        cached = self._cache.get(user.id)
        if cached and now < cached[1]:
            return cached[0]

        try:
            member = await bot.get_chat_member(SUPPORT_GROUP_ID, user.id)
            allowed = member.status in ("administrator", "creator")
        except TelegramAPIError:
            allowed = False

        self._cache[user.id] = (allowed, now + self.ttl)
        return allowed


def setup_routers() -> Router:
    root_router = Router()

    staff_filter = SupportStaffFilter()

    # Роутер групи підтримки (працює лише в супергрупі SUPPORT_GROUP_ID для адмінів/сапорту)
    support_router = Router(name="support")
    support_router.message.filter(F.chat.id == SUPPORT_GROUP_ID, staff_filter)
    support_router.edited_message.filter(F.chat.id == SUPPORT_GROUP_ID, staff_filter)
    support_router.message_reaction.filter(F.chat.id == SUPPORT_GROUP_ID, staff_filter)    
    support_router.callback_query.filter(F.message.chat.id == SUPPORT_GROUP_ID, staff_filter)
    support_router.include_router(support.router)

    # Роутер користувачів (працює лише в приватних повідомленнях)
    private_router = Router(name="private")
    private_router.message.filter(F.chat.type == ChatType.PRIVATE)
    private_router.edited_message.filter(F.chat.type == ChatType.PRIVATE)
    private_router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
    private_router.include_routers(
        user_auth.router,
        user_menu.router,
        user_tickets.router,  # Має йти останнім, бо містить загальний хендлер @router.message()
    )

    root_router.include_routers(support_router, private_router)
    return root_router
