"""Collects Telegram albums (media groups) into one handler call with data['album']."""

import asyncio
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

from bot.middlewares import Handler


class AlbumMiddleware(BaseMiddleware):
    def __init__(self, latency_s: float = 0.8) -> None:
        self.latency_s = latency_s
        self._albums: dict[str, list[Message]] = {}

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        if not isinstance(event, Message) or not event.media_group_id:
            return await handler(event, data)
        gid = event.media_group_id
        if gid in self._albums:
            self._albums[gid].append(event)
            return None
        self._albums[gid] = [event]
        await asyncio.sleep(self.latency_s)
        data["album"] = self._albums.pop(gid)
        return await handler(event, data)
