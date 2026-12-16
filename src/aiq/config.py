"""Configuration discovery, validation and merging.

The effective configuration is built from five layers, later layers win:

    1. built-in defaults
    2. the built-in preset of the selected provider
    3. the configuration file (~/.config/aiq/config.toml, see docs/configuration.md)
    4. AIQ_* environment variables
    5. command line flags

No secret has to live in a file: a provider may point at an environment
variable, a file or a command instead of storing the key in clear text.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .errors import ConfigError

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - only on old interpreters
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore[assignment]

CONFIG_DIR = "aiq"
CONFIG_NAME = "config.toml"
LEGACY_RC = ".aiqrc"
APP = "aiq"

DEFAULT_SYSTEM_PROMPT = (
    "You are a terminal assistant. Answer directly and keep it short: no preamble, "
    "no restating the question. Reply in the language the question is asked in. Put "
    "commands, code and paths in Markdown. When asked for a command, give the command "
    "first and only then one or two lines of explanation."
)

THINKING_VALUES = ("auto", "on", "off")
REASONING_TOGGLES = ("none", "chat_template_kwargs", "reasoning_effort")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")

# Providers that work out of the box, without a configuration file.
PRESETS: dict[str, dict[str, Any]] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4.1-mini", "o4-mini"],
        "reasoning_toggle": "reasoning_effort",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "model": "openai/gpt-4o-mini",
        "reasoning_toggle": "reasoning_effort",
        "headers": {
            "HTTP-Referer": "https://github.com/malakhovskiy/aiq",
            "X-Title": "aiq",
        },
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "api_key": "ollama",
        "model": "llama3.2",
    },
    "lmstudio": {
        "base_url": "http://localhost:1234/v1",
        "api_key": "lm-studio",
        "model": "local-model",
    },
}

TOP_LEVEL_KEYS = {
    "default_provider", "default_model", "max_tokens", "timeout", "stream",
    "temperature", "effort", "thinking", "system_prompt", "history",
    "history_path", "color", "providers",
}
PROVIDER_KEYS = {
    "display_name", "base_url", "api", "api_key", "api_key_env", "api_key_file",
    "api_key_command", "model", "models", "reasoning_toggle", "thinking_off_payload",
    "thinking_on_payload", "extra_payload", "headers", "dsh_credentials",
}


def config_home() -> Path:
    """Directory holding the configuration file, XDG_CONFIG_HOME aware."""
    raw = os.environ.get("XDG_CONFIG_HOME") or ""
    base = Path(raw).expanduser() if raw else Path.home() / ".config"
    return base / CONFIG_DIR


def state_home() -> Path:
    """Directory holding the conversation history, XDG_STATE_HOME aware."""
    raw = os.environ.get("XDG_STATE_HOME") or ""
    base = Path(raw).expanduser() if raw else Path.home() / ".local" / "state"
    return base / APP


def config_candidates() -> list[Path]:
    """Configuration files in priority order; the first existing one wins."""
    raw = os.environ.get("AIQ_CONFIG") or ""
    if raw:
        return [Path(raw).expanduser()]
    return [config_home() / CONFIG_NAME, Path.home() / LEGACY_RC]


def find_config_file(explicit: str | None = None) -> Path | None:
    """Return the configuration file to read, or None when there is none."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError("no such config file: " + str(path))
        return path
    for candidate in config_candidates():
        if candidate.is_file():
            return candidate
    return None


def load_toml(path: Path) -> dict[str, Any]:
    if tomllib is None:  # pragma: no cover - ancient interpreter
        raise ConfigError("reading a config file needs Python 3.11+ (or pip install tomli)")
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except OSError as exc:
        raise ConfigError("cannot read " + str(path) + ": " + str(exc)) from exc
    except ValueError as exc:
        raise ConfigError("invalid TOML in " + str(path) + ": " + str(exc)) from exc


def _as_dict(value: Any, what: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    raise ConfigError(what + " must be a table, got " + type(value).__name__)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


@dataclass
class Provider:
    """One OpenAI-compatible endpoint plus the way to authenticate against it."""

    name: str
    base_url: str = ""
    api: str = "chat-completions"
    display_name: str = ""
    api_key: str | None = None
    api_key_env: str | None = None
    api_key_file: str | None = None
    api_key_command: str | None = None
    model: str | None = None
    models: tuple[str, ...] = ()
    reasoning_toggle: str = "none"
    thinking_off_payload: dict[str, Any] | None = None
    thinking_on_payload: dict[str, Any] | None = None
    extra_payload: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    dsh_credentials: bool = True
    source: str = "builtin"

    def label(self) -> str:
        return self.display_name or self.name

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any], source: str) -> Provider:
        unknown = sorted(set(data) - PROVIDER_KEYS)
        if unknown:
            raise ConfigError("unknown key(s) in [providers." + name + "]: " + ", ".join(unknown))
        api = str(data.get("api", "chat-completions"))
        if api != "chat-completions":
            raise ConfigError("unsupported api " + repr(api) + " for provider " + name
                              + " (aiq speaks OpenAI chat completions)")
        toggle = str(data.get("reasoning_toggle", "none"))
        if toggle not in REASONING_TOGGLES:
            raise ConfigError("reasoning_toggle must be one of "
                              + ", ".join(REASONING_TOGGLES) + ", got " + repr(toggle))
        models = data.get("models", ()) or ()
        if isinstance(models, str):
            models = [models]
        if not isinstance(models, (list, tuple)):
            raise ConfigError("models in [providers." + name + "] must be a list")
        return cls(
            name=name,
            base_url=str(data.get("base_url", "") or "").strip(),
            api=api,
            display_name=str(data.get("display_name", "") or ""),
            api_key=_text(data.get("api_key")),
            api_key_env=_text(data.get("api_key_env")),
            api_key_file=_text(data.get("api_key_file")),
            api_key_command=_text(data.get("api_key_command")),
            model=_text(data.get("model")),
            models=tuple(str(m) for m in models),
            reasoning_toggle=toggle,
            thinking_off_payload=_as_dict(data.get("thinking_off_payload"),
                                          "thinking_off_payload") or None,
            thinking_on_payload=_as_dict(data.get("thinking_on_payload"),
                                         "thinking_on_payload") or None,
            extra_payload=_as_dict(data.get("extra_payload"), "extra_payload"),
            headers={str(k): str(v)
                     for k, v in _as_dict(data.get("headers"), "headers").items()},
            dsh_credentials=bool(data.get("dsh_credentials", True)),
            source=source,
        )

@dataclass
class Settings:
    """Everything the client needs to make one request."""

    provider: Provider
    model: str
    max_tokens: int = 4096
    timeout: float = 240.0
    stream: bool = True
    temperature: float | None = None
    effort: str | None = None
    thinking: str = "auto"
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    history: bool = True
    history_path: Path = field(default_factory=lambda: state_home() / "session.json")
    color: str = "auto"
    config_path: Path | None = None

    def use_color(self, stream_to) -> bool:
        if self.color == "always":
            return True
        if self.color == "never":
            return False
        if os.environ.get("NO_COLOR"):
            return False
        return bool(getattr(stream_to, "isatty", lambda: False)())

    def describe(self) -> list[str]:
        """Human readable dump used by the config command; never prints the key.

        Only the credential source is shown, never the value: describe_credential
        _source returns labels such as "env $TEAM_KEY".
        """
        from .credentials import describe_credential_source

        return [
            "config file     " + (str(self.config_path) if self.config_path
                                  else "(none: defaults, presets and environment only)"),
            "provider        " + self.provider.name + " [" + self.provider.label()
            + "], from " + self.provider.source,
            "base url        " + (self.provider.base_url or "(not set)"),
            "model           " + self.model,
            "known models    " + (", ".join(self.provider.models) or "(none declared)"),
            "thinking        " + self.thinking + " (toggle: "
            + self.provider.reasoning_toggle + ")",
            "max tokens      " + str(self.max_tokens),
            "timeout         " + str(self.timeout) + "s",
            "temperature     " + ("(provider default)" if self.temperature is None
                                  else str(self.temperature)),
            "stream          " + str(self.stream),
            "history         " + (str(self.history_path) if self.history else "disabled"),
            "color           " + self.color,
            "api key         " + describe_credential_source(self.provider),
        ]


def _env(name: str) -> str | None:
    value = (os.environ.get(name) or "").strip()
    return value or None


def _first(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _as_int(value, what: str) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(what + " must be an integer, got " + repr(value)) from exc


def _as_float(value, what: str) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(what + " must be a number, got " + repr(value)) from exc


def _as_bool(value, what: str) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    low = str(value).strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    raise ConfigError(what + " must be a boolean, got " + repr(value))


def known_providers(file_providers: dict | None = None) -> dict:
    """Every provider name the user could pass to --provider."""
    out: dict[str, Provider] = {}
    for name, data in PRESETS.items():
        out[name] = Provider.from_dict(name, dict(data), "preset")
    for name, data in (file_providers or {}).items():
        merged = dict(PRESETS.get(str(name), {}))
        if isinstance(data, dict):
            merged.update(data)
        out[str(name)] = Provider.from_dict(str(name), merged, "config file")
    return out


def pick_provider(file_providers: dict | None, name: str | None) -> tuple[Provider, str | None]:
    """Resolve the provider to use; returns it together with an optional warning."""
    warning: str | None = None
    if not name:
        name, warning = _autodetect(file_providers or {})
    if not name and warning:
        raise ConfigError(warning)
    if not name:
        raise ConfigError(
            "no provider selected and none could be guessed",
            hint="create " + str(config_home() / CONFIG_NAME)
            + ", pass --provider, or export AIQ_PROVIDER")
    preset = PRESETS.get(name)
    entry = (file_providers or {}).get(name)
    if preset is None and entry is None:
        names = ", ".join(sorted(set(list(PRESETS) + list((file_providers or {}).keys()))))
        raise ConfigError("unknown provider " + repr(name) + "; known: " + names,
                          hint="add a [providers." + str(name) + "] block to your config file")
    merged: dict = dict(preset or {})
    if isinstance(entry, dict):
        merged.update(entry)
        source = "preset + config file" if preset else "config file"
    else:
        source = "preset"
    provider = Provider.from_dict(str(name), merged, source)
    override = _env("AIQ_BASE_URL")
    if override:
        provider = replace(provider, base_url=override, source="env AIQ_BASE_URL")
    if not provider.base_url:
        raise ConfigError("provider " + name + " has no base_url",
                          hint="set base_url in [providers." + name + "] or export AIQ_BASE_URL")
    if provider.api_key and provider.api_key_command:
        raise ConfigError("provider " + name + " sets both api_key and api_key_command",
                          hint="keep exactly one credential source")
    return provider, warning


def _autodetect(file_providers: dict) -> tuple[str | None, str | None]:
    """Guess a provider when the user configured nothing at all."""
    if file_providers:
        if len(file_providers) == 1:
            return next(iter(file_providers)), None
        return None, ("several providers are configured (" + ", ".join(file_providers)
                      + "): pass --provider or set default_provider in the config file")
    for candidate in ("openai", "openrouter"):
        env_name = PRESETS[candidate].get("api_key_env")
        if env_name and _env(str(env_name)):
            return candidate, ("no provider configured, using " + candidate
                               + " because $" + str(env_name) + " is set")
    return None, None


def resolve(cli: dict) -> tuple[Settings, list[str]]:
    """Build the effective settings from all layers; also returns warnings."""
    warnings: list[str] = []
    path = find_config_file(cli.get("config"))
    data: dict = {}
    if path is not None:
        data = load_toml(path)
        unknown = sorted(set(data) - TOP_LEVEL_KEYS)
        if unknown:
            raise ConfigError("unknown top-level key(s) in " + str(path) + ": "
                              + ", ".join(unknown),
                              hint="supported keys are documented in docs/configuration.md")
    table = data.get("providers", {}) or {}
    if not isinstance(table, dict):
        raise ConfigError("providers must be a table of [providers.<name>] blocks")

    requested = _first(cli.get("provider"), _env("AIQ_PROVIDER"))
    default_provider = _text(data.get("default_provider"))
    provider, warning = pick_provider(table, _first(requested, default_provider))
    if warning:
        warnings.append(warning)

    # default_model belongs to the default provider: it replaces the model of a
    # preset there, but must not be sent to another provider that has its own.
    block = table.get(provider.name)
    block_model = _text(block.get("model")) if isinstance(block, dict) else None
    default_model = _text(data.get("default_model"))
    is_default = requested is None or requested == default_provider
    model = _first(cli.get("model"), _env("AIQ_MODEL"), block_model,
                   default_model if is_default else None, provider.model, default_model)
    if not model:
        raise ConfigError("no model selected for provider " + provider.name,
                          hint="pass --model or set model in [providers." + provider.name + "]")
    if provider.models and model not in provider.models:
        warnings.append("model " + str(model) + " is not among the models declared for "
                        + provider.name)

    thinking = str(_first(cli.get("thinking"), _env("AIQ_THINKING"),
                          _text(data.get("thinking"))) or "auto")
    if thinking not in THINKING_VALUES:
        raise ConfigError("thinking must be one of " + ", ".join(THINKING_VALUES)
                          + ", got " + repr(thinking))

    effort = _first(cli.get("effort"), _env("AIQ_EFFORT"), _text(data.get("effort")))
    if effort and effort not in EFFORTS:
        raise ConfigError("effort must be one of " + ", ".join(EFFORTS)
                          + ", got " + repr(effort))

    stream = _first(False if cli.get("no_stream") else None,
                    _as_bool(_env("AIQ_STREAM"), "AIQ_STREAM"),
                    _as_bool(data.get("stream"), "stream"), True)
    history = _first(_as_bool(_env("AIQ_HISTORY"), "AIQ_HISTORY"),
                     _as_bool(data.get("history"), "history"), True)
    raw_path = _first(_env("AIQ_HISTORY_PATH"), _text(data.get("history_path")))
    history_path = Path(raw_path).expanduser() if raw_path else state_home() / "session.json"

    color = "never" if os.environ.get("NO_COLOR") else "auto"
    configured = _text(data.get("color"))
    if configured:
        if configured not in ("auto", "always", "never"):
            raise ConfigError("color must be auto, always or never, got " + repr(configured))
        color = configured

    settings = Settings(
        provider=provider,
        model=str(model),
        max_tokens=_first(cli.get("max_tokens"),
                          _as_int(_env("AIQ_MAX_TOKENS"), "AIQ_MAX_TOKENS"),
                          _as_int(data.get("max_tokens"), "max_tokens"), 4096),
        timeout=_first(cli.get("timeout"), _as_float(_env("AIQ_TIMEOUT"), "AIQ_TIMEOUT"),
                       _as_float(data.get("timeout"), "timeout"), 240.0),
        stream=bool(stream),
        temperature=_first(cli.get("temperature"),
                           _as_float(_env("AIQ_TEMPERATURE"), "AIQ_TEMPERATURE"),
                           _as_float(data.get("temperature"), "temperature")),
        effort=effort,
        thinking=thinking,
        system_prompt=str(_first(cli.get("system"), _env("AIQ_SYSTEM"),
                                 data.get("system_prompt"), DEFAULT_SYSTEM_PROMPT)),
        history=bool(history),
        history_path=history_path,
        color=color,
        config_path=path,
    )
    if settings.max_tokens <= 0:
        raise ConfigError("max_tokens must be positive")
    if settings.timeout <= 0:
        raise ConfigError("timeout must be positive")
    return settings, warnings
