import asyncio
from html import escape
from random import choice
from time import time
from weakref import WeakValueDictionary

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

from src.config import logger
from src.db import db, games, group_data
from src.keyboards import game_kb as kb
from src.texts import icons, messages as copy
from src.utilities.notification import notify_user
from src.utilities.presentation import Cover, basic_html, cover_photo, edit_with_cover, remember_cover, room_cover


_room_locks = WeakValueDictionary()
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def room_lock(key):
    lock = _room_locks.get(key)
    if lock is None:
        lock = _room_locks[key] = asyncio.Lock()
    return lock


def room_url(username, purpose, code):
    return f"https://t.me/{username}?start={purpose}_{code}"


async def create_group_link(bot, room):
    username = (await bot.me()).username
    token = group_data.new_link(room.key)
    return f"https://t.me/{username}?startgroup=group_{token}", f"/santa_link@{username} {token}", token


def link_button(label, icon, url):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"{icon} {label}", url=url, style="success")
    ]])


def display_name(person):
    return escape(" ".join(person.name.replace("@", "＠").split()))


async def send_group(bot, group, html, markup=None, *, quiet=True):
    return await bot.send_message(
        group.chat_id, basic_html(html), parse_mode="HTML", reply_markup=markup,
        message_thread_id=group.thread_id, disable_notification=quiet, link_preview_options=NO_PREVIEW,
    )


def invitation(room, username):
    people = games.members(room)
    message = None
    if room.drawn:
        message = "Участники могут узнать, кому дарят подарок, в личном чате с ботом."
        markup = link_button("Открыть конверт", icons.LETTER, room_url(username, "envelope", room.code))
    elif room.registration_closed:
        markup = None
    else:
        message = "Присоединяйтесь к игре и добавляйте пожелания к подарку."
        markup = link_button("Вступить в игру", icons.GIFT, room_url(username, "join", room.code))
    status = f"{copy.room_status(room)} · {copy.participant_count(len(people))}"
    if room.deadline is not None and not room.drawn:
        status += f"\n{copy.registration_until(room)}"
    card = (
        copy.heading(f"Тайный Санта · {room.title}", icon="")
        + copy.paragraph(status)
        + copy.paragraph(copy.event_details(room))
    )
    if message:
        card += f"<footer>{message}</footer>"
    return card, markup


async def edit_card(bot, room, group, username):
    html, markup = invitation(room, username)
    try:
        await edit_with_cover(
            bot, group.chat_id, group.card_id, html, markup, cover=room_cover(room, open_cover=Cover.INVITE),
        )
    except TelegramBadRequest as exc:
        error = exc.message.lower()
        if "message is not modified" in error:
            return True
        if "message to edit not found" in error or "message can't be edited" in error:
            with db.db:
                group_data.set_card(room.key, None)
            return False
        raise
    return True


async def publish_card(bot, room, group):
    username = (await bot.me()).username
    if group.card_id is not None and await edit_card(bot, room, group, username):
        return
    html, markup = invitation(room, username)
    cover = room_cover(room, open_cover=Cover.INVITE)
    photo = cover_photo(bot.id, cover)
    if photo is None:
        message = await send_group(bot, group, html, markup, quiet=False)
    else:
        message = await bot.send_photo(
            group.chat_id, photo, caption=basic_html(html), parse_mode="HTML", reply_markup=markup,
            message_thread_id=group.thread_id, disable_notification=False,
        )
        remember_cover(bot.id, cover, message)
    with db.db:
        group_data.set_card(room.key, message.message_id)
        current = games.get_room(room.key)
        if current:
            group_data.sync_schedule(current, exchange=False)
            # Joins or a draw may have happened while Telegram was sending.
            group_data.refresh_card(room.key)


async def remove_card_button(bot, group):
    if group is not None and group.card_id is not None:
        try:
            await bot.edit_message_reply_markup(chat_id=group.chat_id, message_id=group.card_id, reply_markup=None)
        except TelegramAPIError:
            pass


async def deliver_job(bot, job, room, group):
    if job.kind == "publish":
        await publish_card(bot, room, group)
        return
    if job.kind.startswith("join:"):
        person = games.member(room, int(job.kind.removeprefix("join:")))
        if person is not None:
            html = choice(copy.JOIN_ANNOUNCEMENTS).format(name=display_name(person), room=escape(room.title))
            await send_group(bot, group, html)
        return

    username = (await bot.me()).username
    if job.kind in {"card", "close_card"}:
        if group.card_id is not None:
            await edit_card(bot, room, group, username)
        return
    title = escape(room.title)
    markup = None
    if job.kind == "registration":
        if room.registration_closed or group.card_id is None:
            return
        html = copy.notice(
            "Запись скоро закроется",
            f"В комнате <b>{title}</b> ещё можно стать Тайным Сантой.\n"
            f"Запись до · <b>{copy.deadline(room)}</b>.", icons.HOURGLASS,
        )
        markup = link_button("Вступить в игру", icons.GIFT, room_url(username, "join", room.code))
    elif job.kind == "draw":
        if not room.drawn:
            return
        html = copy.notice(
            "Жеребьёвка прошла",
            f"<b>{title}</b> · участников <b>{len(games.members(room))}</b>.\n"
            "Конверты готовы. Имя получателя ждёт вас в личном чате с ботом.", icons.LETTER,
        )
        markup = link_button("Открыть конверт", icons.LETTER, room_url(username, "envelope", room.code))
    elif job.kind == "exchange":
        if not room.drawn or not copy.has_setting(room.date):
            return
        html = copy.notice(
            "Завтра обмен подарками",
            f"<b>{title}</b>\n"
            f"Дата · <b>{escape(copy.date(room.date))}</b>\n"
            f"Формат · <b>{escape(copy.exchange(room.exchange))}</b>", icons.GIFT,
        )
        markup = link_button("Открыть конверт", icons.LETTER, room_url(username, "envelope", room.code))
    else:
        return
    await send_group(bot, group, html, markup)


async def process_jobs(bot, now=None):
    now = int(time()) if now is None else now
    for job in group_data.due_jobs(now):
        async with room_lock(job.room_key):
            if not group_data.is_current(job):
                continue
            room = games.get_room(job.room_key)
            group = group_data.get_group(job.room_key)
            if not room or not group or (job.expires is not None and now >= job.expires):
                group_data.finish(job, failed=True)
                continue
            try:
                await deliver_job(bot, job, room, group)
            except TelegramRetryAfter as exc:
                group_data.finish(job, now + exc.retry_after)
            except (TelegramNetworkError, TelegramServerError):
                group_data.finish(job, now + 60)
            except TelegramAPIError as exc:
                logger.warning("Групповое объявление %s не доставлено (%s)", job.kind, type(exc).__name__)
                group_data.finish(job, failed=True)
                if job.kind == "publish":
                    text = copy.notice(
                        "Карточка не отправилась",
                        "Проверьте, может ли бот писать в группе, и повторите публикацию в настройках группы.",
                    )
                    markup = kb.keyboard((kb.button("Группа и снежки", "group", room.code),))
                    await notify_user(bot, room.owner, text, markup)
            else:
                group_data.finish(job)


async def run(bot):
    while True:
        try:
            await process_jobs(bot)
        except Exception:
            logger.exception("Ошибка в очереди групповых объявлений")
        await asyncio.sleep(3)
