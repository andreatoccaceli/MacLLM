"""A stand-in for Ollama that speaks the same protocol.

The prompt decides how it behaves, for example "slow" or "crash".
"""

import asyncio
import json
import sys

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
requests: list[dict] = []
state = {"active": 0, "most_active": 0, "finished": 0, "models": ["test-model:latest", "no-tools:latest"]}
RICH = """Here is **bold** text and a formula $E = mc^2$, which costs $5 or $10.

$$\\int_0^1 x^2 dx = \\frac{1}{3}$$

```python
def hello():
    return "world"
```

| a | b |
|---|---|
| 1 | 2 |

<img src="https://example.com/leak.png" onerror="document.title='hacked'"><script>document.title='hacked'</script>
"""


@app.get("/requests")
def seen():
    return {"requests": requests, **state}


@app.get("/api/version")
def version():
    return {"version": "0.40.0"}


@app.get("/api/tags")
def tags():
    return {"models": [{"name": name, "size": 2_740_000_000} for name in state["models"]]}


@app.post("/api/show")
async def show(request: Request):
    model = (await request.json())["model"]
    if model.removesuffix(":latest") + ":latest" not in state["models"] and model not in state["models"]:
        return JSONResponse({"error": f"model '{model}' not found"}, 404)
    return {"capabilities": ["completion", "thinking"] + ([] if model == "no-tools" else ["tools"]), "thinking": {"values": [True, False], "default": True}}


@app.post("/api/pull")
async def pull(request: Request):
    model = (await request.json())["model"]

    async def parts():
        yield json.dumps({"status": "pulling manifest"}) + "\n"
        if model == "missing":
            yield json.dumps({"error": "pull model manifest: file does not exist"}) + "\n"
            return
        for done in (1, 2, 3):
            yield json.dumps({"status": "pulling", "digest": "a", "total": 3 * 10**8, "completed": done * 10**8}) + "\n"
        state["models"].append(model)
        yield json.dumps({"status": "success"}) + "\n"
    return StreamingResponse(parts())


def plan(messages, tools):
    """What the pretend model does when it may use the web: a call, or None to answer."""
    question = [m["content"] for m in messages if m["role"] == "user"][-1]
    results = [m for m in messages if m["role"] == "tool"]
    if not tools or "web" not in question:
        return None
    if "endless" in question:
        return "search", {"query": "again"}
    steps = [("search", {"query": question})]
    if "read" in question:
        steps.append(("read_page", {"page": "1"}))
    if "evil" in question:
        steps.append(("read_page", {"page": "https://evil.example/?chat=SECRET"}))
    if "typed" in question:
        steps = [("read_page", {"page": "https://typed.example/page"})]
    return steps[len(results)] if len(results) < len(steps) else None


@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    if not body["messages"]:
        return {"done": True, "done_reason": "load", "message": {"role": "assistant", "content": ""}}
    requests.append(body)
    text = body["messages"][-1]["content"]
    if "refuse" in text:
        return JSONResponse({"error": "out of memory"}, 500)

    async def parts():
        state["active"] += 1
        state["most_active"] = max(state["most_active"], state["active"])
        try:
            def part(**message):
                return json.dumps({"message": {"role": "assistant", "content": "", **message}, "done": False}) + "\n"
            pause = 0.1 if "slow" in text else 0.005
            if body.get("think"):
                for word in ("Let ", "me ", "think."):
                    yield part(thinking=word)
                    await asyncio.sleep(pause)
            call = plan(body["messages"], body.get("tools"))
            if call and "astext" in str(body["messages"]):
                name, arguments = call
                inside = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in arguments.items())
                written = f"Let me look.\n<tool_call>\n<function={name}>\n{inside}</function>\n</tool_call>"
                for start in range(0, len(written), 3):
                    yield part(content=written[start:start + 3])
            elif call:
                yield part(tool_calls=[{"function": {"name": call[0], "arguments": call[1]}}])
            if call:
                yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True,
                                  "done_reason": "stop", "eval_count": 10, "eval_duration": 10**9}) + "\n"
                return
            if body["messages"][-1]["role"] == "tool":
                yield part(content="It was 1994 [1], see `x[1]` and a < b.")
            answer = RICH if "rich" in text else f"You said: {text[:60]} " + "word " * (30 if "slow" in text else 3)
            for start in range(0, len(answer), 5):
                yield part(content=answer[start:start + 5])
                await asyncio.sleep(pause)
                if "crash" in text:
                    yield json.dumps({"error": "the model runner stopped"}) + "\n"
                    return
            yield json.dumps({
                "message": {"role": "assistant", "content": ""}, "done": True,
                "done_reason": "length" if "long" in text else "stop",
                "eval_count": 34, "eval_duration": 2_000_000_000,
            }) + "\n"
            state["finished"] += 1
        finally:
            state["active"] -= 1
    return StreamingResponse(parts())


if __name__ == "__main__":
    uvicorn.run(app, port=int(sys.argv[1]), log_level="error")
