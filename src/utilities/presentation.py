import re
from enum import StrEnum
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.types import (
    FSInputFile,
    InputMediaDocument,
    InputMediaPhoto,
    InputRichMessage,
    InputRichMessageMedia,
    LinkPreviewOptions,
    Message,
    RichBlockPhoto,
)

from src.config import logger


class Cover(StrEnum):
    MENU = "menu"
    GAMES = "games"
    SETUP = "setup"
    ROOM = "room"
    MEMBERS = "members"
    INVITE = "invite"
    WISHES = "wishes"
    SETTINGS = "settings"
    CLOSED = "closed"
    DRAW = "draw"
    REVEAL = "reveal"
    HELP = "help"


ASSETS = Path(__file__).resolve().parents[2] / "assets"
_cover_ids: dict[tuple[int, Cover], str] = {}


def room_cover(room, *, open_cover=Cover.ROOM):
    if room.drawn:
        return Cover.DRAW
    if room.registration_closed:
        return Cover.CLOSED
    return open_cover


def cover_file_id(bot_id, cover):
    return _cover_ids.get((bot_id, cover))


def cover_photo(bot_id, cover):
    if cover is None:
        return None
    cached = cover_file_id(bot_id, cover)
    if cached:
        return cached
    path = ASSETS / f"{cover.value}-cover.jpg"
    return FSInputFile(path) if path.is_file() else None


def remember_cover(bot_id, cover, message):
    if cover is None or not isinstance(message, Message):
        return
    photos = message.photo
    if not photos and message.rich_message:
        photos = next((block.photo for block in message.rich_message.blocks if isinstance(block, RichBlockPhoto)), None)
    if photos:
        _cover_ids[bot_id, cover] = max(photos, key=lambda photo: photo.width * photo.height).file_id


def content(html, *, photo=None, document=None):
    media = []
    if photo:
        media.append(InputRichMessageMedia(id="photo", media=InputMediaPhoto(media=photo)))
        html = '<img src="tg://photo?id=photo"/>' + html
    if document:
        media.append(InputRichMessageMedia(id="document", media=InputMediaDocument(media=document)))
        html += '<tg-document src="tg://document?id=document"></tg-document>'
    return InputRichMessage(html=html, media=media or None)


def _table_as_text(match):
    rows = re.findall(r"<tr>(.*?)</tr>", match.group(1), re.DOTALL)
    lines = [" · ".join(re.findall(r"<t[dh]>(.*?)</t[dh]>", row, re.DOTALL)) for row in rows]
    return "\n".join(lines) + "\n\n"


def basic_html(html):
    """Keep the text and supported entities when the rich message endpoint declines it."""
    html = re.sub(r"<table\b[^>]*>(.*?)</table>", _table_as_text, html, flags=re.DOTALL)
    html = re.sub(r"<h[1-6]>", "<b>", html)
    html = re.sub(r"</h[1-6]>", "</b>\n\n", html)
    html = re.sub(r"<br\s*/?>", "\n", html)
    html = re.sub(r"<hr\s*/?>", "\n", html)
    html = html.replace("<li>", "• ").replace("</li>", "\n")
    html = re.sub(r"</(?:p|ul|ol)>", "\n\n", html)
    html = re.sub(r"<(?:p|ul|ol)>", "", html)
    html = html.replace("</blockquote>", "</blockquote>\n\n")
    html = html.replace("<footer>", "<i>").replace("</footer>", "</i>\n\n")
    return re.sub(r"\n{3,}", "\n\n", html).strip()


async def edit_with_cover(bot, chat_id, message_id, html, markup, *, cover):
    photo = cover_photo(bot.id, cover)
    if photo is None:
        return await bot.edit_message_text(
            chat_id=chat_id, message_id=message_id, text=basic_html(html), parse_mode="HTML",
            reply_markup=markup, link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    result = await bot.edit_message_media(
        chat_id=chat_id, message_id=message_id,
        media=InputMediaPhoto(media=photo, caption=basic_html(html), parse_mode="HTML"), reply_markup=markup,
    )
    remember_cover(bot.id, cover, result)
    return result


async def send(
    bot, chat_id, html, markup=None, *, cover=None, photo=None, document=None, message_thread_id=None, message_effect_id=None,
):
    cover = cover if not photo and not document else None
    photo = photo or cover_photo(bot.id, cover)
    rich = content(html, photo=photo, document=document)
    context = {"message_thread_id": message_thread_id, "message_effect_id": message_effect_id}
    try:
        result = await bot.send_rich_message(chat_id, rich, reply_markup=markup, **context)
        remember_cover(bot.id, cover, result)
        return result
    except (TelegramBadRequest, TelegramNotFound) as error:
        logger.info("Rich message unavailable (%s); sending compatible message", type(error).__name__)

    text = basic_html(html)
    if photo or document:
        send_media = bot.send_photo if photo else bot.send_document
        media = photo if photo else document
        if len(text.encode("utf-16-le")) // 2 <= 1024:
            result = await send_media(chat_id, media, caption=text, reply_markup=markup, **context)
            remember_cover(bot.id, cover, result)
            return result
        result = await send_media(chat_id, media, **context)
        remember_cover(bot.id, cover, result)
    return await bot.send_message(chat_id, text, reply_markup=markup, **context)


async def render(message, html, markup=None, *, edit=False, cover=None, photo=None, document=None):
    if (edit and message.from_user and message.from_user.id == message.bot.id
            and (message.rich_message is not None or message.text is not None)):
        cover = cover if not photo and not document else None
        image = photo or cover_photo(message.bot.id, cover)
        try:
            result = await message.edit_text(
                rich_message=content(html, photo=image, document=document),
                parse_mode=None,
                reply_markup=markup,
            )
            remember_cover(message.bot.id, cover, result)
            return result
        except (TelegramBadRequest, TelegramNotFound) as error:
            if "message is not modified" in error.message.lower():
                return None

    return await send(
        message.bot, message.chat.id, html, markup,
        cover=cover, photo=photo, document=document,
        message_thread_id=message.message_thread_id if message.is_topic_message else None,
    )
