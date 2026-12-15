from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import Message

from src.texts import messages as copy
from src.utilities.presentation import render

router = Router(name=__name__)
router.message.filter(F.chat.type == ChatType.PRIVATE)


@router.message(Command("id", "ID"))
async def get_id(message: Message):
    lines = [f"Ваш ID: <code>{message.from_user.id}</code>"]
    origin = message.forward_origin
    if origin:
        source = getattr(origin, "sender_user", None) or getattr(origin, "sender_chat", None) or getattr(origin, "chat", None)
        if source:
            lines.append(f"ID источника: <code>{source.id}</code>")
    await render(message, copy.notice("Telegram ID", "\n".join(lines)))
