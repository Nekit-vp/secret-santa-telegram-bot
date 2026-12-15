from os import getenv
from pathlib import Path
from time import time


def health_file():
    filename = getenv("BOT_HEALTH_FILE")
    return Path(filename) if filename else None


def polling_is_healthy():
    marker = health_file()
    if marker is None:
        return False
    try:
        age = time() - marker.stat().st_mtime
    except OSError:
        return False
    return 0 <= age < 60


if __name__ == "__main__":
    raise SystemExit(0 if polling_is_healthy() else 1)
