import html

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from callbacks import LangCallback
from database import Database
from keyboards import (
    get_language_keyboard,
    get_main_menu_keyboard,
    get_profile_keyboard,
)
from states import RegistrationStates
from texts import TEXTS
from utils import (
    is_valid_name,
    normalize_name,
    send_unregistered_warning,
)

router = Router(name="user_auth")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        text=TEXTS["choose_lang"],
        reply_markup=get_language_keyboard(source="start"),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(text=TEXTS["help_en"])


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, db: Database) -> None:
    current_state = await state.get_state()
    data = await state.get_data()
    user_id = message.from_user.id

    registered = await db.is_registered(user_id)
    user = await db.get_user(user_id) if registered else None
    lang = user["lang"] if user else data.get("lang", "en")

    if current_state is None:
        await message.answer(text=TEXTS[lang]["nothing_to_cancel"])
        return

    await state.clear()
    await message.answer(text=TEXTS[lang]["cancelled"])

    if not registered:
        await send_unregistered_warning(message, state)


@router.callback_query(LangCallback.filter())
async def on_language_selected(
    callback: CallbackQuery,
    callback_data: LangCallback,
    state: FSMContext,
    db: Database,
) -> None:
    lang = callback_data.code
    user_id = callback.from_user.id

    if await db.is_registered(user_id):
        await db.update_user(user_id, actor_type="user", actor_tg_id=user_id, lang=lang)
        await state.clear()
        u = await db.get_user(user_id)

        if callback_data.source == "profile":
            await callback.message.edit_text(
                text=TEXTS[lang]["profile_text"].format(
                    first_name=html.escape(u["first_name"]),
                    last_name=html.escape(u["last_name"]),
                ),
                reply_markup=get_profile_keyboard(lang),
            )
        else:
            await callback.message.edit_text(
                text=TEXTS[lang]["menu_title"].format(
                    first_name=html.escape(u["first_name"]),
                    last_name=html.escape(u["last_name"]),
                ),
                reply_markup=get_main_menu_keyboard(lang),
            )
        await callback.answer()
        return

    await state.set_state(RegistrationStates.waiting_for_first_name)
    await state.update_data(lang=lang)
    await callback.message.edit_text(text=TEXTS[lang]["ask_first_name"])
    await callback.answer()


@router.message(RegistrationStates.waiting_for_first_name, F.text, ~F.text.startswith("/"))
async def process_first_name(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    lang = data.get("lang", "en")

    if not is_valid_name(message.text):
        await message.answer(text=TEXTS[lang]["invalid_name"])
        return

    first_name = normalize_name(message.text)
    await state.update_data(first_name=first_name)
    await state.set_state(RegistrationStates.waiting_for_last_name)

    await message.answer(
        text=TEXTS[lang]["ask_last_name"].format(first_name=html.escape(first_name))
    )


@router.message(RegistrationStates.waiting_for_first_name, ~F.text.startswith("/"))
async def invalid_first_name_type(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    lang = data.get("lang", "en")
    await message.answer(text=TEXTS[lang]["invalid_name"])


@router.message(RegistrationStates.waiting_for_last_name, F.text, ~F.text.startswith("/"))
async def process_last_name(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    lang = data.get("lang", "en")
    first_name = data["first_name"]

    if not is_valid_name(message.text):
        await message.answer(text=TEXTS[lang]["invalid_name"])
        return

    last_name = normalize_name(message.text)
    user_id = message.from_user.id

    await db.register_user(
        tg_id=user_id,
        lang=lang,
        first_name=first_name,
        last_name=last_name,
    )
    await state.clear()

    await message.answer(
        text=TEXTS[lang]["menu_title"].format(
            first_name=html.escape(first_name),
            last_name=html.escape(last_name),
        ),
        reply_markup=get_main_menu_keyboard(lang),
    )


@router.message(RegistrationStates.waiting_for_last_name, ~F.text.startswith("/"))
async def invalid_last_name_type(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    lang = data.get("lang", "en")
    await message.answer(text=TEXTS[lang]["invalid_name"])
