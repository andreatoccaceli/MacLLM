"""The only file that talks to Ollama."""

import json

import httpx


class OllamaError(Exception):
    """Carries a message that is fit to show on the page."""


class Ollama:
    def __init__(self, url: str):
        self.url = url
        # Reading has no time limit: a long prompt can take minutes before the first word.
        self.client = httpx.AsyncClient(
            base_url=url, timeout=httpx.Timeout(None, connect=5), trust_env=False
        )

    async def close(self):
        await self.client.aclose()

    async def models(self) -> list[dict]:
        return (await self._json("GET", "/api/tags"))["models"]

    async def show(self, model: str) -> dict:
        return await self._json("POST", "/api/show", {"model": model})

    async def load(self, model: str, context_length: int, keep_alive):
        """Put the model in memory, so the first prompt does not wait for it."""
        await self._json("POST", "/api/chat", {
            "model": model, "messages": [], "stream": False,
            "keep_alive": keep_alive, "options": {"num_ctx": context_length},
        })

    async def chat(self, model, messages, *, thinking, context_length, max_tokens, keep_alive,
                   tools=None):
        body = {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": keep_alive,
            "options": {"num_ctx": context_length, "num_predict": max_tokens},
        }
        if thinking is not None:
            body["think"] = thinking
        if tools:
            body["tools"] = tools
        async for part in self._stream("/api/chat", body):
            yield part

    async def pull(self, model: str):
        async for part in self._stream("/api/pull", {"model": model}):
            yield part

    async def _json(self, method, path, body=None) -> dict:
        try:
            response = await self.client.request(method, path, json=body)
        except httpx.HTTPError as error:
            raise OllamaError(self._unreachable()) from error
        if response.status_code != 200:
            raise OllamaError(self._explain(response.text))
        return response.json()

    async def _stream(self, path, body):
        try:
            async with self.client.stream("POST", path, json=body) as response:
                if response.status_code != 200:
                    raise OllamaError(self._explain((await response.aread()).decode()))
                async for line in response.aiter_lines():
                    if line:
                        part = json.loads(line)
                        if "error" in part:
                            raise OllamaError(f"Ollama reported a problem: {part['error']}")
                        yield part
        except httpx.ConnectError as error:
            raise OllamaError(self._unreachable()) from error
        except httpx.HTTPError as error:
            raise OllamaError("The connection to Ollama was lost during the answer.") from error

    def _unreachable(self):
        return f"Ollama is not answering at {self.url}. Open the Ollama app and try again."

    @staticmethod
    def _explain(text: str):
        try:
            text = json.loads(text)["error"]
        except (ValueError, KeyError, TypeError):
            pass
        return f"Ollama reported a problem: {text}"


def can_think(show: dict, override: str = "auto") -> bool:
    if override in ("yes", "no"):
        return override == "yes"
    values = (show.get("thinking") or {}).get("values")
    if values is not None:
        return any(value is not False for value in values)
    return "thinking" in (show.get("capabilities") or [])


def can_use_tools(show: dict) -> bool:
    return "tools" in (show.get("capabilities") or [])
