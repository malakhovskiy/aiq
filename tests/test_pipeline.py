"""Real pipelines, with a local server in place of the model."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tests.support import isolated_env, sse  # noqa: E402

SOURCE = str(Path(__file__).resolve().parents[1] / "src")
NAME = "caf\u00e9.txt"  # not ASCII: it has to survive the code pages on Windows


class PipelineTests(unittest.TestCase):
    def pipe(self, pipeline, command):
        """Run pipeline while the model answers with command; list the files it made."""
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - the name http.server looks for
                length = int(self.headers["Content-Length"])
                requests.append(json.loads(self.rfile.read(length)))
                self.send_response(200)
                self.end_headers()
                answer = "```\n" + command + "\n```"
                self.wfile.write(b"\n\n".join(sse([("content", answer)])))

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        workdir = tempfile.mkdtemp(prefix="aiq-pipe-")
        with isolated_env(AIQ_PROVIDER="ollama", PYTHONPATH=SOURCE, NO_PROXY="127.0.0.1",
                          AIQ_BASE_URL="http://127.0.0.1:" + str(server.server_port)):
            done = subprocess.run(pipeline, cwd=workdir, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=60, check=False)
        self.assertEqual(len(requests), 1, done.stderr)
        return requests[0]["messages"][0]["content"], os.listdir(workdir), done.stderr

    @unittest.skipIf(sys.platform == "win32", "needs a POSIX shell")
    def test_bash_is_detected(self):
        aiq = "'" + sys.executable + "' -m aiq.cli q"
        prompt, files, err = self.pipe(["bash", "-c", aiq + " | bash"], "touch " + NAME)
        self.assertIn("piped into bash", prompt)
        self.assertEqual(files, [NAME], err)
        prompt, files, _ = self.pipe(["bash", "-c", aiq + " | cat"], "touch " + NAME)
        self.assertNotIn("piped into", prompt)
        self.assertEqual(files, [])

    @unittest.skipUnless(sys.platform == "win32", "needs Windows")
    def test_powershell(self):
        for shell in ("powershell", "pwsh"):
            pipeline = "& '" + sys.executable + "' -m aiq.cli --exec q | iex"
            prompt, files, err = self.pipe([shell, "-NoProfile", "-Command", pipeline],
                                           "New-Item -ItemType File " + NAME)
            self.assertIn("5.1" if shell == "powershell" else "PowerShell 7", prompt)
            self.assertEqual(files, [NAME], (shell, err))

    @unittest.skipUnless(sys.platform == "win32", "needs Windows")
    def test_cmd(self):
        # cmd garbles UTF-8 input, so there a name like this must be refused.
        for page, name, expected in (("437", NAME, [NAME]), ("65001", NAME, []),
                                     ("65001", "plain.txt", ["plain.txt"])):
            pipeline = ('cmd /c "chcp ' + page + '>nul & "' + sys.executable
                        + '" -m aiq.cli --exec q | cmd /q & chcp 65001>nul"')
            prompt, files, err = self.pipe(pipeline, "echo x>" + name)
            self.assertIn("cmd.exe", prompt)
            self.assertEqual(files, expected, (page, err))


if __name__ == "__main__":
    unittest.main()
