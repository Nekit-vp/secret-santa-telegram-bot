import re
from datetime import date


def normalize_price_range(raw):
    value = raw.strip().lower()
    if value in ("нет", "не установлен", "не установлено"):
        return "не установлен"
    value = re.sub(r"\s", "", value).translate(str.maketrans("–—", "--"))
    if not re.fullmatch(r"[0-9]{1,9}(?:-[0-9]{1,9})?", value):
        return None
    numbers = [int(part) for part in value.split("-")]
    if numbers[0] <= 0 or numbers[-1] < numbers[0]:
        return None
    return "-".join(map(str, numbers))


def normalize_event_time(raw):
    value = raw.strip().lower()
    if value in ("нет", "не установлена", "не установлено"):
        return "не установлено"
    match = re.fullmatch(r"([0-9]{1,2})[.:/-]([0-9]{1,2})(?:\.([0-9]{4}))?", value)
    if not match:
        return None
    days, months, year = match.groups()
    day, month = int(days), int(months)
    try:
        date(int(year) if year else 2000, month, day)
    except ValueError:
        return None
    return f"{day:02}.{month:02}.{year}" if year else f"{day:02}.{month:02}"
