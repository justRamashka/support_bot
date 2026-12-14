from datetime import datetime, time, timedelta, timezone
from typing import Any

from config import SUPPORT_WORK_END_TIME, SUPPORT_WORK_START_TIME

from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from texts import TEXTS
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, ReactionTypeEmoji
from typing import TypeVar
from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import (
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
    TelegramObject,
)

ALLOWED_NAME_CHARS = {" ", "-", "'", "’", "ʼ"}


def is_valid_name(raw_text: str) -> bool:
    cleaned = raw_text.strip()
    if not (2 <= len(cleaned) <= 50):
        return False
    if cleaned[0] in ALLOWED_NAME_CHARS or cleaned[-1] in ALLOWED_NAME_CHARS:
        return False
    if not any(ch.isalpha() for ch in cleaned):
        return False
    return all(ch.isalpha() or ch in ALLOWED_NAME_CHARS for ch in cleaned)


def normalize_name(raw_text: str) -> str:
    return " ".join(raw_text.strip().split())


def parse_ban_duration(raw_duration: str) -> tuple[bool, datetime | None, str]:
    val = raw_duration.strip().lower()
    now = datetime.now(timezone.utc)
    if val == "1h":
        return True, now + timedelta(hours=1), "1h"
    if val == "7d":
        return True, now + timedelta(days=7), "7d"
    if val == "perm":
        return True, None, "permanent"
    return False, None, ""


def format_ban_until(ban_until: datetime | None) -> str:
    if ban_until is None or ban_until.year >= 9999:
        return "permanent"
    return ban_until.strftime("%Y-%m-%d %H:%M UTC")


async def send_unregistered_warning(message: Message, state: FSMContext) -> None:
    from keyboards import get_language_keyboard

    data = await state.get_data()
    lang = data.get("lang")
    if lang in ("en", "sk"):
        await message.answer(TEXTS[lang]["invalid_name"])
    else:
        await message.answer(
            f"⚠️ Please choose your language first / Najprv si vyberte jazyk.\n\n"
            f"{TEXTS['choose_lang']}",
            reply_markup=get_language_keyboard(source="start"),
        )


def format_agent_name(user) -> str:
    if user.username:
        return f"@{user.username}"
    full = f"{user.first_name or ''} {user.last_name or ''}".strip()
    return full or str(user.id)



T = TypeVar("T")


async def retry_tg_call(
    coro_factory: Callable[[], Awaitable[T]],
    attempts: int = 4,
    base_delay: float = 0.8,
) -> T:
    """Виконує запит до Telegram API з повторами при затримках мережі або FloodWait."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            return await coro_factory()
        except TelegramRetryAfter as exc:
            last_exc = exc
            await asyncio.sleep(exc.retry_after + 0.5)
        except TelegramNetworkError as exc:
            last_exc = exc
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(base_delay * (attempt + 1))
    assert last_exc is not None
    raise last_exc



def is_non_working_hours(now: datetime) -> bool:
    start = SUPPORT_WORK_START_TIME % 24
    end = SUPPORT_WORK_END_TIME % 24
    if start == end:
        return False  # Режим 24/7
    t = now.time()
    if start < end:
        return t >= time(end, 0) or t < time(start, 0)
    return time(end, 0) <= t < time(start, 0)


def should_send_autoreply(ticket: dict[str, Any], now: datetime) -> bool:
    if not is_non_working_hours(now):
        return False

    start = SUPPORT_WORK_START_TIME % 24
    end = SUPPORT_WORK_END_TIME % 24
    if start < end and now.time() < time(start, 0):
        period_date = (now - timedelta(days=1)).date()
    else:
        period_date = now.date()

    period_start = datetime.combine(period_date, time(end, 0), tzinfo=now.tzinfo)

    last_autoreply: datetime | None = ticket.get("last_autoreply_at")
    if last_autoreply is None:
        return True

    if last_autoreply.tzinfo is None:
        last_autoreply = last_autoreply.replace(tzinfo=timezone.utc)
    if now.tzinfo is not None:
        last_autoreply = last_autoreply.astimezone(now.tzinfo)

    return last_autoreply < period_start


def extract_message_payload(
    message: Message,
) -> tuple[str, str | None, dict[str, Any] | None]:
    """
    Повертає (content_type, text_or_caption, attachment_dict | None)
    відповідно до ENUM таблиці `messages` та полів таблиці `attachments`.
    """
    text = message.text if message.text is not None else message.caption

    if message.text is not None:
        return "text", text, None

    if message.photo:
        photo = message.photo[-1]
        return "photo", text, {
            "file_id": photo.file_id,
            "file_unique_id": photo.file_unique_id,
            "file_name": None,
            "mime_type": "image/jpeg",
            "file_size": photo.file_size,
        }

    if message.document:
        doc = message.document
        return "document", text, {
            "file_id": doc.file_id,
            "file_unique_id": doc.file_unique_id,
            "file_name": doc.file_name,
            "mime_type": doc.mime_type,
            "file_size": doc.file_size,
        }

    if message.voice:
        voice = message.voice
        return "voice", text, {
            "file_id": voice.file_id,
            "file_unique_id": voice.file_unique_id,
            "file_name": None,
            "mime_type": voice.mime_type,
            "file_size": voice.file_size,
        }

    if message.video:
        video = message.video
        return "video", text, {
            "file_id": video.file_id,
            "file_unique_id": video.file_unique_id,
            "file_name": video.file_name,
            "mime_type": video.mime_type,
            "file_size": video.file_size,
        }

    if message.video_note:
        vn = message.video_note
        return "video_note", text, {
            "file_id": vn.file_id,
            "file_unique_id": vn.file_unique_id,
            "file_name": None,
            "mime_type": "video/mp4",
            "file_size": vn.file_size,
        }

    if message.audio:
        audio = message.audio
        return "audio", text, {
            "file_id": audio.file_id,
            "file_unique_id": audio.file_unique_id,
            "file_name": audio.file_name,
            "mime_type": audio.mime_type,
            "file_size": audio.file_size,
        }

    if message.sticker:
        st = message.sticker
        return "sticker", text, {
            "file_id": st.file_id,
            "file_unique_id": st.file_unique_id,
            "file_name": None,
            "mime_type": None,
            "file_size": st.file_size,
        }

    if message.animation:
        anim = message.animation
        return "animation", text, {
            "file_id": anim.file_id,
            "file_unique_id": anim.file_unique_id,
            "file_name": anim.file_name,
            "mime_type": anim.mime_type,
            "file_size": anim.file_size,
        }

    if message.location:
        return "location", text, None
    if message.venue:
        return "venue", text, None
    if message.contact:
        return "contact", text, None

    return "other", text, None

async def set_safe_reaction(
    bot: Bot,
    chat_id: int,
    message_id: int | None,
    emoji: str,
) -> None:
    """Ставить реакцію на повідомлення користувача (👍 або 👀), ігноруючи помилки API."""
    if not message_id:
        return
    try:
        await bot.set_message_reaction(
            chat_id=chat_id,
            message_id=message_id,
            reaction=[ReactionTypeEmoji(emoji=emoji)],
        )
    except TelegramBadRequest:
        pass






class AlbumMiddleware(BaseMiddleware):
    def __init__(self, latency: float = 0.5) -> None:
        self.latency = latency
        self.album_data: dict[str, list[Message]] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, Message) or not event.media_group_id:
            return await handler(event, data)

        group_id = event.media_group_id
        if group_id in self.album_data:
            self.album_data[group_id].append(event)
            return None

        self.album_data[group_id] = [event]
        await asyncio.sleep(self.latency)

        album = sorted(self.album_data.pop(group_id, []), key=lambda m: m.message_id)
        data["album"] = album
        return await handler(event, data)

InputMediaItem = InputMediaPhoto | InputMediaVideo | InputMediaDocument | InputMediaAudio 

def build_input_media(album: list[Message]) -> list[InputMediaItem]:
    media_group: list[InputMediaItem] = []
    captioned_msgs = [m for m in album if m.caption]
    single_caption_msg = captioned_msgs[0] if len(captioned_msgs) == 1 else None
    is_document_album = bool(album and album[0].document)

    for idx, msg in enumerate(album):
        if single_caption_msg is not None:
            target_idx = (len(album) - 1) if is_document_album else 0
            if idx == target_idx:
                caption = single_caption_msg.caption
                caption_entities = single_caption_msg.caption_entities
            else:
                caption = None
                caption_entities = None
        else:
            caption = msg.caption
            caption_entities = msg.caption_entities

        kwargs = {
            "caption": caption,
            "caption_entities": caption_entities,
            "parse_mode": None,
        }
        if msg.photo:
            media_group.append(InputMediaPhoto(media=msg.photo[-1].file_id, **kwargs))
        elif msg.video:
            media_group.append(InputMediaVideo(media=msg.video.file_id, **kwargs))
        elif msg.document:
            media_group.append(InputMediaDocument(media=msg.document.file_id, **kwargs))
        elif msg.audio:
            media_group.append(InputMediaAudio(media=msg.audio.file_id, **kwargs))
    return media_group
