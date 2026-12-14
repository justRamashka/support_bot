import asyncio
import contextlib
import logging
import socket

from utils import AlbumMiddleware

import logging
from config import BOT_TOKEN, DEBUG

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand

from config import BOT_TOKEN, SUPPORT_GROUP_ID
from database import Database
from handlers import setup_routers
from tasks import ticket_lifecycle_worker
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
)

async def setup_bot_commands(bot: Bot) -> None:
    # Очищаємо глобальний список, щоб команди не дублювалися в сторонніх чатах
    await bot.delete_my_commands()

    # 1. Меню для звичайних користувачів (лише в особистих повідомленнях)
    user_commands = [
        BotCommand(command="start", description="Choose language / Start registration"),
        BotCommand(command="help", description="Info about the bot"),
        BotCommand(command="new_ticket", description="Write to PCKlub"),
        BotCommand(command="close", description="Cancel / close your active ticket"),
        BotCommand(command="profile", description="Open profile settings"),
        BotCommand(command="menu", description="Open the main menu"),
        BotCommand(command="cancel", description="Cancel the current action"),
    ]
    await bot.set_my_commands(
        commands=user_commands,
        scope=BotCommandScopeAllPrivateChats(),
    )

    # 2. Меню для сапорту (лише всередині супергрупи SUPPORT_GROUP_ID)
    support_commands = [
        BotCommand(command="history", description="Ticket history: /history <user_id>"),
        BotCommand(command="ban", description="Ban user: /ban <1h|7d|perm> <reason>"),
        BotCommand(command="unban", description="Unban user in current ticket"),
        BotCommand(command="del", description="Delete replied message for both sides"),
        BotCommand(command="note", description="Leave an internal note in topic"),
    ]
    try:
        await bot.set_my_commands(
            commands=support_commands,
            scope=BotCommandScopeChat(chat_id=SUPPORT_GROUP_ID),
        )
    except TelegramAPIError as exc:
        logging.warning("Failed to set support group commands: %s", exc)




async def verify_support_group_setup(bot: Bot) -> None:
    if not SUPPORT_GROUP_ID or SUPPORT_GROUP_ID == 0:
        raise RuntimeError("SUPPORT_GROUP_ID is not configured (cannot be 0).")

    try:
        chat = await bot.get_chat(SUPPORT_GROUP_ID)
    except TelegramAPIError as exc:
        raise RuntimeError(
            f"Failed to access SUPPORT_GROUP_ID ({SUPPORT_GROUP_ID}): {exc}"
        ) from exc

    if not getattr(chat, "is_forum", False):
        raise RuntimeError(
            f"SUPPORT_GROUP_ID ({SUPPORT_GROUP_ID}) is NOT a forum supergroup! Enable Topics in group settings."
        )

    me = await bot.me()
    member = await bot.get_chat_member(SUPPORT_GROUP_ID, me.id)
    if member.status not in ("administrator", "creator"):
        raise RuntimeError(
            f"Bot is NOT an administrator in SUPPORT_GROUP_ID ({SUPPORT_GROUP_ID})!"
        )
    if member.status == "administrator" and not getattr(member, "can_manage_topics", False):
        raise RuntimeError(
            f"Bot is admin in SUPPORT_GROUP_ID ({SUPPORT_GROUP_ID}), but lacks 'Manage Topics' permission."
        )




async def main() -> None:
    log_level = logging.DEBUG if DEBUG else logging.ERROR

    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    # Опціонально: при DEBUG=1 приглушити спам від мережевих запитів polling,
    # залишивши детальні логи тільки для коду нашого бота:
    if DEBUG:
        logging.getLogger("aiogram.event").setLevel(logging.INFO)


    db = Database()
    await db.connect()

    session = AiohttpSession(timeout=120)
    session._connector_init["family"] = socket.AF_INET

    bot = Bot(
        token=BOT_TOKEN,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.message.middleware(AlbumMiddleware(latency=1.2))
    dp.include_router(setup_routers())

    worker_task = asyncio.create_task(ticket_lifecycle_worker(bot, db))

    try:
        await setup_bot_commands(bot)
        await bot.delete_webhook(drop_pending_updates=True)
        await verify_support_group_setup(bot)
        await dp.start_polling(
            bot,
            db=db,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        worker_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker_task
        await bot.session.close()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
