"""Runs answers in the background.

An answer belongs to the server, not to the browser connection. If the tunnel
drops or the laptop sleeps, the answer is still finished and saved, and the
page can join it again.
"""

import asyncio
import json
import logging
import time

from . import context
from .mcp import tools as web_tools
from .ollama import OllamaError

log = logging.getLogger("local-chat")


class Job:
    def __init__(self):
        self.events: list[dict] = []
        self.finished = False
        self.task: asyncio.Task | None = None
        self._changed = asyncio.Event()

    def emit(self, event: dict):
        # Joining small pieces keeps the replay short for a page that joins late.
        self.events.append(event)
        self._wake()

    def finish(self):
        self.finished = True
        self._wake()

    def _wake(self):
        self._changed.set()
        self._changed = asyncio.Event()

    async def follow(self):
        position = 0
        while True:
            changed = self._changed
            while position < len(self.events):
                yield self.events[position]
                position += 1
            if self.finished:
                return
            await changed.wait()


class Generator:
    def __init__(self, settings, database, ollama, web=None):
        self.settings, self.database, self.ollama = settings, database, ollama
        self.web = web  # the MCP server for web search, if it is switched on
        self.jobs: dict[str, Job] = {}
        self.turn = asyncio.Lock()  # one answer at a time: the Mac has one GPU

    def start(self, conversation_id: str, prompt, max_tokens: int, thinking,
              search_for: list[dict] | None = None) -> Job:
        """search_for holds the chat's messages when the model may search the web."""
        job = Job()
        self.jobs[conversation_id] = job
        job.task = asyncio.create_task(
            self._run(job, conversation_id, prompt, max_tokens, thinking, search_for)
        )
        # Covers a task cancelled before its first step, which never reaches "finally".
        job.task.add_done_callback(lambda _: self._forget(conversation_id, job))
        return job

    def _forget(self, conversation_id, job):
        if self.jobs.get(conversation_id) is job:
            del self.jobs[conversation_id]
        if not job.finished:
            job.finish()

    async def stop(self, conversation_id: str):
        job = self.jobs.get(conversation_id)
        if job:
            job.task.cancel()
            await asyncio.gather(job.task, return_exceptions=True)

    async def stop_all(self):
        for conversation_id in list(self.jobs):
            await self.stop(conversation_id)

    async def _run(self, job, conversation_id, prompt, max_tokens, thinking, search_for):
        written = Written(job)
        status, problem, started = "complete", None, None
        try:
            if self.turn.locked():
                job.emit({"type": "waiting"})
            async with self.turn:
                started = time.monotonic()
                job.emit({"type": "started"})
                if search_for is None:
                    status, _ = await self._write(written, prompt, max_tokens, thinking)
                else:
                    browsing = web_tools.Browsing(self.web, search_for, self.settings.context_length)
                    status = await self._write_with_web(written, prompt, thinking, browsing)
        except asyncio.CancelledError:
            status = "stopped"
        except OllamaError as error:
            status, problem = "failed", str(error)
        except Exception:
            log.exception("The answer failed")
            status, problem = "failed", "Something went wrong on the server. Its log has the details."

        try:
            saved = None
            if written.thought or written.answer or written.steps or status == "stopped":
                tokens, seconds = written.tokens, written.seconds
                if seconds is None and started is not None:
                    seconds = time.monotonic() - started
                saved = self.database.add_message(
                    conversation_id, "assistant", "".join(written.answer),
                    thinking="".join(written.thought), model=self.settings.model,
                    status=status, tokens=tokens, seconds=seconds, steps=written.steps,
                )
            if problem:
                job.emit({"type": "error", "text": problem})
            job.emit({"type": "done", "message": saved})
        except Exception:
            log.exception("The answer could not be saved")
            job.emit({"type": "error", "text": "The answer could not be saved."})
        finally:
            job.finish()

    async def _write(self, written, prompt, max_tokens, thinking, tools=None):
        """Let the model write once. Returns how it ended and the tool calls it made."""
        status, calls, held, thought = "complete", [], "", ""
        async for part in self.ollama.chat(
            self.settings.model, prompt,
            thinking=thinking,
            context_length=self.settings.context_length,
            max_tokens=max_tokens,
            keep_alive=self.settings.keep_alive,
            tools=tools,
        ):
            message = part.get("message") or {}
            if message.get("thinking"):
                thought += message["thinking"]
                written.think(message["thinking"])
            if message.get("content"):
                text = message["content"]
                if tools:  # a call written as plain text must not reach the page
                    text, held = web_tools.split_at_call(held + text)
                written.say(text)
            calls += [call["function"] for call in message.get("tool_calls") or []]
            if part.get("done"):
                written.count(part)
                if part.get("done_reason") == "length":
                    status = "cut_off"
        if tools and not calls:
            call = web_tools.read_call(held)
            if not call and not written.said_this_round:
                call = web_tools.read_call(thought)
            if call:
                log.info("Read a tool call that the model wrote as text")
                calls = [call]
            else:
                written.say(held)
        return status, calls

    async def _write_with_web(self, written, prompt, thinking, browsing):
        """Let the model write, search and read pages until it has answered."""
        size = self.settings.context_length
        system = {**prompt[0], "content": prompt[0]["content"] + web_tools.INSTRUCTIONS}
        prompt = [system, *prompt[1:]]
        tools_size = context.estimate_tokens(json.dumps(web_tools.TOOLS))
        tools, ignored = web_tools.TOOLS, 0
        while True:
            written.new_round()
            room = size - context.prompt_tokens(prompt) - tools_size
            if room < size // 4:  # earlier thinking matters less than space for the answer
                for message in prompt:
                    message.pop("thinking", None)
                room = size - context.prompt_tokens(prompt) - tools_size
            status, calls = await self._write(written, prompt, max(room, size // 10), thinking, tools)
            if not calls or tools is None:
                return status
            prompt.append({
                "role": "assistant", "content": written.said_this_round,
                "thinking": written.thought_this_round,
                "tool_calls": [{"function": call} for call in calls],
            })
            for call in calls:
                if browsing.finished:
                    text = "No more searches or pages are possible. Answer now."
                    ignored += 1
                else:
                    arguments = call.get("arguments")
                    step = browsing.describe(
                        call.get("name"), arguments if isinstance(arguments, dict) else {})
                    number = written.start_step(step)
                    text = await browsing.run(step)
                    written.finish_step(number)
                prompt.append({"role": "tool", "tool_name": call.get("name") or "", "content": text})
            if ignored:
                tools = None  # it did not listen, so the next text is the answer


class Written:
    """What the model has produced so far for one answer, sent to the page as it comes."""

    def __init__(self, job: Job):
        self.job = job
        self.thought: list[str] = []
        self.answer: list[str] = []
        self.steps: list[dict] = []
        self.tokens = self.seconds = None
        self.thought_this_round = self.said_this_round = ""

    def new_round(self):
        self.thought_this_round = self.said_this_round = ""

    def think(self, text: str):
        if not self.thought_this_round and self.thought:
            text = "\n\n" + text
        self.thought_this_round += text
        self.thought.append(text)
        self.job.emit({"type": "thinking", "text": text})

    def say(self, text: str):
        if not self.said_this_round and self.steps:
            text = text.lstrip()
            if text and self.answer:
                text = ("\n" if self.answer[-1].endswith("\n") else "\n\n") + text
        if text:
            self.said_this_round += text
            self.answer.append(text)
            self.job.emit({"type": "answer", "text": text})

    def count(self, part: dict):
        self.tokens = (self.tokens or 0) + (part.get("eval_count") or 0) or None
        self.seconds = (self.seconds or 0) + (part.get("eval_duration") or 0) / 1e9 or None

    def start_step(self, step: dict) -> int:
        self.steps.append(step)
        self._show(len(self.steps) - 1, running=True)
        return len(self.steps) - 1

    def finish_step(self, number: int):
        self._show(number, running=False)

    def _show(self, number: int, running: bool):
        # A copy, because the step is completed later and a page can join at any time.
        self.job.emit({"type": "step", "number": number, "step": dict(self.steps[number]),
                       "running": running})
