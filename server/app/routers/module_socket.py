"""Keep a module's WebSocket grant current for incoming and delayed outgoing messages."""
from __future__ import annotations

import asyncio

from fastapi import WebSocket, WebSocketDisconnect

from app.core import security


class ModuleSocket:
    """A narrow interface shared by interactive channels and their stream writers."""

    def __init__(self, socket: WebSocket, module: str):
        self.socket = socket
        self.module = module
        self.token = socket.cookies.get(security.settings.session_cookie_name) or ""
        self.closed = False
        self._lock = asyncio.Lock()

    async def identity(self):
        return await asyncio.to_thread(security.verify_session, self.token, module=self.module)

    async def _check(self):
        if not self.closed and await self.identity() and not self.closed:
            return
        if not self.closed:
            self.closed = True
            await self.socket.close(code=1008)
        raise WebSocketDisconnect(1008)

    async def receive_text(self):
        data = await self.socket.receive_text()
        await self._check()
        return data

    async def send_text(self, text):
        async with self._lock:
            await self._check()
            await self.socket.send_text(text)

    async def send_json(self, data):
        async with self._lock:
            await self._check()
            await self.socket.send_json(data)
