import asyncio
import html
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.enums import ContentType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
    MessageReactionUpdated,
    ReactionTypeEmoji,
)

from callbacks import HistoryCallback, HistoryPreviewCallback, TicketCardCallback
from config import (
    HISTORY_PREVIEW_TTL_MINUTES,
    SUPPORT_GROUP_ID,
    SUPPORT_TIMEZONE,
    TICKET_REOPEN_DAYS,
)
from database import CLOSED_TICKET_STATES, Database
from keyboards import (
    get_history_keyboard,
    get_history_preview_topic_keyboard,
    get_history_ticket_link_keyboard,
    get_user_reopen_keyboard,
    get_user_resolve_keyboard,
    render_history_card_text,
    resolve_agent_label,
    sync_ticket_alert,
    update_ticket_card,
)
from texts import TEXTS
from utils import (
    build_input_media,
    extract_message_payload,
    format_agent_name,
    format_ban_until,
    parse_ban_duration,
    retry_tg_call,
    set_safe_reaction,
)

_ticket_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
_history_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

router = Router(name="support")
router.message.filter(F.chat.id == SUPPORT_GROUP_ID)
router.edited_message.filter(F.chat.id == SUPPORT_GROUP_ID)
router.callback_query.filter(F.message.chat.id == SUPPORT_GROUP_ID)

COPYABLE_CONTENT_TYPES = {
    ContentType.TEXT,
    ContentType.PHOTO,
    ContentType.DOCUMENT,
    ContentType.VIDEO,
    ContentType.AUDIO,
    ContentType.VOICE,
    ContentType.VIDEO_NOTE,
    ContentType.STICKER,
    ContentType.ANIMATION,
    ContentType.LOCATION,
    ContentType.VENUE,
    ContentType.CONTACT,
}


def _fmt_local_dt(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone(ZoneInfo(SUPPORT_TIMEZONE))
    return local_dt.strftime("%Y-%m-%d %H:%M")


async def mark_user_blocked_and_notify(
    bot: Bot,
    db: Database,
    ticket_id: int | None,
    topic_id: int | None,
    target_user_id: int,
    error_text: str,
) -> None:
    await db.set_user_unreachable(
        target_user_id,
        unreachable=True,
        ticket_id=ticket_id,
        details={"error": error_text},
    )
    if ticket_id is not None:
        await update_ticket_card(bot, db, ticket_id)

    if topic_id:
        try:
            await bot.send_message(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=topic_id,
                text="🚫 <i>User blocked the bot and is now marked as unreachable.</i>",
            )
        except TelegramBadRequest:
            pass


async def resolve_ticket_context(
    message: Message,
    db: Database,
) -> tuple[int | None, dict | None]:
    """Повертає (user_id, ticket_dict | None) за топіком або reply-повідомленням."""
    if message.message_thread_id:
        ticket = await db.get_ticket_by_topic(message.message_thread_id)
        if ticket:
            return ticket["user_id"], ticket
    if message.reply_to_message:
        msg_record = await db.get_message_by_tg(
            SUPPORT_GROUP_ID,
            message.reply_to_message.message_id,
        )
        if msg_record:
            ticket = await db.get_ticket(msg_record["ticket_id"])
            return msg_record["user_id"], ticket
    return None, None


async def _replay_ticket_to_preview_topic(
    bot: Bot,
    db: Database,
    ticket: dict,
    user: dict | None,
    preview_topic_id: int,
) -> None:
    ticket_id = ticket["ticket_id"]
    first_name = (user or {}).get("first_name") or ""
    last_name = (user or {}).get("last_name") or ""
    user_full_name = f"{first_name} {last_name}".strip() or f"User {ticket['user_id']}"

    assignee_id = ticket.get("support_assignee_nickname")
    agent_label = await resolve_agent_label(bot, assignee_id) if assignee_id else "Unassigned"

    header_card = (
        f"📜 <b>Archive Preview — Ticket #{ticket_id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>State:</b> {html.escape(ticket['state'].upper())}\n"
        f"• <b>Assigned:</b> {html.escape(agent_label or 'Unassigned')}\n"
        f"• <b>User:</b> {html.escape(user_full_name)} (<code>{ticket['user_id']}</code>)\n"
        f"• <b>Created:</b> {_fmt_local_dt(ticket.get('created_at'))}\n"
        f"• <b>Closed/Modified:</b> {_fmt_local_dt(ticket.get('last_state_modification'))}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⏳ <i>This temporary topic will auto-delete in {HISTORY_PREVIEW_TTL_MINUTES} minutes, "
        f"or click the button below when done.</i>"
    )

    try:
        card_msg = await retry_tg_call(
            lambda: bot.send_message(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=preview_topic_id,
                text=header_card,
                reply_markup=get_history_preview_topic_keyboard(ticket_id),
                disable_notification=True,
            )
        )
        try:
            await bot.pin_chat_message(
                chat_id=SUPPORT_GROUP_ID,
                message_id=card_msg.message_id,
                disable_notification=True,
            )
        except TelegramBadRequest:
            pass
    except TelegramAPIError:
        pass

    messages = await db.list_ticket_messages_with_attachments(ticket_id)
    if not messages:
        await bot.send_message(
            chat_id=SUPPORT_GROUP_ID,
            message_thread_id=preview_topic_id,
            text="<i>No messages recorded in this ticket.</i>",
            disable_notification=True,
        )
        return

    for msg in messages:
        direction = msg["direction"]
        author = (
            f"👤 <b>{html.escape(user_full_name)}</b>"
            if direction == "to_support"
            else "🛠 <b>Support</b>"
        )
        edited_tag = " <i>(edited)</i>" if msg.get("edited_at") else ""
        msg_header = f"{author} • <code>{_fmt_local_dt(msg.get('created_at'))}</code>{edited_tag}"
        body_text = html.escape(msg["text"]) if msg.get("text") else ""
        full_caption = f"{msg_header}\n{body_text}".strip()
        attachments = msg.get("attachments") or []
        ctype = msg["content_type"]

        try:
            if len(attachments) > 1 and ctype in ("photo", "video", "document", "audio"):
                media_group = []
                for idx, att in enumerate(attachments):
                    cap = full_caption[:1024] if idx == 0 else None
                    fid = att["file_id"]
                    if ctype == "photo":
                        media_group.append(InputMediaPhoto(media=fid, caption=cap))
                    elif ctype == "video":
                        media_group.append(InputMediaVideo(media=fid, caption=cap))
                    elif ctype == "document":
                        media_group.append(InputMediaDocument(media=fid, caption=cap))
                    elif ctype == "audio":
                        media_group.append(InputMediaAudio(media=fid, caption=cap))

                await retry_tg_call(
                    lambda: bot.send_media_group(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=preview_topic_id,
                        media=media_group,
                        disable_notification=True,
                    )
                )
            elif len(attachments) == 1:
                fid = attachments[0]["file_id"]
                cap = full_caption[:1024]
                if ctype == "photo":
                    await retry_tg_call(
                        lambda: bot.send_photo(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            photo=fid,
                            caption=cap,
                            disable_notification=True,
                        )
                    )
                elif ctype == "document":
                    await retry_tg_call(
                        lambda: bot.send_document(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            document=fid,
                            caption=cap,
                            disable_notification=True,
                        )
                    )
                elif ctype == "video":
                    await retry_tg_call(
                        lambda: bot.send_video(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            video=fid,
                            caption=cap,
                            disable_notification=True,
                        )
                    )
                elif ctype == "voice":
                    await retry_tg_call(
                        lambda: bot.send_voice(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            voice=fid,
                            caption=cap,
                            disable_notification=True,
                        )
                    )
                elif ctype == "audio":
                    await retry_tg_call(
                        lambda: bot.send_audio(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            audio=fid,
                            caption=cap,
                            disable_notification=True,
                        )
                    )
                elif ctype == "animation":
                    await retry_tg_call(
                        lambda: bot.send_animation(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            animation=fid,
                            caption=cap,
                            disable_notification=True,
                        )
                    )
                elif ctype == "sticker":
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            text=msg_header,
                            disable_notification=True,
                        )
                    )
                    await retry_tg_call(
                        lambda: bot.send_sticker(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            sticker=fid,
                            disable_notification=True,
                        )
                    )
                elif ctype == "video_note":
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            text=msg_header,
                            disable_notification=True,
                        )
                    )
                    await retry_tg_call(
                        lambda: bot.send_video_note(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            video_note=fid,
                            disable_notification=True,
                        )
                    )
                else:
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=preview_topic_id,
                            text=f"{full_caption}\n<i>[{html.escape(ctype)}]</i>",
                            disable_notification=True,
                        )
                    )
            else:
                text_to_send = full_caption if body_text else f"{msg_header}\n<i>[{html.escape(ctype)}]</i>"
                await retry_tg_call(
                    lambda: bot.send_message(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=preview_topic_id,
                        text=text_to_send[:4096],
                        disable_notification=True,
                    )
                )
        except TelegramAPIError:
            fallback_line = f"{full_caption}\n<i>[Media unavailable: {html.escape(ctype)}]</i>"
            try:
                await bot.send_message(
                    chat_id=SUPPORT_GROUP_ID,
                    message_thread_id=preview_topic_id,
                    text=fallback_line[:4096],
                    disable_notification=True,
                )
            except TelegramAPIError:
                pass

        await asyncio.sleep(0.15)


@router.message(Command("history"))
async def cmd_support_history(
    message: Message,
    command: CommandObject,
    db: Database,
) -> None:
    target_user_id: int | None = None

    if command.args and command.args.strip():
        raw_arg = command.args.strip().split()[0]
        if not raw_arg.isdigit():
            await message.reply("⚠️ Invalid user ID. Usage: <code>/history &lt;user_id&gt;</code>")
            return
        target_user_id = int(raw_arg)
    else:
        resolved_uid, _ = await resolve_ticket_context(message, db)
        target_user_id = resolved_uid

    if not target_user_id:
        await message.reply(
            "⚠️ Usage: <code>/history &lt;user_id&gt;</code> (or use <code>/history</code> without arguments inside a ticket topic)."
        )
        return

    user = await db.get_user(target_user_id)
    if not user:
        await message.reply(f"⚠️ User <code>{target_user_id}</code> not found in database.")
        return

    tickets, total_count = await db.get_user_tickets_page(target_user_id, limit=4, offset=0)
    if total_count == 0:
        full_name = f"{user.get('first_name') or ''} {user.get('last_name') or ''}".strip() or "Unknown"
        await message.answer(
            f"ℹ️ User <b>{html.escape(full_name)}</b> (<code>{target_user_id}</code>) has no tickets yet."
        )
        return

    await message.answer(
        text=render_history_card_text(user, total_count=total_count, page=0, page_size=4),
        reply_markup=get_history_keyboard(
            user_id=target_user_id,
            tickets=tickets,
            page=0,
            total_count=total_count,
            page_size=4,
        ),
    )


async def _safe_callback_answer(
    callback: CallbackQuery,
    text: str | None = None,
    show_alert: bool = False,
) -> None:
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest:
        pass

@router.callback_query(HistoryCallback.filter())
async def on_history_action(
    callback: CallbackQuery,
    callback_data: HistoryCallback,
    bot: Bot,
    db: Database,
) -> None:
    action = callback_data.action
    target_user_id = callback_data.target_user_id
    page = callback_data.page

    if action == "noop":
        await _safe_callback_answer(callback, "No more tickets in this direction.")
        return

    if action == "close":
        try:
            await callback.message.delete()
        except TelegramBadRequest:
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass
        await _safe_callback_answer(callback)
        return

    user = await db.get_user(target_user_id)
    if not user:
        await _safe_callback_answer(callback, "User not found.", show_alert=True)
        return

    if action == "page":
        tickets, total_count = await db.get_user_tickets_page(
            target_user_id,
            limit=4,
            offset=page * 4,
        )
        try:
            await callback.message.edit_text(
                text=render_history_card_text(user, total_count=total_count, page=page, page_size=4),
                reply_markup=get_history_keyboard(
                    user_id=target_user_id,
                    tickets=tickets,
                    page=page,
                    total_count=total_count,
                    page_size=4,
                ),
            )
        except TelegramBadRequest:
            pass
        await _safe_callback_answer(callback)
        return

    if action == "open":
        ticket_id = callback_data.ticket_id
        async with _history_locks[ticket_id]:
            ticket = await db.get_ticket(ticket_id)
            if not ticket:
                await _safe_callback_answer(callback, "Ticket not found.", show_alert=True)
                return

            first_name = user.get("first_name") or ""
            last_name = user.get("last_name") or ""
            full_name = f"{first_name} {last_name}".strip() or f"User {target_user_id}"

            # 1. Якщо оригінальна гілка тікета ще існує (тікет не заархівований)
            if ticket["state"] != "archived" and ticket.get("topic_id"):
                topic_id = ticket["topic_id"]
                await callback.message.edit_text(
                    text=(
                        f"🎫 <b>Ticket #{ticket_id}</b> — {html.escape(full_name)} (<code>{target_user_id}</code>)\n"
                        f"• <b>State:</b> {html.escape(ticket['state'].upper())}\n\n"
                        f"<i>Click the button below to jump to the existing ticket topic:</i>"
                    ),
                    reply_markup=get_history_ticket_link_keyboard(
                        user_id=target_user_id,
                        ticket_id=ticket_id,
                        topic_id=topic_id,
                        page=page,
                    ),
                )
                await _safe_callback_answer(callback)
                return

            # 2. Якщо тікет заархівований — перевіряємо, чи вже створена активна тимчасова гілка
            existing_preview = await db.get_active_history_preview(ticket_id)
            if existing_preview:
                preview_topic_id = existing_preview["topic_id"]
                await db.extend_history_preview(
                    existing_preview["preview_id"],
                    ttl_minutes=HISTORY_PREVIEW_TTL_MINUTES,
                )
            else:
                await _safe_callback_answer(callback, "⏳ Restoring archived ticket history...")
                topic_title = f"📜 [Archive] #{ticket_id} {full_name}"
                try:
                    forum_topic = await retry_tg_call(
                        lambda: bot.create_forum_topic(
                            chat_id=SUPPORT_GROUP_ID,
                            name=topic_title[:128],
                        )
                    )
                except TelegramAPIError as exc:
                    await callback.message.reply(
                        f"⚠️ Failed to create preview topic: <code>{html.escape(str(exc))}</code>"
                    )
                    return

                preview_topic_id = forum_topic.message_thread_id
                await db.create_history_preview(
                    ticket_id=ticket_id,
                    topic_id=preview_topic_id,
                    created_by=callback.from_user.id if callback.from_user else None,
                    ttl_minutes=HISTORY_PREVIEW_TTL_MINUTES,
                )
                await _replay_ticket_to_preview_topic(
                    bot=bot,
                    db=db,
                    ticket=ticket,
                    user=user,
                    preview_topic_id=preview_topic_id,
                )

            try:
                await callback.message.edit_text(
                    text=(
                        f"📜 <b>Archive Preview — Ticket #{ticket_id}</b>\n"
                        f"• <b>User:</b> {html.escape(full_name)} (<code>{target_user_id}</code>)\n"
                        f"• <b>Created:</b> {_fmt_local_dt(ticket.get('created_at'))}\n\n"
                        f"<i>Temporary topic will auto-delete in {HISTORY_PREVIEW_TTL_MINUTES} minutes.</i>"
                    ),
                    reply_markup=get_history_ticket_link_keyboard(
                        user_id=target_user_id,
                        ticket_id=ticket_id,
                        topic_id=preview_topic_id,
                        page=page,
                    ),
                )
            except TelegramBadRequest:
                pass
            await _safe_callback_answer(callback)

@router.callback_query(HistoryPreviewCallback.filter(F.action == "delete"))
async def on_history_preview_delete(
    callback: CallbackQuery,
    callback_data: HistoryPreviewCallback,
    bot: Bot,
    db: Database,
) -> None:
    topic_id = callback.message.message_thread_id if callback.message else None
    if not topic_id:
        await _safe_callback_answer(callback, "Topic not found.", show_alert=True)
        return

    preview = await db.get_history_preview_by_topic(topic_id)
    if preview:
        await db.delete_history_preview_record(preview["preview_id"])

    await _safe_callback_answer(callback, "Deleting preview topic...")
    try:
        await bot.delete_forum_topic(
            chat_id=SUPPORT_GROUP_ID,
            message_thread_id=topic_id,
        )
    except TelegramBadRequest:
        pass


@router.callback_query(TicketCardCallback.filter())
async def on_ticket_card_action(
    callback: CallbackQuery,
    callback_data: TicketCardCallback,
    bot: Bot,
    db: Database,
) -> None:
    async with _ticket_locks[callback_data.ticket_id]:
        ticket = await db.get_ticket(callback_data.ticket_id)
        if not ticket:
            await callback.answer("Ticket not found.", show_alert=True)
            return

        ticket_id = ticket["ticket_id"]
        topic_id = ticket["topic_id"]
        target_user_id = ticket["user_id"]
        action = callback_data.action
        agent = callback.from_user
        agent_name = format_agent_name(agent)
        user_record = await db.get_user(target_user_id)

        if action == "take":
            if ticket.get("support_assignee_nickname") is not None:
                await callback.answer("Ticket is already assigned.")
                return

            await db.assign_ticket(ticket_id, agent.id)
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

            if topic_id:
                try:
                    await bot.send_message(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                        text=(
                            f"🔒 <i>Ticket taken by "
                            f'<a href="tg://user?id={agent.id}">{html.escape(agent_name)}</a>.</i>'
                        ),
                    )
                except TelegramBadRequest:
                    pass

            seen_messages = await db.mark_ticket_messages_seen(ticket_id)
            for msg in seen_messages:
                await set_safe_reaction(bot, target_user_id, msg.get("user_chat_msg_id"), "👀")

            if user_record:
                lang = user_record["lang"]
                try:
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=target_user_id,
                            text=TEXTS[lang]["ticket_taken_notify"],
                        )
                    )
                except TelegramForbiddenError as exc:
                    await mark_user_blocked_and_notify(
                        bot, db, ticket_id, topic_id, target_user_id, str(exc)
                    )
                except TelegramAPIError:
                    pass

            await callback.answer(f"Assigned to {agent_name}")

        elif action == "give":
            await db.unassign_ticket(ticket_id, actor_tg_id=agent.id)
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

            if topic_id:
                try:
                    await bot.send_message(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                        text="🔓 <i>Ticket unassigned. New user messages will notify all agents again.</i>",
                    )
                except TelegramBadRequest:
                    pass

            await callback.answer("Ticket unassigned (returned to queue)")

        elif action == "close":
            await db.change_ticket_state(
                ticket_id,
                "resolved",
                actor_type="support",
                actor_tg_id=agent.id,
            )
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

            if topic_id:
                try:
                    await bot.close_forum_topic(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                    )
                except TelegramBadRequest:
                    pass

            if user_record:
                lang = user_record["lang"]
                try:
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=target_user_id,
                            text=TEXTS[lang]["ticket_resolved_notify"].format(ticket_id=ticket_id),
                            reply_markup=get_user_reopen_keyboard(lang, ticket_id),
                        )
                    )
                except TelegramForbiddenError as exc:
                    await mark_user_blocked_and_notify(
                        bot, db, ticket_id, topic_id, target_user_id, str(exc)
                    )
                except TelegramAPIError:
                    pass

            await callback.answer("Ticket closed")

        elif action == "open":
            if ticket["state"] == "archived":
                await update_ticket_card(bot, db, ticket_id)
                await callback.answer("Archived tickets cannot be reopened.", show_alert=True)
                return

            now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
            last_mod: datetime = ticket["last_state_modification"]
            if ticket["state"] == "resolved" and (now_utc - last_mod) > timedelta(days=TICKET_REOPEN_DAYS):
                await db.change_ticket_state(
                    ticket_id,
                    "archived",
                    actor_type="system",
                )
                if topic_id:
                    try:
                        await bot.delete_forum_topic(
                            chat_id=SUPPORT_GROUP_ID,
                            message_thread_id=topic_id,
                        )
                    except TelegramBadRequest:
                        pass
                    await db.clear_ticket_topic(ticket_id)
                await sync_ticket_alert(bot, db, ticket_id)
                await callback.answer(
                    f"Cannot reopen: more than {TICKET_REOPEN_DAYS} day(s) passed. Ticket archived.",
                    show_alert=True,
                )
                return

            active = await db.get_active_ticket(target_user_id)
            if active and active["ticket_id"] != ticket_id:
                await callback.answer(
                    f"User already has another active ticket (#{active['ticket_id']}).",
                    show_alert=True,
                )
                return

            await db.change_ticket_state(
                ticket_id,
                "open",
                actor_type="support",
                actor_tg_id=agent.id,
            )
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

            if topic_id:
                try:
                    await bot.reopen_forum_topic(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                    )
                except TelegramBadRequest:
                    pass

            if user_record:
                lang = user_record["lang"]
                try:
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=target_user_id,
                            text=TEXTS[lang]["ticket_reopened_notify"].format(ticket_id=ticket_id),
                        )
                    )
                except TelegramForbiddenError as exc:
                    await mark_user_blocked_and_notify(
                        bot, db, ticket_id, topic_id, target_user_id, str(exc)
                    )
                except TelegramAPIError:
                    pass

            await callback.answer("Ticket reopened")


@router.message(Command("ban"))
async def cmd_support_ban(
    message: Message,
    command: CommandObject,
    bot: Bot,
    db: Database,
) -> None:
    target_user_id, ticket = await resolve_ticket_context(message, db)
    if not target_user_id:
        await message.reply("⚠️ Use this command inside a ticket topic or reply to a ticket message.")
        return

    if not command.args:
        await message.reply("⚠️ Usage: <code>/ban &lt;1h|7d|perm&gt; &lt;reason&gt;</code>")
        return

    parts = command.args.split(maxsplit=1)
    raw_duration = parts[0]
    reason = parts[1].strip() if len(parts) > 1 else "No reason provided"

    ok, until, label = parse_ban_duration(raw_duration)
    if not ok:
        await message.reply("⚠️ Invalid duration. Allowed values: <code>1h</code>, <code>7d</code>, <code>perm</code>.")
        return

    await db.block_user(
        target_user_id,
        until=until,
        reason=reason,
        actor_tg_id=message.from_user.id,
    )
    await message.reply(
        f"🚫 User <code>{target_user_id}</code> banned (<b>{label}</b>).\n"
        f"Reason: {html.escape(reason)}"
    )

    user_record = await db.get_user(target_user_id)
    if user_record:
        lang = user_record["lang"]
        ticket_id = ticket["ticket_id"] if ticket else None
        topic_id = ticket["topic_id"] if ticket else message.message_thread_id
        try:
            await retry_tg_call(
                lambda: bot.send_message(
                    chat_id=target_user_id,
                    text=TEXTS[lang]["banned"].format(
                        duration=format_ban_until(until),
                        reason=html.escape(reason),
                    ),
                )
            )
        except TelegramForbiddenError as exc:
            await mark_user_blocked_and_notify(
                bot, db, ticket_id, topic_id, target_user_id, str(exc)
            )
        except TelegramAPIError:
            pass


@router.message(Command("unban"))
async def cmd_support_unban(message: Message, bot: Bot, db: Database) -> None:
    target_user_id, ticket = await resolve_ticket_context(message, db)
    if not target_user_id:
        await message.reply("⚠️ Use this command inside a ticket topic or reply to a ticket message.")
        return

    user_record = await db.get_user(target_user_id)
    if not user_record or user_record.get("ban_until") is None:
        await message.reply(f"ℹ️ User <code>{target_user_id}</code> is not banned.")
        return

    await db.unblock_user(target_user_id, actor_tg_id=message.from_user.id)
    await message.reply(f"✅ User <code>{target_user_id}</code> has been unbanned.")

    lang = user_record["lang"]
    ticket_id = ticket["ticket_id"] if ticket else None
    topic_id = ticket["topic_id"] if ticket else message.message_thread_id
    try:
        await retry_tg_call(
            lambda: bot.send_message(chat_id=target_user_id, text=TEXTS[lang]["unbanned"])
        )
    except TelegramForbiddenError as exc:
        await mark_user_blocked_and_notify(
            bot, db, ticket_id, topic_id, target_user_id, str(exc)
        )
    except TelegramAPIError:
        pass


@router.message(Command("del"))
async def cmd_support_del(message: Message, bot: Bot, db: Database) -> None:
    if not message.reply_to_message:
        await message.reply("⚠️ Reply to the message you want to delete for both sides.")
        return

    support_msg_id = message.reply_to_message.message_id
    topic_id = message.message_thread_id
    ticket = await db.get_ticket_by_topic(topic_id) if topic_id else None

    if ticket and support_msg_id == ticket.get("card_message_id"):
        await message.reply("⚠️ The ticket card cannot be deleted.")
        return

    msg_record = await db.get_message_by_tg(SUPPORT_GROUP_ID, support_msg_id)
    if not msg_record or msg_record.get("deleted_at") is not None or not msg_record.get("user_chat_msg_id"):
        await message.reply("⚠️ This message is not linked to the user's chat or is already deleted.")
        return

    user_chat_id = msg_record["user_id"]
    user_msg_id = msg_record["user_chat_msg_id"]

    try:
        await retry_tg_call(
            lambda: bot.delete_message(chat_id=user_chat_id, message_id=user_msg_id)
        )
    except TelegramAPIError as exc:
        await message.reply(
            f"⚠️ Failed to delete message in user's chat (it may be older than 48h or user blocked the bot): "
            f"<code>{html.escape(str(exc))}</code>"
        )
        return

    await db.delete_message(
        msg_record["message_id"],
        actor_type="support",
        actor_tg_id=message.from_user.id,
    )

    try:
        await bot.delete_message(chat_id=SUPPORT_GROUP_ID, message_id=support_msg_id)
    except TelegramBadRequest:
        pass

    try:
        await message.delete()
    except TelegramBadRequest:
        pass


@router.message(Command("note"))
async def cmd_support_note(
    message: Message,
    command: CommandObject,
    db: Database,
) -> None:
    target_user_id, ticket = await resolve_ticket_context(message, db)
    if not ticket:
        await message.reply("⚠️ Use this command inside a ticket topic or reply to a ticket message.")
        return

    if not command.args or not command.args.strip():
        await message.reply("⚠️ Usage: <code>/note &lt;internal note text&gt;</code>")
        return

    note_text = command.args.strip()
    await db.add_log(
        actor_type="support",
        actor_tg_id=message.from_user.id if message.from_user else None,
        action="internal_note",
        ticket_id=ticket["ticket_id"],
        target_user_id=target_user_id,
        details={"note": note_text, "topic_msg_id": message.message_id},
    )
    await message.reply("📝 <i>Internal note saved (not sent to user).</i>")


@router.message(F.content_type.in_(COPYABLE_CONTENT_TYPES))
async def relay_support_to_user(
    message: Message,
    bot: Bot,
    db: Database,
    album: list[Message] | None = None,
) -> None:
    if message.from_user and message.from_user.is_bot:
        return
    if message.text and message.text.startswith("/"):
        return

    topic_id = message.message_thread_id
    ticket = await db.get_ticket_by_topic(topic_id) if topic_id else None
    if not ticket:
        return

    if ticket["state"] in CLOSED_TICKET_STATES:
        await message.reply(
            "⚠️ This ticket is <b>closed</b>. Click <b>Open ticket</b> on the card above before replying."
        )
        return

    ticket_id = ticket["ticket_id"]
    target_user_id = ticket["user_id"]
    agent_id = message.from_user.id if message.from_user else None
    user_record = await db.get_user(target_user_id)
    user_lang = user_record["lang"] if user_record else "en"

    items = album or [message]
    caption_msg = next((m for m in items if m.caption or m.text), items[0])
    content_type, text, _ = extract_message_payload(caption_msg)

    db_msg_id = await db.register_message(
        ticket_id=ticket_id,
        user_id=target_user_id,
        direction="to_user",
        content_type=content_type,
        text=text,
        status="pending",
        topic_msg_id=items[0].message_id,
        actor_tg_id=agent_id,
    )
    for item in items:
        _, _, attachment = extract_message_payload(item)
        if attachment:
            await db.add_attachment(message_id=db_msg_id, **attachment)

    try:
        # 1. Якщо тікет ще новий або без призначеного агента — беремо в роботу (new -> open)
        was_unassigned = ticket.get("support_assignee_nickname") is None
        if (ticket["state"] == "new" or was_unassigned) and agent_id:
            await db.assign_ticket(ticket_id, agent_id)
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

            seen_messages = await db.mark_ticket_messages_seen(ticket_id)
            for msg in seen_messages:
                await set_safe_reaction(bot, target_user_id, msg.get("user_chat_msg_id"), "👀")

            if user_record:
                try:
                    await retry_tg_call(
                        lambda: bot.send_message(
                            chat_id=target_user_id,
                            text=TEXTS[user_lang]["ticket_taken_notify"],
                        )
                    )
                except TelegramAPIError:
                    pass

            ticket["state"] = "open"

        # 2. Пересилаємо альбом або одиночне повідомлення юзеру
        if album:
            sent_msgs = await retry_tg_call(
                lambda: bot.send_media_group(
                    chat_id=target_user_id,
                    media=build_input_media(album),
                )
            )
            await db.update_message(
                db_msg_id,
                status="delivered",
                user_chat_msg_id=sent_msgs[0].message_id,
            )
            await retry_tg_call(
                lambda: bot.send_message(
                    chat_id=target_user_id,
                    text="📎 <i>Attachments sent.</i>",
                    reply_markup=get_user_resolve_keyboard(user_lang, ticket_id),
                )
            )
        else:
            copied = await retry_tg_call(
                lambda: bot.copy_message(
                    chat_id=target_user_id,
                    from_chat_id=SUPPORT_GROUP_ID,
                    message_id=message.message_id,
                    reply_markup=get_user_resolve_keyboard(user_lang, ticket_id),
                )
            )
            await db.update_message(
                db_msg_id,
                status="delivered",
                user_chat_msg_id=copied.message_id,
            )

        await db.mark_ticket_messages_answered(ticket_id)

        if ticket["state"] == "open":
            await db.change_ticket_state(
                ticket_id,
                "waiting_for_user",
                actor_type="support",
                actor_tg_id=agent_id,
            )
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

    except TelegramForbiddenError as exc:
        await mark_user_blocked_and_notify(
            bot, db, ticket_id, topic_id, target_user_id, str(exc)
        )

    except TelegramAPIError as exc:
        await db.add_log(
            actor_type="system",
            action="message_delivery_failed",
            ticket_id=ticket_id,
            message_id=db_msg_id,
            target_user_id=target_user_id,
            details={"error": str(exc)},
            level="error",
        )
        await message.reply(f"⚠️ Failed to deliver message to user: {html.escape(str(exc))}")


@router.edited_message()
async def sync_support_edit_to_user(
    edited_message: Message,
    bot: Bot,
    db: Database,
) -> None:
    if edited_message.text and edited_message.text.startswith("/"):
        return

    msg_record = None
    for _ in range(15):
        msg_record = await db.get_message_by_tg(SUPPORT_GROUP_ID, edited_message.message_id)
        if msg_record and (
            msg_record.get("deleted_at") is not None or msg_record.get("user_chat_msg_id")
        ):
            break
        await asyncio.sleep(0.3)

    if not msg_record or msg_record.get("deleted_at") is not None or not msg_record.get("user_chat_msg_id"):
        return

    target_user_id = msg_record["user_id"]
    target_msg_id = msg_record["user_chat_msg_id"]
    ticket_id = msg_record["ticket_id"]
    new_text = edited_message.text if edited_message.text is not None else edited_message.caption

    user_record = await db.get_user(target_user_id)
    user_lang = user_record["lang"] if user_record else "en"

    try:
        if edited_message.text is not None:
            await retry_tg_call(
                lambda: bot.edit_message_text(
                    chat_id=target_user_id,
                    message_id=target_msg_id,
                    text=edited_message.text,
                    entities=edited_message.entities,
                    parse_mode=None,
                    reply_markup=get_user_resolve_keyboard(user_lang, ticket_id),
                )
            )
        elif edited_message.caption is not None:
            await retry_tg_call(
                lambda: bot.edit_message_caption(
                    chat_id=target_user_id,
                    message_id=target_msg_id,
                    caption=edited_message.caption,
                    caption_entities=edited_message.caption_entities,
                    parse_mode=None,
                    reply_markup=get_user_resolve_keyboard(user_lang, ticket_id),
                )
            )

        await db.update_message(
            msg_record["message_id"],
            text=new_text,
            actor_type="support",
            actor_tg_id=edited_message.from_user.id if edited_message.from_user else None,
        )
    except TelegramForbiddenError as exc:
        ticket = await db.get_ticket(ticket_id)
        topic_id = ticket["topic_id"] if ticket else edited_message.message_thread_id
        await mark_user_blocked_and_notify(
            bot, db, ticket_id, topic_id, target_user_id, str(exc)
        )
    except TelegramAPIError:
        pass


@router.message_reaction()
async def sync_admin_reaction_to_user(
    event: MessageReactionUpdated,
    bot: Bot,
    db: Database,
) -> None:
    if event.user and event.user.is_bot:
        return

    msg_record = await db.get_message_by_topic_msg(event.message_id)
    if not msg_record or not msg_record.get("user_chat_msg_id"):
        return

    user_id = msg_record["user_id"]
    user_chat_msg_id = msg_record["user_chat_msg_id"]

    standard_emojis = [
        r.emoji for r in event.new_reaction if isinstance(r, ReactionTypeEmoji)
    ]
    reaction_payload = (
        [ReactionTypeEmoji(emoji=standard_emojis[-1])] if standard_emojis else []
    )

    try:
        await bot.set_message_reaction(
            chat_id=user_id,
            message_id=user_chat_msg_id,
            reaction=reaction_payload,
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        pass
