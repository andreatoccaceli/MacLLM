"""Chooses, downloads and tries the model. install.sh runs this."""

import argparse
import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .config import ENV_FILE, ROOT, load, read_env_file
from .database import Database
from .mcp.search import sandbox_problem, search_server
from .mcp.tools import Browsing
from .ollama import Ollama, OllamaError, can_think, can_use_tools

GB = 1e9
# macOS lets the GPU use about two thirds of the memory on small Macs.
GPU_SHARE = 0.66
CONTEXT_GB = 0.5


def write_env(key: str, value: str):
    source = ENV_FILE if ENV_FILE.exists() else ROOT / ".env.example"
    lines = source.read_text(encoding="utf-8").splitlines()
    entry = f"{key}={value}"
    for number, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[number] = entry
            break
    else:
        lines.append(entry)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_recipes() -> list[dict]:
    recipes = []
    for path in sorted((ROOT / "models").glob("*.Modelfile")):
        text = path.read_text(encoding="utf-8")
        recipe = {"path": path, "text": text}
        for line in text.splitlines():
            if line.startswith("# ") and ": " in line:
                key, value = line[2:].split(": ", 1)
                recipe[key] = value.strip()
        recipes.append(recipe)
    return recipes


def memory_bytes() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        return input(f"{question}{suffix}: ").strip() or default
    except EOFError:
        return default


def confirm(question: str) -> bool:
    return ask(f"{question} (y/n)", "n").lower() in ("y", "yes", "s", "si", "sì")


def fits(size: float) -> bool:
    """Warn about a model that is too large. Returns False if the user backs out."""
    limit = memory_bytes() * GPU_SHARE
    if size + CONTEXT_GB * GB <= limit:
        return True
    print(f"\n  This model needs about {size / GB + CONTEXT_GB:.1f} GB, and the GPU on this Mac "
          f"can use about {limit / GB:.1f} GB.\n  It would be very slow or fail to load.")
    return confirm("  Use it anyway?")


def bare(name: str) -> str:
    return name.removesuffix(":latest")


async def choose(ollama: Ollama, current: str | None) -> str | None:
    """Return the name of a model that is ready in Ollama, or None to ask again."""
    installed = [m for m in await ollama.models() if m.get("size", 0) > 0]
    names = {bare(m["name"]) for m in installed}
    recipes = [r for r in read_recipes() if r["name"] not in names]

    options = []
    print("\nWhich model should answer?\n")
    for model in installed:
        options.append(("installed", model))
        mark = "  (in use now)" if bare(model["name"]) == current else ""
        print(f"  {len(options)}. {bare(model['name'])}, {model['size'] / GB:.1f} GB, "
              f"already in Ollama{mark}")
    for recipe in recipes:
        options.append(("recipe", recipe))
        print(f"  {len(options)}. {recipe['title']}, {recipe['size_gb']} GB download")
    print("\n  Or type a name from ollama.com/library, such as qwen3.5:4b\n")

    default = next((str(n) for n, (kind, m) in enumerate(options, 1)
                    if kind == "installed" and bare(m["name"]) == current), "")
    default = default or ("1" if options else "")
    answer = ask("Number or name", default)
    if not answer:
        return None
    if answer.isdigit():
        if not 1 <= int(answer) <= len(options):
            print("  There is no option with that number.")
            return None
        kind, item = options[int(answer) - 1]
        if kind == "recipe":
            return build_recipe(item)
        return bare(item["name"]) if fits(item["size"]) else None
    if bare(answer) in names:
        return bare(answer)
    return await pull(ollama, answer)


async def pull(ollama: Ollama, name: str) -> str | None:
    print(f"\nDownloading {name} from Ollama")
    layers, checked = {}, False
    try:
        async for part in ollama.pull(name):
            if part.get("total"):
                layers[part["digest"]] = (part.get("completed", 0), part["total"])
                total = sum(t for _, t in layers.values())
                if not checked and total > 0.3 * GB:
                    checked = True
                    if not fits(total):
                        print("  Stopped. Nothing was installed.")
                        return None
                done = sum(c for c, _ in layers.values())
                print(f"\r  {done / GB:.2f} of {total / GB:.2f} GB   ", end="", flush=True)
    except OllamaError as error:
        print(f"\n  {error}")
        return None
    print("\n  Downloaded.")
    return name


def ollama_program() -> str:
    for path in (shutil.which("ollama"), "/usr/local/bin/ollama",
                 "/Applications/Ollama.app/Contents/Resources/ollama"):
        if path and Path(path).exists():
            return path
    raise OllamaError("The ollama command was not found. Open the Ollama app once and try again.")


def build_recipe(recipe: dict) -> str | None:
    size = float(recipe["size_gb"]) * GB
    if not fits(size):
        return None
    folder = ROOT / "data" / "download"
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / recipe["url"].rsplit("/", 1)[1]
    # Ollama keeps its own copy, so both exist for a moment.
    needed = 2 * size + 3 * GB
    if shutil.disk_usage(folder).free < needed:
        print(f"  This needs {needed / GB:.0f} GB of free disk space while it installs.")
        return None

    print(f"\nDownloading {recipe['title']}")
    if not file.exists():
        partial = file.with_name(file.name + ".partial")
        result = subprocess.run(
            ["curl", "-fL", "--progress-bar", "-C", "-", "-o", str(partial), recipe["url"]])
        if result.returncode != 0:
            print("  The download stopped. Run ./install.sh again to continue it.")
            return None
        partial.rename(file)
    (folder / "Modelfile").write_text(recipe["text"], encoding="utf-8")
    result = subprocess.run(
        [ollama_program(), "create", recipe["name"], "-f", "Modelfile"], cwd=folder)
    if result.returncode != 0:
        print("  Ollama could not register the model. The download is kept for another try.")
        return None
    file.unlink()
    (folder / "Modelfile").unlink()
    return recipe["name"]


async def try_model(settings, ollama: Ollama):
    print(f"\nTrying {settings.model}. Loading it can take a moment.")
    thinks = can_think(await ollama.show(settings.model), settings.thinking_supported)
    answered, last = False, {}
    async for part in ollama.chat(
        settings.model, [{"role": "user", "content": "Count from one to thirty in words."}],
        thinking=False if thinks else None, context_length=settings.context_length,
        max_tokens=120, keep_alive=settings.keep_alive,
    ):
        message = part.get("message") or {}
        answered = answered or bool(message.get("content") or message.get("thinking"))
        last = part
    if not answered:
        raise OllamaError("The model gave an empty answer.")
    if last.get("eval_duration"):
        print(f"  Speed: {last['eval_count'] / (last['eval_duration'] / 1e9):.1f} tokens per second")
    print(f"  Thinking: {'available' if thinks else 'not available for this model'}")


async def try_search(settings, ollama: Ollama):
    """Check the web search. A problem here never stops the installation."""
    if not settings.web_search:
        print("  Web search: switched off in .env")
        return
    if not can_use_tools(await ollama.show(settings.model)):
        print("  Web search: not available, because Ollama reports that this model cannot use tools")
        return
    problem = sandbox_problem(settings.database, urlsplit(settings.ollama_url).port or 80)
    if problem:
        write_env("WEB_SEARCH", "false")
        print(f"  Web search: switched off, because its sandbox failed: {problem}")
        return
    server = search_server(settings)
    browsing = Browsing(server, [], settings.context_length)
    try:
        for name, arguments in (("search", {"query": "Mac mini"}), ("read_page", {"page": "1"})):
            step = browsing.describe(name, arguments)
            await browsing.run(step)
            if step.get("problem"):
                print(f"  Web search: ready, but the test did not work now. {step['problem']}")
                return
        print("  Web search: works, inside its sandbox")
    finally:
        await server.close()


async def main(keep: bool):
    settings = load()
    ollama = Ollama(settings.ollama_url)
    try:
        chosen = read_env_file(ENV_FILE).get("MODEL")
        names = {bare(m["name"]) for m in await ollama.models()}
        if not (keep and chosen and bare(chosen) in names):
            model = None
            while not model:
                model = await choose(ollama, bare(chosen) if chosen else None)
                if not model and not confirm("Choose again?"):
                    sys.exit("No model was chosen, so nothing was changed.")
            write_env("MODEL", model)
        settings = load()
        await try_model(settings, ollama)
        Database(settings.database)
        await try_search(settings, ollama)
    except OllamaError as error:
        sys.exit(f"  {error}")
    finally:
        await ollama.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="keep the model already in .env")
    try:
        asyncio.run(main(parser.parse_args().keep))
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
