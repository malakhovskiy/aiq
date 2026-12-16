"""Where the API key comes from.

A provider never has to store a key in clear text. These sources are tried in
order, and the first one that yields a value wins:

    1. AIQ_API_KEY                     (ad hoc override for the selected provider)
    2. api_key                         (in the config file; discouraged)
    3. api_key_env -> $NAME            (the usual case)
    4. api_key_file                    (a file holding only the key)
    5. api_key_command                 (a password manager, e.g. pass/openssl)
    6. the DSH credential store        (~/.dsh/.env and ~/.dsh/.credentials.yaml)

The last one is a convenience for people who already keep provider keys in
DeepSeek Harness; turn it off per provider with dsh_credentials = false.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .config import Provider
from .errors import CredentialError

MAX_KEY_LENGTH = 4096


def dsh_home() -> Path:
    """The DSH harness home, read late so tests and DSH_HOME can redirect it."""
    raw = os.environ.get("DSH_HOME") or ""
    return Path(raw).expanduser() if raw else Path.home() / ".dsh"


def mask(value: str | None) -> str:
    """Short, safe fingerprint of a secret: first four characters only."""
    if not value:
        return "(not set)"
    head = value[:4] if len(value) > 8 else value[:1]
    return head + "... (" + str(len(value)) + " chars)"


def describe_credential_source(provider: Provider) -> str:
    """How the key would be obtained; the key itself is never included.

    Follows the order of resolve_api_key, except that api_key_command is named
    without being run: it may ask for a password.
    """
    if _clean(os.environ.get("AIQ_API_KEY")):
        return "env AIQ_API_KEY"
    if _clean(provider.api_key):
        return "config file api_key (" + str(len(provider.api_key)) + " chars, hidden)"
    name = provider.api_key_env
    if name and _clean(os.environ.get(name)):
        return "env $" + name
    if provider.api_key_file and _from_file(provider.api_key_file):
        return "file " + provider.api_key_file
    if provider.api_key_command:
        return "command " + provider.api_key_command
    if provider.dsh_credentials and name and (_dsh_env_value(name)
                                              or _dsh_credentials_ref(name)):
        return "DSH credential store for $" + name
    if name:
        return "env $" + name + " (not set)"
    if provider.api_key_file:
        return "file " + provider.api_key_file + " (missing or empty)"
    return "none configured"


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().strip('"').strip("'").strip()
    if not text:
        return None
    if len(text) > MAX_KEY_LENGTH:
        return None
    return text


def _from_file(path_text: str) -> str | None:
    path = Path(path_text).expanduser()
    try:
        return _clean(path.read_text(encoding="utf-8"))
    except OSError:
        return None


def _from_command(command: str) -> str | None:
    try:
        done = subprocess.run(  # noqa: S602 - the command is authored by the user
            command, shell=True, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    for line in (done.stdout or "").splitlines():
        value = _clean(line)
        if value:
            return value
    return None


def _dsh_env_value(name: str) -> str | None:
    """KEY=value lines from the DSH harness environment file."""
    path = dsh_home() / ".env"
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        if key.strip().replace("export ", "", 1).strip() == name:
            return _clean(value)
    return None


def _dsh_credentials_ref(name: str) -> str | None:
    """Read refs: from the DSH credential file, which is flat key: value YAML."""
    path = dsh_home() / ".credentials.yaml"
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    in_refs = False
    for line in lines:
        if not line[:1].isspace() and line.rstrip().endswith(":"):
            in_refs = line.rstrip() == "refs:"
            continue
        if not in_refs or ":" not in line:
            continue
        key, _, value = line.strip().partition(":")
        if key.strip().strip('"').strip("'") == name:
            return _clean(value.split(" #", 1)[0])
    return None


def resolve_api_key(provider: Provider) -> tuple[str, str]:
    """Return (key, source); raises CredentialError when nothing yielded a key."""
    tried: list[str] = []

    direct = _clean(os.environ.get("AIQ_API_KEY"))
    if direct:
        return direct, "env AIQ_API_KEY"
    tried.append("env AIQ_API_KEY")

    if provider.api_key:
        value = _clean(provider.api_key)
        if value:
            return value, "config file api_key"
    if provider.api_key_env:
        value = _clean(os.environ.get(provider.api_key_env))
        if value:
            return value, "env $" + provider.api_key_env
        tried.append("env $" + provider.api_key_env)
    if provider.api_key_file:
        value = _from_file(provider.api_key_file)
        if value:
            return value, "file " + provider.api_key_file
        tried.append("file " + provider.api_key_file)
    if provider.api_key_command:
        value = _from_command(provider.api_key_command)
        if value:
            return value, "command " + provider.api_key_command
        tried.append("command " + provider.api_key_command)

    if provider.dsh_credentials and provider.api_key_env:
        for getter in (_dsh_env_value, _dsh_credentials_ref):
            value = getter(provider.api_key_env)
            if value:
                return value, "DSH credential store (" + str(dsh_home()) + ")"
        tried.append("DSH credential store for $" + provider.api_key_env)

    raise CredentialError(
        "no API key for provider " + provider.name + "; tried " + ", ".join(tried),
        hint="export the key, or set api_key / api_key_env / api_key_file / "
             "api_key_command in [providers." + provider.name + "]")
