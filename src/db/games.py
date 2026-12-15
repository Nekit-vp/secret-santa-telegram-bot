import re
from dataclasses import dataclass
from hashlib import blake2s
from time import time

from src.db import db, group_data
from src.utilities.utils import randomize_members


@dataclass(frozen=True)
class Room:
    key: str
    code: str
    title: str
    drawn: bool
    owner: int
    price: str
    date: str
    exchange: str
    deadline: int | None
    zone: str
    snowballs: bool
    setup_step: str | None = None

    @property
    def registration_closed(self):
        return self.drawn or (self.deadline is not None and self.deadline <= time())


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    wishes: str
    photo: str | None

    @property
    def has_wishes(self):
        return bool(self.photo or (self.wishes.strip() and self.wishes != "-"))


ROOM_FIELDS = (
    "rooms.room_iden, invite_code, display_name, status, admin, gift_price_range, event_time, "
    "exchange_type, registration_until, time_zone, snowballs_enabled, setup_step"
)
SETUP_FIELDS = {"price": "gift_price_range", "date": "event_time", "exchange": "exchange_type"}


def _room(row):
    if row:
        key, code, title, drawn, owner, price, date, exchange, deadline, zone, snowballs, setup_step = row
        return Room(key, code, title, bool(drawn), owner, price, date, exchange, deadline, zone, bool(snowballs), setup_step)
    return None


def get_room(reference):
    return _room(db.cur.execute(
        f"SELECT {ROOM_FIELDS} FROM rooms WHERE invite_code = ? OR room_iden = ?",
        (reference.upper(), reference),
    ).fetchone())


def get_invited_room(value):
    value = value.strip()
    if ":" in value:
        name, _, number = value.rpartition(":")
        if not name or not re.fullmatch(r"[0-9]{4}", number):
            return None
        return get_room(name + number)
    return get_room(value)


def create_room(title, owner, *, setup_step=None):
    title = title.strip()
    if not 1 <= len(title) <= 50 or not title.isprintable():
        return None
    code = db.new_room_code()
    db.insert_room(f"room_{code}", owner, title, code, setup_step=setup_step)
    return get_room(code)


def change_setup(room, next_step, *, value=None):
    settings = "setup_step = ?"
    values = [next_step]
    if value is not None:
        settings += f", {SETUP_FIELDS[room.setup_step]} = ?"
        values.append(value)
    with db.db:
        updated = db.cur.execute(
            f"""UPDATE rooms SET {settings}
                WHERE room_iden = ? AND admin = ? AND setup_step = ? AND NOT status""",
            (*values, room.key, room.owner, room.setup_step),
        ).rowcount
        if updated and value is not None:
            group_data.refresh_card(room.key)
    return get_room(room.key)


def list_rooms(user_id):
    rows = db.cur.execute(
        f"""SELECT {ROOM_FIELDS} FROM rooms JOIN user_rooms
            ON user_rooms.room_iden = rooms.room_iden
            WHERE tg_id = ? AND (is_admin OR is_member)
            ORDER BY status, rooms.rowid DESC""",
        (user_id,),
    ).fetchall()
    return [_room(row) for row in rows]


def _member(row):
    if row:
        user_id, first, last, wishes, photo = row
        return Member(user_id, " ".join(part for part in (first, last) if part) or "Участник", wishes or "", photo)
    return None


def members(room):
    table = db.room_table(room.key, "mem")
    rows = db.cur.execute(
        f"""SELECT user_id, first_name, last_name, wishes, photo_id
            FROM {table} LEFT JOIN users ON user_id = tg_id ORDER BY user_id"""
    ).fetchall()
    return [_member(row) for row in rows]


def member(room, user_id):
    table = db.room_table(room.key, "mem")
    return _member(db.cur.execute(
        f"""SELECT user_id, first_name, last_name, wishes, photo_id
            FROM {table} LEFT JOIN users ON user_id = tg_id WHERE user_id = ?""",
        (user_id,),
    ).fetchone())


def join(room, user_id):
    table = db.room_table(room.key, "mem")
    with db.db:
        db.cur.execute("BEGIN IMMEDIATE")
        current = get_room(room.code)
        if current is None:
            return "missing"
        if member(current, user_id) is not None:
            return "existing"
        if current.registration_closed:
            return "closed"
        db.cur.execute(f"INSERT INTO {table} (user_id, wishes) VALUES (?, '-')", (user_id,))
        db.cur.execute(
            """INSERT INTO user_rooms (tg_id, room_iden, is_member) VALUES (?, ?, TRUE)
               ON CONFLICT (tg_id, room_iden) DO UPDATE SET is_member = TRUE""",
            (user_id, room.key),
        )
        group_data.record_join(room.key, user_id)
    return "joined"


def leave(room, user_id):
    with db.db:
        db.cur.execute("BEGIN IMMEDIATE")
        current = get_room(room.code)
        if current is None or current.drawn:
            return False
        table = db.room_table(room.key, "mem")
        db.cur.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        db.cur.execute(
            "UPDATE user_rooms SET is_member = FALSE WHERE room_iden = ? AND tg_id = ?",
            (room.key, user_id),
        )
        group_data.refresh_card(room.key)
        db.cur.execute(
            "DELETE FROM user_rooms WHERE room_iden = ? AND tg_id = ? AND NOT is_admin",
            (room.key, user_id),
        )
    return True


def delete_room(room, user_id):
    if room.owner != user_id:
        return
    with db.db:
        db.cur.execute("DELETE FROM user_rooms WHERE room_iden = ?", (room.key,))
        db.cur.execute("DELETE FROM rooms WHERE room_iden = ?", (room.key,))
        db.cur.execute(f"DROP TABLE IF EXISTS {db.room_table(room.key, 'mem')}")
        db.cur.execute(f"DROP TABLE IF EXISTS {db.room_table(room.key, 'saint')}")


def participant_version(people):
    ids = ",".join(str(person.id) for person in people)
    return blake2s(ids.encode(), digest_size=8).hexdigest()


def draw(room, user_id, expected_participants):
    with db.db:
        db.cur.execute("BEGIN IMMEDIATE")
        current = get_room(room.code)
        if current is None or current.owner != user_id:
            return "forbidden", ()
        if current.drawn:
            return "already", ()
        people = members(current)
        if len(people) < 2:
            return "too_few", ()
        if expected_participants != participant_version(people):
            return "changed", ()
        participant_ids = [person.id for person in people]
        pairs = randomize_members(participant_ids)
        table = db.room_table(room.key, "saint")
        db.cur.executemany(
            f"INSERT INTO {table} (saint_user_id, reciver_user_id) VALUES (?, ?)", pairs.items()
        )
        db.cur.execute("UPDATE rooms SET status = TRUE WHERE room_iden = ?", (room.key,))
        group_data.record_draw(get_room(room.key))
    return "drawn", participant_ids


def recipient(room, giver):
    if not room.drawn or member(room, giver) is None:
        return None
    table = db.room_table(room.key, "saint")
    row = db.cur.execute(f"SELECT reciver_user_id FROM {table} WHERE saint_user_id = ?", (giver,)).fetchone()
    if not row:
        return None
    target_id = row[0]
    target = member(room, target_id)
    if target:
        return target
    return _member(db.cur.execute(
        "SELECT tg_id, first_name, last_name, '', NULL FROM users WHERE tg_id = ?", (target_id,)
    ).fetchone())


def save_wishes(room, user_id, text, photo):
    table = db.room_table(room.key, "mem")
    with db.db:
        result = db.cur.execute(
            f"UPDATE {table} SET wishes = ?, photo_id = ? WHERE user_id = ?",
            (text if text else "-", photo, user_id),
        )
    return result.rowcount == 1
