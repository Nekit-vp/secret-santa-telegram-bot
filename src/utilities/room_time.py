import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULT_ZONE = "Europe/Moscow"
DAY = 24 * 60 * 60


def parse_deadline(raw, current_zone, now):
    """Return a timestamp and zone. A cleared deadline keeps the current zone."""
    value = raw.strip()
    if value.lower() == "нет":
        return None, current_zone
    fields = value.split(maxsplit=2)
    if len(fields) < 2:
        raise ValueError("Missing deadline time")
    zone_name = fields[2] if len(fields) == 3 else current_zone
    try:
        zone = ZoneInfo(zone_name)
        local = datetime.strptime(" ".join(fields[:2]), "%d.%m.%Y %H:%M")
        # Reject clock changes where this local time is ambiguous or does not exist.
        first = local.replace(tzinfo=zone, fold=0)
        if first.utcoffset() != local.replace(tzinfo=zone, fold=1).utcoffset():
            raise ValueError("Ambiguous wall time")
        stamp = int(first.timestamp())
        if stamp <= now:
            raise ValueError("Deadline has passed")
    except (ZoneInfoNotFoundError, OverflowError, OSError) as exc:
        raise ValueError("Invalid deadline") from exc
    return stamp, zone_name


def deadline_label(stamp, zone_name):
    local = datetime.fromtimestamp(stamp, ZoneInfo(zone_name))
    return f"{local:%d.%m.%Y в %H:%M} · {zone_name}"


def exchange_window(raw, zone_name, now):
    if not raw or not re.fullmatch(r"[0-9]{1,2}[.:/-][0-9]{1,2}(?:\.[0-9]{4})?", raw):
        return None
    parts = [int(value) for value in re.split(r"[.:/-]", raw)]
    day, month, *year = parts
    zone = ZoneInfo(zone_name)
    today = datetime.fromtimestamp(now, zone).date()
    # Older rooms store only a day and month. Use the next occurrence when
    # scheduling, and store the resulting timestamp so it cannot roll over.
    for candidate in year or range(today.year, today.year + 5):
        try:
            exchange = date(candidate, month, day)
            reminder = datetime.combine(exchange - timedelta(days=1), time(18), zone)
        except (ValueError, OverflowError):
            continue
        if exchange >= today:
            return int(reminder.timestamp()), int(datetime.combine(exchange, time(), zone).timestamp())
    return None
