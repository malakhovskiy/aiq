# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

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
