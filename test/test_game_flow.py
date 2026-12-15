import base64
import itertools
import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramConflictError, TelegramForbiddenError
from aiogram.methods import (
    AnswerCallbackQuery, AnswerInlineQuery, EditMessageMedia, EditMessageReplyMarkup, EditMessageText, GetChat,
    GetChatAdministrators, GetChatMember, GetMe, GetUpdates, PinChatMessage, SendMessage, SendPhoto, SendRichMessage,
)
from aiogram.types import BotFullInfo, FSInputFile, InputRichMessageContent, Message, Update

from src.db import db, games, group_data
from src.keyboards.game_kb import GameAction
from src.texts import icons


SCREEN_ICONS = {value for name, value in vars(icons).items() if name.isupper()}


def media_id(photo):
    return Path(photo.path).stem if isinstance(photo, FSInputFile) else photo


def cover_on(view):
    return media_id(view.method.rich_message.media[0].media.media)


class TestTelegram(BaseSession):
    __test__ = False

    def __init__(self):
        super().__init__()
        self.me = BotFullInfo(
            id=123456, is_bot=True, first_name="Конверт", username="DemoKonvertBot",
            can_join_groups=True, can_read_all_group_messages=False,
            supports_guest_queries=False, supports_inline_queries=True,
            needs_inline_query_location=False, can_connect_to_business=False,
            has_main_web_app=False, has_topics_enabled=False, allows_users_to_create_topics=False,
            has_topic_sidebar=False, can_manage_bots=False, supports_join_request_queries=False,
        )
        self.sent = {}
        self.views = {}
        self.inline_answer = None
        self.ids = itertools.count(100)
        self.blocked = set()
        self.reject_rich = set()
        self.reject_inline_rich = False

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("Tests must not fetch files")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, GetMe):
            return self.me
        if isinstance(method, AnswerCallbackQuery):
            return True
        if isinstance(method, AnswerInlineQuery):
            if self.reject_inline_rich and any(
                isinstance(result.input_message_content, InputRichMessageContent) for result in method.results
            ):
                raise TelegramBadRequest(method, "Rich inline contents unavailable in test")
            self.inline_answer = method
            return True
        assert isinstance(method, (SendMessage, EditMessageText, EditMessageMedia, SendPhoto, SendRichMessage)), type(method)
        if isinstance(method, (SendMessage, SendRichMessage, SendPhoto)) and method.chat_id in self.blocked:
            raise TelegramForbiddenError(method, "Bot blocked")
        rich = getattr(method, "rich_message", None)
        if rich and method.chat_id in self.reject_rich:
            raise TelegramBadRequest(method, "Rich content unavailable in test")
        photo = rich.media[0].media.media if rich and rich.media else getattr(method, "photo", None)
        caption = getattr(method, "caption", None)
        if isinstance(method, EditMessageMedia):
            photo = method.media.media
            caption = method.media.caption
        sizes = [{"file_id": media_id(photo), "file_unique_id": media_id(photo), "width": 900, "height": 300}] if photo else None
        blocks = [{"type": "photo", "photo": sizes}] if sizes else []
        message = Message.model_validate({
            "message_id": getattr(method, "message_id", None) or next(self.ids),
            "date": 1700000000,
            "chat": {"id": method.chat_id, "type": "private"},
            "from": self.me.model_dump(),
            "text": getattr(method, "text", None),
            "caption": caption,
            "reply_markup": method.reply_markup,
            "rich_message": {"blocks": blocks} if rich else None,
            "photo": sizes if not rich else None,
        }, context={"bot": bot})
        self.sent[method.chat_id] = message
        markup = method.reply_markup
        if markup:
            buttons = [button for row in markup.inline_keyboard for button in row]
            accents = [button.style for button in buttons if button.style]
            assert accents in ([], ["success"])
            assert all(button.text.split(" ", 1)[0] in SCREEN_ICONS for button in buttons)
        self.views[method.chat_id] = SimpleNamespace(
            text=rich.html if rich else message.text or message.caption,
            reply_markup=markup,
            method=method,
        )
        return message

@pytest.fixture
def database(monkeypatch, tmp_path):
    path = tmp_path / "games.db"
    with sqlite3.connect(path) as seed:
        seed.executescript("""
            CREATE TABLE rooms (room_iden TEXT PRIMARY KEY, status BOOLEAN, admin INTEGER);
            INSERT INTO rooms VALUES ('Старая1234', FALSE, 10);
            CREATE TABLE "Старая1234_mem" (user_id INTEGER PRIMARY KEY, wishes TEXT, photo_id TEXT);
            CREATE TABLE "Старая1234_saint" (saint_user_id INTEGER PRIMARY KEY, reciver_user_id INTEGER);
        """)
    connection = sqlite3.connect(path)
    monkeypatch.setattr(db, "db", connection)
    monkeypatch.setattr(db, "cur", connection.cursor())
    yield path
    db.db.close()


@pytest.mark.asyncio
async def test_two_player_game_through_telegram_dispatcher(database, monkeypatch):
    monkeypatch.setenv("ADMIN_ID", "10")
    monkeypatch.setenv("BOT_TOKEN", "123456:test-token")
    monkeypatch.setenv("CHAT_ID", "")
    from src.app.bot import create_dispatcher
    from src.utilities.presentation import ASSETS, Cover

    assert all((ASSETS / f"{cover.value}-cover.jpg").is_file() for cover in Cover)

    await db.start_db()
    migrated = games.get_room("Старая1234")
    assert migrated.title == "Старая"
    await db.start_db()
    assert games.get_room("Старая1234").code == migrated.code
    assert games.get_invited_room("Старая:1234") == migrated

    session = TestTelegram()
    bot = Bot("123456:test-token", session=session)
    dispatcher = create_dispatcher()
    counter = itertools.count(1)

    async def update(user_id, text=None, action=None, label=None, photo=False, album=None):
        update_id = next(counter)
        sender = {"id": user_id, "is_bot": False, "first_name": {10: "Анна", 20: "Илья <3"}[user_id]}
        chat = {"id": user_id, "type": "private"}
        if action or label:
            previous = session.sent[user_id]
            if label:
                markup = session.views[user_id].reply_markup
                matches = [button for row in markup.inline_keyboard for button in row if button.text.partition(" ")[2] == label]
                assert len(matches) == 1, (label, previous.text)
                data = matches[0].callback_data
            else:
                data = action
            body = {"callback_query": {
                "id": str(update_id), "from": sender, "chat_instance": str(user_id),
                "data": data, "message": previous.model_dump(by_alias=True, exclude_none=True),
            }}
        else:
            body = {"message": {
                "message_id": update_id, "date": 1700000000, "from": sender, "chat": chat, "text": text,
            }}
            if photo:
                body["message"]["photo"] = [{"file_id": "wish-photo", "file_unique_id": "photo", "width": 2, "height": 2}]
            if album:
                body["message"]["media_group_id"] = album
        event = Update.model_validate({"update_id": update_id, **body}, context={"bot": bot})
        await dispatcher.feed_update(bot, event)
        return session.views.get(user_id)

    async def inline_invitation(user_id, query):
        update_id = next(counter)
        event = Update.model_validate({
            "update_id": update_id,
            "inline_query": {
                "id": str(update_id), "from": {"id": user_id, "is_bot": False, "first_name": "Игрок"},
                "query": query, "offset": "",
            },
        }, context={"bot": bot})
        await dispatcher.feed_update(bot, event)
        return session.inline_answer

    session.reject_rich.add(10)
    fallback = await update(10, "/start")
    assert isinstance(fallback.method, SendPhoto)
    assert "<b>Тайный Санта Бот</b>" in fallback.text
    assert fallback.method.reply_markup.inline_keyboard
    assert Path(fallback.method.photo.path).name == "menu-cover.jpg"
    session.reject_rich.clear()
    assert cover_on(await update(10, "/help")) == "help-cover"
    home = await update(10, "/start")
    assert isinstance(home.method, SendRichMessage)
    assert home.method.reply_markup.inline_keyboard[0][0].text == "❄️ Создать игру"
    assert "<h2>Тайный Санта Бот</h2>" in home.text
    assert home.text.startswith('<img src="tg://photo?id=photo"/>')
    assert home.method.rich_message.media[0].media.media == "menu-cover"
    draft = await update(10, label="Создать игру")
    assert isinstance(draft.method, EditMessageText)
    assert draft.method.text is None and "<h2>❄️ Новая игра</h2>" in draft.method.rich_message.html
    assert draft.method.reply_markup.inline_keyboard[0][0].text == "‹ Отмена"
    assert cover_on(draft) == "setup-cover"
    await update(10, photo=True)
    budget = await update(10, "Новогодняя команда 🎄")
    assert "2 из 5" in budget.text and "Бюджет" in budget.text
    await update(10, "/menu")
    await update(10, label="Мои комнаты")
    await update(10, label="Новогодняя команда 🎄")
    assert "2 из 5" in (await update(10, label="Продолжить настройку")).text
    assert "3 из 5" in (await update(10, label="1 000 ₽")).text
    assert "2 из 5" in (await update(10, label="Назад")).text
    assert "3 из 5" in (await update(10, label="1 000 ₽")).text
    assert "Проверьте формат" in (await update(10, "31.11")).text
    assert "4 из 5" in (await update(10, "25.12.2026")).text
    summary = await update(10, label="Оставляем подарки тайно")
    assert "5 из 5" in summary.text and "1 000 ₽" in summary.text and "25 декабря 2026" in summary.text
    assert "Оставляем подарки тайно" in summary.text
    assert "приглашение с кнопкой вступления" in summary.text
    created = await update(10, label="Позже")
    assert "Игра создана" in created.text
    assert "<b>Набор открыт</b> · 0 участников" in created.text
    assert "0 из 0" not in created.text
    assert "Пожелания" not in created.text
    assert created.text.index("Набор открыт") < created.text.index("<hr/>") < created.text.index("Дата ·")
    assert created.text.index("Дата ·") < created.text.index("Бюджет ·") < created.text.index("Формат ·")
    assert created.text.index("Формат ·") < created.text.index("Игра создана")
    assert "<table" not in created.text and "<blockquote>" not in created.text
    assert cover_on(created) == "room-cover"
    assert created.method.reply_markup.inline_keyboard[0][0].text == "✉️ Пригласить"
    room = next(room for room in games.list_rooms(10) if room.title == "Новогодняя команда 🎄")
    assert len(room.code) == 12

    session.reject_rich.add(10)
    compatible_room = await update(10, action=GameAction(action="room", room=room.code).pack())
    assert isinstance(compatible_room.method, SendPhoto)
    assert "Бюджет · <b>1 000 ₽</b>" in compatible_room.text and "Дата · <b>25 декабря 2026</b>" in compatible_room.text
    assert "Формат · <b>Оставляем подарки тайно</b>" in compatible_room.text
    assert "<table" not in compatible_room.text and "<td>" not in compatible_room.text and "<hr" not in compatible_room.text
    session.reject_rich.clear()
    await update(10, label="Участвовать")
    room_message_id = session.sent[10].message_id
    for label, cover in (("Участники", "members-cover"), ("Настройки", "settings-cover")):
        screen = await update(10, label=label)
        assert isinstance(screen.method, EditMessageText) and screen.method.message_id == room_message_id
        assert cover_on(screen) == cover
        returned = await update(10, label="К игре")
        assert isinstance(returned.method, EditMessageText) and returned.method.message_id == room_message_id
        assert cover_on(returned) == "room-cover"
    wish = await update(10, label="Пожелания")
    assert isinstance(wish.method, EditMessageText) and wish.method.message_id == room_message_id
    assert cover_on(wish) == "wishes-cover"
    assert all(button.text.partition(" ")[2] != "Очистить" for row in wish.reply_markup.inline_keyboard for button in row)
    await update(10, label="Добавить пожелание")
    album_rejected = await update(10, photo=True, album="album")
    assert "Альбом не принят" in album_rejected.text
    saved = await update(10, "Книга & чай")
    assert "Пожелание сохранено" in saved.text
    assert [button.text.partition(" ")[2] for button in saved.reply_markup.inline_keyboard[0]] == [
        "К пожеланиям", "В меню",
    ]
    home_from_wishes = await update(10, label="В меню")
    assert isinstance(home_from_wishes.method, EditMessageText)
    assert cover_on(home_from_wishes) == "menu-cover"
    await update(10, label="Мои комнаты")
    await update(10, label=room.title)
    assert cover_on(await update(10, label="Настройки")) == "settings-cover"
    await update(10, label="Дата обмена")
    assert "Проверьте формат" in (await update(10, "31.11")).text
    await update(10, "27.12")
    assert games.get_room(room.code).date == "27.12"
    await update(10, label="Бюджет")
    await update(10, "1 000–1 500")
    assert games.get_room(room.code).price == "1000-1500"
    configured = await update(10, label="К игре")
    assert "1 участник" in configured.text and "<footer>Пожелания · <b>1 из 1</b>" in configured.text
    assert "Бюджет · <b>1 000–1 500 ₽</b>" in configured.text
    assert "Дата · <b>27 декабря</b>" in configured.text
    invitation = await update(10, label="Пригласить")
    assert cover_on(invitation) == "invite-cover"
    buttons = [button for row in invitation.reply_markup.inline_keyboard for button in row]
    copy_button = next(button for button in buttons if button.copy_text)
    share_button = next(button for button in buttons if button.switch_inline_query)
    assert share_button.text == "↗ Отправить в чат"
    link = f"https://t.me/DemoKonvertBot?start=join_{room.code}"
    assert copy_button.copy_text.text == link
    invitation_query = share_button.switch_inline_query
    answer = await inline_invitation(10, invitation_query)
    assert answer.is_personal and answer.cache_time == 0
    result, = answer.results
    assert isinstance(result.input_message_content, InputRichMessageContent)
    assert room.title in result.input_message_content.rich_message.html
    assert "Дата · <b>27 декабря</b>" in result.input_message_content.rich_message.html
    assert result.input_message_content.rich_message.media[0].media.media == "invite-cover"
    join_button, = result.reply_markup.inline_keyboard[0]
    assert join_button.text == "✉️ Вступить в игру" and join_button.url == link and join_button.style == "success"
    assert not (await inline_invitation(20, invitation_query)).results
    session.reject_inline_rich = True
    compatible_result, = (await inline_invitation(10, invitation_query)).results
    assert room.title in compatible_result.input_message_content.message_text
    assert compatible_result.reply_markup == result.reply_markup
    session.reject_inline_rich = False

    forwardable = await update(10, label="Карточка для пересылки")
    assert forwardable.reply_markup == result.reply_markup
    await update(10, action=GameAction(action="invite", room=room.code).pack())

    legacy_payload = base64.urlsafe_b64encode("Старая1234".encode()).decode().rstrip("=")
    assert "Вы в игре" in (await update(20, f"/start join_to_room-{legacy_payload}end_invitation")).text
    assert "Вы в игре" in (await update(20, f"/start join_{room.code}")).text
    await update(20, label="Пожелания")
    await update(20, label="Добавить пожелание")
    await update(20, photo=True)

    await update(10, label="К игре")
    before_draw = await update(10, label="Провести жеребьёвку")
    assert "Всё готово" in before_draw.text and not games.get_room(room.code).drawn
    assert cover_on(before_draw) == "draw-cover"
    draw_button = before_draw.reply_markup.inline_keyboard[0][0].callback_data
    session.blocked.add(20)
    drawn = await update(10, action=draw_button)
    session.blocked.clear()
    assert "1 из 2" in drawn.text
    assert "Жеребьёвка прошла" in drawn.text and "Запись до" not in drawn.text
    assert cover_on(drawn) == "draw-cover"
    result = games.get_room(room.code)
    assert result.drawn and games.recipient(result, 10).id == 20
    assert not (await inline_invitation(10, invitation_query)).results
    assert games.recipient(result, 20).id == 10
    assert "уже распределены" in (await update(10, action=draw_button)).text
    assert games.recipient(games.get_room(room.code), 10).id == 20
    await update(10, action=GameAction(action="reveal", room=room.code).pack())
    target_photo = await update(10, label="Пожелания получателя")
    assert '<img src="tg://photo?id=photo"/>' in target_photo.text
    assert target_photo.method.rich_message.media[0].media.media == "wish-photo"
    status = await update(10, "/status")
    assert "<h2>✦ Статус бота</h2>" in status.text

    db.db.close()
    with sqlite3.connect(database) as reopened:
        monkeypatch.setattr(db, "db", reopened)
        monkeypatch.setattr(db, "cur", reopened.cursor())
        await update(20, "/start")
        rooms = await update(20, label="Мои комнаты")
        assert cover_on(rooms) == "games-cover" and "Мои комнаты" in rooms.text
        await update(20, label="Новогодняя команда 🎄")
        opened = await update(20, label="Открыть конверт")
        assert "<tg-spoiler>Анна</tg-spoiler>" in opened.text
        assert "<h2>✉️ Ваш конверт</h2>" in opened.text
        assert cover_on(opened) == "reveal-cover"
        target = await update(20, label="Пожелания получателя")
        assert "Книга &amp; чай" in target.text
        assert games.recipient(games.get_room(room.code), 20).id == 10
    await dispatcher.storage.close()


@pytest.mark.asyncio
async def test_group_events_and_snowballs_through_telegram_dispatcher(database, monkeypatch):
    monkeypatch.setenv("ADMIN_ID", "10")
    monkeypatch.setenv("BOT_TOKEN", "123456:test-token")
    monkeypatch.setenv("CHAT_ID", "")
    from src.app.bot import create_dispatcher
    from src.handlers import admin_command, debug, game, groups
    from src.utilities import group_announcements as announce

    # The application attaches its singleton routers once per process.
    for module in (admin_command, debug, game, groups):
        monkeypatch.setattr(module.router, "_parent_router", None)

    def stamp(day, hour=18):
        return int(datetime(2026, 12, day, hour, tzinfo=ZoneInfo("Europe/Moscow")).timestamp())

    clock = SimpleNamespace(now=stamp(20))
    for module in (game, games, group_data, groups, announce):
        monkeypatch.setattr(module, "time", lambda: clock.now)
    await db.start_db()
    room = games.create_room("Ёлка & друзья", 10, setup_step="group")
    assert room.snowballs and games.get_room("Старая1234").snowballs
    address = -100123456

    class GroupTelegram(TestTelegram):
        def __init__(self):
            super().__init__()
            self.actions = []
            self.admins = set()

        async def make_request(self, bot, method, timeout=None):
            self.actions.append(method)
            if isinstance(method, GetChatAdministrators):
                return [SimpleNamespace(user=SimpleNamespace(id=admin)) for admin in self.admins]
            if isinstance(method, GetChatMember):
                return SimpleNamespace(status="member")
            if isinstance(method, GetChat):
                return SimpleNamespace(permissions=SimpleNamespace(can_send_messages=True))
            if isinstance(method, (PinChatMessage, EditMessageReplyMarkup)):
                return True
            return await super().make_request(bot, method, timeout)

    session = GroupTelegram()
    bot = Bot("123456:test-token", session=session)
    dispatcher = create_dispatcher()
    ids = itertools.count(1)

    async def update(user_id, text=None, action=None, *, label=None, value="", group=False):
        number = next(ids)
        sender = {"id": user_id, "is_bot": False, "first_name": {10: "Никита <3", 20: "Маша @team"}.get(user_id, "Гость")}
        chat = {"id": address, "type": "supergroup", "title": "Наш чат"} if group else {"id": user_id, "type": "private"}
        if label or action:
            if label:
                markup = session.views[user_id].reply_markup
                button, = (
                    button for row in markup.inline_keyboard for button in row
                    if button.text.partition(" ")[2] == label
                )
                data = button.callback_data
            else:
                data = GameAction(action=action, room=room.code, value=value).pack()
            payload = {"callback_query": {
                "id": str(number), "from": sender, "chat_instance": str(user_id), "data": data,
                "message": session.sent[user_id].model_dump(by_alias=True, exclude_none=True),
            }}
        else:
            message = {"message_id": number, "date": clock.now, "from": sender, "chat": chat, "text": text}
            if group:
                message.update(message_thread_id=321, is_topic_message=True)
            payload = {"message": message}
        event = Update.model_validate({"update_id": number, **payload}, context={"bot": bot})
        await dispatcher.feed_update(bot, event)
        return session.views.get(user_id)

    def posts():
        return [
            item for item in session.actions if isinstance(item, (SendMessage, SendPhoto)) and item.chat_id == address
        ]

    def button_actions(view):
        return {
            GameAction.unpack(button.callback_data).action
            for row in view.reply_markup.inline_keyboard for button in row
            if button.callback_data
        }

    def button_rows(view):
        return [
            [GameAction.unpack(button.callback_data).action for button in row]
            for row in view.reply_markup.inline_keyboard
        ]

    home = await update(10, "/start")
    assert button_actions(home).isdisjoint({"groups", "group", "group_link"})
    await update(10, label="Мои комнаты")
    room_view = await update(10, label=room.title)
    assert "setup" in button_actions(room_view)
    assert button_actions(room_view).isdisjoint({"group", "group_link"})
    assert "Дата · <b>Не указана</b>" in room_view.text
    assert "Бюджет · <b>Не указан</b>" in room_view.text
    await update(10, action="opt_in")
    await update(10, action="deadline")
    await update(10, "24.12.2026 18:00")
    assert games.get_room(room.code).deadline == stamp(24)
    await update(10, action="date")
    await update(10, "26.12.2026")
    await update(10, action="price")
    await update(10, "1500")
    await update(10, label="К игре")
    link_view = await update(10, label="Продолжить настройку")
    assert "5 из 5" in link_view.text
    setup_message_id = session.sent[10].message_id
    picker = link_view.reply_markup.inline_keyboard[0][0]
    assert picker.style == "success" and picker.callback_data is None
    group_url = urlsplit(picker.url)
    assert group_url.netloc == "t.me" and group_url.path == "/DemoKonvertBot"
    group_payload = parse_qs(group_url.query)["startgroup"][0]
    fallback = link_view.reply_markup.inline_keyboard[1][0].copy_text.text
    assert fallback == f"/santa_link@DemoKonvertBot {group_payload.removeprefix('group_')}"
    session.admins = {20}
    await update(20, f"/start@DemoKonvertBot {group_payload}", group=True)
    assert group_data.get_group(room.key) is None
    rejected = await update(10, f"/start@DemoKonvertBot {group_payload}", group=True)
    assert "быть администратором" in rejected.text
    session.admins = {10}
    calls_before_binding = len(session.actions)
    completed = await update(10, f"/start@DemoKonvertBot {group_payload}", group=True)
    assert "Игра готова" in completed.text and "Наш чат" in completed.text
    assert isinstance(completed.method, EditMessageMedia) and completed.method.message_id == setup_message_id
    assert completed.reply_markup.inline_keyboard[0][0].text == f"{icons.SNOW} Открыть комнату"
    assert not any(
        isinstance(method, (SendMessage, SendPhoto, SendRichMessage)) and method.chat_id == 10
        for method in session.actions[calls_before_binding:]
    )
    assert group_data.get_group(room.key).thread_id == 321
    assert group_data.link_room(group_payload.removeprefix("group_")) is None
    assert games.get_room(room.code).setup_step is None
    assert not posts()

    linked_room = await update(10, label="Открыть комнату")
    assert button_rows(linked_room) == [["invite"], ["members", "wish"], ["games", "settings"]]
    await update(10, label="Настройки")
    assert "<b>Наш чат</b>" in (await update(10, label="Группа и снежки")).text

    await announce.process_jobs(bot)
    post, = posts()
    assert isinstance(post, SendPhoto) and media_id(post.photo) == "invite-cover"
    assert post.message_thread_id == 321 and "1 500 ₽" in post.caption and "Ёлка &amp; друзья" in post.caption
    assert "Встречаемся лично" in post.caption
    assert post.reply_markup.inline_keyboard[0][0].url.endswith(f"start=join_{room.code}")
    await announce.process_jobs(bot)
    assert posts() == [post]
    same_group_link = await update(10, action="group_link")
    fallback = same_group_link.reply_markup.inline_keyboard[1][0].copy_text.text
    standalone = await update(10, fallback, group=True)
    assert isinstance(standalone.method, SendMessage) and "привязана" in standalone.text
    await announce.process_jobs(bot)
    assert posts() == [post]
    card_id = group_data.get_group(room.key).card_id
    await update(10, action="group_pin")
    assert any(isinstance(item, PinChatMessage) and item.message_id == card_id for item in session.actions)
    player_view = await update(20, f"/start join_{room.code}")
    assert any("Кинуть снежок" in button.text for row in player_view.reply_markup.inline_keyboard for button in row)
    assert button_actions(player_view).isdisjoint({"group", "group_link"})
    organizer_view = await update(10, action="room")
    assert button_rows(organizer_view) == [
        ["draw_check"], ["invite", "members"], ["wish", "snow"], ["games", "settings"],
    ]
    await announce.process_jobs(bot)
    invitation, joined = posts()
    assert invitation is post
    assert joined.message_thread_id == 321 and "Маша ＠team" in joined.text and "Ёлка &amp; друзья" in joined.text
    card_edit = next(
        method for method in reversed(session.actions)
        if isinstance(method, EditMessageMedia) and method.chat_id == address
    )
    assert card_edit.message_id == card_id
    assert media_id(card_edit.media.media) == "invite-cover"
    assert "2 участника" in card_edit.media.caption
    assert card_edit.reply_markup.inline_keyboard[0][0].url.endswith(f"start=join_{room.code}")

    await update(20, f"/start join_{room.code}")
    await announce.process_jobs(bot)
    assert posts() == [invitation, joined]

    monkeypatch.setattr(groups, "random", lambda: 0.1)
    await update(10, action="snow")
    hit = posts()[-1]
    assert hit.text.splitlines() == [
        f"{icons.SNOW} В воздухе просвистел снежок!",
        "<b>Никита &lt;3 → Маша ＠team</b>",
        f"{icons.TARGET} Прямо в цель!",
    ]
    assert hit.reply_markup.inline_keyboard[0][0].url.endswith(f"start=snow_{room.code}")
    await update(20, f"/start snow_{room.code}")
    await update(20, action="snow")
    assert posts()[-1] is hit
    assert "через" in session.actions[-1].text
    clock.now += 61
    await update(10, action="snow")
    assert posts()[-1] is hit
    monkeypatch.setattr(groups, "random", lambda: 0.9)
    await update(20, action="snow")
    assert posts()[-1].text.splitlines() == [
        f"{icons.SNOW} В воздухе просвистел снежок!",
        "<b>Маша ＠team → Никита &lt;3</b>",
        f"{icons.FLURRY} Мимо! Снежок улетел в сугроб.",
    ]
    await update(10, action="snow_toggle", value="off")
    assert not games.get_room(room.code).snowballs
    await update(10, action="snow")
    assert "недоступны" in session.actions[-1].text
    await update(10, action="snow_toggle", value="on")

    db.db.close()
    connection = sqlite3.connect(database)
    monkeypatch.setattr(db, "db", connection)
    monkeypatch.setattr(db, "cur", connection.cursor())
    await db.start_db()
    clock.now = stamp(23)
    await announce.process_jobs(bot)
    assert "Запись скоро закроется" in posts()[-1].text
    sent = len(posts())
    await announce.process_jobs(bot)
    assert len(posts()) == sent
    clock.now = stamp(24)
    await announce.process_jobs(bot)
    assert "Запись закрыта" in session.views[address].text and session.views[address].reply_markup is None
    assert media_id(session.views[address].method.media.media) == "closed-cover"
    closed = await update(20, action="room")
    assert "Запись закрыта" in closed.text and "Ждём жеребьёвку." in closed.text
    assert "Запись до" not in closed.text and "Запись закрылась" in closed.text
    assert cover_on(closed) == "closed-cover"
    late_view = await update(30, f"/start join_{room.code}")
    assert "Срок записи" in late_view.text and games.member(room, 30) is None

    await update(10, action="draw", value=games.participant_version(games.members(room)))
    assert games.get_room(room.code).drawn
    session.blocked.add(address)
    await announce.process_jobs(bot)
    session.blocked.clear()
    assert "поставлен в очередь" in (await update(10, action="group_publish")).text
    await announce.process_jobs(bot)
    draw = posts()[-1]
    assert "Жеребьёвка прошла" in draw.text and "Маша" not in draw.text and "Никита" not in draw.text
    assert draw.reply_markup.inline_keyboard[0][0].url.endswith(f"start=envelope_{room.code}")
    assert "уже опубликован" in (await update(10, action="group_publish")).text
    assert "Маша" in (await update(10, f"/start envelope_{room.code}")).text
    assert "Комната недоступна" in (await update(30, f"/start envelope_{room.code}")).text
    clock.now = stamp(25)
    await announce.process_jobs(bot)
    assert "Завтра обмен подарками" in posts()[-1].text
    await update(10, action="group_unbind")
    assert group_data.get_group(room.key) is None
    assert any(isinstance(item, EditMessageReplyMarkup) and item.message_id == card_id for item in session.actions)
    drawn_room = await update(10, label="К игре")
    assert button_rows(drawn_room)[0] == ["reveal"]
    assert button_actions(drawn_room).isdisjoint({"group", "group_link"})
    clock.now = stamp(26, 0)
    await update(10, label="Настройки")
    await update(10, label="Группа и снежки")
    link_view = await update(10, label="Привязать группу")
    group_url = link_view.reply_markup.inline_keyboard[0][0].url
    group_payload = parse_qs(urlsplit(group_url).query)["startgroup"][0]
    sent = len(posts())
    await update(10, f"/start@DemoKonvertBot {group_payload}", group=True)
    await announce.process_jobs(bot)
    assert len(posts()) == sent + 1
    drawn_card = posts()[-1]
    assert isinstance(drawn_card, SendPhoto) and "Жеребьёвка прошла" in drawn_card.caption
    assert media_id(drawn_card.photo) == "draw-cover"
    assert drawn_card.reply_markup.inline_keyboard[0][0].url.endswith(f"start=envelope_{room.code}")
    await dispatcher.storage.close()
    await bot.session.close()


@pytest.mark.asyncio
async def test_new_participants_are_announced_without_a_published_invitation(database, monkeypatch):
    monkeypatch.setenv("ADMIN_ID", "10")
    from src.utilities import group_announcements as announce

    clock = SimpleNamespace(now=1_800_000_000)
    monkeypatch.setattr(group_data, "time", lambda: clock.now)
    await db.start_db()
    room = games.create_room("Сбор & друзья", 10)
    assert games.join(room, 10) == "joined"
    # Existing rooms can have a linked group from before automatic publishing.
    with db.db:
        db.cur.execute("INSERT INTO room_groups VALUES (?, ?, ?, ?, NULL)", (room.key, -10001, "Ёлка", 321))
    assert group_data.get_group(room.key).card_id is None

    for user_id, name in ((20, "Аня <3"), (30, "Илья")):
        await db.add_user(SimpleNamespace(id=user_id, first_name=name, last_name=None, username=None))
        assert games.join(room, user_id) == "joined"

    posts = []

    async def send_message(chat_id, text, *, message_thread_id, **kwargs):
        assert chat_id == -10001 and message_thread_id == 321
        posts.append(text)

    bot = SimpleNamespace(send_message=send_message)
    await announce.process_jobs(bot, now=clock.now)
    assert len(posts) == 2
    assert "Аня &lt;3" in posts[0] and "Илья" in posts[1]
    assert all("Сбор &amp; друзья" in post for post in posts)

    clock.now += 60
    assert games.leave(room, 20)
    assert games.join(room, 20) == "joined"
    await announce.process_jobs(bot, now=clock.now)
    assert len(posts) == 2


@pytest.mark.asyncio
async def test_draw_rolls_back_pairs_and_room_status(database):
    await db.start_db()
    room = games.create_room("Гости у ёлки", 10)
    games.join(room, 10)
    games.join(room, 20)
    version = games.participant_version(games.members(room))
    games.join(room, 30)
    assert games.draw(room, 10, version) == ("changed", ())
    assert games.draw(room, 20, version) == ("forbidden", ())
    version = games.participant_version(games.members(room))
    table = db.room_table(room.key, "saint")
    db.cur.execute(f"""CREATE TRIGGER reject_draw BEFORE INSERT ON {table}
                       WHEN NEW.saint_user_id = 20 BEGIN SELECT RAISE(ABORT, 'test write failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        games.draw(room, 10, version)
    assert not games.get_room(room.code).drawn
    assert db.cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    db.cur.execute("DROP TRIGGER reject_draw")
    assert games.draw(room, 10, version)[0] == "drawn"
    assert games.draw(room, 10, version) == ("already", ())


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_job", [False, True])
async def test_late_draw_releases_the_exchange_reminder_once(database, monkeypatch, legacy_job):
    monkeypatch.setenv("ADMIN_ID", "10")
    from src.utilities import group_announcements as announce

    def at(day, hour):
        return int(datetime(2026, 12, day, hour, tzinfo=ZoneInfo("Europe/Moscow")).timestamp())

    clock = SimpleNamespace(now=at(24, 12))
    for module in (games, group_data, announce):
        monkeypatch.setattr(module, "time", lambda: clock.now)
    await db.start_db()
    room = games.create_room("Гости у ёлки", 10)
    await db.update_room_settings(room.key, event_time="26.12.2026")
    room = games.get_room(room.code)
    assert games.join(room, 10) == games.join(room, 20) == "joined"
    assert group_data.bind(room, group_data.new_link(room.key), -10001, "Ёлка", None)
    if legacy_job:
        with db.db:
            db.cur.execute(
                """INSERT OR REPLACE INTO group_jobs
                   (room_iden, kind, revision, scheduled_at, due, expires, done)
                   VALUES (?, 'exchange', 'legacy', ?, ?, ?, 1)""",
                (room.key, at(25, 18), at(25, 18), at(26, 0)),
            )

    session = TestTelegram()
    async with Bot("123456:test-token", session=session) as bot:
        posts = []
        make_request = session.make_request

        async def record_posts(bot, method, timeout=None):
            if isinstance(method, (SendMessage, SendPhoto)) and method.chat_id == -10001:
                posts.append(method.text if isinstance(method, SendMessage) else method.caption)
            return await make_request(bot, method, timeout)

        monkeypatch.setattr(session, "make_request", record_posts)
        await announce.process_jobs(bot)
        assert len(posts) == 1 and "Набор открыт" in posts[0]
        posts.clear()
        clock.now = at(25, 18)
        await announce.process_jobs(bot)
        assert not posts

        clock.now = at(25, 19)
        assert games.draw(room, 10, games.participant_version(games.members(room)))[0] == "drawn"
        await announce.process_jobs(bot)
        assert len(posts) == 2
        assert "Жеребьёвка прошла" in posts[0]
        assert "Завтра обмен подарками" in posts[1]
        await announce.process_jobs(bot)
        assert len(posts) == 2


@pytest.mark.asyncio
async def test_polling_health_requires_a_successful_get_updates(database, monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_ID", "10")
    from src.app import bot as app

    marker = tmp_path / "polling-ready"
    marker.touch()
    monkeypatch.setenv("BOT_HEALTH_FILE", str(marker))

    class PollingSession(TestTelegram):
        reject_updates = True

        async def make_request(self, bot, method, timeout=None):
            if isinstance(method, GetUpdates):
                if self.reject_updates:
                    raise TelegramConflictError(method, "Another poller is active")
                return []
            return await super().make_request(bot, method, timeout)

    session = PollingSession()
    monkeypatch.setattr(app, "Bot", lambda token, **kwargs: Bot(token, session=session, **kwargs))

    async def poll(bot, **kwargs):
        assert not marker.exists()
        await bot.get_me()
        assert not marker.exists()
        with pytest.raises(TelegramConflictError):
            await bot.get_updates()
        assert not marker.exists()
        session.reject_updates = False
        assert await bot.get_updates() == []
        assert marker.is_file()
        marker.unlink()
        assert await bot.get_updates() == []
        assert marker.is_file()

    monkeypatch.setattr(app, "create_dispatcher", lambda: SimpleNamespace(start_polling=poll))
    await app.run_bot("123456:test-token")
