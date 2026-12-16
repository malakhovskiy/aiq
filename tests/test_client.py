import http.client
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aiq.client import ChatClient, Completion, build_payload, endpoints  # noqa: E402
from aiq.config import Provider, Settings  # noqa: E402
from aiq.errors import ModelError  # noqa: E402
from tests.support import FakeResponse, sse  # noqa: E402


def provider(**kwargs):
    base = {"name": "p", "base_url": "https://gw.example/"}
    base.update(kwargs)
    return Provider(**base)


def settings_for(prov, **kwargs):
    base = {"provider": prov, "model": "m-1", "max_tokens": 100, "timeout": 5.0,
            "stream": True}
    base.update(kwargs)
    return Settings(**base)


class EndpointTests(unittest.TestCase):
    def test_plain_base_url_gets_both_candidates(self):
        self.assertEqual(endpoints("https://gw.example/"),
                         ["https://gw.example/chat/completions",
                          "https://gw.example/v1/chat/completions"])

    def test_v1_base_url_is_not_duplicated(self):
        self.assertEqual(endpoints("https://api.openai.com/v1"),
                         ["https://api.openai.com/v1/chat/completions",
                          "https://api.openai.com/chat/completions"])

    def test_trailing_slash_is_normalised(self):
        self.assertEqual(endpoints("https://gw.example"), endpoints("https://gw.example//"))


class PayloadTests(unittest.TestCase):
    def test_thinking_off_uses_chat_template_kwargs(self):
        prov = provider(reasoning_toggle="chat_template_kwargs")
        payload = build_payload(settings_for(prov), prov, [{"role": "user"}], "off", True)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})

    def test_auto_sends_nothing_about_thinking(self):
        prov = provider(reasoning_toggle="chat_template_kwargs")
        payload = build_payload(settings_for(prov, thinking="auto"), prov, [], "auto", True)
        self.assertNotIn("chat_template_kwargs", payload)

    def test_custom_payload_wins_on_top(self):
        prov = provider(reasoning_toggle="chat_template_kwargs",
                        thinking_off_payload={"chat_template_kwargs": {"thinking": False},
                                             "return_text": True})
        payload = build_payload(settings_for(prov), prov, [], "off", True)
        self.assertEqual(payload["chat_template_kwargs"],
                         {"enable_thinking": False, "thinking": False})
        self.assertTrue(payload["return_text"])

    def test_custom_payload_without_a_toggle(self):
        prov = provider(reasoning_toggle="none", thinking_off_payload={"enable_thinking": False})
        payload = build_payload(settings_for(prov), prov, [], "off", True)
        self.assertFalse(payload["enable_thinking"])

    def test_effort_and_temperature_are_forwarded(self):
        prov = provider(reasoning_toggle="reasoning_effort")
        payload = build_payload(settings_for(prov, effort="high", temperature=0.2), prov, [],
                               "auto", True)
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertEqual(payload["temperature"], 0.2)

    def test_extra_payload_is_merged(self):
        prov = provider(extra_payload={"user": "aiq"})
        payload = build_payload(settings_for(prov), prov, [], "auto", True)
        self.assertEqual(payload["user"], "aiq")


class TransportTests(unittest.TestCase):
    def make_client(self, prov, responses, **kwargs):
        settings = settings_for(prov, **kwargs)
        client = ChatClient(settings, prov, "sk-test")
        opened = []

        def fake_open(url, payload, stream):
            opened.append((url, payload, stream))
            return responses[len(opened) - 1]

        client._open = fake_open  # noqa: SLF001 - deliberate seam for the test
        return client, opened

    def test_headers_include_bearer_and_custom_values(self):
        prov = provider(headers={"X-Tenant": "team-ai"})
        captured = {}

        def capture(request, timeout=None):
            captured["headers"] = dict(request.headers)
            captured["url"] = request.full_url
            return FakeResponse(body={"choices": [{"message": {"content": "ok"},
                                                    "finish_reason": "stop"}]})

        settings = settings_for(prov, stream=False)
        client = ChatClient(settings, prov, "sk-abc")
        with mock.patch("urllib.request.urlopen", side_effect=capture):
            client.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-abc")
        self.assertEqual(captured["headers"]["X-tenant"], "team-ai")
        self.assertTrue(captured["url"].endswith("/chat/completions"))

    def test_second_endpoint_is_tried_after_404(self):
        prov = provider()
        good = FakeResponse(body={"choices": [{"message": {"content": "second worked"},
                                               "finish_reason": "stop"}]})

        missing = urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b"nope"))

        def fail_then_succeed(url, payload, stream):
            if "/v1/" not in url:
                raise missing
            return good

        client = ChatClient(settings_for(prov, stream=False), prov, "k")
        client._open = fail_then_succeed  # noqa: SLF001
        try:
            result = client.complete([{"role": "user", "content": "hi"}])
        finally:
            missing.close()
        self.assertEqual(result.text, "second worked")

    def test_server_error_is_reported_with_the_body(self):
        prov = provider()

        broken = urllib.error.HTTPError("u", 500, "Server Error", {},
                                       io.BytesIO(b'{"error":"model overloaded"}'))

        def always_fail(url, payload, stream):
            raise broken

        client = ChatClient(settings_for(prov), prov, "k")
        client._open = always_fail  # noqa: SLF001
        try:
            with self.assertRaises(ModelError) as caught:
                client.complete([{"role": "user", "content": "hi"}])
        finally:
            broken.close()
        self.assertIn("500", str(caught.exception))
        self.assertIn("model overloaded", str(caught.exception))

    def test_unreachable_host_suggests_the_network(self):
        prov = provider()

        def refuse(url, payload, stream):
            raise urllib.error.URLError("nodename nor servname provided, not known")

        client = ChatClient(settings_for(prov), prov, "k")
        client._open = refuse  # noqa: SLF001
        with self.assertRaises(ModelError) as caught:
            client.complete([{"role": "user", "content": "hi"}])
        self.assertIn("VPN", str(caught.exception.hint))


class ParsingTests(unittest.TestCase):
    def test_streaming_collects_content_and_thinking(self):
        prov = provider()
        seen_text, seen_think = [], []
        client = ChatClient(settings_for(prov), prov, "k",
                            on_text=seen_text.append, on_thinking=seen_think.append)
        lines = sse([("reasoning", "let me "), ("reasoning", "think"),
                     ("content", "hello "), ("content", "world")], model="m-9")
        result = client._read_stream(FakeResponse(lines=lines), "fallback", "u", [])
        self.assertEqual(result.text, "hello world")
        self.assertEqual(result.thinking, "let me think")
        self.assertEqual(result.model, "m-9")
        self.assertEqual(result.finish_reason, "stop")
        self.assertEqual("".join(seen_text), "hello world")
        self.assertEqual("".join(seen_think), "let me think")

    def test_leading_blank_chunks_are_dropped(self):
        prov = provider()
        client = ChatClient(settings_for(prov), prov, "k")
        lines = sse([("content", "  "), ("content", "answer")])
        result = client._read_stream(FakeResponse(lines=lines), "m", "u", [])
        self.assertEqual(result.text, "answer")

    def test_json_response_is_parsed(self):
        prov = provider()
        client = ChatClient(settings_for(prov), prov, "k")
        body = {"model": "m-2", "choices": [{"message": {"content": " hi ",
                                                          "reasoning_content": "hm"},
                                              "finish_reason": "stop"}]}
        result = client._read_json(FakeResponse(body=body), "fallback", "u", [])
        self.assertEqual(result.text, "hi")
        self.assertEqual(result.thinking, "hm")
        self.assertEqual(result.model, "m-2")

    def test_malformed_json_is_a_model_error(self):
        prov = provider()
        client = ChatClient(settings_for(prov, stream=False), prov, "k")
        with self.assertRaises(ModelError):
            client._read_json(FakeResponse(body="<html>not json</html>"), "m", "u", [])


class BrokenStreamTests(unittest.TestCase):
    def ask(self, opener, on_text=None):
        prov = provider()
        client = ChatClient(settings_for(prov), prov, "k", on_text=on_text)
        client._open = opener  # noqa: SLF001
        return client.complete([{"role": "user", "content": "hi"}])

    def test_connection_lost_mid_answer_is_a_model_error(self):
        for failure in (TimeoutError("timed out"), http.client.IncompleteRead(b"")):
            def broken_lines(failure=failure):
                yield sse([("content", "par")])[0]
                raise failure

            response = FakeResponse()
            with mock.patch.object(FakeResponse, "__iter__", lambda self: broken_lines()):
                with self.assertRaises(ModelError) as caught:
                    self.ask(lambda *a: response)
            self.assertIn("broke mid-answer", str(caught.exception))

    def test_closed_pager_is_not_a_connection_error(self):
        def closed(piece):
            raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            self.ask(lambda *a: FakeResponse(lines=sse([("content", "hi")])), on_text=closed)

    def test_error_event_inside_the_stream(self):
        for error in ({"message": "overloaded"}, "overloaded"):
            lines = [sse([("content", "par")])[0],
                     b"data: " + json.dumps({"error": error}).encode()]
            with self.assertRaises(ModelError) as caught:
                self.ask(lambda *a, lines=lines: FakeResponse(lines=lines))
            self.assertIn("overloaded", str(caught.exception))

    def test_rate_limit_is_not_hidden_by_the_second_endpoint(self):
        limited = urllib.error.HTTPError("u", 429, "Too Many", {}, io.BytesIO(b"slow down"))
        self.addCleanup(limited.close)
        opener = mock.Mock(side_effect=limited)
        with self.assertRaises(ModelError) as caught:
            self.ask(opener)
        self.assertIn("slow down", str(caught.exception))
        self.assertEqual(opener.call_count, 1)

    def test_leading_newlines_in_the_first_piece_are_not_streamed(self):
        seen = []
        self.ask(lambda *a: FakeResponse(lines=sse([("content", "\n\nHi"), ("content", " you")])),
                 on_text=seen.append)
        self.assertEqual(seen, ["Hi", " you"])


class FallbackTests(unittest.TestCase):
    def test_empty_answer_with_thinking_is_retried_without_thinking(self):
        prov = provider(reasoning_toggle="chat_template_kwargs")
        client = ChatClient(settings_for(prov), prov, "k")
        calls = []

        def fake_attempt(messages, thinking):
            calls.append(thinking)
            if thinking == "auto":
                return Completion(text="", model="m", thinking="lots of thinking")
            return Completion(text="42", model="m")

        client._attempt = fake_attempt  # noqa: SLF001
        result = client.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(result.text, "42")
        self.assertEqual(calls, ["auto", "off"])

    def test_no_retry_when_thinking_was_already_off(self):
        prov = provider()
        client = ChatClient(settings_for(prov, thinking="off"), prov, "k")
        calls = []

        def fake_attempt(messages, thinking):
            calls.append(thinking)
            return Completion(text="", model="m", thinking="still thinking")

        client._attempt = fake_attempt  # noqa: SLF001
        with self.assertRaises(ModelError):
            client.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(calls, ["off"])


if __name__ == "__main__":
    unittest.main()
