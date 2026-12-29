"""Starts, calls and stops one MCP server. Nothing here is specific to search."""

import asyncio
import logging
from contextlib import suppress

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

log = logging.getLogger("local-chat")

START_SECONDS = 30
IDLE_SECONDS = 600


class McpError(Exception):
    """Carries a message that is fit to show on the page."""


class McpServer:
    """A server that starts on the first call and stops when it is idle, to free its memory."""

    def __init__(self, name: str, command: list[str], env: dict[str, str],
                 idle_seconds: float = IDLE_SECONDS):
        self.name = name
        self._parameters = StdioServerParameters(
            command=command[0], args=command[1:], env=env, cwd="/")
        self._idle_seconds = idle_seconds
        self._task: asyncio.Task | None = None
        self._session: ClientSession | None = None
        self._used = asyncio.Event()
        self._calls = 0
        self._starting = asyncio.Lock()

    async def call(self, tool: str, arguments: dict, seconds: float) -> str:
        self._calls += 1
        try:
            session = await self._connect()
            try:
                async with asyncio.timeout(seconds):
                    result = await session.call_tool(tool, arguments)
            except TimeoutError as error:
                raise McpError(f"{self.name} took too long.") from error
            except Exception as error:
                log.warning("%s failed: %r", self.name, error)
                await self.close()  # the next call starts a fresh one
                raise McpError(f"{self.name} stopped working. Try again.") from error
        finally:
            self._calls -= 1
            self._used.set()
        text = "\n".join(part.text for part in result.content if part.type == "text")
        if result.is_error:
            log.warning("%s reported: %s", self.name, text[:300])
            raise McpError(f"{self.name} reported a problem.")
        return text

    async def close(self):
        task, self._task, self._session = self._task, None, None
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task

    async def _connect(self) -> ClientSession:
        async with self._starting:
            if self._session and self._task and not self._task.done():
                return self._session
            await self.close()
            ready = asyncio.get_running_loop().create_future()
            self._task = asyncio.create_task(self._serve(ready))
            try:
                async with asyncio.timeout(START_SECONDS):
                    self._session = await asyncio.shield(ready)
            except asyncio.CancelledError:
                await self.close()
                raise
            except Exception as error:
                log.warning("%s did not start: %r", self.name, error)
                await self.close()
                raise McpError(f"{self.name} did not start. The server's log has the details.") from error
            return self._session

    async def _serve(self, ready: asyncio.Future):
        # One task owns the connection from start to end, as the MCP package requires.
        try:
            async with stdio_client(self._parameters) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    if not ready.done():
                        ready.set_result(session)
                    await self._until_idle()
        except Exception as error:
            if ready.done():
                log.warning("%s ended: %r", self.name, error)
            else:
                ready.set_exception(error)

    async def _until_idle(self):
        while True:
            self._used.clear()
            try:
                async with asyncio.timeout(self._idle_seconds):
                    await self._used.wait()
            except TimeoutError:
                if not self._calls:
                    self._session = None  # from here on, a call starts a new server
                    return
