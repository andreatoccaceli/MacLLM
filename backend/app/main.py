"""The web server: the page, the API and the rules on who may call it."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import date
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import context
from .config import ROOT, load
from .database import Database
from .generation import Generator
from .mcp.search import search_server
from .mcp.tools import TOOL_TOKENS, web_tokens
from .ollama import Ollama, OllamaError, can_think, can_use_tools

log = logging.getLogger("local-chat")

LOCAL_NAMES = {"localhost", "127.0.0.1"}
SECURITY_HEADERS = {
    # Images from the internet are blocked so that an answer cannot leak a chat
    # by making the page fetch an address that contains it.
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class NewConversation(BaseModel):
    title: str = Field("New chat", max_length=200)


class Rename(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class Prompt(BaseModel):
    content: str = Field(min_length=1, max_length=400_000)
    thinking: bool = True
    search: bool = False


class Retry(BaseModel):
    thinking: bool = True
    search: bool = False


def make_title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= 60 else line[:57].rsplit(" ", 1)[0] + "..."


def create_app(settings=None) -> FastAPI:
    settings = settings or load()
    database = Database(settings.database)
    ollama = Ollama(settings.ollama_url)
    web = search_server(settings) if settings.web_search else None
    generator = Generator(settings, database, ollama, web)

    async def warm_up():
        try:
            await ollama.load(settings.model, settings.context_length, settings.keep_alive)
            log.info("%s is loaded and ready", settings.model)
        except OllamaError as error:
            log.warning("The model is not loaded yet. %s", error)

    @asynccontextmanager
    async def lifespan(_):
        warming = asyncio.create_task(warm_up())
        yield
        warming.cancel()
        await generator.stop_all()
        if web:
            await web.close()
        await ollama.close()

    app = FastAPI(title="Local chat", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Refuse other websites open in the same browser.

        SSH decides who can connect, so the app has no login. That makes these
        two checks necessary: without them, any web page could send requests to
        localhost while the chat is reachable.
        """
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if urlsplit(f"//{host}").hostname not in LOCAL_NAMES:
            return JSONResponse({"detail": "Open the chat at a localhost address."}, 403)
        if origin is not None and origin != f"http://{host}":
            return JSONResponse({"detail": "Requests from other websites are refused."}, 403)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if not request.url.path.startswith("/vendor/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def find(conversation_id: str) -> dict:
        conversation = database.conversation(conversation_id)
        if not conversation:
            raise HTTPException(404, "This chat no longer exists.")
        return conversation

    def refuse_if_answering(conversation_id: str):
        if conversation_id in generator.jobs:
            raise HTTPException(409, "This chat is still being answered.")

    async def abilities() -> tuple[bool, bool]:
        """Whether the model can think, and whether it can search the web."""
        show = await ollama.show(settings.model)
        return (can_think(show, settings.thinking_supported),
                web is not None and can_use_tools(show))

    async def answer(conversation: dict, messages: list[dict], body: Prompt | Retry):
        """Start the answer. Raises before anything is saved if it cannot start."""
        thinks, searches = await abilities()
        if body.search and not searches:
            raise HTTPException(409, "Web search is not available with this model. Turn it off and try again.")
        reserve = TOOL_TOKENS + web_tokens(settings.context_length) if body.search else 0
        prompt, start, room = context.build(
            conversation["system_prompt"], messages,
            conversation["context_start"], settings.context_length, reserve,
        )
        refuse_if_answering(conversation["id"])
        # A search needs space for one answer only, so what it leaves out is not dropped for good.
        if start != conversation["context_start"] and not body.search:
            database.set_context_start(conversation["id"], start)
        return generator.start(
            conversation["id"], prompt, room, body.thinking if thinks else None,
            messages if body.search else None,
        )

    def stream(job, first=()):
        async def events():
            for event in first:
                yield f"data: {json.dumps(event)}\n\n"
            async for event in job.follow():
                yield f"data: {json.dumps(event)}\n\n"
        return StreamingResponse(events(), media_type="text/event-stream")

    @app.exception_handler(OllamaError)
    async def ollama_problem(_, error):
        return JSONResponse({"detail": str(error)}, 503)

    @app.exception_handler(context.TooLong)
    async def too_long(_, error):
        return JSONResponse({"detail": str(error)}, 413)

    @app.get("/api/status")
    async def status():
        result = {
            "model": settings.model, "ready": False, "thinking": False, "search": False,
            "thinking_default": settings.thinking_default, "problem": None,
        }
        try:
            result["thinking"], result["search"] = await abilities()
            result["ready"] = True
        except OllamaError as error:
            result["problem"] = str(error)
        return result

    @app.get("/api/conversations")
    async def list_conversations():
        return [{**c, "answering": c["id"] in generator.jobs} for c in database.conversations()]

    @app.post("/api/conversations", status_code=201)
    async def create_conversation(body: NewConversation):
        # The date is fixed per chat: changing it would make Ollama reread the whole chat.
        prompt = f"{settings.system_prompt}\nThis chat started on {date.today():%A %d %B %Y}."
        return database.create_conversation(make_title(body.title) or "New chat", prompt)

    @app.get("/api/conversations/{conversation_id}")
    async def get_conversation(conversation_id: str):
        conversation = find(conversation_id)
        return {
            **conversation,
            "messages": database.messages(conversation_id),
            "answering": conversation_id in generator.jobs,
        }

    @app.patch("/api/conversations/{conversation_id}")
    async def rename_conversation(conversation_id: str, body: Rename):
        find(conversation_id)
        database.rename_conversation(conversation_id, " ".join(body.title.split()) or "New chat")
        return find(conversation_id)

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    async def delete_conversation(conversation_id: str):
        find(conversation_id)
        await generator.stop(conversation_id)
        database.delete_conversation(conversation_id)

    @app.post("/api/conversations/{conversation_id}/messages")
    async def send(conversation_id: str, body: Prompt):
        conversation = find(conversation_id)
        refuse_if_answering(conversation_id)
        if not body.content.strip():
            raise HTTPException(422, "The message is empty.")
        saved = database.add_message(conversation_id, "user", body.content)
        try:
            job = await answer(conversation, database.messages(conversation_id), body)
        except BaseException:
            database.delete_message(saved["id"])  # the page keeps the text in the input box
            raise
        return stream(job, [{"type": "saved", "message": saved}])

    @app.post("/api/conversations/{conversation_id}/retry")
    async def retry(conversation_id: str, body: Retry):
        conversation = find(conversation_id)
        refuse_if_answering(conversation_id)
        messages = database.messages(conversation_id)
        old = messages.pop() if messages and messages[-1]["role"] == "assistant" else None
        if not messages:
            raise HTTPException(409, "There is no message to answer.")
        job = await answer(conversation, messages, body)
        if old:
            database.delete_message(old["id"])
        return stream(job)

    @app.get("/api/conversations/{conversation_id}/stream")
    async def join(conversation_id: str):
        """Join an answer that is already being written, from its beginning."""
        find(conversation_id)
        job = generator.jobs.get(conversation_id)
        if not job:
            raise HTTPException(404, "No answer is being written.")
        return stream(job)

    @app.post("/api/conversations/{conversation_id}/stop", status_code=204)
    async def stop(conversation_id: str):
        find(conversation_id)
        await generator.stop(conversation_id)

    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True))
    return app
