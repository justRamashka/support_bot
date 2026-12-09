import html
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder

from callbacks import (
    LangCallback,
    MenuCallback,
    ProfileCallback,
    TicketCardCallback,
    UserTicketCallback,
)
from config import ALERT_GROUP_ID, ALERT_TOPIC_ID, SUPPORT_GROUP_ID
from database import ACTIVE_TICKET_STATES, Database
from texts import TEXTS
from utils import format_agent_name  # додайте до імпортів у keyboards.py

def get_language_keyboard(source: str = "start"):
    builder = InlineKeyboardBuilder()
    builder.button(text="🇬🇧 English", callback_data=LangCallback(code="en", source=source))
    builder.button(text="🇸🇰 Slovenčina", callback_data=LangCallback(code="sk", source=source))
    builder.adjust(2)
    return builder.as_markup()


def get_main_menu_keyboard(lang: str):
    t = TEXTS[lang]
    builder = InlineKeyboardBuilder()
    builder.button(text=t["btn_new_ticket"], callback_data=MenuCallback(action="new_ticket"))
    builder.button(text=t["btn_profile"], callback_data=MenuCallback(action="profile"))
    builder.button(text=t["btn_guides"], callback_data=MenuCallback(action="guides"))
    builder.button(text=t["btn_links"], callback_data=MenuCallback(action="links"))
    builder.adjust(1)
    return builder.as_markup()


def get_profile_keyboard(lang: str):
    t = TEXTS[lang]
    builder = InlineKeyboardBuilder()
    builder.button(text=t["btn_prof_lang"], callback_data=ProfileCallback(action="language"))
    builder.button(text=t["btn_prof_name"], callback_data=ProfileCallback(action="edit_name"))
    builder.button(text=t["btn_prof_last_ticket"], callback_data=ProfileCallback(action="last_ticket"))
    builder.button(text=t["btn_back_menu"], callback_data=MenuCallback(action="back_menu"))
    builder.adjust(1)
    return builder.as_markup()


def get_back_to_menu_keyboard(lang: str):
    builder = InlineKeyboardBuilder()
    builder.button(text=TEXTS[lang]["btn_back_menu"], callback_data=MenuCallback(action="back_menu"))
    return builder.as_markup()


def get_back_to_profile_keyboard(lang: str):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=TEXTS[lang]["btn_back_profile"],
        callback_data=ProfileCallback(action="back_profile"),
    )
    return builder.as_markup()


def get_user_resolve_keyboard(lang: str, ticket_id: int):
    """Кнопка під відповіддю сапорту, щоб користувач міг сам підтвердити вирішення (* -> resolved)."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=TEXTS[lang]["btn_confirm_resolved"],
        callback_data=UserTicketCallback(ticket_id=ticket_id, action="confirm_resolved"),
    )
    return builder.as_markup()


def get_ticket_card_keyboard(ticket_id: int, is_assigned: bool, state: str):
    # Архівований тікет більше не можна відкривати чи перепризначати
    if state == "archived":
        return None

    builder = InlineKeyboardBuilder()
    is_open = state in ACTIVE_TICKET_STATES

    if is_assigned:
        builder.button(
            text="🤝 Give ticket",
            callback_data=TicketCardCallback(ticket_id=ticket_id, action="give"),
        )
    else:
        builder.button(
            text="🙋‍♂️ Take ticket",
            callback_data=TicketCardCallback(ticket_id=ticket_id, action="take"),
        )

    if is_open:
        builder.button(
            text="🔒 Close ticket",
            callback_data=TicketCardCallback(ticket_id=ticket_id, action="close"),
        )
    else:
        builder.button(
            text="🔓 Open ticket",
            callback_data=TicketCardCallback(ticket_id=ticket_id, action="open"),
        )

    builder.adjust(1, 1)
    return builder.as_markup()




async def resolve_agent_label(bot: Bot, assignee_id: int | None) -> str | None:
    if not assignee_id:
        return None
    try:
        member = await bot.get_chat_member(SUPPORT_GROUP_ID, assignee_id)
        return format_agent_name(member.user)
    except TelegramBadRequest:
        return f"Agent {assignee_id}"


def render_ticket_card_text(
    ticket: dict[str, Any],
    user: dict[str, Any] | None,
    username: str = "—",
    agent_label: str | None = None,
) -> str:
    first_name = (user or {}).get("first_name") or ""
    last_name = (user or {}).get("last_name") or ""
    full_name = f"{first_name} {last_name}".strip() or "Unknown"
    lang = ((user or {}).get("lang") or "en").upper()
    is_unreachable = (user or {}).get("unreachable_at") is not None

    state = ticket["state"]
    if state in ACTIVE_TICKET_STATES:
        status_label = f"🟢 {state.upper()}"
    elif state == "resolved":
        status_label = "🔴 RESOLVED"
    else:
        status_label = "📦 ARCHIVED"

    assignee_id = ticket.get("support_assignee_nickname")
    if assignee_id:
        display_name = html.escape(agent_label or f"Agent {assignee_id}")
        assigned_label = f'<a href="tg://user?id={assignee_id}">{display_name}</a>'
    else:
        assigned_label = "<i>Unassigned</i>"

    reachability_line = (
        "\n• <b>Reachability:</b> ⚠️ <b>Unreachable (blocked bot)</b>"
        if is_unreachable
        else ""
    )

    return (
        f"🎫 <b>Support Ticket #{ticket['ticket_id']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>State:</b> {status_label}\n"
        f"• <b>Assigned:</b> {assigned_label}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>User:</b> {html.escape(full_name)}\n"
        f"• <b>ID:</b> <code>{ticket['user_id']}</code> ({html.escape(username)})\n"
        f"• <b>Language:</b> {lang}"
        f"{reachability_line}"
    )


async def update_ticket_card(
    bot: Bot,
    db: Database,
    ticket_id: int,
    username: str = "—",
) -> None:
    ticket = await db.get_ticket(ticket_id)
    if not ticket or not ticket.get("card_message_id"):
        return

    user = await db.get_user(ticket["user_id"])
    assignee_id = ticket.get("support_assignee_nickname")
    agent_label = await resolve_agent_label(bot, assignee_id)

    try:
        await bot.edit_message_text(
            chat_id=SUPPORT_GROUP_ID,
            message_id=ticket["card_message_id"],
            text=render_ticket_card_text(
                ticket,
                user,
                username=username,
                agent_label=agent_label,
            ),
            reply_markup=get_ticket_card_keyboard(
                ticket_id=ticket_id,
                is_assigned=assignee_id is not None,
                state=ticket["state"],
            ),
        )
    except TelegramBadRequest:
        pass



def get_user_reopen_keyboard(lang: str, ticket_id: int):
    """Кнопка Reopen під повідомленням 'Ticket #123 resolved'."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=TEXTS[lang]["btn_reopen_ticket"],
        callback_data=UserTicketCallback(ticket_id=ticket_id, action="reopen"),
    )
    return builder.as_markup()


def get_guides_keyboard(lang: str):
    is_sk = lang == "sk"
    builder = InlineKeyboardBuilder()
    builder.button(
        text="⚙️ Ako sa zaregistrovať na userpanel.pcklub.sk ⚙️" if is_sk else "⚙️ How to register at userpanel.pcklub.sk ⚙️",
        url="https://j13.sk/pc-klub-sk/faq-pc-sk/registracia-na-userpanel/" if is_sk else "https://j13.sk/language/en/pc-klub-3/registration-on-userpanel/",
    )
    builder.button(
        text="💻 Ako zistiť MAC adresu počítača 💻" if is_sk else "💻 How to find out the MAC address of a computer 💻",
        url="https://j13.sk/pc-klub-sk/faq-pc-sk/ako-najst-mac-adresu/" if is_sk else "https://j13.sk/language/en/pc-klub-3/how-to-find-a-mac-address/",
    )
    builder.button(
        text="📲 Ako zistiť MAC adresu telefónu 📲" if is_sk else "📲 How to find the MAC address of a phone 📲",
        url="https://j13.sk/ako-najst-mac-adresu-v-telefone/" if is_sk else "https://j13.sk/language/en/mac-address-phone/",
    )
    builder.button(
        text="📶 Ako pripojiť WiFi na telefóne 📶" if is_sk else "📶 How to connect WiFi on the phone 📶",
        url="https://j13.sk/pc-klub-sk/faq-pc-sk/pripojenie-wi-fi-k-telefonu/" if is_sk else "https://j13.sk/language/en/pc-klub-3/connecting-wi-fi-to-your-phone/",
    )
    builder.button(
        text="📄 Ako platiť za OZ 📄" if is_sk else "📄 How to pay for OZ 📄",
        url="https://j13.sk/platba/" if is_sk else "https://j13.sk/language/en/payment/",
    )
    builder.button(
        text=TEXTS[lang]["btn_back_menu"],
        callback_data=MenuCallback(action="back_menu"),
    )
    builder.adjust(1)
    return builder.as_markup()


def get_links_keyboard(lang: str):
    is_sk = lang == "sk"
    builder = InlineKeyboardBuilder()
    builder.button(
        text="📜 Prevádzkový poriadok siete ❗️" if is_sk else "📜 Operating rules of network ❗️",
        url="https://j13.sk/pc-klub-sk/poriadok-siete-sk/" if is_sk else "https://j13.sk/language/en/pc-klub-3/operating-rules-of-the-network/",
    )
    builder.button(
        text="🎥 Prihláste sa na film 🎬" if is_sk else "🎥 Sign up for the film 🎬",
        url="https://rezervacie.j13.sk/frontend/",
    )
    builder.button(
        text="🎮 Rezervačný systém pre relax/fitnes 💪" if is_sk else "🎮 Reservation system for relax or gym rooms 💪",
        url="https://rezervacie.j13.sk/frontend/",
    )
    builder.button(
        text="✉️ Emailové adresy" if is_sk else "✉️ Email Addresses",
        callback_data=MenuCallback(action="email_addresses"),
    )
    builder.button(
        text="🤖 Chat-bot polície Jedlíkova 13 🤖" if is_sk else "🤖 Student Police Chatbot 🤖",
        url="https://t.me/SPolicia_J13_Bot",
    )
    builder.button(
        text="🏠 Chat-bot študentskej rady 🏠" if is_sk else "🏠 Student Council Chatbot 🏠",
        url="https://t.me/SR_J13_bot",
    )
    builder.button(
        text="🖨 Print-bot 🖨",
        url="https://t.me/Print_J13_PCklub_bot",
    )
    builder.button(
        text="📰 Oznamy J13 📰" if is_sk else "📰 News J13 📰",
        url="https://t.me/oznamy_j13",
    )
    builder.button(
        text=TEXTS[lang]["btn_back_menu"],
        callback_data=MenuCallback(action="back_menu"),
    )
    builder.adjust(1)
    return builder.as_markup()

def get_back_to_links_keyboard(lang: str):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=TEXTS[lang]["btn_back_links"],
        callback_data=MenuCallback(action="links"),
    )
    return builder.as_markup()


def get_write_to_pcklub_keyboard(lang: str):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=TEXTS[lang]["btn_new_ticket"],
        callback_data=MenuCallback(action="new_ticket"),
    )
    return builder.as_markup()


def build_topic_url(topic_id: int) -> str:
    clean_group_id = str(SUPPORT_GROUP_ID).replace("-100", "", 1)
    return f"https://t.me/c/{clean_group_id}/{topic_id}"


async def sync_ticket_alert(bot: Bot, db: Database, ticket_id: int) -> None:
    if not ALERT_GROUP_ID or not ALERT_TOPIC_ID:
        return

    ticket = await db.get_ticket(ticket_id)
    if not ticket or not ticket.get("topic_id"):
        return

    user = await db.get_user(ticket["user_id"])
    user_name = (
        f"{user['first_name']} {user['last_name']}"
        if user
        else f"User {ticket['user_id']}"
    )

    state = ticket["state"]
    assignee_id = ticket.get("support_assignee_nickname")

    agent_label = "Unassigned"
    if assignee_id:
        try:
            member = await bot.get_chat_member(SUPPORT_GROUP_ID, assignee_id)
            u = member.user
            agent_label = f"@{u.username}" if u.username else u.full_name
        except TelegramBadRequest:
            agent_label = f"ID {assignee_id}"

    status_map = {
        "new": "🆕 <b>New ticket</b> (waiting for agent)",
        "open": f"🟢 <b>In progress</b> — taken by <b>{html.escape(agent_label)}</b>",
        "waiting_for_user": f"💬 <b>Waiting for user</b> — agent: <b>{html.escape(agent_label)}</b>",
        "resolved": f"🔴 <b>Resolved</b> (agent: {html.escape(agent_label)})",
        "archived": "📦 <b>Archived</b>",
    }

    text = (
        f"🎫 <b>Ticket #{ticket_id}</b> — {html.escape(user_name)}\n"
        f"Status: {status_map.get(state, state)}"
    )

    builder = InlineKeyboardBuilder()
    if state != "archived":
        builder.button(
            text=f"➡️ Open ticket #{ticket_id}",
            url=build_topic_url(ticket["topic_id"]),
        )
    markup = builder.as_markup() if state != "archived" else None

    alert_msg_id = ticket.get("alert_message_id")
    if alert_msg_id:
        try:
            await bot.edit_message_text(
                chat_id=ALERT_GROUP_ID,
                message_id=alert_msg_id,
                text=text,
                reply_markup=markup,
            )
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return

    try:
        sent = await bot.send_message(
            chat_id=ALERT_GROUP_ID,
            message_thread_id=ALERT_TOPIC_ID,
            text=text,
            reply_markup=markup,
            disable_notification=(state != "new"),
        )
        await db.set_alert_message(ticket_id, sent.message_id)
    except TelegramBadRequest:
        pass
