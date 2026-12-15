import asyncio
import base64
import binascii
import re
from html import escape
from time import time
from urllib.parse import parse_qs, urlsplit

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineQuery,
    InlineQueryResultArticle,
    InputRichMessageContent,
    InputTextMessageContent,
    Message,
)

from src.config import RATE_LIMIT_DELAY, logger, settings
from src.db import db, games, group_data
from src.keyboards import game_kb as kb
from src.keyboards.game_kb import GameAction
from src.texts import icons, messages as copy
from src.utilities import group_announcements, notification, validators
from src.utilities.presentation import Cover, basic_html, content, cover_file_id, render, room_cover
from src.utilities.room_time import parse_deadline


router = Router(name=__name__)
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)


class GameInput(StatesGroup):
    value = State()


DRAFTS = {
    "create": (copy.ROOM_NAME, "home", Cover.SETUP),
    "join": (copy.JOIN, "home", Cover.INVITE),
    "wish_edit": (copy.WISH_PROMPT, "wish", Cover.WISHES),
    "invite_edit": (copy.INVITE_PROMPT, "invite", Cover.INVITE),
    "price": (copy.PRICE_PROMPT, "settings", Cover.SETTINGS),
    "date": (copy.DATE_PROMPT, "settings", Cover.SETTINGS),
    "deadline": (None, "settings", Cover.SETTINGS),
}
SETUP_STEPS = ("price", "date", "exchange", "group")
SETUP_ACTIONS = {
    "setup_price": "price",
    "setup_date": "date",
    "setup_exchange": "exchange",
    "setup_finish": "group",
}
SETUP_INPUT = {
    "price": (validators.normalize_price_range, copy.PRICE_ERROR),
    "date": (validators.normalize_event_time, copy.DATE_ERROR),
}
PAGE_SIZE = 8
WISH_LIMIT = 750
INVITE_LIMIT = 500


async def tap(call):
    if not isinstance(call.message, Message):
        await call.answer(f"{icons.NOTICE} Кнопка устарела. Откройте /menu.", show_alert=True)
        return None
    await call.answer()
    return call.message


async def home(message, *, edit=False):
    await render(message, copy.HOME, kb.home(), edit=edit, cover=Cover.MENU)


async def show_room(message, room, user_id, *, edit=False, intro=None):
    if room is None:
        await render(message, copy.notice("Игра недоступна", copy.ROOM_MISSING), kb.home(), edit=edit)
        return
    people = games.members(room)
    plays = any(person.id == user_id for person in people)
    group = group_data.get_group(room.key)
    text = copy.room_card(room, people, user_id, feedback=intro)
    await render(
        message, text, kb.room_card(
            room, plays, room.owner == user_id, len(people), group_linked=group is not None,
        ),
        edit=edit, cover=room_cover(room),
    )


def room_or_notice(reference, user_id, *, organizer=False):
    room = games.get_room(reference)
    if room is None:
        return None, copy.ROOM_MISSING
    if room.owner != user_id and (organizer or games.member(room, user_id) is None):
        return None, copy.NOT_ALLOWED
    return room, None


def page_slice(items, value):
    page = int(value) if re.fullmatch(r"[0-9]{1,6}", value) else 0
    last = max(0, (len(items) - 1) // PAGE_SIZE)
    page = min(page, last)
    return items[page * PAGE_SIZE:(page + 1) * PAGE_SIZE], page, last


def invite_reference(value, username):
    value = value.strip()
    if value.lower().startswith("t.me/"):
        value = "https://" + value
    if "://" in value:
        try:
            url = urlsplit(value)
        except ValueError:
            return ""
        if url.scheme != "https" or url.netloc.lower() != "t.me" or url.path.strip("/").lower() != username.lower():
            return ""
        value = parse_qs(url.query).get("start", [""])[0]
    if value.startswith("join_") and not value.startswith("join_to_room-"):
        return value[5:]
    if value.startswith("join_to_room-") and value.endswith("end_invitation"):
        encoded = value[len("join_to_room-"):-len("end_invitation")]
        try:
            return base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True).decode()
        except (ValueError, binascii.Error):
            return ""
    return value


async def open_invitation(message, value, user_id, state, *, from_link=False):
    username = (await message.bot.me()).username
    room = games.get_invited_room(invite_reference(value, username))
    if room is None:
        await render(
            message, copy.notice("Приглашение не найдено", copy.INVITE_MISSING),
            kb.home() if from_link else kb.input_field(),
        )
        return
    result = games.join(room, user_id)
    if result in ("closed", "missing"):
        await state.clear()
        text = copy.registration_note(room) if result == "closed" else copy.ROOM_MISSING
        await render(message, copy.notice("Вступить не получилось", text), kb.home(), cover=room_cover(room))
        return
    await state.clear()
    intro = f"{icons.DONE} <b>Вы в игре</b>" if result == "joined" else None
    await show_room(message, room, user_id, intro=intro)


@router.message(Command("start", "menu"))
async def start(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    if command.command == "start" and command.args:
        private_link = re.fullmatch(r"(envelope|snow)_([0-9A-Fa-f]{12})", command.args)
        if private_link:
            purpose, ref = private_link.groups()
            user_id = message.from_user.id
            room, error = room_or_notice(ref, user_id)
            if error or games.member(room, user_id) is None:
                await render(message, copy.notice("Комната недоступна", error or copy.NOT_ALLOWED), kb.home())
            elif purpose == "envelope":
                await show_room_view(message, "reveal", ref, user_id)
            else:
                await show_room(message, room, user_id)
            return
        await open_invitation(message, command.args, message.from_user.id, state, from_link=True)
        return
    await home(message)


@router.message(Command("help", "info"))
async def help_command(message: Message, state: FSMContext):
    await state.clear()
    await render(message, copy.HELP, kb.back(), cover=Cover.HELP)


@router.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await home(message)


@router.callback_query(GameAction.filter(F.action.in_({"home", "help", "games", "groups", "create", "join"})))
async def navigation(call: CallbackQuery, callback_data: GameAction, state: FSMContext):
    message = await tap(call)
    if message is None:
        return
    await state.clear()
    action = callback_data.action
    if action == "home":
        await home(message, edit=True)
    elif action == "help":
        await render(message, copy.HELP, kb.back(), edit=True, cover=Cover.HELP)
    elif action in {"games", "groups"}:
        rooms = games.list_rooms(call.from_user.id)
        visible, page, last = page_slice(rooms, callback_data.value)
        text = copy.EMPTY_ROOMS if not rooms else copy.heading(copy.ROOMS_TITLE, icons.ARCHIVE)
        await render(message, text, kb.games(visible, page, last), edit=True, cover=Cover.GAMES)
    else:
        await open_draft(message, state, action)


async def open_draft(message, state, action, room=None):
    prompt, return_to, cover = DRAFTS[action]
    if action == "deadline":
        prompt = copy.deadline_prompt(room)
    ref = room.code if room else ""
    await state.set_state(GameInput.value)
    await state.set_data({"action": action, "room": ref})
    await render(message, prompt, kb.input_field(ref, return_to), edit=True, cover=cover)


async def show_setup(message, state, room, user_id, *, edit=False, feedback=None):
    await state.clear()
    if room is None or room.drawn or room.setup_step not in SETUP_STEPS:
        await show_room(message, room, user_id, edit=edit)
        return
    await state.set_state(GameInput.value)
    await state.set_data({"action": "setup", "room": room.code, "step": room.setup_step})
    group = group_link = setup_token = None
    if room.setup_step == "group":
        group = group_data.get_group(room.key)
        if group is None:
            url, command, setup_token = await group_announcements.create_group_link(message.bot, room)
            group_link = url, command
            if edit:
                group_data.save_setup_message(setup_token, message.message_id)
    text = copy.room_setup(room, group.title if group else None)
    if feedback:
        text += copy.paragraph(feedback)
    view = await render(message, text, kb.setup(room, group_link=group_link), edit=edit, cover=Cover.SETUP)
    if setup_token is not None and isinstance(view, Message) and (not edit or view.message_id != message.message_id):
        group_data.save_setup_message(setup_token, view.message_id)


@router.callback_query(GameAction.filter(F.action.in_((*SETUP_ACTIONS, "setup", "setup_back"))))
async def setup_navigation(call: CallbackQuery, callback_data: GameAction, state: FSMContext):
    message = await tap(call)
    if message is None:
        return
    user_id = call.from_user.id
    room, error = room_or_notice(callback_data.room, user_id, organizer=True)
    if error:
        await state.clear()
        await render(message, copy.notice("Не удалось открыть", error), kb.home(), edit=True)
        return
    action, value = callback_data.action, callback_data.value
    step = room.setup_step
    if room.drawn or step not in SETUP_STEPS:
        await show_setup(message, state, room, user_id, edit=True)
        return

    feedback = None
    position = SETUP_STEPS.index(step)
    if action == "setup_back" and value == step and position:
        room = games.change_setup(room, SETUP_STEPS[position - 1])
    elif SETUP_ACTIONS.get(action) == step:
        if step == "group":
            room = games.change_setup(room, None)
            await state.clear()
            await show_room(message, room, user_id, edit=True, intro=f"{icons.DONE} <b>Игра создана</b>")
            return
        if step == "price" and value == "custom":
            feedback = "Отправьте сумму или диапазон одним сообщением."
        else:
            if step in SETUP_INPUT:
                normalizer, _ = SETUP_INPUT[step]
                value = normalizer("нет" if value == "skip" else value)
            elif value not in {"meet", "drop"}:
                value = None
            if value is not None:
                room = games.change_setup(room, SETUP_STEPS[position + 1], value=value)
    await show_setup(message, state, room, user_id, edit=True, feedback=feedback)


async def setup_input(message, state, draft):
    user_id = message.from_user.id
    room, error = room_or_notice(draft.get("room", ""), user_id, organizer=True)
    if error:
        await state.clear()
        await render(message, copy.notice("Не удалось сохранить", error), kb.home())
        return
    step = room.setup_step
    if room.drawn or step != draft.get("step"):
        await show_setup(message, state, room, user_id)
        return
    if step not in SETUP_INPUT:
        await show_setup(message, state, room, user_id, feedback="Выберите вариант кнопкой ниже.")
        return
    normalizer, hint = SETUP_INPUT[step]
    value = normalizer(message.text or "")
    if value is None:
        await show_setup(message, state, room, user_id, feedback=f"<b>Проверьте формат</b>\n{hint}")
        return
    next_step = SETUP_STEPS[SETUP_STEPS.index(step) + 1]
    await show_setup(message, state, games.change_setup(room, next_step, value=value), user_id)


def invite_url(room, username):
    return f"https://t.me/{username}?start=join_{room.code}"


async def show_invite(message, room, user_id, *, forward_card=False):
    account = await message.bot.me()
    link = invite_url(room, account.username)
    if forward_card:
        await render(message, copy.invitation_card(room), kb.shared_invite(link), cover=Cover.INVITE)
        return
    inline_enabled = account.supports_inline_queries
    markup = kb.invite(room, link, room.owner == user_id, inline_enabled)
    await render(message, copy.invitation(room, inline_enabled), markup, edit=True, cover=Cover.INVITE)


@router.inline_query()
async def share_invitation(query: InlineQuery):
    match = re.fullmatch(r"invite_([0-9A-Fa-f]{12})", query.query.strip())
    if not match:
        await query.answer([], cache_time=0, is_personal=True)
        return
    room, error = room_or_notice(match[1], query.from_user.id)
    if error or room.registration_closed:
        await query.answer([], cache_time=0, is_personal=True)
        return
    username = (await query.bot.me()).username
    card = copy.invitation_card(room)
    result = InlineQueryResultArticle(
        id=room.code,
        title=f"{icons.LETTER} Приглашение · {room.title}",
        description="Приглашение в игру «Тайный Санта»",
        input_message_content=InputRichMessageContent(
            rich_message=content(card, photo=cover_file_id(query.bot.id, Cover.INVITE))
        ),
        reply_markup=kb.shared_invite(invite_url(room, username)),
    )
    try:
        await query.answer([result], cache_time=0, is_personal=True)
    except (TelegramBadRequest, TelegramNotFound):
        result.input_message_content = InputTextMessageContent(message_text=basic_html(card), parse_mode="HTML")
        await query.answer([result], cache_time=0, is_personal=True)


async def show_wishes(message, room, person, *, own, edit=True):
    markup = kb.wish(room, person.has_wishes) if own else kb.recipient_wish(room)
    await render(message, copy.wishes(person, own=own), markup, edit=edit, cover=Cover.WISHES, photo=person.photo)


@router.callback_query(GameAction.filter(F.action.in_({
    "room", "members", "manage", "wish", "reveal", "target_wish", "invite", "invite_card", "settings", "exchange",
})))
async def room_view(call: CallbackQuery, callback_data: GameAction, state: FSMContext):
    message = await tap(call)
    if message is None:
        return
    await state.clear()
    await show_room_view(message, callback_data.action, callback_data.room, call.from_user.id, callback_data.value)


async def show_room_view(message, action, ref, user_id, value=""):
    room, error = room_or_notice(ref, user_id, organizer=action in {"settings", "exchange", "manage"})
    if error:
        await render(message, copy.notice("Не удалось открыть", error), kb.home(), edit=True)
        return
    if action == "room":
        await show_room(message, room, user_id, edit=True)
    elif action in {"invite", "invite_card"}:
        if room.registration_closed:
            await render(
                message, copy.notice("Запись закрыта", copy.registration_note(room)),
                kb.back(room.code), edit=True, cover=room_cover(room),
            )
        else:
            await show_invite(message, room, user_id, forward_card=action == "invite_card")
    elif action in {"members", "manage"}:
        people = games.members(room)
        if action == "manage" and room.drawn:
            action = "members"
        visible, page, last = page_slice(people, value)
        markup = kb.participant_list(room, visible, room.owner == user_id, page, last, managing=action == "manage")
        await render(message, copy.participant_list(visible, len(people), room.owner), markup, edit=True, cover=Cover.MEMBERS)
    elif action in {"settings", "exchange"}:
        markup = kb.settings(room, games.member(room, user_id) is not None) if action == "settings" else kb.exchange(room)
        text = copy.settings(room) if action == "settings" else copy.notice(
            "Формат обмена", "Выберите, как участники получат подарки.", icons.GIFT,
        )
        await render(message, text, markup, edit=True, cover=Cover.SETTINGS)
    elif action == "wish":
        person = games.member(room, user_id)
        if person is not None:
            await show_wishes(message, room, person, own=True)
        else:
            await render(
                message, copy.notice("Мои пожелания", "Вступите в игру, чтобы добавить пожелание."),
                kb.back(room.code), edit=True, cover=Cover.WISHES,
            )
    else:
        target = games.recipient(room, user_id)
        if target is None:
            text = "Ваш конверт откроется после жеребьёвки." if not room.drawn else "Для вас в этой игре нет назначения."
            await render(
                message, copy.notice("Ваш конверт", text, icons.LETTER),
                kb.back(room.code), edit=True, cover=Cover.DRAW,
            )
        elif action == "reveal":
            await render(message, copy.envelope(room, target), kb.reveal(room), edit=True, cover=Cover.REVEAL)
        else:
            await show_wishes(message, room, target, own=False)


@router.callback_query(GameAction.filter(F.action.in_({"wish_edit", "invite_edit", "price", "date", "deadline"})))
async def start_input(call: CallbackQuery, callback_data: GameAction, state: FSMContext):
    message = await tap(call)
    if message is None:
        return
    action = callback_data.action
    room, error = room_or_notice(callback_data.room, call.from_user.id, organizer=action != "wish_edit")
    if error or (action == "wish_edit" and games.member(room, call.from_user.id) is None):
        await render(message, copy.notice("Не удалось открыть", error or copy.NOT_ALLOWED), kb.home(), edit=True)
        return
    if (action == "invite_edit" and room.registration_closed) or (action == "deadline" and room.drawn):
        await render(message, copy.notice("Запись закрыта", copy.registration_note(room)), kb.back(room.code), edit=True)
        return
    await open_draft(message, state, action, room)


@router.message(GameInput.value)
async def input_value(message: Message, state: FSMContext):
    draft = await state.get_data()
    action = draft.get("action")
    ref = draft.get("room", "")
    user_id = message.from_user.id
    if action == "setup":
        await setup_input(message, state, draft)
        return
    if action not in DRAFTS:
        await state.clear()
        await home(message)
        return
    _, return_to, _ = DRAFTS[action]
    cancel = kb.input_field(ref, return_to)
    if action in {"create", "join", "price", "date", "deadline"} and not message.text:
        await render(message, copy.notice("Нужен текст", copy.TEXT_REQUIRED), cancel)
        return
    if action == "join":
        await open_invitation(message, message.text, user_id, state)
        return
    if action == "create":
        if sum(room.owner == user_id and not room.drawn for room in games.list_rooms(user_id)) >= 6:
            await state.clear()
            text = copy.notice("У вас уже шесть открытых комнат", f"Откройте «{copy.ROOMS_TITLE}», чтобы выбрать игру.")
            await render(message, text, kb.home())
            return
        room = games.create_room(message.text, user_id, setup_step=SETUP_STEPS[0])
        if room is None:
            await render(message, copy.notice("Уточните название", "Введите название в одну строку, от 1 до 50 символов."), cancel)
            return
        await show_setup(message, state, room, user_id)
        return
    room, error = room_or_notice(ref, user_id, organizer=action != "wish_edit")
    if error:
        await state.clear()
        await render(message, copy.notice("Не удалось сохранить", error), kb.home())
        return
    if action == "deadline":
        if room.drawn:
            await state.clear()
            await show_room_view(message, "settings", room.code, user_id)
            return
        try:
            deadline, zone = parse_deadline(message.text, room.zone, time())
        except ValueError:
            await render(message, copy.notice("Проверьте срок записи", copy.DEADLINE_ERROR), cancel)
            return
        with db.db:
            group_data.set_deadline(room.key, deadline, zone)
            current = games.get_room(room.key)
            group_data.sync_schedule(current, exchange=zone != room.zone)
            group_data.refresh_card(room.key)
        await state.clear()
        await show_room_view(message, "settings", room.code, user_id)
        return
    if action in {"price", "date"}:
        normalizer = validators.normalize_price_range if action == "price" else validators.normalize_event_time
        value = normalizer(message.text)
        if value is None:
            error = copy.PRICE_ERROR if action == "price" else copy.DATE_ERROR
            await render(message, copy.notice("Проверьте формат", error), cancel)
            return
        if action == "price":
            await db.update_room_settings(room.key, price=value)
        else:
            await db.update_room_settings(room.key, event_time=value)
        with db.db:
            if action == "date" and value != room.date:
                group_data.sync_schedule(games.get_room(room.code))
            group_data.refresh_card(room.key)
        await state.clear()
        await show_room_view(message, "settings", room.code, user_id)
        return

    text = (message.text or message.caption or "").strip()
    photo = message.photo[-1].file_id if message.photo else None
    if message.media_group_id:
        if draft.get("rejected_album") != message.media_group_id:
            await state.update_data(rejected_album=message.media_group_id)
            await render(message, copy.notice("Альбом не принят", copy.MEDIA_REQUIRED), cancel)
        return
    if not (text or photo):
        await render(message, copy.notice("Нужно пожелание или фото", copy.MEDIA_REQUIRED), cancel)
        return
    limit = WISH_LIMIT if action == "wish_edit" else INVITE_LIMIT
    if len(text) > limit:
        await render(message, copy.notice("Сообщение слишком длинное", f"Сократите текст до {limit} символов и отправьте снова."), cancel)
        return
    if action == "wish_edit":
        if not games.save_wishes(room, user_id, text, photo):
            await state.clear()
            await render(message, copy.notice("Пожелание недоступно", copy.NOT_ALLOWED), kb.back(room.code))
            return
        await state.clear()
        markup = kb.keyboard((
            kb.button("К пожеланиям", "wish", room.code, icon=icons.BACK),
            kb.button("В меню", "home"),
        ))
        await render(
            message, copy.notice("Пожелание сохранено", "Ваш Тайный Санта увидит его в своём конверте.", icons.DONE),
            markup, cover=Cover.WISHES,
        )
        if photo and settings.chat_id:
            try:
                await message.bot.send_photo(settings.chat_id, photo)
            except Exception:
                logger.warning("Could not save wish photo to the configured backup chat")
        return
    if room.registration_closed:
        await state.clear()
        await render(message, copy.notice("Запись закрыта", copy.registration_note(room)), kb.back(room.code))
        return
    await state.clear()
    username = (await message.bot.me()).username
    link = invite_url(room, username)
    await render(message, copy.invitation_card(room, text), kb.shared_invite(link), cover=Cover.INVITE, photo=photo)
    await render(
        message, copy.notice("Приглашение готово", "Перешлите участникам карточку выше.", icons.LETTER),
        kb.back(room.code), cover=Cover.INVITE,
    )


ORGANIZER_ACTIONS = {
    "draw_check", "draw", "delete_check", "delete", "remove_check", "remove",
    "exchange_set", "remind_check", "remind", "opt_in",
}

CONFIRMATIONS = {
    "draw_check": ("Подтвердить жеребьёвку", "draw", "room", True),
    "leave_check": ("Выйти из игры", "leave", "room", False),
    "delete_check": ("Удалить игру", "delete", "settings", False),
    "remove_check": ("Убрать участника", "remove", "manage", False),
    "remind_check": ("Отправить напоминание", "remind", "settings", True),
    "wish_clear": ("Очистить пожелание", "clear", "wish", False),
}


def confirmation(room, action, user_id, value):
    if action == "draw_check":
        people = games.members(room)
        if room.drawn or len(people) < 2:
            return copy.notice("Жеребьёвка недоступна", copy.CLOSED if room.drawn else copy.TOO_FEW), kb.back(room.code)
        title = "Всё готово к жеребьёвке?"
        description = (
            f"Участников <b>{len(people)}</b>. После подтверждения список закроется, "
            "а участники получат свои конверты."
        )
        value = games.participant_version(people)
    elif action == "delete_check":
        title = "Удалить игру?"
        description = f"Игра «{escape(room.title)}», пожелания и результаты будут удалены."
    elif action == "remove_check":
        person = games.member(room, participant_id(value))
        if person is None or person.id == room.owner or room.drawn:
            return copy.notice("Участник недоступен", "Обновите список участников."), kb.back(room.code, "members")
        title = "Убрать участника?"
        description = f"{escape(person.name)} больше не будет участвовать в этой игре."
    elif action == "leave_check":
        title = "Выйти из игры?"
        description = "Ваше пожелание будет удалено. До жеребьёвки вы сможете вступить снова."
    elif action == "remind_check":
        if not room.drawn:
            return copy.notice("Жеребьёвка ещё впереди", "Напоминание станет доступно после розыгрыша."), kb.back(room.code)
        title = "Напомнить участникам?"
        description = "Каждый участник получит сообщение с кнопкой «Открыть конверт»."
    else:
        if games.member(room, user_id) is None:
            return copy.notice("Пожелание недоступно", copy.NOT_ALLOWED), kb.back(room.code)
        title = "Очистить пожелание?"
        description = "Текст и фото будут удалены. Новое пожелание можно добавить в этой игре."
    label, next_action, back_to, primary = CONFIRMATIONS[action]
    return copy.notice(title, description, kb.ACTION_ICONS[next_action]), kb.confirm(
        room, label, next_action, value=value, return_to=back_to, primary=primary
    )


def participant_id(value):
    return int(value) if re.fullmatch(r"[0-9]{1,16}", value) else 0


async def deliver_envelopes(bot, room, participant_ids, *, reminder=False):
    delivered = 0
    for user_id in participant_ids:
        response = await notification.notify_user(
            bot, user_id, copy.drawn_notification(room, reminder=reminder),
            reply_markup=kb.notification(room), cover=Cover.DRAW,
        )
        delivered += response is not None
        await asyncio.sleep(RATE_LIMIT_DELAY)
    return delivered


@router.callback_query(GameAction.filter(F.action.in_(
    set(CONFIRMATIONS) | {"draw", "leave", "delete", "remove", "remind", "clear", "opt_in", "exchange_set"}
)))
async def room_action(call: CallbackQuery, callback_data: GameAction, state: FSMContext):
    message = await tap(call)
    if message is None:
        return
    await state.clear()
    action, value = callback_data.action, callback_data.value
    user_id = call.from_user.id
    room, error = room_or_notice(callback_data.room, user_id, organizer=action in ORGANIZER_ACTIONS)
    if error:
        await render(message, copy.notice("Действие недоступно", error), kb.home(), edit=True)
        return
    if action in CONFIRMATIONS:
        text, markup = confirmation(room, action, user_id, value)
        cover = {"draw_check": Cover.DRAW, "remind_check": Cover.DRAW, "wish_clear": Cover.WISHES}.get(action, Cover.SETTINGS)
        await render(message, text, markup, edit=True, cover=cover)
        return
    if action == "opt_in":
        result = games.join(room, user_id)
        if result == "closed":
            await render(message, copy.notice("Вступить не получилось", copy.registration_note(room)), kb.back(room.code), edit=True)
        else:
            await show_room(message, room, user_id, edit=True, intro="<b>Вы участвуете в игре</b>")
        return
    if action == "exchange_set":
        if value in ("meet", "drop"):
            await db.update_room_settings(room.key, exchange_type=value)
        await show_room_view(message, "settings", room.code, user_id)
        return
    if action == "delete":
        async with group_announcements.room_lock(room.key):
            group = group_data.get_group(room.key)
            games.delete_room(room, user_id)
            await group_announcements.remove_card_button(message.bot, group)
        await render(message, copy.notice("Игра удалена", "Другие игры доступны в меню."), kb.home(), edit=True)
        return
    if action == "clear":
        if games.save_wishes(room, user_id, "", None):
            await show_room_view(message, "wish", room.code, user_id)
        else:
            await render(message, copy.notice("Пожелание недоступно", copy.NOT_ALLOWED), kb.back(room.code), edit=True)
        return
    if action in {"leave", "remove"}:
        target_id = user_id if action == "leave" else participant_id(value)
        if action == "remove" and (target_id == room.owner or games.member(room, target_id) is None):
            await show_room_view(message, "manage", room.code, user_id)
            return
        if not games.leave(room, target_id):
            await render(message, copy.notice("Список закрыт", copy.CLOSED), kb.back(room.code), edit=True)
        elif action == "remove":
            await show_room_view(message, "manage", room.code, user_id)
        elif room.owner == user_id:
            await show_room(message, room, user_id, edit=True, intro="<b>Вы ведёте игру как организатор</b>")
        else:
            await render(message, copy.notice("Вы вышли из игры", "До жеребьёвки можно вернуться по приглашению."), kb.home(), edit=True)
        return

    if action == "draw":
        outcome, participant_ids = games.draw(room, user_id, value)
        if outcome != "drawn":
            details = {
                "changed": "Состав участников изменился. Откройте игру и проверьте список.",
                "too_few": copy.TOO_FEW,
                "already": "Конверты уже распределены. Участники могут открыть их в игре.",
                "forbidden": copy.NOT_ALLOWED,
            }
            await render(message, copy.notice("Жеребьёвка", details[outcome]), kb.back(room.code), edit=True)
            return
        room = games.get_room(room.code)
    else:
        if not room.drawn:
            await render(message, copy.notice("Жеребьёвка ещё впереди", "Напоминание станет доступно после розыгрыша."), kb.back(room.code), edit=True)
            return
        participant_ids = [person.id for person in games.members(room) if games.recipient(room, person.id)]
    delivered = await deliver_envelopes(message.bot, room, participant_ids, reminder=action == "remind")
    label = "Доставлено напоминаний" if action == "remind" else "Доставлено уведомлений"
    lead = f"{label} · <b>{delivered} из {len(participant_ids)}</b>."
    if delivered < len(participant_ids):
        lead += f"\nВсе участники могут открыть конверты в разделе «{copy.ROOMS_TITLE}»."
    await show_room(message, room, user_id, edit=True, intro=lead)


LEGACY_ACTIONS = {
    "create_room": "create", "join_room": "join", "back_to_menu": "home",
    "list_of_rooms": "games", "my_rooms": "games", "show_room": "room",
    "members_list": "members", "refresh_list": "members", "who_gives": "reveal",
    "see_wishes": "target_wish", "my_wishes": "wish", "edit_wishes": "wish",
    "create_invitation": "invite", "custom_invitation": "invite", "remind_about_event": "settings",
    "edit_room_settings": "settings", "open_room_settings_edit": "settings",
    "show_room_settings": "room",
}


@router.callback_query(F.data.regexp(r"^(calldata|remem):"))
async def old_button(call: CallbackQuery, state: FSMContext):
    _, previous_action, ref, *_ = (call.data + "::").split(":")
    action = LEGACY_ACTIONS.get(previous_action, "room" if ref not in {"", " ", "None"} else "home")
    if action == "settings" and games.get_room(ref) is None:
        action = "home"
    data = GameAction(action=action, room=ref)
    if action in {"home", "games", "create", "join"}:
        await navigation(call, data, state)
    else:
        await room_view(call, data, state)


@router.message()
async def fallback(message: Message):
    await home(message)
