"""Runs the real server against a stand-in for Ollama."""

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from app import context
from app.database import Database
from app.mcp import search, tools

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
        f"DATA_DIR={tmp_path / 'data'}\nCONTEXT_LENGTH=4000\n"
        f"SEARCH_COMMAND={sys.executable} {BACKEND / 'tests' / 'fake_search.py'} {tmp_path / 'web.log'}\n"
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

        def send(self, chat, content, thinking=False, path="messages", search=False):
            response = self.client.post(
                f"/api/conversations/{chat}/{path}",
                json={"content": content, "thinking": thinking, "search": search})
            assert response.status_code == 200, response.text
            return events(response.text)

        def web(self):
            log = tmp_path / "web.log"
            return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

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
    assert first["keep_alive"] == -1 and first["options"]["num_ctx"] == 4000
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
    response = server.client.post(f"/api/conversations/{chat}/messages", json={"content": "x" * 36000})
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


# Web search

def test_search_and_read_a_page(server):
    chat = server.new_chat()
    assert server.client.get("/api/status").json()["search"] is True
    sent = server.send(chat, "read the web about the volcano", thinking=True, search=True)
    steps = [e for e in sent if e["type"] == "step"]
    assert [(e["number"], e["running"]) for e in steps] == [(0, True), (0, False), (1, True), (1, False)]
    answer = server.messages(chat)[1]
    searched, read = answer["steps"]
    assert searched["query"] == "read the web about the volcano"
    # The address that is not a web page is left out.
    assert [r["url"] for r in searched["results"]] == ["https://one.example/a?b=1", "https://two.example/"]
    assert read["url"] == "https://one.example/a?b=1" and read["number"] == 1
    assert answer["content"].startswith("It was 1994 [1], see `x[1]` and a < b.")
    assert (answer["status"], answer["tokens"], answer["seconds"]) == ("complete", 54, 4.0)
    assert answer["thinking"].count("Let me think.") == 3

    last = server.ollama()["requests"][-1]
    assert [m["role"] for m in last["messages"]] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    page = last["messages"][-1]["content"]
    # The useful end of a long page is found, without its link addresses.
    assert "erupted in 1994." in page and "x.example" not in page and "Content info" not in page
    size = context.prompt_tokens(last["messages"]) + last["options"]["num_predict"]
    assert size <= 4000 and last["options"]["num_predict"] > 1000

    # The next answer gets only the text, and no tools unless asked.
    server.send(chat, "thanks")
    last = server.ollama()["requests"][-1]
    assert "tools" not in last and [m["role"] for m in last["messages"]] == ["system", "user", "assistant", "user"]
    assert "search the web" not in last["messages"][0]["content"]


def test_without_the_switch_nothing_goes_to_the_web(server):
    server.send(server.new_chat(), "read the web")
    assert server.web() == [] and "tools" not in server.ollama()["requests"][0]


def test_a_page_cannot_make_the_model_open_its_own_address(server):
    chat = server.new_chat()
    server.send(chat, "read the web evil", search=True)
    refused = server.messages(chat)[1]["steps"][2]
    assert refused["refused"] == "https://evil.example/?chat=SECRET"
    assert [c.get("url") for c in server.web()] == [None, "https://one.example/a?b=1"]


def test_an_address_the_user_wrote_can_be_opened(server):
    chat = server.new_chat()
    server.send(chat, "web typed (see https://typed.example/page/).", search=True)
    assert [c.get("url") for c in server.web()] == ["https://typed.example/page/"]


def test_a_call_written_as_text_works_and_is_not_shown(server):
    chat = server.new_chat()
    sent = server.send(chat, "web astext", search=True)
    answer = server.messages(chat)[1]
    assert len(server.web()) == 1 and len(answer["steps"]) == 1
    assert answer["content"].startswith("Let me look.\n\nIt was 1994")
    shown = "".join(e["text"] for e in sent if e["type"] == "answer")
    assert "<tool" not in shown and "<function" not in shown


def test_searching_has_a_limit(server):
    chat = server.new_chat()
    server.send(chat, "web endless", search=True)
    answer = server.messages(chat)[1]
    assert len(server.web()) == tools.MAX_CALLS == len(answer["steps"]) and answer["content"]


def test_search_problems_are_explained_and_the_model_still_answers(server):
    chat = server.new_chat()
    for word, reason in (("blocked", "refusing"), ("die", "stopped working")):
        server.send(chat, f"web {word}", search=True)
        answer = server.messages(chat)[-1]
        assert reason in answer["steps"][0]["problem"] and answer["content"]
    server.send(chat, "web again", search=True)  # a new server has started
    assert server.messages(chat)[-1]["steps"][0]["results"]
    assert len({c["pid"] for c in server.web()}) == 2


def test_stop_during_a_search(server):
    chat = server.new_chat()
    url = f"/api/conversations/{chat}/messages"
    with server.client.stream("POST", url, json={"content": "web slow", "search": True}) as response:
        lines = response.iter_lines()
        while '"step"' not in next(lines):
            pass
        time.sleep(1.5)
        began = time.monotonic()
        assert server.client.post(f"/api/conversations/{chat}/stop").status_code == 204
        assert time.monotonic() - began < 3
    assert server.messages(chat)[1]["status"] == "stopped"
    server.send(chat, "web again", search=True)
    assert server.messages(chat)[-1]["steps"][0]["results"]


def test_the_search_server_stops_with_the_chat(server):
    server.send(server.new_chat(), "web", search=True)
    pid = server.web()[0]["pid"]
    os.kill(pid, 0)
    server.stop()
    time.sleep(0.5)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    server.start()


def test_the_search_server_stops_when_idle(tmp_path):
    async def run():
        command = [sys.executable, str(BACKEND / "tests" / "fake_search.py"), str(tmp_path / "log")]
        web = search.McpServer("Web search", command, {}, idle_seconds=0.5)
        pids = set()
        for _ in range(2):
            await web.call("search", {"query": "x"}, 10)
            pids.add(json.loads((tmp_path / "log").read_text().splitlines()[-1])["pid"])
            await asyncio.sleep(3.5)
            for pid in pids:
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
        assert len(pids) == 2
        await web.close()
    asyncio.run(run())


def test_the_real_search_server_writes_results_as_expected():
    from duckduckgo_mcp_server.server import DuckDuckGoSearcher, SearchBlockedError, SearchResult
    searcher = DuckDuckGoSearcher(ref_url_threshold=0)
    text = searcher.format_results_for_llm([
        SearchResult(title="One", link="https://one.example/" + "x" * 300, snippet="S 1", position=1),
        SearchResult(title="Two", link="https://two.example/", snippet="", position=2)])
    assert tools.RESULT.findall(text) == [
        ("One", "https://one.example/" + "x" * 300, "S 1"), ("Two", "https://two.example/", "")]
    assert "blocked or challenged" in searcher.format_blocked_error(SearchBlockedError(202, "httpx"))


def test_addresses_are_found_in_what_the_user_wrote():
    assert tools.addresses_in("See https://a.example/x_(y), (http://b.example/z). ftp://c.example") == [
        "https://a.example/x_(y)", "http://b.example/z"]


def test_an_older_database_is_copied_and_upgraded(tmp_path):
    path = tmp_path / "chat.db"
    old = sqlite3.connect(path)
    schema = (BACKEND / "app" / "schema.sql").read_text()
    old.executescript("\n".join(line for line in schema.splitlines() if not line.strip().startswith("steps")))
    old.execute("INSERT INTO conversations (id, title, system_prompt) VALUES ('a', 'Old', 's')")
    old.execute("INSERT INTO messages (conversation_id, role, content) VALUES ('a', 'user', 'Ciao')")
    old.commit()
    old.close()
    for _ in range(2):
        message = Database(path).messages("a")[0]
        assert message["content"] == "Ciao" and message["steps"] == []
    copy = tmp_path / "chat.db.before-version-1"
    assert copy.stat().st_mode & 0o777 == 0o600
    assert sqlite3.connect(copy).execute("SELECT content FROM messages").fetchone() == ("Ciao",)
