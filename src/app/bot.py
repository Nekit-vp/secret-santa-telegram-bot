import asyncio
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import GetUpdates

from src.app.polling_health import health_file
from src.config import logger
from src.db import db
from src.middlewares import UpdateUserMiddleware
from src.handlers import admin_command, debug, game, groups
from src.utilities import group_announcements


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(UpdateUserMiddleware())
    dp.callback_query.middleware(UpdateUserMiddleware())
    dp.include_routers(admin_command.router, debug.router, groups.router, game.router)
    return dp


async def run_bot(token: str) -> None:
    marker = health_file()
    if marker is not None:
        marker.unlink(missing_ok=True)
    await db.start_db()
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    if marker is not None:
        @bot.session.middleware()
        async def record_polling(make_request, bot, method):
            result = await make_request(bot, method)
            if isinstance(method, GetUpdates):
                try:
                    marker.touch()
                except OSError:
                    logger.warning("Could not update the polling health file")
            return result

    dp = create_dispatcher()
    announcements = asyncio.create_task(group_announcements.run(bot))
    try:
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        announcements.cancel()
        with suppress(asyncio.CancelledError):
            await announcements
        await bot.session.close()
