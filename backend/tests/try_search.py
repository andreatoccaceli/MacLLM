"""Asks the running chat questions that need the web, and reports how it did.

./test-search.sh runs this. pytest skips it, because it needs the real model and the internet.
The test chats are deleted at the end.
"""

import json
import time

import httpx

from app.config import load

QUESTIONS = [
    "What is the latest stable version of Python? Search the web.",
    "Che tempo fa oggi a Milano? Cerca sul web.",
    "Who won the most recent Formula 1 world championship? Search the web.",
    "Quali sono le ultime notizie sul Politecnico di Milano? Cerca sul web.",
    "What did Ollama change in its latest release? Search the web.",
    "Qual è il prezzo attuale di un Mac mini in Italia? Cerca sul web.",
    "Open https://www.python.org/downloads/ and tell me what it offers.",
    "Find one recent paper about small language models and say what it found. Search the web.",
]


def ask(client: httpx.Client, question: str) -> tuple[dict | None, float]:
    chat = client.post("/api/conversations", json={"title": "Search test"}).json()["id"]
    began = time.monotonic()
    try:
        response = client.post(f"/api/conversations/{chat}/messages",
                               json={"content": question, "search": True, "thinking": True})
        if response.status_code != 200:
            print(f"  {response.json().get('detail')}")
            return None, 0
        events = [json.loads(part[6:]) for part in response.text.split("\n\n") if part]
        return events[-1].get("message"), time.monotonic() - began
    finally:
        client.delete(f"/api/conversations/{chat}")


def main():
    settings = load()
    client = httpx.Client(base_url=f"http://127.0.0.1:{settings.port}", timeout=None, trust_env=False)
    good = 0
    for number, question in enumerate(QUESTIONS, 1):
        print(f"\n{number}. {question}")
        message, seconds = ask(client, question)
        if not message:
            print("  No answer")
            continue
        steps = message["steps"]
        found = any(not s.get("problem") for s in steps)
        clean = "<tool_call" not in message["content"] and "<function" not in message["content"]
        ok = found and clean and message["status"] == "complete" and bool(message["content"].strip())
        good += ok
        print(f"  {'GOOD' if ok else 'PROBLEM'}  {seconds:.0f} seconds, ended: {message['status']}")
        for step in steps:
            what = step.get("query") or step.get("url") or step.get("refused") or step["tool"]
            print(f"  - {step['tool']}: {what}" + (f"  ({step['problem']})" if step.get("problem") else ""))
        if not steps:
            print("  - it did not search")
        print("  " + " ".join(message["content"].split())[:300])
    print(f"\n{good} of {len(QUESTIONS)} worked.")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPError as error:
        raise SystemExit(f"The chat did not answer: {error}")
