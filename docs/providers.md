# Provider recipes

Copy a block into `~/.config/aiq/config.toml`, set the key, and run
`aiq doctor --live` to confirm it works.

## OpenAI

```bash
export OPENAI_API_KEY=sk-...
aiq --provider openai --model gpt-4o-mini 'hello'
```

No config needed for one provider; the config file is useful once you want a
second one or different defaults:

```toml
default_provider = "openai"
default_model = "gpt-4o-mini"
```

## OpenRouter

```toml
default_provider = "openrouter"

[providers.openrouter]
model = "meta-llama/llama-3.3-70b-instruct"
models = ["meta-llama/llama-3.3-70b-instruct", "openai/gpt-4o-mini"]
```

## Ollama, local and offline

```bash
ollama serve            # if it is not already running
aiq --provider ollama --model llama3.2 'explain quicksort in one paragraph'
```

```toml
default_provider = "ollama"

[providers.ollama]
model = "llama3.2"
models = ["llama3.2", "qwen2.5-coder:7b"]
```

## LM Studio

```toml
default_provider = "lmstudio"
```

## vLLM, or a team gateway built on it

These usually expose `/v1/chat/completions` on an internal host and emit
`reasoning_content` deltas for thinking models:

```toml
default_provider = "team-gateway"

[providers.team-gateway]
display_name = "team gateway"
base_url = "https://gateway.example.com/"
api_key_env = "TEAM_GATEWAY_API_KEY"
model = "qwen-flash"
models = ["qwen-flash", "qwen-pro"]
reasoning_toggle = "chat_template_kwargs"
# max_tokens is a global default, not a provider key
```

Faster answers, without thinking:

```bash
aiq --no-thinking 'quick question'
```

Watch what the model is thinking while it answers:

```bash
aiq --show-thinking 'design a small LRU cache'
```

## Two providers at once

```toml
default_provider = "team-gateway"

[providers.team-gateway]
base_url = "https://gateway.example.com/"
api_key_env = "TEAM_GATEWAY_API_KEY"
model = "qwen-flash"
reasoning_toggle = "chat_template_kwargs"

[providers.ollama]
model = "llama3.2"
```

`aiq --provider ollama ...` picks the local one for a single call. Without a
flag, `default_provider` decides; without `default_provider` aiq uses the only
block it found, and tells you to choose when there are several.

## A gateway behind a proxy or with tenant headers

```toml
[providers.team-gateway]
base_url = "https://internal.example/v1"
api_key_file = "~/.config/aiq/keys/gateway.key"
headers = { "X-Tenant" = "team-ai", "X-Request-Tier" = "interactive" }
extra_payload = { user = "aiq" }
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `no API key for provider ...` | `aiq doctor` names every source it tried |
| `unknown provider ...` | the name must match a preset or a `[providers.*]` block |
| `HTTP 401` | wrong key, or the key reached the wrong gateway |
| `HTTP 404` on both candidates | `base_url` is missing its path prefix |
| `HTTP 429` | the provider limits your request rate or your quota is used up |
| `could not reach ...` | VPN, corporate network, or `ollama serve` not running |
| empty answer with thinking | `--max-tokens` too small, or use `--no-thinking` |
| `the model returned no command` | rephrase the request, or pass `--no-exec` for prose |
| prose arrives in the shell | the shell was not detected: pass `--exec` |
