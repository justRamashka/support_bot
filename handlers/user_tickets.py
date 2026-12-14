import html
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from callbacks import MenuCallback, UserTicketCallback
from config import SUPPORT_GROUP_ID, SUPPORT_TIMEZONE, TICKET_REOPEN_DAYS
from database import ACTIVE_TICKET_STATES, CLOSED_TICKET_STATES, Database
from keyboards import (
    get_language_keyboard,
    get_ticket_card_keyboard,
    get_user_cancel_draft_keyboard,
    get_user_cancel_ticket_keyboard,
    get_user_reopen_keyboard,
    get_write_to_pcklub_keyboard,
    render_ticket_card_text,
    resolve_agent_label,
    sync_ticket_alert,
    update_ticket_card,
)
from states import TicketStates
from texts import TEXTS
from utils import (
    build_input_media,
    extract_message_payload,
    format_ban_until,
    retry_tg_call,
    send_unregistered_warning,
    set_safe_reaction,
    should_send_autoreply,
)

router = Router(name="user_tickets")


def is_topic_missing_error(exc: Exception) -> bool:
    err = str(exc).lower()
    return any(
        marker in err
        for marker in (
            "message thread not found",
            "topic_deleted",
            "topic_id_invalid",
            "thread not found",
        )
    )


async def recover_deleted_topic(
    bot: Bot,
    db: Database,
    ticket: dict,
    user: dict,
    username: str,
    old_topic_id: int,
    error_text: str,
) -> int | None:
    ticket_id = ticket["ticket_id"]
    user_id = user["tg_id"]

    await db.add_log(
        actor_type="system",
        action="topic_missing",
        ticket_id=ticket_id,
        target_user_id=user_id,
        details={"old_topic_id": old_topic_id, "error": error_text},
        level="warning",
    )

    topic_title = f"#{ticket_id} {user['first_name']} {user['last_name']} ({user_id})"
    try:
        forum_topic = await bot.create_forum_topic(
            chat_id=SUPPORT_GROUP_ID,
            name=topic_title[:128],
        )
        new_topic_id = forum_topic.message_thread_id

        ticket_preview = {**ticket, "topic_id": new_topic_id}
        agent_label = await resolve_agent_label(bot, ticket.get("support_assignee_nickname"))
        card_msg = await bot.send_message(
            chat_id=SUPPORT_GROUP_ID,
            message_thread_id=new_topic_id,
            text=render_ticket_card_text(
                ticket_preview,
                user,
                username=username,
                agent_label=agent_label,
            ),
            reply_markup=get_ticket_card_keyboard(
                ticket_id=ticket_id,
                is_assigned=ticket.get("support_assignee_nickname") is not None,
                state=ticket["state"],
            ),
        )
        await db.set_topic(
            ticket_id,
            new_topic_id,
            card_msg.message_id,
            recreated=True,
        )
        await sync_ticket_alert(bot, db, ticket_id)

        try:
            await bot.pin_chat_message(
                chat_id=SUPPORT_GROUP_ID,
                message_id=card_msg.message_id,
                disable_notification=True,
            )
        except TelegramBadRequest:
            pass

        await bot.send_message(
            chat_id=SUPPORT_GROUP_ID,
            message_thread_id=new_topic_id,
            text=(
                f"⚠️ <i>Previous forum topic (<code>{old_topic_id}</code>) was deleted manually. "
                f"A new topic has been recreated automatically.</i>"
            ),
        )
        return new_topic_id

    except TelegramBadRequest as recreate_exc:
        await db.change_ticket_state(ticket_id, "resolved", actor_type="system")
        await db.add_log(
            actor_type="system",
            action="topic_recreate_failed",
            ticket_id=ticket_id,
            target_user_id=user_id,
            details={"error": str(recreate_exc)},
            level="error",
        )
        return None


async def close_ticket_by_user(
    bot: Bot,
    db: Database,
    ticket: dict,
    user_id: int,
    lang: str,
    reply_target: Message,
    cancelled: bool = False,
) -> None:
    ticket_id = ticket["ticket_id"]
    topic_id = ticket.get("topic_id")

    await db.change_ticket_state(
        ticket_id,
        "resolved",
        actor_type="user",
        actor_tg_id=user_id,
    )
    await update_ticket_card(bot, db, ticket_id)
    await sync_ticket_alert(bot, db, ticket_id)

    if topic_id:
        topic_notice = (
            "🚫 <i>User cancelled the ticket.</i>"
            if cancelled
            else "✅ <i>User confirmed that the issue is resolved. Ticket closed.</i>"
        )
        try:
            await bot.send_message(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=topic_id,
                text=topic_notice,
            )
            await bot.close_forum_topic(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=topic_id,
            )
        except TelegramBadRequest:
            pass

    notify_key = "ticket_cancelled_notify" if cancelled else "ticket_resolved_notify"
    fallback_text = (
        f"🚫 Ticket #{ticket_id} has been cancelled."
        if lang == "en"
        else f"🚫 Tiket #{ticket_id} bol zrušený."
    )
    text = TEXTS[lang].get(notify_key, fallback_text).format(ticket_id=ticket_id)

    await reply_target.answer(
        text=text,
        reply_markup=get_user_reopen_keyboard(lang, ticket_id),
    )


async def maybe_send_offline_autoreply(
    message: Message,
    db: Database,
    ticket_id: int,
    lang: str,
) -> None:
    ticket = await db.get_ticket(ticket_id)
    if not ticket:
        return

    now = datetime.now(ZoneInfo(SUPPORT_TIMEZONE))
    if should_send_autoreply(ticket, now):
        await db.set_autoreply_sent(ticket_id)
        await message.answer(text=TEXTS[lang]["offline_autoreply"])


async def start_new_ticket_flow(
    target: Message | CallbackQuery,
    state: FSMContext,
    db: Database,
    user_id: int,
) -> None:
    user = await db.get_user(user_id)
    lang = user["lang"]
    msg = target.message if isinstance(target, CallbackQuery) else target

    if await db.is_blocked(user_id):
        await msg.answer(
            text=TEXTS[lang]["banned"].format(
                duration=format_ban_until(user.get("ban_until")),
                reason=html.escape(user.get("ban_reason") or "—"),
            )
        )
        return

    active = await db.get_active_ticket(user_id)
    if active:
        await msg.answer(
            text=TEXTS[lang]["ticket_already_open"],
            reply_markup=get_user_cancel_ticket_keyboard(lang, active["ticket_id"]),
        )
        return

    await state.set_state(TicketStates.composing_ticket)
    await msg.answer(
        text=TEXTS[lang]["ticket_prompt"],
        reply_markup=get_user_cancel_draft_keyboard(lang),
    )


@router.message(Command("new_ticket"))
async def cmd_new_ticket(message: Message, state: FSMContext, db: Database) -> None:
    user_id = message.from_user.id
    if not await db.is_registered(user_id):
        await send_unregistered_warning(message, state)
        return

    await state.clear()
    await start_new_ticket_flow(message, state, db, user_id)


@router.callback_query(MenuCallback.filter(F.action == "new_ticket"))
async def on_new_ticket_callback(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
) -> None:
    user_id = callback.from_user.id
    if not await db.is_registered(user_id):
        await callback.message.edit_text(
            text=TEXTS["choose_lang"],
            reply_markup=get_language_keyboard(source="start"),
        )
        await callback.answer()
        return

    await start_new_ticket_flow(callback, state, db, user_id)
    await callback.answer()


@router.callback_query(UserTicketCallback.filter(F.action == "cancel_draft"))
async def on_user_cancel_draft(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
) -> None:
    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    lang = user["lang"] if user else "en"

    await state.clear()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass

    fallback = "❌ Ticket creation cancelled." if lang == "en" else "❌ Vytvorenie tiketu bolo zrušené."
    await callback.message.answer(TEXTS[lang].get("ticket_draft_cancelled", fallback))
    await callback.answer()


@router.message(Command("close"))
@router.message(StateFilter(None), Command("cancel"))
async def cmd_user_cancel_active_ticket(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
) -> None:
    user_id = message.from_user.id
    if not await db.is_registered(user_id):
        await send_unregistered_warning(message, state)
        return

    user = await db.get_user(user_id)
    lang = user["lang"] if user else "en"

    active_ticket = await db.get_active_ticket(user_id)
    if not active_ticket:
        fallback = "ℹ️ You don't have an active ticket." if lang == "en" else "ℹ️ Nemáte žiadny aktívny tiket."
        await message.answer(TEXTS[lang].get("no_active_ticket_to_cancel", fallback))
        return

    await close_ticket_by_user(
        bot=bot,
        db=db,
        ticket=active_ticket,
        user_id=user_id,
        lang=lang,
        reply_target=message,
        cancelled=True,
    )


@router.callback_query(UserTicketCallback.filter(F.action.in_({"confirm_resolved", "cancel_ticket"})))
async def on_user_confirm_resolved(
    callback: CallbackQuery,
    callback_data: UserTicketCallback,
    bot: Bot,
    db: Database,
) -> None:
    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    lang = user["lang"] if user else "en"

    ticket = await db.get_ticket(callback_data.ticket_id)
    if not ticket or ticket["user_id"] != user_id:
        await callback.answer("Ticket not found.", show_alert=True)
        return

    if ticket["state"] in CLOSED_TICKET_STATES:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await callback.answer(TEXTS[lang]["ticket_already_closed"], show_alert=True)
        return

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass

    await close_ticket_by_user(
        bot=bot,
        db=db,
        ticket=ticket,
        user_id=user_id,
        lang=lang,
        reply_target=callback.message,
        cancelled=(callback_data.action == "cancel_ticket"),
    )
    await callback.answer()


@router.callback_query(UserTicketCallback.filter(F.action == "reopen"))
async def on_user_reopen_ticket(
    callback: CallbackQuery,
    callback_data: UserTicketCallback,
    bot: Bot,
    db: Database,
) -> None:
    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    lang = user["lang"] if user else "en"
    if await db.is_blocked(user_id):
        ban_until = format_ban_until(user.get("ban_until")) if user else "—"
        ban_reason = (user.get("ban_reason") or "—") if user else "—"
        await callback.answer(
            f"🚫 Banned ({ban_until}): {ban_reason}"[:200],
            show_alert=True,
        )
        return
    ticket = await db.get_ticket(callback_data.ticket_id)
    if not ticket or ticket["user_id"] != user_id:
        await callback.answer("Ticket not found.", show_alert=True)
        return

    ticket_id = ticket["ticket_id"]
    topic_id = ticket["topic_id"]

    if ticket["state"] in ACTIVE_TICKET_STATES:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await callback.answer(TEXTS[lang]["ticket_already_open_alert"], show_alert=True)
        return

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    last_mod: datetime = ticket["last_state_modification"]
    if ticket["state"] == "archived" or (now_utc - last_mod) > timedelta(days=TICKET_REOPEN_DAYS):
        if ticket["state"] == "resolved":
            await db.change_ticket_state(ticket_id, "archived", actor_type="system")
            if topic_id:
                try:
                    await bot.delete_forum_topic(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                    )
                except TelegramBadRequest:
                    pass
                await db.clear_ticket_topic(ticket_id)
                await db.add_log(
                    actor_type="system",
                    action="topic_deleted",
                    ticket_id=ticket_id,
                    target_user_id=user_id,
                    details={"topic_id": topic_id, "reason": "reopen_expired_after_24h"},
                )

            alert_msg_id = ticket.get("alert_message_id")
            if alert_msg_id:
                from config import ALERT_GROUP_ID
                if ALERT_GROUP_ID:
                    try:
                        await bot.delete_message(
                            chat_id=ALERT_GROUP_ID,
                            message_id=alert_msg_id,
                        )
                    except TelegramBadRequest:
                        pass

        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await callback.answer(
            TEXTS[lang]["ticket_reopen_expired"].format(days=TICKET_REOPEN_DAYS),
            show_alert=True,
        )
        return

    active = await db.get_active_ticket(user_id)
    if active and active["ticket_id"] != ticket_id:
        await callback.answer(
            TEXTS[lang]["ticket_reopen_other_active"].format(active_id=active["ticket_id"]),
            show_alert=True,
        )
        return

    await db.change_ticket_state(
        ticket_id,
        "open",
        actor_type="user",
        actor_tg_id=user_id,
    )
    await update_ticket_card(bot, db, ticket_id)
    await sync_ticket_alert(bot, db, ticket_id)

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass

    if topic_id:
        try:
            await bot.reopen_forum_topic(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=topic_id,
            )
            await bot.send_message(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=topic_id,
                text="🔓 <i>User reopened the ticket.</i>",
            )
        except TelegramBadRequest:
            pass

    await callback.message.answer(
        text=TEXTS[lang]["ticket_reopened_notify"].format(ticket_id=ticket_id),
        reply_markup=get_user_cancel_ticket_keyboard(lang, ticket_id),
    )
    await callback.answer()


@router.message(TicketStates.composing_ticket, ~F.text.startswith("/"))
async def create_ticket_and_send_first_message(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    album: list[Message] | None = None,
) -> None:
    user_id = message.from_user.id
    user = await db.get_user(user_id)
    lang = user["lang"]

    if await db.is_blocked(user_id):
        await state.clear()
        await message.answer(
            text=TEXTS[lang]["banned"].format(
                duration=format_ban_until(user.get("ban_until")),
                reason=html.escape(user.get("ban_reason") or "—"),
            )
        )
        return

    try:
        ticket_id = await db.create_ticket(user_id)
    except ValueError:
        await state.clear()
        await message.answer(text=TEXTS[lang]["ticket_already_open"])
        return

    topic_id: int | None = None
    try:
        topic_title = f"#{ticket_id} {user['first_name']} {user['last_name']} ({user_id})"
        forum_topic = await retry_tg_call(
            lambda: bot.create_forum_topic(
                chat_id=SUPPORT_GROUP_ID,
                name=topic_title[:128],
            )
        )
        topic_id = forum_topic.message_thread_id
        username = f"@{message.from_user.username}" if message.from_user.username else "—"

        ticket_preview = {
            "ticket_id": ticket_id,
            "topic_id": topic_id,
            "user_id": user_id,
            "state": "new",
            "support_assignee_nickname": None,
        }

        card_msg = await retry_tg_call(
            lambda: bot.send_message(
                chat_id=SUPPORT_GROUP_ID,
                message_thread_id=topic_id,
                text=render_ticket_card_text(ticket_preview, user, username=username),
                reply_markup=get_ticket_card_keyboard(
                    ticket_id=ticket_id,
                    is_assigned=False,
                    state="new",
                ),
            )
        )
        await db.set_topic(ticket_id, topic_id, card_msg.message_id)
    except TelegramAPIError as exc:
        if topic_id is not None:
            try:
                await bot.delete_forum_topic(
                    chat_id=SUPPORT_GROUP_ID,
                    message_thread_id=topic_id,
                )
            except TelegramAPIError:
                pass
        await db.change_ticket_state(ticket_id, "archived", actor_type="system")
        await db.add_log(
            actor_type="system",
            action="ticket_creation_failed",
            ticket_id=ticket_id,
            target_user_id=user_id,
            details={"error": str(exc)},
            level="error",
        )
        await state.clear()
        await message.answer(
            "⚠️ Support chat is temporarily unavailable. Please try again later."
        )
        return

    await sync_ticket_alert(bot, db, ticket_id)

    try:
        await bot.pin_chat_message(
            chat_id=SUPPORT_GROUP_ID,
            message_id=card_msg.message_id,
            disable_notification=True,
        )
    except TelegramBadRequest:
        pass

    await state.clear()

    items = album or [message]
    caption_msg = next((m for m in items if m.caption or m.text), items[0])
    content_type, text, _ = extract_message_payload(caption_msg)

    db_msg_id = await db.register_message(
        ticket_id=ticket_id,
        user_id=user_id,
        direction="to_support",
        content_type=content_type,
        text=text,
        status="pending",
        user_chat_msg_id=items[0].message_id,
        actor_tg_id=user_id,
    )
    for item in items:
        _, _, attachment = extract_message_payload(item)
        if attachment:
            await db.add_attachment(message_id=db_msg_id, **attachment)

    try:
        if album:
            sent_msgs = await retry_tg_call(
                lambda: bot.send_media_group(
                    chat_id=SUPPORT_GROUP_ID,
                    message_thread_id=topic_id,
                    media=build_input_media(album),
                )
            )
            sent_topic_msg_id = sent_msgs[0].message_id
        else:
            copied = await retry_tg_call(
                lambda: bot.copy_message(
                    chat_id=SUPPORT_GROUP_ID,
                    from_chat_id=user_id,
                    message_id=message.message_id,
                    message_thread_id=topic_id,
                )
            )
            sent_topic_msg_id = copied.message_id

        await db.update_message(
            db_msg_id,
            status="delivered",
            topic_msg_id=sent_topic_msg_id,
        )
        await set_safe_reaction(bot, user_id, items[0].message_id, "👍")
    except TelegramAPIError as exc:
        await db.add_log(
            actor_type="system",
            action="message_delivery_failed",
            ticket_id=ticket_id,
            message_id=db_msg_id,
            target_user_id=user_id,
            details={"error": str(exc)},
            level="error",
        )

    await message.answer(
        text=TEXTS[lang]["ticket_created"].format(ticket_id=ticket_id),
        reply_markup=get_user_cancel_ticket_keyboard(lang, ticket_id),
    )
    await maybe_send_offline_autoreply(message, db, ticket_id, lang)


@router.message()
async def handle_user_messages(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    album: list[Message] | None = None,
) -> None:
    user_id = message.from_user.id

    if not await db.is_registered(user_id):
        await send_unregistered_warning(message, state)
        return

    user = await db.get_user(user_id)
    if user.get("unreachable_at") is not None:
        await db.set_user_unreachable(user_id, unreachable=False)
        user = await db.get_user(user_id)
        active = await db.get_active_ticket(user_id)
        if active:
            uname = f"@{message.from_user.username}" if message.from_user.username else "—"
            await update_ticket_card(bot, db, active["ticket_id"], username=uname)

    lang = user["lang"]

    if await db.is_blocked(user_id):
        await message.answer(
            text=TEXTS[lang]["banned"].format(
                duration=format_ban_until(user.get("ban_until")),
                reason=html.escape(user.get("ban_reason") or "—"),
            )
        )
        return

    active_ticket = await db.get_active_ticket(user_id)
    if active_ticket and active_ticket.get("topic_id"):
        ticket_id = active_ticket["ticket_id"]
        topic_id = active_ticket["topic_id"]

        if active_ticket["state"] == "waiting_for_user":
            await db.change_ticket_state(
                ticket_id,
                "open",
                actor_type="user",
                actor_tg_id=user_id,
            )
            await update_ticket_card(bot, db, ticket_id)
            await sync_ticket_alert(bot, db, ticket_id)

        items = album or [message]
        caption_msg = next((m for m in items if m.caption or m.text), items[0])
        content_type, text, _ = extract_message_payload(caption_msg)

        db_msg_id = await db.register_message(
            ticket_id=ticket_id,
            user_id=user_id,
            direction="to_support",
            content_type=content_type,
            text=text,
            status="pending",
            user_chat_msg_id=items[0].message_id,
            actor_tg_id=user_id,
        )
        for item in items:
            _, _, attachment = extract_message_payload(item)
            if attachment:
                await db.add_attachment(message_id=db_msg_id, **attachment)

        assignee_id = active_ticket.get("support_assignee_nickname")
        is_assigned = assignee_id is not None

        try:
            if album:
                sent_msgs = await retry_tg_call(
                    lambda: bot.send_media_group(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                        media=build_input_media(album),
                        disable_notification=is_assigned,
                    )
                )
                sent_topic_msg_id = sent_msgs[0].message_id
            else:
                copied = await retry_tg_call(
                    lambda: bot.copy_message(
                        chat_id=SUPPORT_GROUP_ID,
                        from_chat_id=user_id,
                        message_id=message.message_id,
                        message_thread_id=topic_id,
                        disable_notification=is_assigned,
                    )
                )
                sent_topic_msg_id = copied.message_id

            await db.update_message(
                db_msg_id,
                status="delivered",
                topic_msg_id=sent_topic_msg_id,
            )
            await set_safe_reaction(bot, user_id, items[0].message_id, "👍")

            if assignee_id:
                try:
                    await bot.send_message(
                        chat_id=SUPPORT_GROUP_ID,
                        message_thread_id=topic_id,
                        text=f'🔔 <a href="tg://user?id={assignee_id}">New reply from user</a>',
                    )
                except TelegramBadRequest:
                    pass

        except TelegramAPIError as exc:
            if is_topic_missing_error(exc):
                username = f"@{message.from_user.username}" if message.from_user.username else "—"
                new_topic_id = await recover_deleted_topic(
                    bot=bot,
                    db=db,
                    ticket=active_ticket,
                    user=user,
                    username=username,
                    old_topic_id=topic_id,
                    error_text=str(exc),
                )
                if new_topic_id:
                    if album:
                        sent_msgs = await retry_tg_call(
                            lambda: bot.send_media_group(
                                chat_id=SUPPORT_GROUP_ID,
                                message_thread_id=new_topic_id,
                                media=build_input_media(album),
                                disable_notification=is_assigned,
                            )
                        )
                        sent_topic_msg_id = sent_msgs[0].message_id
                    else:
                        copied = await retry_tg_call(
                            lambda: bot.copy_message(
                                chat_id=SUPPORT_GROUP_ID,
                                from_chat_id=user_id,
                                message_id=message.message_id,
                                message_thread_id=new_topic_id,
                                disable_notification=is_assigned,
                            )
                        )
                        sent_topic_msg_id = copied.message_id

                    await db.update_message(
                        db_msg_id,
                        status="delivered",
                        topic_msg_id=sent_topic_msg_id,
                    )
                    await set_safe_reaction(bot, user_id, items[0].message_id, "👍")

                    if assignee_id:
                        try:
                            await bot.send_message(
                                chat_id=SUPPORT_GROUP_ID,
                                message_thread_id=new_topic_id,
                                text=f'🔔 <a href="tg://user?id={assignee_id}">New reply from user</a>',
                            )
                        except TelegramBadRequest:
                            pass
                else:
                    await message.answer(
                        text=TEXTS[lang]["ticket_resolved_notify"].format(ticket_id=ticket_id)
                    )
                    return
            else:
                await db.add_log(
                    actor_type="system",
                    action="message_delivery_failed",
                    ticket_id=ticket_id,
                    message_id=db_msg_id,
                    target_user_id=user_id,
                    details={"error": str(exc)},
                    level="error",
                )

        await maybe_send_offline_autoreply(message, db, ticket_id, lang)
    else:
        await message.answer(
            text=TEXTS[lang]["no_active_ticket_prompt"],
            reply_markup=get_write_to_pcklub_keyboard(lang),
        )
