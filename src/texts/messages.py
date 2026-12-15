import re
from html import escape

from src.texts import icons
from src.utilities.room_time import deadline_label


MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


def heading(title, icon=icons.NOTICE):
    label = f"{icon} {title}" if icon else title
    return f"<h2>{escape(label)}</h2>"


def paragraph(html):
    body = html.replace("\n", "<br>")
    return f"<p>{body}</p>"


def notice(title, description, icon=icons.NOTICE):
    return heading(title, icon) + paragraph(description)


HOME = notice(
    "Тайный Санта Бот",
    "Создайте игру или вступите по приглашению. После жеребьёвки каждый получит свой конверт в личном чате.",
    icon="",
)
HELP = heading("Правила игры") + (
    "<ol>"
    "<li>Организатор создаёт игру и отправляет приглашения.</li>"
    "<li>Участники вступают и добавляют пожелания.</li>"
    "<li>Когда все готовы, организатор проводит жеребьёвку.</li>"
    "<li>Каждый открывает свой конверт и видит имя получателя и его пожелания.</li>"
    "</ol>"
)

ROOMS_TITLE = "Мои комнаты"
EMPTY_ROOMS = notice(ROOMS_TITLE, "Здесь появятся комнаты, которые вы создали или к которым присоединились.", icons.ARCHIVE)
ROOM_NAME = notice("Новая игра", "Шаг 1 из 5 · Введите название комнаты до 50 символов.", icons.SNOW)
JOIN = notice(
    "Вступить в игру",
    "Отправьте ссылку или код из приглашения.",
    icons.LETTER,
)
JOIN_ANNOUNCEMENTS = (
    "🎄 {name} в игре «{room}»! Добро пожаловать!",
    "🎁 В комнате «{room}» пополнение — {name}!",
    "✨ {name} с нами в «{room}»! На один сюрприз больше.",
)
WISH_PROMPT = notice("Мои пожелания", "Отправьте текст, ссылку или одно фото с подписью.", icons.GIFT)
INVITE_PROMPT = notice("Текст приглашения", "Отправьте текст или одно фото с подписью. Бот добавит кнопку вступления.", icons.LETTER)
ROOM_MISSING = "Эта игра недоступна. Выберите другую игру в меню."
NOT_ALLOWED = "Это действие недоступно для вашей роли в игре."
INVITE_MISSING = "Проверьте ссылку или попросите организатора прислать новое приглашение."
CLOSED = "Жеребьёвка уже прошла. Список участников закрыт."
REGISTRATION_CLOSED = "Срок записи в эту комнату уже истёк."
TOO_FEW = "Для жеребьёвки нужны как минимум два участника."
TEXT_REQUIRED = "Отправьте текст одним сообщением."
MEDIA_REQUIRED = "Отправьте текст или одно фото. Альбомы и другие вложения не подойдут."
PRICE_PROMPT = notice(
    "Бюджет подарка",
    "Введите сумму или диапазон. Например, <code>1500</code> или <code>1000–1500</code>. Чтобы убрать бюджет, отправьте «нет».",
    icons.BUDGET,
)
DATE_PROMPT = notice(
    "Дата обмена",
    "Введите дату в формате ДД.ММ или ДД.ММ.ГГГГ. Например, <code>27.12.2026</code>. "
    "Чтобы убрать дату, отправьте «нет».", icons.DATE,
)
PRICE_ERROR = "Укажите сумму или диапазон. Например, <code>1000–1500</code>."
DATE_ERROR = "Введите существующую дату в формате ДД.ММ или ДД.ММ.ГГГГ."
DEADLINE_ERROR = "Укажите будущую дату, время и при необходимости часовой пояс, например <code>25.12.2026 18:00 Europe/Moscow</code>."


def deadline_prompt(room):
    return notice(
        "Запись до",
        "Введите дату и время, например <code>25.12.2026 18:00</code>. "
        f"Часовой пояс комнаты · <b>{escape(room.zone)}</b>. "
        "Чтобы сменить его, допишите название пояса, например <code>Asia/Yekaterinburg</code>. "
        "Чтобы убрать срок, отправьте «нет».", icons.HOURGLASS,
    )


def has_setting(value):
    return bool(value and not value.startswith("не "))


def price(value):
    if not has_setting(value):
        return "Не указан"
    return "–".join(f"{int(part):,}".replace(",", " ") if part.isdecimal() else part for part in value.split("-")) + " ₽"


def date(value):
    if not has_setting(value):
        return "Не указана"
    label = value.replace(":", ".")
    match = re.fullmatch(r"([0-9]{1,2})[./-]([0-9]{1,2})(?:\.([0-9]{4}))?", label)
    if match is None:
        return label
    day, month, year = match.groups()
    if not (1 <= int(day) <= 31 and 1 <= int(month) <= 12):
        return label
    return f"{int(day)} {MONTHS[int(month) - 1]}" + (f" {year}" if year else "")


def exchange(value):
    if value in ("централизованый", "централизованный", "meet"):
        return "Встречаемся лично"
    if value in ("drop", "подброс подарка"):
        return "Оставляем подарки тайно"
    return value


def event_details(room):
    return (
        f"Дата · <b>{escape(date(room.date))}</b>\n"
        f"Бюджет · <b>{escape(price(room.price))}</b>\n"
        f"Формат · <b>{escape(exchange(room.exchange))}</b>"
    )


def participant_count(count):
    plural = "участников"
    if not 11 <= count % 100 <= 14:
        if count % 10 == 1:
            plural = "участник"
        elif 2 <= count % 10 <= 4:
            plural = "участника"
    return f"{count} {plural}"


def room_setup(room, group_title=None):
    title = f"<b>{escape(room.title)}</b>"
    if room.setup_step == "price":
        return notice(
            "Бюджет подарка · 2 из 5",
            f"{title}\nВыберите сумму или введите свой бюджет. Можно указать диапазон, например <code>1000–1500</code>.",
            icons.BUDGET,
        )
    if room.setup_step == "date":
        return notice(
            "Дата обмена · 3 из 5",
            f"{title}\nВведите дату дарения, например <code>26.12.2026</code>.",
            icons.DATE,
        )
    if room.setup_step == "exchange":
        return notice("Формат обмена · 4 из 5", f"{title}\nКак участники получат подарки?", icons.GIFT)
    summary = paragraph(title) + paragraph(event_details(room))
    if group_title is None:
        instruction = "Выберите группу, в которой вы администратор. Бот опубликует там приглашение с кнопкой вступления."
    else:
        instruction = f"Группа «{escape(group_title)}» уже привязана."
    return heading("Группа · 5 из 5", icons.CHAT) + summary + paragraph(instruction)


def room_setup_complete(room, group):
    group_line = f"Группа · <b>{escape(group.title)}</b>"
    publication = "Бот опубликует приглашение в группе." if group.card_id is None else "Приглашение опубликовано."
    return (
        heading("Игра готова", icons.DONE)
        + paragraph(f"<b>{escape(room.title)}</b>\n{group_line}")
        + paragraph(event_details(room))
        + f"<footer>{publication}</footer>"
    )


def registration_note(room):
    return CLOSED if room.drawn else REGISTRATION_CLOSED


def deadline(room):
    return escape(deadline_label(room.deadline, room.zone)) if room.deadline is not None else "Без срока"


def room_status(room):
    if room.drawn:
        return f"{icons.DRAW} <b>Жеребьёвка прошла</b>"
    if room.registration_closed:
        return "🔒 <b>Запись закрыта</b>"
    return "🟢 <b>Набор открыт</b>"


def registration_until(room):
    label = "Запись закрылась" if room.registration_closed else "Запись до"
    return f"{label} · <b>{deadline(room)}</b>"


def room_card(room, people, viewer, feedback=None):
    count = len(people)
    organizer = room.owner == viewer
    plays = any(person.id == viewer for person in people)
    closed = room.registration_closed
    notes = [feedback] if feedback else []

    if not room.drawn:
        if closed:
            if not organizer:
                notes.append("Ждём жеребьёвку.")
            elif count < 2:
                notes.append(TOO_FEW)
        elif organizer and not plays:
            notes.append("Вы организатор. Нажмите «Участвовать», чтобы тоже сыграть.")

    status = f"{room_status(room)} · {participant_count(count)}"
    details = event_details(room)
    if room.deadline is not None and not room.drawn:
        details += f"\n{registration_until(room)}"

    if count:
        ready = sum(person.has_wishes for person in people)
        notes.insert(0, f"Пожелания · <b>{ready} из {count}</b>")

    return (
        heading(room.title, icon="")
        + paragraph(status)
        + "<hr/>"
        + paragraph(details)
        + (f"<footer>{'<br>'.join(notes)}</footer>" if notes else "")
    )


def participant_list(people, total, owner):
    title = heading(f"Участники · {total}", icons.PEOPLE)
    if not people:
        return title + paragraph("Поделитесь приглашением, чтобы добавить участников.")
    lines = []
    for person in people:
        role = " · организатор" if person.id == owner else ""
        wish = " · есть пожелание" if person.has_wishes else ""
        lines.append(f"<li>{escape(person.name)}{role}{wish}</li>")
    return title + f"<ul>{''.join(lines)}</ul>"


def invitation(room, inline_enabled):
    instructions = (
        "Нажмите «Отправить в чат» и выберите карточку приглашения."
        if inline_enabled else "Откройте карточку и перешлите её участникам."
    )
    return (
        heading("Приглашение", icons.LETTER)
        + paragraph(f"<b>{escape(room.title)}</b>\nКод игры · <code>{room.code}</code>")
        + f"<footer>{instructions}</footer>"
    )


def invitation_card(room, custom_text=None):
    title = heading(room.title, icon="")
    if custom_text is not None:
        return title + paragraph(escape(custom_text)) if custom_text else title
    return (
        title
        + paragraph("<b>Приглашение в Тайного Санту</b>")
        + paragraph(event_details(room))
        + "<footer>Вступите в игру, чтобы добавить пожелание к подарку.</footer>"
    )


def wishes(person, own=True):
    title = heading("Мои пожелания" if own else f"Пожелания · {person.name}", icons.GIFT)
    if not person.has_wishes:
        description = "Добавьте идеи для подарка." if own else "Получатель пока не оставил пожеланий."
        return title + paragraph(description)
    if person.wishes.strip() and person.wishes != "-":
        return title + paragraph(escape(person.wishes[:3300]))
    return title


def envelope(room, person):
    return (
        heading("Ваш конверт", icons.LETTER)
        + paragraph(f"Вы дарите подарок\n<b><tg-spoiler>{escape(person.name)}</tg-spoiler></b>")
        + paragraph(event_details(room))
        + f"<footer>{escape(room.title)}</footer>"
    )


def drawn_notification(room, reminder=False):
    return notice(
        "Напоминание о подарке" if reminder else "Конверт готов",
        f"Откройте конверт игры «{escape(room.title)}», чтобы узнать получателя.",
        icons.LETTER,
    )


def settings(room):
    return (
        heading("Настройки игры", icons.SETTINGS)
        + paragraph(f"<b>{escape(room.title)}</b>")
        + paragraph(f"{event_details(room)}\nЗапись до · <b>{deadline(room)}</b>")
    )
