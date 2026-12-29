"""Chooses which messages the model sees.

Ollama reuses the part of a prompt that it has already read, as long as the
beginning is unchanged. So old messages are dropped rarely and many at a time:
dropping one per turn would make the model read the whole chat again each time.
"""

import json

ANSWER_RESERVE = 0.4  # share of the context kept free for thinking and the answer


class TooLong(Exception):
    pass


def estimate_tokens(text: str) -> int:
    # Deliberately on the high side: English is nearer 4 bytes a token.
    return len(text.encode()) // 3 + 8


def prompt_tokens(prompt: list[dict]) -> int:
    """The size of a prompt, with the thinking and tool calls of the current answer."""
    total = 0
    for message in prompt:
        text = message["content"] + message.get("thinking", "")
        if message.get("tool_calls"):
            text += json.dumps(message["tool_calls"])
        total += estimate_tokens(text)
    return total


def build(system_prompt: str, messages: list[dict], start: int, context_length: int,
          reserve: int = 0):
    """Return (messages for the model, new start id, tokens left for the answer).

    reserve is space kept free for what the model may find on the web.
    """
    system = estimate_tokens(system_prompt)
    budget = int(context_length * (1 - ANSWER_RESERVE)) - system - reserve
    history = [m for m in messages if m["id"] >= start and m["content"]]
    sizes = {m["id"]: estimate_tokens(m["content"]) for m in history}
    total = sum(sizes.values())

    newest = sizes[history[-1]["id"]]
    if newest > budget:
        raise TooLong(
            f"This message is too long for the model: about {newest:,} tokens, "
            f"and the limit is about {budget:,}. Shorten it or split it into parts."
            + (" Without web search, the limit is higher." if reserve else "")
        )

    if total > budget:
        while len(history) > 1 and (total > budget // 2 or history[0]["role"] != "user"):
            total -= sizes[history.pop(0)["id"]]
        start = history[0]["id"]

    prompt = [{"role": "system", "content": system_prompt}]
    # Thinking is left out on purpose: it would fill the context with old reasoning.
    prompt += [{"role": m["role"], "content": m["content"]} for m in history]
    return prompt, start, context_length - system - total - reserve
