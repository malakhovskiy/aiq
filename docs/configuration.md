# Configuration reference

- File: `$XDG_CONFIG_HOME/aiq/config.toml` (default `~/.config/aiq/config.toml`),
  or `~/.aiqrc`, or `--config PATH` / `$AIQ_CONFIG`.
- On Windows the paths are the same, under your user folder:
  `C:\Users\you\.config\aiq\config.toml`.
- Format: TOML. The first existing file wins; files are not merged.
- Unknown keys are an error rather than a silent typo, and the message names them.
- Precedence: defaults < provider preset < config file < `AIQ_*` variables < flags.

## Top level

| Key | Type | Default | Also settable with | Notes |
| --- | --- | --- | --- | --- |
| `default_provider` | string | guessed | `AIQ_PROVIDER`, `--provider` | name of a `[providers.*]` block or a preset |
| `default_model` | string | provider model | `AIQ_MODEL`, `--model` | model for the default provider; a `model` in the `[providers.*]` block wins |
| `max_tokens` | int | `4096` | `AIQ_MAX_TOKENS`, `--max-tokens` | budget for the whole completion, thinking included |
| `timeout` | float | `240` | `AIQ_TIMEOUT`, `--timeout` | seconds per HTTP request |
| `stream` | bool | `true` | `AIQ_STREAM`, `--no-stream` | tokens are printed as they arrive |
| `temperature` | float | server default | `AIQ_TEMPERATURE`, `--temperature` | omitted from the request when unset |
| `effort` | string | unset | `AIQ_EFFORT`, `--effort` | `minimal`, `low`, `medium`, `high`, `xhigh` |
| `thinking` | string | `auto` | `AIQ_THINKING`, `--thinking` | `auto`, `on` or `off` |
| `system_prompt` | string | see below | `AIQ_SYSTEM`, `--system` | one paragraph is enough |
| `history` | bool | `true` | `AIQ_HISTORY` | keeps the last exchange for `--continue` |
| `history_path` | path | `~/.local/state/aiq/session.json` | `AIQ_HISTORY_PATH` | `~` is expanded |
| `color` | string | `auto` | `NO_COLOR` | `auto`, `always`, `never` |
| `providers` | table | — | — | one entry per provider |

The built-in system prompt asks for a short, terminal-sized answer in the
language of the question, with commands in Markdown. Override it when you want
a different voice, for example `system_prompt = "Answer in two sentences."`

Command mode (`| bash`, `--exec`, `--shell`) uses a prompt of its own and ignores
`system_prompt` and `AIQ_SYSTEM`; text passed with `--system` is added to it.

## `[providers.<name>]`

The name is what you pass to `--provider`. Unknown keys inside a block are
reported, so a typo cannot quietly do nothing.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `display_name` | string | the block name | shown by `aiq config` and `aiq doctor` |
| `base_url` | string | required | the endpoint, with or without `/v1`, trailing slash optional |
| `api` | string | `chat-completions` | the only supported value today |
| `api_key` | string | — | the key, in the file: works, but discouraged |
| `api_key_env` | string | — | name of the variable holding the key |
| `api_key_file` | path | — | file containing only the key |
| `api_key_command` | string | — | command whose first stdout line is the key |
| `model` | string | — | default model for this provider |
| `models` | list | `[]` | models to advertise in `aiq models` and warn about |
| `reasoning_toggle` | string | `none` | `none`, `chat_template_kwargs` or `reasoning_effort` |
| `thinking_off_payload` | table | — | merged into the body when thinking is off |
| `thinking_on_payload` | table | — | merged into the body when thinking is on |
| `extra_payload` | table | `{}` | merged into every request body |
| `headers` | table | `{}` | extra request headers |
| `dsh_credentials` | bool | `true` | allow the DeepSeek Harness lookup for `api_key_env` |

### Where the key comes from

Exactly one of these should be set; aiq tries them in this order and reports
the one that worked:

1. `AIQ_API_KEY` — an ad-hoc override for whatever provider is selected.
2. `api_key` — the key, written into the config file.
3. `api_key_env` — the usual choice; the variable name is yours to pick.
4. `api_key_file` — for a key stored in its own file.
5. `api_key_command` — for a password manager:

   ```toml
   api_key_command = "pass show ai/gateway | head -1"
   api_key_command = "op read op://personal/gateway/credential"
   ```

6. DeepSeek Harness: if `api_key_env` is set and the variable is empty, aiq
   looks for a `KEY=value` line in `~/.dsh/.env` and a `refs:` entry of the same
   name in `~/.dsh/.credentials.yaml`. Set `dsh_credentials = false` to opt out,
   and `DSH_HOME` to point somewhere else.

aiq never prints a key. `aiq config` and `aiq doctor` show the source
(`env $TEAM_KEY`) and, at most, a four character fingerprint.

### Endpoints

`base_url` is forgiving, because gateways disagree about the path:

```text
base_url = "https://gw.example/"     tries /chat/completions, then /v1/chat/completions
base_url = "https://gw.example/v1"   tries /v1/chat/completions, then /chat/completions
```

A 404, 405 or 415 on the first candidate falls through to the second; any other
HTTP error is reported immediately with the server body, which is where the
real message usually is.

### Thinking, effort and custom payloads

```toml
[providers.gateway]
base_url = "https://gw.example/"
api_key_env = "GW_KEY"
model = "qwen-flash"
models = ["qwen-flash", "qwen-flash-pro"]
reasoning_toggle = "chat_template_kwargs"   # vLLM style thinking switch
headers = { "X-Tenant" = "team-ai" }
extra_payload = { user = "aiq" }
```

- `--thinking off` with `reasoning_toggle = "chat_template_kwargs"` adds
  `{"chat_template_kwargs": {"enable_thinking": false}}`.
- `thinking_off_payload` / `thinking_on_payload` are merged on top, so a server
  that wants a different shape can declare it without a code change.
- With `reasoning_toggle = "reasoning_effort"`, thinking is steered by
  `--effort`, which is sent as `reasoning_effort`.
- The empty-answer retry (see the README) happens once and only when the model
  produced thinking but no answer.
