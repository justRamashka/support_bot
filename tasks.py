import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from config import (
    ALERT_GROUP_ID,
    SUPPORT_GROUP_ID,
    TICKET_AUTO_CLOSE_DAYS,
    TICKET_REOPEN_DAYS,
)
from database import Database
from keyboards import get_user_reopen_keyboard, sync_ticket_alert, update_ticket_card
from texts import TEXTS

logger = logging.getLogger(__name__)


async def process_stale_tickets(bot: Bot, db: Database) -> None:
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    # 1. Автозакриття: waiting_for_user -> resolved (логується як ticket_auto_closed)
    auto_close_cutoff = now_utc - timedelta(days=TICKET_AUTO_CLOSE_DAYS)
    stale_waiting = await db.list_stale_tickets("waiting_for_user", auto_close_cutoff)

    for ticket in stale_waiting:
        ticket_id = ticket["ticket_id"]
        topic_id = ticket.get("topic_id")
        user_id = ticket["user_id"]

        await db.change_ticket_state(ticket_id, "resolved", actor_type="system")
        await update_ticket_card(bot, db, ticket_id)
        await sync_ticket_alert(bot, db, ticket_id)

        if topic_id:
            try:
                await bot.send_message(
                    chat_id=SUPPORT_GROUP_ID,
                    message_thread_id=topic_id,
                    text=f"⏰ <i>Ticket auto-closed after {TICKET_AUTO_CLOSE_DAYS} days without user reply.</i>",
                )
                await bot.close_forum_topic(
                    chat_id=SUPPORT_GROUP_ID,
                    message_thread_id=topic_id,
                )
            except TelegramAPIError:
                pass

        user = await db.get_user(user_id)
        if user:
            lang = user["lang"]
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=TEXTS[lang]["ticket_resolved_notify"].format(ticket_id=ticket_id),
                    reply_markup=get_user_reopen_keyboard(lang, ticket_id),
                )
            except TelegramAPIError:
                pass

    # 2. Архівація: resolved -> archived через N днів (логується як ticket_state_changed)
    archive_cutoff = now_utc - timedelta(days=TICKET_REOPEN_DAYS)
    stale_resolved = await db.list_stale_tickets("resolved", archive_cutoff)

    for ticket in stale_resolved:
        ticket_id = ticket["ticket_id"]
        await db.change_ticket_state(ticket_id, "archived", actor_type="system")
        await update_ticket_card(bot, db, ticket_id)

        topic_id = ticket.get("topic_id")
        if topic_id:
            try:
                await bot.delete_forum_topic(
                    chat_id=SUPPORT_GROUP_ID,
                    message_thread_id=topic_id,
                )
            except TelegramBadRequest:
                pass

        alert_msg_id = ticket.get("alert_message_id")
        if alert_msg_id and ALERT_GROUP_ID:
            try:
                await bot.delete_message(
                    chat_id=ALERT_GROUP_ID,
                    message_id=alert_msg_id,
                )
            except TelegramBadRequest:
                pass


async def ticket_lifecycle_worker(bot: Bot, db: Database, interval_seconds: int = 300) -> None:
    while True:
        try:
            await process_stale_tickets(bot, db)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Error in ticket lifecycle worker: %s", exc)
        await asyncio.sleep(interval_seconds)
