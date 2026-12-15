from aiogram.filters.callback_data import CallbackData
from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

from src.texts import icons
from src.texts.messages import ROOMS_TITLE


ACCENT_STYLE = "success"
ACTION_ICONS = {
    "group": icons.CHAT,
    "group_link": icons.CHAT,
    "group_publish": icons.SEND,
    "group_pin": icons.PIN,
    "group_unbind": icons.CANCEL,
    "group_unbind_check": icons.CANCEL,
    "snow_toggle": icons.SNOW,
    "snow": icons.SNOW,
    "deadline": icons.HOURGLASS,
    "create": icons.SNOW,
    "join": icons.LETTER,
    "games": icons.ARCHIVE,
    "help": icons.NOTICE,
    "room": icons.SNOW,
    "reveal": icons.LETTER,
    "draw_check": icons.DRAW,
    "draw": icons.DRAW,
    "members": icons.PEOPLE,
    "wish": icons.GIFT,
    "invite": icons.LETTER,
    "opt_in": icons.PEOPLE,
    "settings": icons.SETTINGS,
    "leave_check": icons.CANCEL,
    "leave": icons.CANCEL,
    "invite_card": icons.LETTER,
    "invite_edit": icons.EDIT,
    "remove_check": icons.CANCEL,
    "remove": icons.CANCEL,
    "manage": icons.SETTINGS,
    "wish_edit": icons.EDIT,
    "wish_clear": icons.CANCEL,
    "clear": icons.CANCEL,
    "target_wish": icons.GIFT,
    "price": icons.BUDGET,
    "date": icons.DATE,
    "exchange": icons.GIFT,
    "exchange_set": icons.DONE,
    "setup": icons.SETTINGS,
    "setup_price": icons.BUDGET,
    "setup_date": icons.DATE,
    "setup_exchange": icons.GIFT,
    "setup_finish": icons.DONE,
    "remind_check": icons.LETTER,
    "remind": icons.LETTER,
    "delete_check": icons.CANCEL,
    "delete": icons.CANCEL,
}


class GameAction(CallbackData, prefix="game"):
    action: str
    room: str = ""
    value: str = ""


def button(text, action, room="", value="", *, primary=False, icon=None):
    marker = icon or ACTION_ICONS.get(action, icons.BACK)
    return InlineKeyboardButton(
        text=f"{marker} {text}",
        style=ACCENT_STYLE if primary else None,
        callback_data=GameAction(action=action, room=room, value=value).pack(),
    )


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(row) for row in rows if row])


def home():
    return keyboard(
        (button("Создать игру", "create", primary=True),),
        (button("Вступить", "join"), button(ROOMS_TITLE, "games")),
        (button("Правила", "help"),),
    )


def pages(action, page, last_page, room=""):
    return tuple(
        button(label, action, room, str(target), icon=marker)
        for label, marker, target in (("Предыдущая", icons.BACK, page - 1), ("Следующая", icons.NEXT, page + 1))
        if 0 <= target <= last_page
    )


def games(rooms, page, last_page):
    rows = [(button(room.title, "room", room.code),) for room in rooms]
    if not rooms:
        rows.extend((
            (button("Создать игру", "create", primary=True),),
            (button("Вступить", "join"),),
        ))
    return keyboard(*rows, pages("games", page, last_page), (button("В меню", "home"),))


def room_card(room, plays, owns, participant_count, *, group_linked=False):
    ref = room.code
    rows = []
    actions = [button("Участники", "members", ref)]
    wish = button("Пожелания", "wish", ref)
    invite = button("Пригласить", "invite", ref)
    registration_open = not room.registration_closed

    if room.drawn:
        if plays:
            rows.append((button("Открыть конверт", "reveal", ref, primary=True),))
    elif owns:
        if participant_count >= 2:
            rows.append((button("Провести жеребьёвку", "draw_check", ref, primary=True),))
            if registration_open:
                actions.insert(0, invite)
        elif registration_open:
            rows.append((button("Пригласить", "invite", ref, primary=True),))
    else:
        rows.append((button("Пожелания", "wish", ref, primary=True),))
        if registration_open:
            actions.append(invite)

    if plays and (owns or room.drawn):
        actions.append(wish)
    elif owns and registration_open:
        actions.append(button("Участвовать", "opt_in", ref))
    if group_linked and room.snowballs and plays and participant_count >= 2:
        actions.append(button("Кинуть снежок", "snow", ref))
    if owns and room.setup_step and not room.drawn:
        rows.append((button("Продолжить настройку", "setup", ref),))
    rows.extend(actions[index:index + 2] for index in range(0, len(actions), 2))

    navigation = (button(ROOMS_TITLE, "games"),)
    if owns:
        navigation += (button("Настройки", "settings", ref),)
    elif not room.drawn:
        navigation += (button("Выйти из игры", "leave_check", ref),)
    return keyboard(*rows, navigation)


def back(room="", screen=None):
    labels = {"members": "К участникам", "manage": "К участникам", "wish": "К пожеланиям"}
    label = labels.get(screen, "К игре" if room else "В меню")
    return keyboard((button(label, screen or ("room" if room else "home"), room, icon=icons.BACK),))


def input_field(room="", return_to=None):
    return keyboard((button("Отмена", return_to or ("room" if room else "home"), room, icon=icons.BACK),))


def group_link_buttons(url, command, *, label="Выбрать группу"):
    picker = InlineKeyboardButton(text=f"{icons.CHAT} {label}", url=url, style=ACCENT_STYLE)
    copy_command = InlineKeyboardButton(
        text=f"{icons.COPY} Скопировать команду", copy_text=CopyTextButton(text=command),
    )
    return picker, copy_command


def setup(room, *, group_link=None):
    ref, step = room.code, room.setup_step
    navigation = (button("К игре", "room", ref, icon=icons.BACK),)
    if step != "price":
        navigation = (button("Назад", "setup_back", ref, step), *navigation)
    if step == "price":
        return keyboard(
            tuple(button(label, "setup_price", ref, amount) for label, amount in (
                ("500 ₽", "500"), ("1 000 ₽", "1000"), ("1 500 ₽", "1500"),
            )),
            (button("Свой бюджет", "setup_price", ref, "custom"), button("Пропустить", "setup_price", ref, "skip")),
            navigation,
        )
    if step == "date":
        return keyboard((button("Пропустить", "setup_date", ref, "skip"),), navigation)
    if step == "exchange":
        return keyboard(
            (button("Встречаемся лично", "setup_exchange", ref, "meet"),),
            (button("Оставляем подарки тайно", "setup_exchange", ref, "drop"),),
            navigation,
        )
    if group_link is None:
        return keyboard((button("Готово", "setup_finish", ref, primary=True),), navigation)
    picker, copy_command = group_link_buttons(*group_link, label="Выбрать группу и отправить приглашение")
    return keyboard(
        (picker,),
        (copy_command, button("Позже", "setup_finish", ref)),
        navigation,
    )


def invite(room, link, owns, inline_enabled):
    share = InlineKeyboardButton(
        text=f"{icons.SEND} Отправить в чат", switch_inline_query=f"invite_{room.code}", style=ACCENT_STYLE,
    )
    forward = button("Карточка для пересылки", "invite_card", room.code, primary=not inline_enabled)
    copy = InlineKeyboardButton(text=f"{icons.COPY} Копировать ссылку", copy_text=CopyTextButton(text=link))
    return keyboard(
        (share,) if inline_enabled else (forward,),
        (copy, button("Свой текст", "invite_edit", room.code)) if owns else (copy,),
        (forward,) if inline_enabled else (),
        (button("К игре", "room", room.code, icon=icons.BACK),),
    )


def shared_invite(link):
    return keyboard((InlineKeyboardButton(text=f"{icons.LETTER} Вступить в игру", url=link, style=ACCENT_STYLE),))


def participant_list(room, people, owns, page, last_page, managing=False):
    ref = room.code
    rows = []
    if managing:
        rows.extend(
            (button(f"Убрать {person.name[:42]}", "remove_check", ref, str(person.id)),)
            for person in people if person.id != room.owner
        )
    elif owns and not room.drawn:
        rows.append((button("Управлять списком", "manage", ref),))
    return keyboard(
        *rows,
        pages("manage" if managing else "members", page, last_page, ref),
        (button("К участникам", "members", ref, icon=icons.BACK),)
        if managing else (button("К игре", "room", ref, icon=icons.BACK),),
    )


def wish(room, has_wishes):
    edit = "Изменить пожелание" if has_wishes else "Добавить пожелание"
    navigation = (button("К игре", "room", room.code, icon=icons.BACK),)
    if has_wishes:
        navigation += (button("Очистить", "wish_clear", room.code),)
    return keyboard((button(edit, "wish_edit", room.code, primary=True),), navigation)


def reveal(room):
    return keyboard(
        (button("Пожелания получателя", "target_wish", room.code, primary=True),),
        (button("К игре", "room", room.code, icon=icons.BACK),),
    )


def recipient_wish(room):
    return keyboard((button("К конверту", "reveal", room.code), button("К игре", "room", room.code, icon=icons.BACK)))


def settings(room, plays):
    ref = room.code
    return keyboard(
        (button("Бюджет", "price", ref), button("Дата обмена", "date", ref)),
        (button("Формат обмена", "exchange", ref),),
        (button("Запись до", "deadline", ref),) if not room.drawn else (),
        (button("Группа и снежки", "group", ref),),
        (button("Напомнить участникам", "remind_check", ref),) if room.drawn else (),
        (button("Перестать участвовать", "leave_check", ref),) if plays and not room.drawn else (),
        (button("К игре", "room", ref, icon=icons.BACK), button("Удалить игру", "delete_check", ref)),
    )


def exchange(room):
    return keyboard(
        (button("Встречаемся лично", "exchange_set", room.code, "meet"),),
        (button("Оставляем подарки тайно", "exchange_set", room.code, "drop"),),
        (button("К настройкам", "settings", room.code, icon=icons.BACK),),
    )


def confirm(room, label, action, *, value="", return_to="room", primary=False):
    return keyboard(
        (button(label, action, room.code, value, primary=primary),),
        (button("Отмена", return_to, room.code, icon=icons.BACK),),
    )


def notification(room):
    return keyboard((button("Открыть конверт", "reveal", room.code, primary=True),))
