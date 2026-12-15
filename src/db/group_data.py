import secrets
from dataclasses import dataclass
from time import time

from src.db import db
from src.utilities.room_time import DAY, exchange_window


@dataclass(frozen=True)
class Group:
    chat_id: int
    title: str
    thread_id: int | None
    card_id: int | None


@dataclass(frozen=True)
class Job:
    room_key: str
    kind: str
    revision: str
    expires: int | None


def create_tables():
    db.cur.executescript("""
        CREATE TABLE IF NOT EXISTS room_groups (
            room_iden TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, title TEXT NOT NULL,
            thread_id INTEGER, card_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS group_links (
            room_iden TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, expires INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS group_link_messages (
            token TEXT PRIMARY KEY, message_id INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS group_jobs (
            room_iden TEXT, kind TEXT, revision TEXT NOT NULL, scheduled_at INTEGER NOT NULL,
            due INTEGER NOT NULL, expires INTEGER, done INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (room_iden, kind)
        );
        CREATE TABLE IF NOT EXISTS snowball_players (
            room_iden TEXT, user_id INTEGER, until INTEGER NOT NULL,
            PRIMARY KEY (room_iden, user_id)
        );
        CREATE TABLE IF NOT EXISTS snowball_chats (
            chat_id INTEGER PRIMARY KEY, until INTEGER NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS clean_room_groups AFTER DELETE ON rooms
        BEGIN
            DELETE FROM room_groups WHERE room_iden = OLD.room_iden;
            DELETE FROM group_links WHERE room_iden = OLD.room_iden;
            DELETE FROM group_jobs WHERE room_iden = OLD.room_iden;
            DELETE FROM snowball_players WHERE room_iden = OLD.room_iden;
        END;
        CREATE TRIGGER IF NOT EXISTS clean_group_link_message AFTER DELETE ON group_links
        BEGIN
            DELETE FROM group_link_messages WHERE token = OLD.token;
        END;
    """)


def get_group(key):
    row = db.cur.execute(
        "SELECT chat_id, title, thread_id, card_id FROM room_groups WHERE room_iden = ?", (key,)
    ).fetchone()
    return Group(*row) if row else None


def new_link(key):
    token = secrets.token_urlsafe(18)
    with db.db:
        db.cur.execute("DELETE FROM group_links WHERE room_iden = ?", (key,))
        db.cur.execute("INSERT INTO group_links VALUES (?, ?, ?)", (key, token, int(time()) + 900))
    return token


def save_setup_message(token, message_id):
    with db.db:
        db.cur.execute(
            """INSERT INTO group_link_messages (token, message_id)
               SELECT token, ? FROM group_links WHERE token = ?
               ON CONFLICT (token) DO UPDATE SET message_id = excluded.message_id""",
            (message_id, token),
        )


def setup_message_for(token):
    row = db.cur.execute("SELECT message_id FROM group_link_messages WHERE token = ?", (token,)).fetchone()
    return row[0] if row else None


def link_room(token):
    row = db.cur.execute(
        "SELECT room_iden FROM group_links WHERE token = ? AND expires > ?", (token, time())
    ).fetchone()
    return row[0] if row else None


def bind(room, token, chat_id, title, thread_id):
    with db.db:
        db.cur.execute("BEGIN IMMEDIATE")
        if link_room(token) != room.key:
            return False
        old = get_group(room.key)
        new_target = old is None or (old.chat_id, old.thread_id) != (chat_id, thread_id)
        if new_target:
            db.cur.execute("DELETE FROM group_jobs WHERE room_iden = ?", (room.key,))
            db.cur.execute(
                "INSERT OR REPLACE INTO room_groups VALUES (?, ?, ?, ?, NULL)",
                (room.key, chat_id, title, thread_id),
            )
            sync_schedule(room)
        else:
            db.cur.execute("UPDATE room_groups SET title = ? WHERE room_iden = ?", (title, room.key))
        if new_target or old.card_id is None:
            _schedule(room.key, "publish", int(time()), replace=True)
        db.cur.execute(
            "UPDATE rooms SET setup_step = NULL WHERE room_iden = ? AND setup_step = 'group'",
            (room.key,),
        )
        db.cur.execute("DELETE FROM group_links WHERE room_iden = ?", (room.key,))
    return True


def disconnect(key):
    with db.db:
        db.cur.execute("DELETE FROM room_groups WHERE room_iden = ?", (key,))
        db.cur.execute("DELETE FROM group_links WHERE room_iden = ?", (key,))
        db.cur.execute("DELETE FROM group_jobs WHERE room_iden = ?", (key,))


def set_card(key, card_id):
    db.cur.execute("UPDATE room_groups SET card_id = ? WHERE room_iden = ?", (card_id, key))


def set_deadline(key, deadline, zone):
    db.cur.execute("UPDATE rooms SET registration_until = ?, time_zone = ? WHERE room_iden = ?", (deadline, zone, key))


def set_snowballs(key, enabled):
    with db.db:
        db.cur.execute("UPDATE rooms SET snowballs_enabled = ? WHERE room_iden = ?", (enabled, key))


def _schedule(key, kind, scheduled_at, expires=None, *, due=None, replace=False):
    db.cur.execute("""
        INSERT INTO group_jobs (room_iden, kind, revision, scheduled_at, due, expires)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (room_iden, kind) DO UPDATE SET revision = excluded.revision,
            scheduled_at = excluded.scheduled_at, due = excluded.due, expires = excluded.expires, done = 0
        WHERE group_jobs.scheduled_at <> excluded.scheduled_at
            OR group_jobs.expires IS NOT excluded.expires OR ?
    """, (key, kind, secrets.token_hex(8), scheduled_at, scheduled_at if due is None else due, expires, replace))


def refresh_card(key):
    group = get_group(key)
    if group and group.card_id is not None:
        _schedule(key, "card", int(time()), replace=True)


def record_join(key, user_id):
    if get_group(key) is None:
        return
    refresh_card(key)
    kind = f"join:{user_id}"
    if db.cur.execute(
        "SELECT 1 FROM group_jobs WHERE room_iden = ? AND kind = ?", (key, kind),
    ).fetchone() is None:
        _schedule(key, kind, int(time()))


def record_draw(room):
    if get_group(room.key):
        refresh_card(room.key)
        request_draw(room.key)
        # Replace legacy reminders that were marked done while the draw was still pending.
        sync_schedule(room, replace_exchange=True)


def request_draw(key):
    result = db.cur.execute(
        "SELECT done FROM group_jobs WHERE room_iden = ? AND kind = 'draw'", (key,)
    ).fetchone()
    if result and result[0] != 2:
        return "sent" if result[0] else "pending"
    now = int(time())
    _schedule(key, "draw", now, now + 2 * DAY, replace=True)
    return "queued"


def sync_schedule(room, *, exchange=True, now=None, replace_exchange=False):
    group = get_group(room.key)
    if group is None:
        return
    now = int(time()) if now is None else now
    if not room.drawn and group.card_id is not None and room.deadline is not None:
        # A newly published invitation already shows the deadline. Skip a
        # redundant reminder if the 24-hour window has already started.
        due = room.deadline - DAY
        if due > now:
            _schedule(room.key, "registration", due, room.deadline)
        else:
            db.cur.execute("""DELETE FROM group_jobs WHERE room_iden = ? AND kind = 'registration'
                              AND expires IS NOT ?""", (room.key, room.deadline))
        _schedule(room.key, "close_card", room.deadline)
    else:
        db.cur.execute("DELETE FROM group_jobs WHERE room_iden = ? AND kind IN ('registration', 'close_card')", (room.key,))
    if exchange:
        window = exchange_window(room.date, room.zone, now) if room.drawn else None
        if window:
            scheduled_at, expires = window
            if now < expires:
                _schedule(room.key, "exchange", scheduled_at, expires, due=max(now, scheduled_at), replace=replace_exchange)
                return
        db.cur.execute("DELETE FROM group_jobs WHERE room_iden = ? AND kind = 'exchange'", (room.key,))


def due_jobs(now):
    return [Job(*row) for row in db.cur.execute(
        """SELECT room_iden, kind, revision, expires FROM group_jobs
           WHERE NOT done AND due <= ? ORDER BY due, kind LIMIT 50""", (now,)
    ).fetchall()]


def is_current(job):
    return db.cur.execute(
        "SELECT 1 FROM group_jobs WHERE room_iden = ? AND kind = ? AND revision = ? AND NOT done",
        (job.room_key, job.kind, job.revision),
    ).fetchone() is not None


def finish(job, retry_at=None, *, failed=False):
    with db.db:
        if retry_at is None:
            db.cur.execute(
                "UPDATE group_jobs SET done = ? WHERE room_iden = ? AND kind = ? AND revision = ?",
                (2 if failed else 1, job.room_key, job.kind, job.revision),
            )
        else:
            db.cur.execute(
                "UPDATE group_jobs SET due = ? WHERE room_iden = ? AND kind = ? AND revision = ?",
                (retry_at, job.room_key, job.kind, job.revision),
            )


def reserve_throw(key, chat_id, user_id, now):
    with db.db:
        db.cur.execute("BEGIN IMMEDIATE")
        player = db.cur.execute(
            "SELECT until FROM snowball_players WHERE room_iden = ? AND user_id = ?", (key, user_id)
        ).fetchone()
        chat = db.cur.execute("SELECT until FROM snowball_chats WHERE chat_id = ?", (chat_id,)).fetchone()
        wait = max((row[0] - now for row in (player, chat) if row), default=0)
        if wait > 0:
            return wait
        db.cur.execute("DELETE FROM snowball_players WHERE until <= ?", (now,))
        db.cur.execute("DELETE FROM snowball_chats WHERE until <= ?", (now,))
        db.cur.execute("INSERT INTO snowball_players VALUES (?, ?, ?)", (key, user_id, now + 900))
        db.cur.execute("INSERT INTO snowball_chats VALUES (?, ?)", (chat_id, now + 60))
    return 0


def cancel_throw(key, chat_id, user_id, now):
    with db.db:
        db.cur.execute(
            "DELETE FROM snowball_players WHERE room_iden = ? AND user_id = ? AND until = ?",
            (key, user_id, now + 900),
        )
        db.cur.execute("DELETE FROM snowball_chats WHERE chat_id = ? AND until = ?", (chat_id, now + 60))
