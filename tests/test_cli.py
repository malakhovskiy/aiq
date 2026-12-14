import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aiq import cli  # noqa: E402
from aiq.client import Completion  # noqa: E402
from tests.support import isolated_env  # noqa: E402


class StubClient:
    """Stands in for the network: records the request, returns a canned answer."""

    calls = []
    answer = "42"
    thinking = ""

    def __init__(self, settings, provider, api_key, on_text=None, on_thinking=None):
        self.settings = settings
        self.provider = provider
        self.api_key = api_key
        self.on_text = on_text
        self.on_thinking = on_thinking

    def complete(self, messages):
        StubClient.calls.append({"messages": messages, "model": self.settings.model,
                                 "thinking": self.settings.thinking,
                                 "stream": self.settings.stream})
        if self.on_text:
            self.on_text(self.answer)
        if self.on_thinking and self.thinking:
            self.on_thinking(self.thinking)
        return Completion(text=self.answer, model=self.settings.model,
                          thinking=self.thinking, finish_reason="stop")


def run(args, stdin="", env_overrides=None):
    """Run the CLI with captured streams, a piped stdin and a stubbed client."""
    out, err = io.StringIO(), io.StringIO()
    updates = {"AIQ_API_KEY": "sk-test", "AIQ_PROVIDER": "openai"}
    updates.update(env_overrides or {})
    with contextlib.ExitStack() as stack:
        stack.enter_context(isolated_env(**updates))
        stack.enter_context(contextlib.redirect_stdout(out))
        stack.enter_context(contextlib.redirect_stderr(err))
        stack.enter_context(mock.patch.object(sys, "stdin", io.StringIO(stdin)))
        stack.enter_context(mock.patch.object(cli, "ChatClient", StubClient))
        code = cli.main(args)
    return code, out.getvalue(), err.getvalue()


class AskTests(unittest.TestCase):
    def setUp(self):
        StubClient.calls = []
        StubClient.answer = "42"
        StubClient.thinking = ""
        self.state = tempfile.mkdtemp(prefix="aiq-state-")

    def test_answer_is_printed(self):
        code, out, err = run(["how many steps?"], env_overrides={"XDG_STATE_HOME": self.state})
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "42")
        self.assertEqual(StubClient.calls[-1]["messages"][-1]["content"], "how many steps?")

    def test_words_without_quotes_are_joined(self):
        run(["how", "do", "I", "list", "files?"])
        self.assertEqual(StubClient.calls[-1]["messages"][-1]["content"],
                         "how do I list files?")

    def test_stdin_becomes_the_question(self):
        code, out, _ = run([], stdin="what is this log?\nline two")
        self.assertEqual(code, 0)
        self.assertIn("what is this log?", StubClient.calls[-1]["messages"][-1]["content"])

    def test_stdin_becomes_context_when_a_question_is_given(self):
        run(["explain"], stdin="alpha\nbeta")
        content = StubClient.calls[-1]["messages"][-1]["content"]
        self.assertTrue(content.startswith("explain"))
        self.assertIn("Context from stdin:", content)
        self.assertIn("alpha", content)

    def test_empty_question_exits_with_two(self):
        code, _, err = run([])
        self.assertEqual(code, 2)
        self.assertIn("empty question", err)

    def test_missing_key_exits_with_three(self):
        code, _, err = run(["hi"], env_overrides={"AIQ_API_KEY": None})
        self.assertEqual(code, 3)
        self.assertIn("no api key", err.lower())

    def test_json_output(self):
        StubClient.thinking = "reasoning here"
        code, out, _ = run(["--json", "hi"])
        payload = json.loads(out)
        self.assertEqual(payload["answer"], "42")
        self.assertEqual(payload["thinking"], "reasoning here")
        self.assertEqual(payload["model"], "gpt-4o-mini")

    def test_thinking_flags_reach_the_settings(self):
        run(["--no-thinking", "hi"])
        self.assertEqual(StubClient.calls[-1]["thinking"], "off")
        run(["--thinking", "on", "hi"])
        self.assertEqual(StubClient.calls[-1]["thinking"], "on")

    def test_no_stream_prints_once(self):
        code, out, _ = run(["hi"], env_overrides={"AIQ_STREAM": "false"})
        self.assertEqual(code, 0)
        self.assertEqual(out, "42" + chr(10))

    def test_history_is_written_and_continued(self):
        run(["first question"], env_overrides={"XDG_STATE_HOME": self.state})
        history = Path(self.state) / "aiq" / "session.json"
        self.assertTrue(history.exists())
        self.assertEqual(len(json.loads(history.read_text())), 2)
        run(["second question", "--continue"], env_overrides={"XDG_STATE_HOME": self.state})
        roles = [m["role"] for m in StubClient.calls[-1]["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])

    def test_new_ignores_history(self):
        run(["first"], env_overrides={"XDG_STATE_HOME": self.state})
        run(["second", "--new"], env_overrides={"XDG_STATE_HOME": self.state})
        self.assertEqual([m["role"] for m in StubClient.calls[-1]["messages"]],
                         ["system", "user"])

    def test_new_starts_a_conversation_that_continue_can_use(self):
        env_overrides = {"XDG_STATE_HOME": self.state}
        run(["first", "--new"], env_overrides=env_overrides)
        run(["second", "--continue"], env_overrides=env_overrides)
        self.assertEqual([m["role"] for m in StubClient.calls[-1]["messages"]],
                         ["system", "user", "assistant", "user"])

    def test_version(self):
        code, out, _ = run(["--version"])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("aiq "))

    def test_system_prompt_override(self):
        run(["-s", "Be terse.", "hi"])
        self.assertEqual(StubClient.calls[-1]["messages"][0]["content"], "Be terse.")


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.config_dir = tempfile.mkdtemp(prefix="aiq-cfg-")
        self.state = tempfile.mkdtemp(prefix="aiq-state-")

    def test_config_init_writes_a_starting_point(self):
        code, out, _ = run(["config", "--init"],
                           env_overrides={"XDG_CONFIG_HOME": self.config_dir})
        self.assertEqual(code, 0)
        written = Path(self.config_dir) / "aiq" / "config.toml"
        self.assertTrue(written.is_file())
        self.assertIn("default_provider", written.read_text())

    def test_config_init_refuses_to_clobber(self):
        env_overrides = {"XDG_CONFIG_HOME": self.config_dir}
        run(["config", "--init"], env_overrides=env_overrides)
        code, _, err = run(["config", "--init"], env_overrides=env_overrides)
        self.assertEqual(code, 2)
        self.assertIn("already exists", err)
        code, _, _ = run(["config", "--init", "--force"], env_overrides=env_overrides)
        self.assertEqual(code, 0)

    def test_bootstrap_commands_work_with_nothing_configured(self):
        # The README tells a newcomer to run these first, on a machine that has
        # neither a config file nor an exported key. They must not fail because
        # no provider can be picked yet.
        empty = {"AIQ_API_KEY": None, "AIQ_PROVIDER": None,
                 "XDG_CONFIG_HOME": self.config_dir, "XDG_STATE_HOME": self.state}
        code, out, _ = run(["models"], env_overrides=empty)
        self.assertEqual(code, 0)
        self.assertIn("openai", out)
        code, _, _ = run(["history", "--clear"], env_overrides=empty)
        self.assertEqual(code, 0)
        code, out, _ = run(["config", "--init"], env_overrides=empty)
        self.assertEqual(code, 0)
        self.assertTrue((Path(self.config_dir) / "aiq" / "config.toml").is_file())

    def test_asking_still_needs_a_provider(self):
        code, _, err = run(["hello"], env_overrides={"AIQ_API_KEY": None,
                                                     "AIQ_PROVIDER": None})
        self.assertEqual(code, 3)
        self.assertIn("provider", err)

    def test_config_prints_the_effective_settings_without_the_key(self):
        code, out, _ = run(["config"])
        self.assertEqual(code, 0)
        self.assertIn("base url", out)
        self.assertNotIn("sk-test", out)

    def test_models_lists_providers(self):
        code, out, _ = run(["models"])
        self.assertEqual(code, 0)
        self.assertIn("openai", out)
        self.assertIn("ollama", out)
        self.assertIn("*", out)

    def test_doctor_reports_the_plan(self):
        code, out, _ = run(["doctor"])
        self.assertEqual(code, 0)
        self.assertIn("provider        openai", out)
        self.assertIn("api key", out)
        self.assertIn("endpoint", out)

    def test_history_command_and_clear(self):
        directory = Path(self.state) / "aiq"
        directory.mkdir(parents=True, exist_ok=True)
        session = directory / "session.json"
        session.write_text(json.dumps([{"role": "user", "content": "a"},
                                       {"role": "assistant", "content": "b"}]),
                           encoding="utf-8")
        env_overrides = {"XDG_STATE_HOME": self.state}
        code, out, _ = run(["history"], env_overrides=env_overrides)
        self.assertEqual(code, 0)
        self.assertIn("messages      2", out)
        code, out, _ = run(["history", "--clear"], env_overrides=env_overrides)
        self.assertEqual(code, 0)
        self.assertFalse(session.exists())

    def test_unknown_provider_fails_before_any_request(self):
        code, _, err = run(["hi"], env_overrides={"AIQ_PROVIDER": "does-not-exist"})
        self.assertEqual(code, 3)
        self.assertIn("unknown provider", err)


if __name__ == "__main__":
    unittest.main()
