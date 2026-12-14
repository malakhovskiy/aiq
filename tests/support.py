"""Small helpers shared by the tests: isolated environment and fake responses."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile

MANAGED = ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "TEAM_KEY", "NO_COLOR")


def _is_ambient(name: str) -> bool:
    return name.startswith("AIQ_")


@contextlib.contextmanager
def env(**updates):
    """Set variables for the block; None means unset. Restores afterwards."""
    saved = {}
    for key, value in updates.items():
        saved[key] = os.environ.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(value)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextlib.contextmanager
def isolated_env(**extra):
    """Run a block as if it landed on a clean machine.

    Beyond the obvious API keys, the configuration file, the history file and
    the DSH credential store are redirected into fresh temporary directories:
    a test must never see, or be steered by, the setup of whoever runs it.
    """
    scratch = tempfile.mkdtemp(prefix="aiq-clean-")
    updates: dict = {
        "AIQ_CONFIG": None,
        "XDG_CONFIG_HOME": os.path.join(scratch, "config"),
        "XDG_STATE_HOME": os.path.join(scratch, "state"),
        "DSH_HOME": os.path.join(scratch, "dsh"),
        "NO_COLOR": "1",
    }
    for name in MANAGED:
        updates[name] = None
    for name in os.environ:
        if _is_ambient(name):
            updates[name] = None
    updates.update(extra)
    with env(**updates):
        yield


class FakeResponse:
    """Stands in for the object urllib returns, for both streaming and not."""

    def __init__(self, body=None, lines=(), headers=None):
        self._body = body
        self._lines = list(lines)
        self.headers = headers or {}

    def read(self):
        if isinstance(self._body, (dict, list)):
            return json.dumps(self._body).encode("utf-8")
        return (self._body or "").encode("utf-8")

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def sse(chunks, model="test-model", finish="stop"):
    """Build SSE byte lines out of (field, text) pairs, e.g. content/reasoning."""
    lines = []
    for field, text in chunks:
        delta = {"content": text} if field == "content" else {"reasoning_content": text}
        event = {"model": model, "choices": [{"index": 0, "delta": delta}]}
        lines.append(("data: " + json.dumps(event)).encode("utf-8"))
    lines.append(("data: " + json.dumps({"model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}))
                .encode("utf-8"))
    lines.append(b"data: [DONE]")
    return lines
