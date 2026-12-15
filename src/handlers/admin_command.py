import shutil
import tempfile
from pathlib import Path

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import Message, FSInputFile

from src.config import settings, logger
from src.db import db
from src.texts import messages as copy
from src.utilities.notification import broadcast
from src.utilities.presentation import render

router = Router(name=__name__)
router.message.filter(F.chat.type == ChatType.PRIVATE)


def _is_admin(msg: Message):
    return msg.from_user and msg.from_user.id == settings.admin_id


@router.message(Command("backup"))
async def backup(msg: Message):
    if not _is_admin(msg):
        return

    db_file = Path(db.DB_PATH)
    log_file = Path("py_log.log").resolve()

    async def _send_file(file_path: Path, title: str):
        if not file_path.exists():
            await render(msg, copy.notice("Файл недоступен", f"«{title}» ещё не создан."))
            return
        tmp_dir = Path(tempfile.mkdtemp())
        tmp_file = tmp_dir / file_path.name
        try:
            shutil.copy(file_path, tmp_file)
            await render(msg, copy.heading(title), document=FSInputFile(tmp_file))
        except Exception as error:
            logger.warning("Backup failed for %s (%s)", file_path.name, type(error).__name__)
            await render(msg, copy.notice("Не удалось отправить файл", f"Попробуйте ещё раз. Файл «{title}»."))
        finally:
            try:
                tmp_file.unlink()
                tmp_dir.rmdir()
            except Exception:
                pass

    await _send_file(db_file, "Резервная копия базы")
    await _send_file(log_file, "Журнал работы")


@router.message(Command("status"))
async def status(msg: Message):
    if not _is_admin(msg):
        return

    users_total, participants, rooms_total, started_rooms = await db.get_stats()
    await render(msg, copy.notice(
        "Статус бота",
        f"Пользователи · <b>{users_total}</b>\n"
        f"Участники игр · <b>{participants}</b>\n"
        f"Игры · <b>{rooms_total}</b>\n"
        f"Проведённые жеребьёвки · <b>{started_rooms}</b>",
    ))


@router.message(Command("test"))
async def test(msg: Message):
    if not _is_admin(msg):
        return
    await broadcast(msg.bot, list(db.get_all_users()), copy.heading("Проверка уведомлений"), delay=0.1)
    await render(msg, copy.heading("Проверка завершена"))
