from health import WORKER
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


def _is_topic_already_gone(exc: TelegramAPIError) -> bool:
    # Invalid IDs and permission failures do not confirm deletion.
    return isinstance(exc, TelegramBadRequest) and (
        exc.message.strip().lower().removeprefix("bad request: ")
        in {"message thread not found", "thread not found", "topic_deleted"}
    )


async def delete_ticket_topic_and_alert(bot: Bot, db: Database, ticket: dict, reason: str) -> None:
    ticket_id = ticket["ticket_id"]
    topic_id = ticket.get("topic_id")

    if topic_id:
        try:
            deleted_ok = await bot.delete_forum_topic(
                chat_id=SUPPORT_GROUP_ID, message_thread_id=topic_id,
            )
        except TelegramAPIError as exc:
            deleted_ok = _is_topic_already_gone(exc)
            if not deleted_ok:
                logger.warning("Cannot delete topic %s for ticket #%s, will retry: %s",
                               topic_id, ticket_id, exc)

        if deleted_ok:
            await db.clear_ticket_topic(ticket_id, topic_id, ticket["user_id"], reason)

    alert_msg_id = ticket.get("alert_message_id")
    if alert_msg_id and ALERT_GROUP_ID:
        try:
            await bot.delete_message(
                chat_id=ALERT_GROUP_ID,
                message_id=alert_msg_id,
            )
        except TelegramAPIError as exc:
            logger.warning("Cannot delete alert for ticket #%s: %s", ticket_id, exc)


async def process_stale_tickets(bot: Bot, db: Database) -> None:
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    # 1. Автозакриття: waiting_for_user -> resolved
    auto_close_cutoff = now_utc - timedelta(days=TICKET_AUTO_CLOSE_DAYS)
    stale_waiting = await db.list_stale_tickets("waiting_for_user", auto_close_cutoff)

    for ticket in stale_waiting:
        ticket_id = ticket["ticket_id"]
        topic_id = ticket.get("topic_id")
        user_id = ticket["user_id"]

        if not await db.change_ticket_state(
            ticket_id, "resolved", actor_type="system",
            expected_state="waiting_for_user", older_than=auto_close_cutoff,
        ):
            continue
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

    # 2. Автоархівація через 24 години (TICKET_REOPEN_DAYS = 1) + видалення гілки із групи
    archive_cutoff = now_utc - timedelta(days=TICKET_REOPEN_DAYS)
    stale_resolved = await db.list_stale_tickets("resolved", archive_cutoff)

    # Snapshot retries before archiving so a failed deletion waits until the next pass.
    legacy_archived = await db.list_archived_tickets_with_topics()
    for ticket in stale_resolved:
        if not await db.change_ticket_state(
            ticket["ticket_id"], "archived", actor_type="system",
            expected_state="resolved", older_than=archive_cutoff,
        ):
            continue
        await delete_ticket_topic_and_alert(bot, db, ticket, reason="archived_after_24h")
        await asyncio.sleep(0.2)

    # 3. Очищення гілок для тікетів, які вже мали стан archived до цього оновлення
    for ticket in legacy_archived:
        await delete_ticket_topic_and_alert(bot, db, ticket, reason="legacy_archived_cleanup")
        await asyncio.sleep(0.2)

    # 4. Автовидалення тимчасових гілок перегляду історії (/history) через 30 хвилин
    expired_previews = await db.list_expired_history_previews()
    for preview in expired_previews:
        preview_id = preview["preview_id"]
        preview_topic_id = preview["topic_id"]

        try:
            await bot.delete_forum_topic(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=preview_topic_id,
            )
        except TelegramBadRequest as exc:
            if not _is_topic_already_gone(exc):
                logger.warning(
                    "Cannot delete preview topic %s (preview_id=%s): %s",
                    preview_topic_id,
                    preview_id,
                    exc,
                )
                continue

        await db.delete_history_preview_record(preview_id)
        await asyncio.sleep(0.2)


async def ticket_lifecycle_worker(bot: Bot, db: Database, interval_seconds: int = 60) -> None:
    while True:
        try:
            await process_stale_tickets(bot, db)
            WORKER.touch()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Error in ticket lifecycle worker: %s", exc)
        await asyncio.sleep(interval_seconds)
