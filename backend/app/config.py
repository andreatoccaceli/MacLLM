"""Settings from .env, on top of the defaults in .env.example."""

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The tests point this at a file of their own.
ENV_FILE = Path(os.environ.get("LOCAL_CHAT_ENV", ROOT / ".env"))


def read_env_file(path: Path) -> dict[str, str]:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def is_yes(value: str) -> bool:
    return value.lower() in ("true", "yes", "1", "on")


@dataclass(frozen=True)
class Settings:
    model: str
    ollama_url: str
    context_length: int
    keep_alive: int | str
    thinking_default: bool
    thinking_supported: str
    system_prompt: str
    web_search: bool
    search_region: str
    search_command: str
    port: int
    data_dir: Path

    @property
    def database(self) -> Path:
        return self.data_dir / "chat.db"


def load(env_file: Path = ENV_FILE) -> Settings:
    values = {**read_env_file(ROOT / ".env.example"), **read_env_file(env_file)}
    keep_alive = values["KEEP_ALIVE"]
    return Settings(
        model=values["MODEL"],
        ollama_url=values["OLLAMA_URL"].rstrip("/"),
        context_length=int(values["CONTEXT_LENGTH"]),
        # Ollama reads a bare number as seconds only when it is not a string.
        keep_alive=int(keep_alive) if keep_alive.lstrip("-").isdigit() else keep_alive,
        thinking_default=is_yes(values["THINKING_DEFAULT"]),
        thinking_supported=values["THINKING_SUPPORTED"].lower(),
        system_prompt=values["SYSTEM_PROMPT"],
        web_search=is_yes(values["WEB_SEARCH"]),
        search_region=values["SEARCH_REGION"].lower(),
        search_command=values.get("SEARCH_COMMAND", ""),
        port=int(values["PORT"]),
        data_dir=Path(values.get("DATA_DIR") or ROOT / "data"),
    )
