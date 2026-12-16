"""One Telegram message pair per database row, including grouped media."""
import logging

from aiogram.exceptions import TelegramAPIError

from config import SUPPORT_GROUP_ID
from utils import build_input_media, extract_message_payload, retry_tg_call


async def register_items(db, ticket_id, user_id, items, *, to_support, actor_id):
    ids = []
    for item in items:
        kind, text, attachment = extract_message_payload(item)
        record = await db.register_message(
            ticket_id=ticket_id, user_id=user_id, actor_tg_id=actor_id,
            direction="to_support" if to_support else "to_user",
            content_type=kind, text=text,
            user_chat_msg_id=item.message_id if to_support else None,
            topic_msg_id=None if to_support else item.message_id,
        )
        if attachment:
            await db.add_attachment(message_id=record, **attachment)
        ids.append(record)
    return ids


async def forward_items(bot, db, items, ids, user_id, *, topic_id=None,
                        silent=False, keyboard=None):
    to_support = topic_id is not None
    target = SUPPORT_GROUP_ID if to_support else user_id
    source = user_id if to_support else SUPPORT_GROUP_ID
    options = dict(chat_id=target, disable_notification=silent)
    if to_support:
        options["message_thread_id"] = topic_id
    if len(items) > 1:
        sent = await retry_tg_call(
            lambda: bot.send_media_group(media=build_input_media(items), **options))
    else:
        sent = [await retry_tg_call(lambda: bot.copy_message(
            from_chat_id=source, message_id=items[0].message_id,
            reply_markup=keyboard, **options))]
    if len(sent) != len(ids):
        raise TelegramAPIError(method=None, message="Incomplete album delivery")
    field = "topic_msg_id" if to_support else "user_chat_msg_id"
    for record, result in zip(ids, sent, strict=True):
        await db.update_message(record, status="delivered", **{field: result.message_id})


async def record_failure(db, ticket_id, ids, user_id, error):
    logging.warning("Delivery unconfirmed ticket=%s messages=%s error=%s",
                    ticket_id, ids, type(error).__name__)
    for record in ids:
        await db.add_log(actor_type="system", action="message_delivery_failed",
                         ticket_id=ticket_id, message_id=record, target_user_id=user_id,
                         details={"error": type(error).__name__}, level="error")


async def skip_delivered(handler, message, data):
    """Ignore replayed source messages with a confirmed destination ID."""
    if message.chat.type != "private" and message.chat.id != SUPPORT_GROUP_ID:
        return await handler(message, data)
    remaining = []
    for item in data.get("album") or [message]:
        row = await data["db"].get_message_by_tg(item.chat.id, item.message_id)
        if not (row and row["topic_msg_id"] and row["user_chat_msg_id"]):
            remaining.append(item)
    if not remaining:
        return None
    if "album" in data:
        data["album"] = remaining
    return await handler(remaining[0], data)
