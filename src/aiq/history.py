"""Conversation history, stored as one small JSON file."""

from __future__ import annotations

import json
import os
from pathlib import Path

MAX_TURNS = 40  # messages kept on disk; the client sends fewer of them


def load(path: Path) -> list[dict]:
    """Return the stored messages; a missing or broken file means no history."""
    try:
        with Path(path).open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [m for m in data if isinstance(m, dict) and m.get("role") in ("user", "assistant")]


def save(path: Path, messages: list[dict]) -> bool:
    """Write the history atomically with private permissions; False on failure."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.unlink(missing_ok=True)  # a leftover would keep its old permissions
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(messages[-MAX_TURNS:], handle, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def append_turn(path: Path, question: str, answer: str, *, keep: int = MAX_TURNS,
                previous: list | None = None) -> bool:
    """Add one question and answer, keeping only the most recent turns.

    Pass previous when the conversation is already known in memory: that is how
    --new starts a stored conversation from scratch instead of appending to the
    one on disk.
    """
    base = load(path) if previous is None else list(previous)
    turn = base + [{"role": "user", "content": question},
                   {"role": "assistant", "content": answer}]
    return save(path, turn[-keep:])


def clear(path: Path) -> bool:
    try:
        Path(path).unlink()
        return True
    except OSError:
        return not Path(path).exists()
