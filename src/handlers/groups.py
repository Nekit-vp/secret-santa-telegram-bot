import re
from html import escape
from random import choice, random
from time import time

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramNotFound, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from src.db import db, games, group_data
from src.keyboards import game_kb as kb
from src.keyboards.game_kb import GameAction
from src.texts import icons, messages as copy
from src.utilities import group_announcements as announce
from src.utilities.presentation import Cover, edit_with_cover, render, send


router = Router(name=__name__)
router.message.filter(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

SETTINGS_ACTIONS = {
    "group", "group_link", "group_publish", "group_pin", "group_unbind",
    "group_unbind_check", "snow_toggle",
}


async def settings_screen(message, room, *, edit=False, feedback=None):
    group = group_data.get_group(room.key)
    if group:
        body = f"Чат · <b>{escape(group.title)}</b>"
        publish = "Опубликовать итог жеребьёвки" if room.drawn else (
            "Обновить карточку" if group.card_id is not None else "Опубликовать приглашение"
        )
        rows = [
            (kb.button(publish, "group_publish", room.code, primary=True),)
            if room.drawn or not room.registration_closed else (),
            (kb.button("Закрепить карточку", "group_pin", room.code),) if group.card_id is not None else (),
            (kb.button("Сменить группу", "group_link", room.code), kb.button("Отвязать", "group_unbind_check", room.code)),
        ]
    else:
        body = "Привяжите чат, чтобы отправлять туда приглашение и объявления комнаты."
        rows = [(kb.button("Привязать группу", "group_link", room.code, primary=True),)]
    body += "\nСнежки · <b>" + ("Включены" if room.snowballs else "Выключены") + "</b>"
    rows.append((kb.button(
        "Выключить снежки" if room.snowballs else "Включить снежки",
        "snow_toggle", room.code, "off" if room.snowballs else "on",
    ),))
    rows.append((
        kb.button("К игре", "room", room.code, icon=icons.BACK),
        kb.button("К настройкам", "settings", room.code, icon=icons.BACK),
    ))
    text = copy.notice("Группа и снежки", f"<b>{escape(room.title)}</b>\n{body}", icons.CHAT)
    if feedback:
        text += copy.paragraph(feedback)
    await render(message, text, kb.keyboard(*rows), edit=edit, cover=Cover.SETTINGS)


async def link_screen(message, room):
    link, command, _ = await announce.create_group_link(message.bot, room)
    picker, copy_command = kb.group_link_buttons(link, command)
    markup = kb.keyboard(
        (picker,),
        (copy_command,),
        (
            kb.button("К игре", "room", room.code, icon=icons.BACK),
            kb.button("К группе и снежкам", "group", room.code, icon=icons.BACK),
        ),
    )
    text = copy.notice(
        "Привязать группу",
        "Выберите чат, в котором вы администратор. Если бот уже в группе, можно скопировать и отправить туда команду. "
        "В группе с темами отправьте её в нужную тему. Ссылка действует 15 минут.", icons.CHAT,
    )
    await render(message, text, markup, edit=True, cover=Cover.SETTINGS)


async def finish_setup_message(bot, owner_id, setup_message_id, room, group):
    text = copy.room_setup_complete(room, group)
    markup = kb.keyboard((kb.button("Открыть комнату", "room", room.code, primary=True),))
    try:
        await edit_with_cover(bot, owner_id, setup_message_id, text, markup, cover=Cover.ROOM)
    except (TelegramBadRequest, TelegramNotFound) as error:
        if "message is not modified" not in error.message.lower():
            await send(bot, owner_id, text, markup, cover=Cover.ROOM)


@router.message(Command("start", "santa_link"))
async def bind_group(message: Message, command: CommandObject):
    raw = command.args or ""
    token = raw.removeprefix("group_") if command.command == "start" and raw.startswith("group_") else (
        raw if command.command == "santa_link" else ""
    )
    if not re.fullmatch(r"[A-Za-z0-9_-]{24}", token):
        return
    key = group_data.link_room(token)
    if key is None:
        return
    room = games.get_room(key)
    user = message.from_user
    if room is None or user is None or message.sender_chat is not None or room.owner != user.id:
        return
    bot = message.bot
    try:
        admins = await bot.get_chat_administrators(message.chat.id)
        if not any(item.user.id == user.id for item in admins):
            message_text = "Для привязки нужно быть администратором выбранной группы."
        else:
            membership = await bot.get_chat_member(message.chat.id, bot.id)
            chat = await bot.get_chat(message.chat.id)
            can_post = membership.status in {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR} or (
                membership.status == ChatMemberStatus.MEMBER
                and (chat.permissions is None or chat.permissions.can_send_messages is True)
            ) or (
                membership.status == ChatMemberStatus.RESTRICTED
                and membership.is_member and membership.can_send_messages
            )
            message_text = None if can_post else "Разрешите боту отправлять сообщения в этой группе."
    except TelegramAPIError:
        message_text = "Проверьте, что бот добавлен в группу и может отправлять сообщения."
    if message_text:
        await bot.send_message(user.id, f"{icons.NOTICE} {message_text}")
        return
    thread = message.message_thread_id if message.is_topic_message else None
    async with announce.room_lock(key):
        room = games.get_room(key)
        if room is None or room.owner != user.id:
            return
        previous = group_data.get_group(key)
        setup_message_id = group_data.setup_message_for(token) if room.setup_step == "group" else None
        if not group_data.bind(room, token, message.chat.id, message.chat.title or "Группа", thread):
            return
        if previous is not None and (previous.chat_id, previous.thread_id) != (message.chat.id, thread):
            await announce.remove_card_button(bot, previous)
        group = group_data.get_group(key)
    if setup_message_id is not None:
        await finish_setup_message(bot, user.id, setup_message_id, room, group)
        return
    publication = ""
    if group.card_id is None:
        publication = "\nБот автоматически опубликует карточку игры в чате."
    await bot.send_message(
        user.id, f"{icons.DONE} Группа <b>{escape(group.title)}</b> привязана.{publication}",
        parse_mode="HTML",
        reply_markup=kb.keyboard(
            (kb.button("Группа и снежки", "group", room.code, primary=True),),
            (kb.button("К игре", "room", room.code, icon=icons.BACK),),
        ),
    )


@router.callback_query(GameAction.filter(F.action.in_(SETTINGS_ACTIONS)))
async def group_settings(call: CallbackQuery, callback_data: GameAction, state: FSMContext):
    room = games.get_room(callback_data.room)
    if not isinstance(call.message, Message) or room is None or room.owner != call.from_user.id:
        await call.answer(copy.NOT_ALLOWED, show_alert=True)
        return
    await call.answer()
    await state.clear()
    message, action = call.message, callback_data.action
    feedback = None
    async with announce.room_lock(room.key):
        room = games.get_room(room.key)
        if room is None:
            await render(message, copy.notice("Комната недоступна", copy.ROOM_MISSING), kb.home(), edit=True)
            return
        group = group_data.get_group(room.key)
        if action == "group_link":
            await link_screen(message, room)
            return
        if action == "snow_toggle" and callback_data.value in {"on", "off"}:
            group_data.set_snowballs(room.key, callback_data.value == "on")
            room = games.get_room(room.key)
        elif action == "group_unbind_check" and group:
            text = copy.notice("Отвязать группу?", "Новые объявления и снежки перестанут приходить в этот чат.", icons.CHAT)
            await render(message, text, kb.confirm(room, "Отвязать", "group_unbind", return_to="group"), edit=True, cover=Cover.SETTINGS)
            return
        elif action == "group_unbind" and group:
            group_data.disconnect(room.key)
            await announce.remove_card_button(message.bot, group)
            feedback = "Группа отвязана."
        elif action == "group_publish" and group:
            if room.drawn:
                with db.db:
                    delivery = group_data.request_draw(room.key)
                feedback = {
                    "queued": "Итог поставлен в очередь.",
                    "pending": "Итог ожидает отправки.",
                    "sent": "Итог уже опубликован в этой группе.",
                }[delivery]
            elif room.registration_closed:
                feedback = copy.REGISTRATION_CLOSED
            else:
                try:
                    await announce.publish_card(message.bot, room, group)
                except TelegramAPIError:
                    feedback = "Карточка не отправилась. Проверьте право бота писать в группе."
                else:
                    feedback = "Карточка приглашения в группе."
        elif action == "group_pin" and group and group.card_id is not None:
            try:
                await message.bot.pin_chat_message(group.chat_id, group.card_id, disable_notification=True)
            except TelegramAPIError:
                feedback = "Не удалось закрепить карточку. Проверьте, есть ли у бота право закреплять сообщения."
            else:
                feedback = "Карточка закреплена."
    await settings_screen(message, room, edit=True, feedback=feedback)


@router.callback_query(GameAction.filter(F.action == "snow"))
async def throw_snowball(call: CallbackQuery, callback_data: GameAction):
    room = games.get_room(callback_data.room)
    if room is None or not isinstance(call.message, Message):
        await call.answer(copy.ROOM_MISSING, show_alert=True)
        return
    async with announce.room_lock(room.key):
        room = games.get_room(room.key)
        group = group_data.get_group(room.key) if room else None
        if not room or not group or not room.snowballs:
            await call.answer("Снежки в этой комнате сейчас недоступны.", show_alert=True)
            return
        people = games.members(room)
        player = next((person for person in people if person.id == call.from_user.id), None)
        if player is None:
            await call.answer("Кидать снежки могут участники комнаты.", show_alert=True)
            return
        targets = [person for person in people if person.id != player.id]
        if not targets:
            await call.answer("Для снежков нужен ещё один участник.", show_alert=True)
            return
        now = int(time())
        wait = group_data.reserve_throw(room.key, group.chat_id, player.id, now)
        if wait:
            remaining = f"{(wait + 59) // 60} мин." if wait >= 60 else f"{wait} сек."
            await call.answer(f"Следующий снежок через {remaining}", show_alert=True)
            return

        try:
            username = (await call.message.bot.me()).username
            target = choice(targets)
            hit = random() < 0.65
            emoji, result = (icons.TARGET, "Прямо в цель!") if hit else (icons.FLURRY, "Мимо! Снежок улетел в сугроб.")
            intro = f"{icons.SNOW} В воздухе просвистел снежок!"
            players = f"<b>{announce.display_name(player)} → {announce.display_name(target)}</b>"
            text = copy.paragraph(f"{intro}\n{players}\n{emoji} {result}")
            markup = announce.link_button("Ответить снежком", icons.SNOW, announce.room_url(username, "snow", room.code))
            await announce.send_group(call.message.bot, group, text, markup)
        except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter):
            group_data.cancel_throw(room.key, group.chat_id, player.id, now)
            await call.answer("Снежок не долетел до чата. Попробуйте чуть позже.", show_alert=True)
            return
        except TelegramAPIError:
            await call.answer("Не удалось подтвердить доставку снежка. Проверьте группу.", show_alert=True)
            return
    await call.answer(f"{emoji} {result}", show_alert=False)
