"""Talking to an OpenAI-compatible chat completions endpoint.

Only the standard library is used: urllib for HTTP and a hand written parser
for the server-sent events, which keeps aiq installable anywhere Python runs.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import Provider, Settings
from .errors import ModelError

USER_AGENT = "aiq/1.0"
SUFFIXES = ("/chat/completions", "/v1/chat/completions")
MAX_ERROR_BODY = 400
RETRYABLE_STATUS = (404, 405, 415)  # wrong path: try the other candidate


def endpoints(base_url: str) -> list[str]:
    """Candidate URLs: base_url as given, and with a /v1 prefix inserted."""
    base = base_url.rstrip("/")
    candidates = [base + "/chat/completions"]
    if base.endswith("/v1"):
        candidates.append(base[:-3].rstrip("/") + "/chat/completions")
    else:
        candidates.append(base + "/v1/chat/completions")
    unique: list[str] = []
    for candidate in candidates:
        if candidate not in unique:
            unique.append(candidate)
    return unique


@dataclass
class Completion:
    """What came back from the model."""

    text: str
    model: str
    thinking: str = ""
    finish_reason: str | None = None
    used_endpoints: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.text)


def _deep_merge(target: dict, overlay: dict) -> dict:
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value
    return target


def build_payload(settings: Settings, provider: Provider, messages: list[dict],
                  thinking: str, stream: bool) -> dict:
    """Assemble the request body for one attempt.

    thinking is "auto", "on" or "off"; how that maps onto the wire depends on
    the provider reasoning_toggle, because gateways disagree about it:

        none                 aiq says nothing and lets the server decide
        chat_template_kwargs enable_thinking, the vLLM convention
        reasoning_effort     aiq relies on --effort and never disables thinking
    """
    payload: dict = {
        "model": settings.model,
        "messages": messages,
        "max_tokens": settings.max_tokens,
        "stream": stream,
    }
    if settings.temperature is not None:
        payload["temperature"] = settings.temperature
    if settings.effort:
        payload["reasoning_effort"] = settings.effort
    payload.update(provider.extra_payload)

    custom = None
    if thinking != "auto":
        custom = provider.thinking_on_payload if thinking == "on" else provider.thinking_off_payload
    if thinking != "auto" and provider.reasoning_toggle == "chat_template_kwargs":
        payload = _deep_merge(payload, {"chat_template_kwargs":
                                        {"enable_thinking": thinking == "on"}})
        if custom:
            payload = _deep_merge(payload, dict(custom))
    elif custom:
        payload = _deep_merge(payload, dict(custom))
    return payload


class ChatClient:
    """Thin client around a single provider."""

    def __init__(self, settings: Settings, provider: Provider, api_key: str,
                 *, on_text=None, on_thinking=None) -> None:
        self.settings = settings
        self.provider = provider
        self.api_key = api_key
        self.on_text = on_text
        self.on_thinking = on_thinking

    # -- transport ---------------------------------------------------------
    def _open(self, url: str, payload: dict, stream: bool):
        headers = {
            "Accept": "text/event-stream" if stream else "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        headers.update(self.provider.headers)
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(  # noqa: S310 - only http(s) URLs are used
            url, data=json.dumps(payload).encode("utf-8"), method="POST", headers=headers)
        return urllib.request.urlopen(request, timeout=self.settings.timeout)

    def _attempt(self, messages: list[dict], thinking: str) -> Completion:
        settings = self.settings
        stream = settings.stream
        last_error = "no endpoint was reachable"
        candidates = endpoints(self.provider.base_url)
        for url in candidates:
            payload = build_payload(settings, self.provider, messages, thinking, stream)
            try:
                response = self._open(url, payload, stream)
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "replace")[:MAX_ERROR_BODY]
                except Exception:  # noqa: BLE001 - error reporting must never fail
                    body = ""
                last_error = "HTTP " + str(exc.code) + " from " + url
                if body.strip():
                    last_error += ": " + body.strip()
                if exc.code in RETRYABLE_STATUS and url != candidates[-1]:
                    continue
                raise ModelError(last_error) from exc
            except urllib.error.URLError as exc:
                last_error = url + ": " + str(exc.reason)
                continue
            except OSError as exc:
                last_error = url + ": " + str(exc)
                continue

            with response:
                model = response.headers.get("x-model") or settings.model
                read = self._read_stream if stream else self._read_json
                try:
                    return read(response, model, url, candidates)
                except BrokenPipeError:
                    raise  # our own reader went away (a pager), not the server
                except (OSError, http.client.HTTPException) as exc:
                    raise ModelError("the connection to " + url + " broke mid-answer: "
                                     + (str(exc) or type(exc).__name__),
                                     hint="try again, or raise --timeout (now "
                                     + str(settings.timeout) + "s)") from exc

        hint = "check base_url with: aiq doctor"
        if "nodename" in last_error or "Name or service not known" in last_error:
            hint = "host not found: are you on the right network or VPN?"
        raise ModelError("could not reach " + self.provider.base_url + ": " + last_error,
                         hint=hint)

    def _read_json(self, response, model: str, url: str, used: list[str]) -> Completion:
        raw = response.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
            first = data["choices"][0]
            message = first["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelError("unexpected response from " + url + ": "
                             + raw[:MAX_ERROR_BODY]) from exc
        thinking = message.get("reasoning_content") or message.get("reasoning") or ""
        return Completion(text=(message.get("content") or "").strip(),
                          model=data.get("model", model),
                          thinking=str(thinking).strip(),
                          finish_reason=first.get("finish_reason"),
                          used_endpoints=used)

    def _read_stream(self, response, model: str, url: str, used: list[str]) -> Completion:
        text: list[str] = []
        thinking: list[str] = []
        finish: str | None = None
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk in ("", "[DONE]"):
                continue
            try:
                event = json.loads(chunk)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("error"):
                # The status line already said 200, so this is the only notice.
                error = event["error"]
                detail = error.get("message") if isinstance(error, dict) else None
                raise ModelError("error from " + url + ": "
                                 + str(detail or error)[:MAX_ERROR_BODY])
            if event.get("model"):
                model = str(event["model"])
            for choice in event.get("choices") or []:
                finish = choice.get("finish_reason") or finish
                delta = choice.get("delta") or {}
                piece = delta.get("content")
                if isinstance(piece, str) and piece:
                    if not text:
                        piece = piece.lstrip()  # drop the leading blank some models emit
                        if not piece:
                            continue
                    text.append(piece)
                    if self.on_text:
                        self.on_text(piece)
                thought = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(thought, str) and thought:
                    thinking.append(thought)
                    if self.on_thinking:
                        self.on_thinking(thought)
        return Completion(text="".join(text).strip(), model=model,
                          thinking="".join(thinking).strip(), finish_reason=finish,
                          used_endpoints=used)

    # -- public API --------------------------------------------------------
    def complete(self, messages: list[dict]) -> Completion:
        """Ask the model once, with a single automatic fallback.

        Reasoning models can spend the whole token budget on thinking and then
        return an empty answer; that is the one case worth retrying, and it is
        retried with thinking switched off.
        """
        thinking = self.settings.thinking
        result = self._attempt(messages, thinking)
        if not result.text and result.thinking and thinking != "off":
            if self.on_thinking:
                self.on_thinking(chr(10))
            result = self._attempt(messages, "off")
        if not result.text:
            extra = " (it only produced reasoning)" if result.thinking else ""
            raise ModelError("the model returned an empty answer" + extra,
                             hint="raise --max-tokens (now "
                             + str(self.settings.max_tokens) + "), or try --thinking off")
        return result
