import html

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from callbacks import MenuCallback, ProfileCallback, UserTicketCallback
from database import ACTIVE_TICKET_STATES, Database
from keyboards import (
    get_back_to_links_keyboard,
    get_back_to_profile_keyboard,
    get_guides_keyboard,
    get_language_keyboard,
    get_links_keyboard,
    get_main_menu_keyboard,
    get_profile_keyboard,
    update_ticket_card,
)
from states import ProfileStates
from texts import TEXTS
from utils import (
    is_valid_name,
    normalize_name,
    send_unregistered_warning,
)

router = Router(name="user_menu")


@router.message(Command("menu", "profile"))
async def cmd_menu_or_profile(message: Message, state: FSMContext, db: Database) -> None:
    user_id = message.from_user.id
    if not await db.is_registered(user_id):
        await send_unregistered_warning(message, state)
        return

    await state.clear()
    u = await db.get_user(user_id)
    lang = u["lang"]

    if message.text.startswith("/menu"):
        await message.answer(
            text=TEXTS[lang]["menu_title"].format(
                first_name=html.escape(u["first_name"]),
                last_name=html.escape(u["last_name"]),
            ),
            reply_markup=get_main_menu_keyboard(lang),
        )
    else:
        await message.answer(
            text=TEXTS[lang]["profile_text"].format(
                first_name=html.escape(u["first_name"]),
                last_name=html.escape(u["last_name"]),
            ),
            reply_markup=get_profile_keyboard(lang),
        )


@router.callback_query(
    MenuCallback.filter(
        F.action.in_({"profile", "guides", "links", "email_addresses", "back_menu"})
    )
)
async def on_menu_callback(
    callback: CallbackQuery,
    callback_data: MenuCallback,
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

    u = await db.get_user(user_id)
    lang = u["lang"]
    action = callback_data.action

    if action == "profile":
        await state.clear()
        await callback.message.edit_text(
            text=TEXTS[lang]["profile_text"].format(
                first_name=html.escape(u["first_name"]),
                last_name=html.escape(u["last_name"]),
            ),
            reply_markup=get_profile_keyboard(lang),
        )
    elif action == "guides":
        await callback.message.edit_text(
            text=TEXTS[lang]["guides_text"],
            reply_markup=get_guides_keyboard(lang),
        )
    elif action == "links":
        await callback.message.edit_text(
            text=TEXTS[lang]["links_text"],
            reply_markup=get_links_keyboard(lang),
        )
    elif action == "email_addresses":
        await callback.message.edit_text(
            text=TEXTS[lang]["email_addresses_text"],
            reply_markup=get_back_to_links_keyboard(lang),
        )
    elif action == "back_menu":
        await state.clear()
        await callback.message.edit_text(
            text=TEXTS[lang]["menu_title"].format(
                first_name=html.escape(u["first_name"]),
                last_name=html.escape(u["last_name"]),
            ),
            reply_markup=get_main_menu_keyboard(lang),
        )

    await callback.answer()


@router.callback_query(ProfileCallback.filter())
async def on_profile_callback(
    callback: CallbackQuery,
    callback_data: ProfileCallback,
    state: FSMContext,
    db: Database,
) -> None:
    user_id = callback.from_user.id
    if not await db.is_registered(user_id):
        await callback.answer()
        return

    u = await db.get_user(user_id)
    lang = u["lang"]
    action = callback_data.action

    if action == "language":
        await callback.message.edit_text(
            text=TEXTS["choose_lang"],
            reply_markup=get_language_keyboard(source="profile"),
        )
    elif action == "edit_name":
        await state.set_state(ProfileStates.editing_first_name)
        await callback.message.edit_text(text=TEXTS[lang]["enter_new_first_name"])
    elif action == "last_ticket":
        ticket = await db.get_last_ticket(user_id)

        if not ticket:
            text = TEXTS[lang]["no_tickets_yet"]
            markup = get_back_to_profile_keyboard(lang)
        else:
            state_val = ticket["state"]
            is_open = state_val in ACTIVE_TICKET_STATES
            status_template = (
                TEXTS[lang]["status_open"] if is_open else TEXTS[lang]["status_closed"]
            )
            status_str = status_template.format(state=state_val)

            text = TEXTS[lang]["last_ticket_info"].format(
                ticket_id=ticket["ticket_id"],
                status=status_str,
            )

            if is_open:
                builder = InlineKeyboardBuilder()
                fallback = "❌ Cancel ticket" if lang == "en" else "❌ Zrušiť tiket"
                builder.button(
                    text=TEXTS[lang].get("btn_cancel_ticket", fallback),
                    callback_data=UserTicketCallback(
                        ticket_id=ticket["ticket_id"],
                        action="cancel_ticket",
                    ),
                )
                builder.button(
                    text=TEXTS[lang]["btn_back_profile"],
                    callback_data=ProfileCallback(action="back_profile"),
                )
                builder.adjust(1)
                markup = builder.as_markup()
            else:
                markup = get_back_to_profile_keyboard(lang)

        await callback.message.edit_text(
            text=text,
            reply_markup=markup,
        )
    elif action == "back_profile":
        await state.clear()
        await callback.message.edit_text(
            text=TEXTS[lang]["profile_text"].format(
                first_name=html.escape(u["first_name"]),
                last_name=html.escape(u["last_name"]),
            ),
            reply_markup=get_profile_keyboard(lang),
        )

    await callback.answer()


@router.message(ProfileStates.editing_first_name, F.text, ~F.text.startswith("/"))
async def save_edited_first_name(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    user_id = message.from_user.id
    u = await db.get_user(user_id)
    lang = u["lang"]

    if not is_valid_name(message.text):
        await message.answer(text=TEXTS[lang]["invalid_name"])
        return

    await state.update_data(new_first_name=normalize_name(message.text))
    await state.set_state(ProfileStates.editing_last_name)
    await message.answer(text=TEXTS[lang]["enter_new_last_name"])


@router.message(ProfileStates.editing_last_name, F.text, ~F.text.startswith("/"))
async def save_edited_last_name(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
) -> None:
    user_id = message.from_user.id
    u = await db.get_user(user_id)
    lang = u["lang"]

    if not is_valid_name(message.text):
        await message.answer(text=TEXTS[lang]["invalid_name"])
        return

    data = await state.get_data()
    await db.update_user(
        user_id,
        actor_type="user",
        actor_tg_id=user_id,
        first_name=data["new_first_name"],
        last_name=normalize_name(message.text),
    )
    await state.clear()

    active_ticket = await db.get_active_ticket(user_id)
    if active_ticket:
        username = f"@{message.from_user.username}" if message.from_user.username else "—"
        await update_ticket_card(bot, db, active_ticket["ticket_id"], username=username)

    u = await db.get_user(user_id)
    await message.answer(
        text=f"{TEXTS[lang]['profile_updated']}\n\n"
        + TEXTS[lang]["profile_text"].format(
            first_name=html.escape(u["first_name"]),
            last_name=html.escape(u["last_name"]),
        ),
        reply_markup=get_profile_keyboard(lang),
    )
