"""Runs answers in the background.

An answer belongs to the server, not to the browser connection. If the tunnel
drops or the laptop sleeps, the answer is still finished and saved, and the
page can join it again.
"""

import asyncio
import logging
import time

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
    def __init__(self, settings, database, ollama):
        self.settings, self.database, self.ollama = settings, database, ollama
        self.jobs: dict[str, Job] = {}
        self.turn = asyncio.Lock()  # one answer at a time: the Mac has one GPU

    def start(self, conversation_id: str, prompt, max_tokens: int, thinking) -> Job:
        job = Job()
        self.jobs[conversation_id] = job
        job.task = asyncio.create_task(
            self._run(job, conversation_id, prompt, max_tokens, thinking)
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

    async def _run(self, job, conversation_id, prompt, max_tokens, thinking):
        thought, answer = [], []
        status, tokens, seconds, problem = "complete", None, None, None
        started = None
        try:
            if self.turn.locked():
                job.emit({"type": "waiting"})
            async with self.turn:
                started = time.monotonic()
                job.emit({"type": "started"})
                async for part in self.ollama.chat(
                    self.settings.model, prompt,
                    thinking=thinking,
                    context_length=self.settings.context_length,
                    max_tokens=max_tokens,
                    keep_alive=self.settings.keep_alive,
                ):
                    message = part.get("message") or {}
                    if message.get("thinking"):
                        thought.append(message["thinking"])
                        job.emit({"type": "thinking", "text": message["thinking"]})
                    if message.get("content"):
                        answer.append(message["content"])
                        job.emit({"type": "answer", "text": message["content"]})
                    if part.get("done"):
                        tokens = part.get("eval_count")
                        if part.get("eval_duration"):
                            seconds = part["eval_duration"] / 1e9
                        if part.get("done_reason") == "length":
                            status = "cut_off"
        except asyncio.CancelledError:
            status = "stopped"
        except OllamaError as error:
            status, problem = "failed", str(error)
        except Exception:
            log.exception("The answer failed")
            status, problem = "failed", "Something went wrong on the server. Its log has the details."

        try:
            saved = None
            if thought or answer or status == "stopped":
                if seconds is None and started is not None:
                    seconds = time.monotonic() - started
                saved = self.database.add_message(
                    conversation_id, "assistant", "".join(answer),
                    thinking="".join(thought), model=self.settings.model,
                    status=status, tokens=tokens, seconds=seconds,
                )
            if problem:
                job.emit({"type": "error", "text": problem})
            job.emit({"type": "done", "message": saved})
        except Exception:
            log.exception("The answer could not be saved")
            job.emit({"type": "error", "text": "The answer could not be saved."})
        finally:
            job.finish()
