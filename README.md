# aiq

[![CI](https://github.com/malakhovskiy/aiq/actions/workflows/ci.yml/badge.svg)](https://github.com/malakhovskiy/aiq/actions/workflows/ci.yml)

Ask an AI model from the terminal, in one line.

```console
$ aiq 'how do I watch a markdown file?'

Answer:

    less README.md      # page through it
    glow README.md      # rendered, with colours
    bat README.md       # syntax highlighted
```

`aiq` is a single-purpose command line tool: it sends your question to any
OpenAI-compatible chat endpoint and prints the answer as it arrives. It has no
dependencies beyond the Python standard library, no daemon, no telemetry and no
account of its own — it uses the provider and the key you configure.

- **Works with anything that speaks `/chat/completions`**: OpenAI, OpenRouter,
  Ollama, LM Studio, vLLM and team gateways built on them.
- **Zero config for the common cases**: export `OPENAI_API_KEY` and it just runs.
- **Keys stay where you keep them**: environment variable, file, password
  manager command, or the DeepSeek Harness credential store.
- **Writes the command for you**: `aiq 'size of directories here' | bash` runs it,
  `--exec` only prints it. [PowerShell and cmd](#straight-into-a-shell) work too.
- **Made for a shell, not a chat UI**: pipe stdin in, `--json` out, real exit
  codes, and no colour when the output is redirected.

Contents: [Install](#install) · [Quick start](#quick-start) ·
[Configuration](#configuration) · [Providers](#providers) ·
[Commands](#commands) · [Options](#options) · [Piping](#piping) ·
[Exit codes](#exit-codes) · [Security](#security) · [Development](#development)

## Install

Python 3.11 or newer is required, and nothing else. aiq runs on Linux, macOS and
Windows.

```bash
# from a clone of this repository
python -m pip install .

# or straight from GitHub
pipx install git+https://github.com/malakhovskiy/aiq.git
```

`pipx` is the recommended route: it installs `aiq` into its own virtual
environment and links it into `~/.local/bin`. If the command is not found
afterwards, run `pipx ensurepath` and open a new terminal.

### Run it without installing

```bash
git clone https://github.com/malakhovskiy/aiq.git && cd aiq
PYTHONPATH=src python3 -m aiq.cli 'hello there'
```

## Quick start

1. Point aiq at a model. The fastest way is a built-in preset plus its key:

   ```bash
   export OPENAI_API_KEY=sk-...
   aiq 'summarise this error' < build.log
   ```

   In PowerShell:

   ```powershell
   $env:OPENAI_API_KEY = 'sk-...'
   aiq 'how do I find large files?'
   ```

2. Or describe your provider once in a config file:

   ```bash
   aiq config --init          # writes ~/.config/aiq/config.toml
   $EDITOR ~/.config/aiq/config.toml
   aiq doctor --live          # checks config, key and network in one go
   ```

   A provider block is four lines:

   ```toml
   default_provider = "team-gateway"

   [providers.team-gateway]
   base_url = "https://gateway.example.com/"
   api_key_env = "TEAM_GATEWAY_API_KEY"
   model = "qwen-flash"
   reasoning_toggle = "chat_template_kwargs"
   ```

3. With several providers defined, name the one to use:

```bash
aiq --provider ollama --model llama3.2 'why is my docker build slow?'
```

## Configuration

aiq reads exactly one configuration file, the first one that exists:

1. `--config PATH`, then `$AIQ_CONFIG`
2. `$XDG_CONFIG_HOME/aiq/config.toml` (default `~/.config/aiq/config.toml`)
3. `~/.aiqrc` — the historical single-file location, same TOML format

Layering, later wins:

| Layer | Example |
| --- | --- |
| built-in defaults | `max_tokens = 4096` |
| provider preset | the OpenAI preset brings its own `base_url` |
| config file | `~/.config/aiq/config.toml` |
| environment | `AIQ_MODEL=...`, `AIQ_BASE_URL=...` |
| command line | `--model ...`, `--max-tokens ...` |

Every supported key is listed with comments in
[`config.example.toml`](config.example.toml), explained in
[docs/configuration.md](docs/configuration.md), and recipes per provider are in
[docs/providers.md](docs/providers.md).

## Providers

Four providers are built in, so a name is enough:

| Name | Default `base_url` | Key | Default model |
| --- | --- | --- | --- |
| `openai` | `https://api.openai.com/v1` | `$OPENAI_API_KEY` | `gpt-4o-mini` |
| `openrouter` | `https://openrouter.ai/api/v1` | `$OPENROUTER_API_KEY` | `openai/gpt-4o-mini` |
| `ollama` | `http://localhost:11434/v1` | not needed | `llama3.2` |
| `lmstudio` | `http://localhost:1234/v1` | not needed | `local-model` |

When no provider is configured, aiq picks the first preset whose key is
present in the environment and says so on stderr. A `[providers.<name>]` block
in the config file extends or overrides a preset of the same name — that is how
you point the OpenAI preset at a proxy, for example.

### Reasoning models and thinking tokens

Some models think out loud before answering. `--thinking off` is how you tell
them not to; `--show-thinking` prints the thinking in dim text on stderr while
the answer streams on stdout. How aiq expresses the choice on the wire is a
provider property, because servers disagree about it:

| `reasoning_toggle` | What `--thinking off` sends |
| --- | --- |
| `none` (default) | nothing; the server decides |
| `chat_template_kwargs` | `{"chat_template_kwargs": {"enable_thinking": false}}`, the vLLM convention |
| `reasoning_effort` | nothing; use `--effort` to steer it instead |

A gateway that wants something else can override the whole fragment:

```toml
[providers.exotic]
base_url = "https://gw.example/"
api_key_env = "GW_KEY"
model = "thinker"
thinking_off_payload = { enable_thinking = false }
```

Reasoning models spend the answer budget on thinking first. If the budget runs
out mid-thought, the model returns an empty answer; aiq detects that, retries
once with thinking disabled, and only then tells you to raise `--max-tokens`.

## Commands

```console
aiq 'what is this stack trace about'         # the normal case
aiq doctor                                   # config, key, endpoints (add --live)
aiq config                                   # effective settings, key masked
aiq config --init                            # write a commented starter file
aiq models                                   # providers and their declared models
aiq history                                  # what is stored for --continue
aiq history --clear                          # forget it
aiq --version                                # print the version
```

## Options

| Option | Meaning |
| --- | --- |
| `-p, --provider NAME` | use that provider instead of the default one |
| `-m, --model ID` | model id for that provider |
| `-s, --system TEXT` | replace the system prompt; in command mode, add to it |
| `-t, --temperature X` | sampling temperature |
| `--max-tokens N` | answer budget, thinking included (default 4096) |
| `--timeout SECONDS` | request timeout (default 240) |
| `--effort LEVEL` | `minimal`, `low`, `medium`, `high`, `xhigh` |
| `--thinking [auto\|on\|off]` | let the model reason, or not |
| `--no-thinking` | same as `--thinking off` |
| `--show-thinking` | stream the reasoning to stderr |
| `-c, --continue` | keep the previous exchange in context |
| `--new` | start a fresh conversation |
| `--no-stream` | print the answer only once it is complete |
| `--json` | print `{provider, model, answer, thinking, finish_reason}` |
| `--exec`, `--no-exec` | print only a runnable command, or never do so (default: on when piped into a shell) |
| `--shell NAME` | write the command for that shell; implies `--exec` |
| `-q, --quiet` | suppress status messages |
| `--show-model` | report model and elapsed time on stderr |
| `--config PATH` | use another config file |
| `-V, --version` | print the version |

The defaults behind these flags live in the config file, so you set them once
and forget about them.

## Piping

stdin is the second input channel, and aiq figures out what you meant:

```bash
# stdin is the question, when you type none
echo 'why does tar complain about a short read?' | aiq

# stdin is context, when you do type one
cat build.log | aiq 'what broke here?'

# the answer lands back in the shell
fix=$(git diff | aiq 'write a commit message for this')
```

Piped input is truncated at 60 000 characters, so a stray `cat` of a huge file
cannot eat your context window. When stdout is not a terminal, colours and the
thinking placeholder are off: `aiq '...' > answer.md` writes clean Markdown.

### Straight into a shell

Forgot the exact command? Pipe the answer into a shell and it runs:

```bash
aiq 'show me size of directories here' | bash
aiq --exec 'show me size of directories here'     # only print the command
```

aiq notices that `bash`, `sh`, `zsh`, `dash` or `ksh` is reading the other end
and prints the bare command instead of prose. Nothing is printed until the
answer is complete. If the model returns prose, several alternatives or a
truncated answer, stdout stays empty, so the shell runs nothing. The command
is echoed on stderr with a leading `+` (`--quiet` hides it).

Detection needs the shell right there in the same pipeline. For anything less
direct, such as `| sudo bash`, `| ssh host bash` or `$(...)`, pass `--exec`;
`--no-exec` turns command mode off.

On Windows, always pass `--exec`: PowerShell's `iex` is not a separate process,
so there is nothing to detect.

```powershell
aiq --exec 'show me size of directories here' | iex
```

```bat
aiq --exec "show me size of directories here" | cmd /q
```

aiq writes for the shell it was started from; `--shell` picks another one:
`bash`, `sh`, `zsh`, `dash`, `ksh`, `powershell` (5.1), `pwsh` (7) or `cmd`.
PowerShell runs piped text line by line, so a command that spans several lines
is refused for it, and for `cmd` as well. In a UTF-8 console (`chcp 65001`) `cmd`
garbles non-ASCII input, so such commands are refused too: use PowerShell there.

**The command runs without confirmation.** The model is told not to change
anything you did not ask for, but that is an instruction, not a guarantee. For
anything that deletes or overwrites, look at it with `--exec` first.

**A command that runs is not always right.** The model does not see your files, so
it may pick the wrong column of a log and still print a plausible table. Describe
the format in the question, and read the `+` line before you trust a number.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | the answer was printed |
| `2` | wrong command line, nothing to ask, or `config --init` refused to overwrite |
| `3` | configuration or key problem (typo in a key, unknown provider, no model); also from `aiq doctor` |
| `4` | the endpoint was unreachable, failed mid-answer, or the model returned nothing usable; in command mode, also when the answer is not exactly one command |
| `130` | interrupted with Ctrl-C |

## Security

- aiq never writes a key anywhere and never prints a whole one: `aiq config`
  shows where the key comes from, `aiq doctor` adds its first four characters.
- Recommended setups keep the secret out of the file entirely: `api_key_env`
  (a variable), `api_key_file` (a `chmod 600` file) or `api_key_command`
  (`pass`, `op`, `gpg`...).
- The optional DeepSeek Harness lookup reads `~/.dsh/.env` and
  `~/.dsh/.credentials.yaml` only to find the variable you named; switch it off
  per provider with `dsh_credentials = false`.
- Use an `https` `base_url` for anything that is not on your own machine: every
  request carries the key. It also carries your question and whatever you piped
  in, so treat it the way you treat anything you paste into a chat box.
- In command mode, the output of a model is executed by your shell; see
  [Straight into a shell](#straight-into-a-shell) for what is and is not checked.
- History is written under `~/.local/state/aiq/`, with owner-only permissions
  (0600) on Linux and macOS; use `history = false` or `aiq history --clear`.

## Development

```bash
python3 -m unittest discover -s tests -t .   # the suite, no third-party deps
python3 -m pip install -e .                  # editable install for hacking
```

Layout:

```text
src/aiq/config.py       config discovery, presets, layering
src/aiq/credentials.py  where the API key comes from
src/aiq/client.py       HTTP, SSE parsing, thinking handling
src/aiq/shell.py        command mode: finding the shell, extracting the command
src/aiq/history.py      the small JSON file behind --continue
src/aiq/cli.py          argument parsing and the commands
src/aiq/errors.py       error types and their exit codes
```

The network layer has one injection point, `ChatClient._open`, which is what
the tests replace. `tests/test_pipeline.py` is the exception: it runs real
pipelines (`| bash`, `| iex`, `| cmd`) against a server on localhost. The suite
needs no internet access and takes a few seconds.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the conventions and
[CHANGELOG.md](CHANGELOG.md) for what changed.

## License

MIT — see [LICENSE](LICENSE).
