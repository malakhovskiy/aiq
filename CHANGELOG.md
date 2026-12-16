# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

### Added

- Command mode: `aiq '...' | bash` prints only a runnable command when a shell
  reads the output; `--exec` and `--no-exec` force it on or off. Incomplete or
  ambiguous answers print nothing to stdout and exit with 4.
- PowerShell and cmd support in command mode: `aiq --exec '...' | iex`, with
  `--shell` to choose the target shell explicitly.

### Changed

- `default_model` no longer overrides the `model` of a `[providers.<name>]`
  block, nor the preset model of a provider other than the default one.
- `aiq doctor` exits with 3 when no API key is found.

### Fixed

- A connection that breaks mid-answer, and an error sent inside the stream, are
  reported with exit code 4 instead of a traceback or a silent success.
- HTTP 429 is reported as such instead of being hidden by a 404 from the second
  endpoint candidate.
- Unquoted questions that start with a command name, such as
  `aiq history of rome`, are asked rather than run as a command.
- `aiq config` and `aiq doctor` name the key source that is actually used.
- With several providers and no default, the error says so and names them.
- `--show-thinking` and `--show-model` respect `NO_COLOR` and redirection.
- Closing a pager early (`aiq ... | head -1`) no longer prints a Python warning,
  on Windows included.
- Leading blank lines are stripped from streamed answers.
- The temporary history file is private from the moment it is created.

## [1.0.0] - 2026-12-14

First public release.

### Added

- `aiq <question>` sends a question to any OpenAI-compatible chat endpoint and
  streams the answer.
- Quoted or unquoted questions, and stdin as either the question or the context
  of one.
- Provider presets for OpenAI, OpenRouter, Ollama and LM Studio; arbitrary
  OpenAI-compatible gateways through `[providers.<name>]`.
- Configuration in TOML at `$XDG_CONFIG_HOME/aiq/config.toml`, `~/.aiqrc`,
  `--config` or `$AIQ_CONFIG`, with a documented layering of file, environment
  and flags.
- Four ways to supply an API key: `api_key`, `api_key_env`, `api_key_file`,
  `api_key_command`, plus an optional lookup in the DeepSeek Harness credential
  store that can be switched off per provider.
- `config --init`, `models` and `history` run before anything is configured, so
  the first steps in the README work on a machine that has no config file and
  no exported key yet.
- `--thinking on|off|auto`, `--no-thinking`, `--show-thinking`, with the wire
  representation chosen per provider (`reasoning_toggle`, `thinking_off_payload`,
  `thinking_on_payload`) and an automatic retry when a reasoning model exhausts
  the token budget before answering.
- Conversation continuation: `--continue`, `--new`, `aiq history`,
  `aiq history --clear`.
- Diagnostics: `aiq doctor` (add `--live` for a real round trip),
  `aiq config [--init]`, `aiq models`; keys are always masked in their output.
- Machine friendly output: `--json`, `--no-stream`, `--quiet`, `NO_COLOR`
  support and stable exit codes (2 usage, 3 configuration, 4 model).
- A unit test suite that runs offline, with the HTTP layer as the only
  injection point.
