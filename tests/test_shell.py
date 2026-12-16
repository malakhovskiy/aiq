import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aiq import cli  # noqa: E402
from aiq.errors import ModelError  # noqa: E402
from aiq.shell import extract_command, find_shell, reads_script_from_stdin  # noqa: E402
from tests.test_cli import StubClient, run  # noqa: E402

FENCED = "```bash\ndu -sh */\n```"


class DetectionTests(unittest.TestCase):
    def test_shells_reading_stdin(self):
        for line, name in (("bash", "bash"), ("/bin/sh", "sh"), ("zsh -f", "zsh"),
                           ("bash -euo pipefail", "bash"), ("bash -s one two", "bash"),
                           ("bash --norc", "bash")):
            self.assertEqual(reads_script_from_stdin(line), name, line)

    def test_other_processes(self):
        for line in ("bash build.sh", "bash -c ls", "-zsh", "zsh -f -i", "less", "cat bash", ""):
            self.assertIsNone(reads_script_from_stdin(line), line)

    def test_only_the_same_pipeline_counts(self):
        pipeline = "10 1 10 zsh\n20 10 20 aiq q\n21 10 20 bash\n"
        self.assertEqual(find_shell(pipeline, 20, 10, 20), "bash")
        for other in ("21 10 20 cat", "21 10 21 bash", "21 11 20 bash", "garbage"):
            self.assertIsNone(find_shell("10 1 10 bash\n20 10 20 aiq q\n" + other, 20, 10, 20))


class ExtractTests(unittest.TestCase):
    def test_single_block(self):
        self.assertEqual(extract_command(FENCED), "du -sh */")
        self.assertEqual(extract_command("Here:\n" + FENCED + "\nDone."), "du -sh */")
        self.assertEqual(extract_command("```\na\nb\n```"), "a\nb")
        self.assertEqual(extract_command("`du -sh`"), "du -sh")

    def test_anything_else_is_refused(self):
        for text in ("rm is dangerous", FENCED + "\nor\n" + FENCED, "```bash\nrm -rf /tmp",
                     "```\n\n```"):
            with self.assertRaises(ModelError, msg=text):
                extract_command(text)

    def test_truncated_answer_is_refused(self):
        with self.assertRaises(ModelError):
            extract_command(FENCED, "length")


class ExecModeTests(unittest.TestCase):
    def setUp(self):
        StubClient.calls = []
        StubClient.answer = FENCED
        StubClient.thinking = ""
        self.addCleanup(setattr, StubClient, "answer", "42")

    def test_exec_prints_only_the_command(self):
        code, out, err = run(["--exec", "sizes"])
        self.assertEqual((code, out), (0, "du -sh */\n"))
        self.assertIn("+ du -sh */", err)
        self.assertIn("piped into bash", StubClient.calls[-1]["messages"][0]["content"])

    def test_piped_shell_switches_it_on(self):
        with mock.patch.object(cli, "piped_shell", return_value="zsh"):
            self.assertEqual(run(["sizes"])[1], "du -sh */\n")
            self.assertIn("piped into zsh", StubClient.calls[-1]["messages"][0]["content"])
            self.assertEqual(run(["--no-exec", "sizes"])[1], FENCED + "\n")
            self.assertIn('"answer"', run(["--json", "sizes"])[1])

    def test_prose_never_reaches_stdout(self):
        StubClient.answer = "Which directory do you mean?"
        code, out, err = run(["--exec", "sizes"])
        self.assertEqual((code, out), (4, ""))
        self.assertIn("Which directory", err)

    def test_exec_and_json_conflict(self):
        self.assertEqual(run(["--exec", "--json", "sizes"])[0], 2)

    def test_quiet_hides_the_echo_and_system_is_appended(self):
        _, _, err = run(["--exec", "-q", "-s", "Prefer fd.", "sizes"])
        self.assertEqual(err, "")
        self.assertTrue(StubClient.calls[-1]["messages"][0]["content"].endswith("Prefer fd."))


if __name__ == "__main__":
    unittest.main()
