from aiogram import F, Router
from aiogram.enums import ChatType

from config import SUPPORT_GROUP_ID
from handlers import support, user_auth, user_menu, user_tickets


def setup_routers() -> Router:
    root_router = Router()

    # Роутер групи підтримки (працює лише в супергрупі SUPPORT_GROUP_ID)
    support_router = Router(name="support")
    support_router.message.filter(F.chat.id == SUPPORT_GROUP_ID)
    support_router.edited_message.filter(F.chat.id == SUPPORT_GROUP_ID)
    support_router.callback_query.filter(F.message.chat.id == SUPPORT_GROUP_ID)
    support_router.include_router(support.router)

    # Роутер користувачів (працює лише в приватних повідомленнях)
    private_router = Router(name="private")
    private_router.message.filter(F.chat.type == ChatType.PRIVATE)
    private_router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
    private_router.include_routers(
        user_auth.router,
        user_menu.router,
        user_tickets.router,  # Має йти останнім, бо містить загальний хендлер @router.message()
    )

    root_router.include_routers(support_router, private_router)
    return root_router
