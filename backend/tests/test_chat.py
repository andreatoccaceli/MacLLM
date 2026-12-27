"""Runs the real server against a stand-in for Ollama."""

import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from app import context

BACKEND = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url):
    for _ in range(100):
        try:
            return httpx.get(url, trust_env=False)
        except httpx.HTTPError:
            time.sleep(0.1)
    raise AssertionError(f"{url} did not start")


@pytest.fixture
def server(tmp_path):
    chat_port, ollama_port = free_port(), free_port()
    env_file = tmp_path / "env"
    env_file.write_text(
        f"MODEL=test-model\nPORT={chat_port}\nOLLAMA_URL=http://127.0.0.1:{ollama_port}\n"
        f"DATA_DIR={tmp_path / 'data'}\nCONTEXT_LENGTH=1000\n"
    )
    env = {**os.environ, "LOCAL_CHAT_ENV": str(env_file)}
    fake = subprocess.Popen([sys.executable, "tests/fake_ollama.py", str(ollama_port)], cwd=BACKEND)

    class Server:
        client = httpx.Client(base_url=f"http://127.0.0.1:{chat_port}", timeout=20, trust_env=False)
        process = None

        def start(self):
            self.process = subprocess.Popen([sys.executable, "-m", "app"], cwd=BACKEND, env=env)
            wait_for(f"http://127.0.0.1:{chat_port}/")

        def stop(self):
            self.process.terminate()
            self.process.wait(10)

        def stop_ollama(self):
            fake.terminate()
            fake.wait(10)

        def ollama(self):
            return httpx.get(f"http://127.0.0.1:{ollama_port}/requests", trust_env=False).json()

        def new_chat(self, title="Test"):
            return self.client.post("/api/conversations", json={"title": title}).json()["id"]

        def send(self, chat, content, thinking=False, path="messages"):
            response = self.client.post(
                f"/api/conversations/{chat}/{path}", json={"content": content, "thinking": thinking})
            assert response.status_code == 200, response.text
            return events(response.text)

        def messages(self, chat):
            return self.client.get(f"/api/conversations/{chat}").json()["messages"]

    wait_for(f"http://127.0.0.1:{ollama_port}/requests")
    running = Server()
    running.start()
    running.port = chat_port
    yield running
    running.stop()
    fake.terminate()
    fake.wait(10)


def events(text):
    return [json.loads(part[6:]) for part in text.split("\n\n") if part]


def test_answer_streams_and_is_saved(server):
    chat = server.new_chat("Ciao   come\nstai")
    sent = server.send(chat, "Ciao", thinking=True)
    assert [e["type"] for e in sent[:3]] == ["saved", "started", "thinking"]
    assert sent[-1]["type"] == "done"
    user, answer = server.messages(chat)
    assert user["content"] == "Ciao"
    assert answer["thinking"] == "Let me think."
    assert answer["content"].startswith("You said: Ciao")
    assert (answer["status"], answer["tokens"], answer["seconds"]) == ("complete", 34, 2.0)
    assert server.client.get("/api/conversations").json()[0]["title"] == "Ciao come stai"

    server.send(chat, "Again")
    first, second = server.ollama()["requests"]
    assert first["think"] is True and second["think"] is False
    assert first["keep_alive"] == -1 and first["options"]["num_ctx"] == 1000
    # The start of the prompt is unchanged, and old thinking is not sent back.
    assert second["messages"][:2] == first["messages"]
    assert "think" not in json.dumps(second["messages"])


def test_answer_survives_a_lost_connection_and_can_be_joined(server):
    chat = server.new_chat()
    url = f"/api/conversations/{chat}/messages"
    with server.client.stream("POST", url, json={"content": "slow"}) as response:
        next(response.iter_lines())
    assert server.client.get(f"/api/conversations/{chat}").json()["answering"]
    assert server.client.post(url, json={"content": "too soon"}).status_code == 409
    joined = events(server.client.get(f"/api/conversations/{chat}/stream").text)
    text = "".join(e["text"] for e in joined if e["type"] == "answer")
    assert text == server.messages(chat)[1]["content"]
    assert joined[-1]["message"]["status"] == "complete"
    assert server.client.get(f"/api/conversations/{chat}/stream").status_code == 404


def test_stop_saves_what_exists_and_frees_the_model(server):
    chat = server.new_chat()
    url = f"/api/conversations/{chat}/messages"
    with server.client.stream("POST", url, json={"content": "slow"}) as response:
        lines = response.iter_lines()
        while '"answer"' not in next(lines):
            pass
        assert server.client.post(f"/api/conversations/{chat}/stop").status_code == 204
    answer = server.messages(chat)[1]
    assert answer["status"] == "stopped" and answer["content"]
    time.sleep(0.5)
    assert server.ollama()["active"] == 0 and server.ollama()["finished"] == 0


def test_one_answer_at_a_time(server):
    chats = [server.new_chat(str(n)) for n in range(3)]
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(lambda chat: server.send(chat, "hello"), chats))
    assert server.ollama()["most_active"] == 1
    assert all(r[-1]["message"]["status"] == "complete" for r in results)
    assert any(e["type"] == "waiting" for r in results for e in r)


def test_failures_are_explained_and_can_be_retried(server):
    chat = server.new_chat()
    sent = server.send(chat, "refuse")
    assert "out of memory" in sent[-2]["text"] and sent[-1]["message"] is None
    assert len(server.messages(chat)) == 1

    sent = server.send(chat, "crash")
    assert "runner stopped" in sent[-2]["text"]
    assert server.messages(chat)[-1]["status"] == "failed"
    server.send(chat, "", path="retry")
    assert [m["role"] for m in server.messages(chat)] == ["user", "user", "assistant"]

    server.send(chat, "long")
    assert server.messages(chat)[-1]["status"] == "cut_off"


def test_without_ollama_nothing_is_saved(server):
    chat = server.new_chat()
    server.stop_ollama()
    status = server.client.get("/api/status").json()
    assert not status["ready"] and "Open the Ollama app" in status["problem"]
    response = server.client.post(f"/api/conversations/{chat}/messages", json={"content": "hi"})
    assert response.status_code == 503 and "Open the Ollama app" in response.json()["detail"]
    assert server.messages(chat) == []


def test_too_long_a_message_is_refused(server):
    chat = server.new_chat()
    response = server.client.post(f"/api/conversations/{chat}/messages", json={"content": "x" * 9000})
    assert response.status_code == 413 and "too long" in response.json()["detail"]
    assert server.messages(chat) == []


def test_chats_can_be_renamed_deleted_and_survive_a_restart(server):
    keep, drop = server.new_chat("keep"), server.new_chat("drop")
    server.send(keep, "remember me")
    assert server.client.patch(f"/api/conversations/{keep}", json={"title": "Kept"}).status_code == 200
    assert server.client.delete(f"/api/conversations/{drop}").status_code == 204
    assert server.client.get(f"/api/conversations/{drop}").status_code == 404
    server.stop()
    server.start()
    assert [c["title"] for c in server.client.get("/api/conversations").json()] == ["Kept"]
    assert len(server.messages(keep)) == 2


def test_deleting_a_chat_while_it_is_answered(server):
    chat = server.new_chat()
    with server.client.stream("POST", f"/api/conversations/{chat}/messages", json={"content": "slow"}) as r:
        next(r.iter_lines())
    assert server.client.delete(f"/api/conversations/{chat}").status_code == 204
    assert server.client.get("/api/conversations").json() == []


@pytest.mark.parametrize("headers", [
    {"Host": "evil.example"},
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
])
def test_other_websites_are_refused(server, headers):
    assert server.client.post("/api/conversations", json={"title": "x"}, headers=headers).status_code == 403
    assert server.client.get("/api/conversations").json() == []


def test_a_tunnel_on_any_local_port_is_accepted(server):
    headers = {"Host": "localhost:9123", "Origin": "http://localhost:9123"}
    assert server.client.post("/api/conversations", json={"title": "x"}, headers=headers).status_code == 201


def test_only_this_computer_can_connect(server):
    address = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()
    if not address:
        pytest.skip("this computer has no network address")
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"http://{address[0]}:{server.port}/", trust_env=False, timeout=3)


def test_context_is_trimmed_rarely_and_from_a_question():
    messages, start, starts = [], 0, []
    for turn in range(40):
        messages.append({"id": 2 * turn + 1, "role": "user", "content": "q" * 90})
        prompt, start, room = context.build("system", messages, start, 1000)
        starts.append(start)
        assert prompt[1]["role"] == "user" and prompt[-1]["content"] == "q" * 90
        assert room >= 390
        messages.append({"id": 2 * turn + 2, "role": "assistant", "content": "a" * 90})
    assert start > 0
    changes = sum(a != b for a, b in zip(starts, starts[1:]))
    assert changes <= 12
