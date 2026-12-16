import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aiq import credentials  # noqa: E402
from aiq.config import Provider  # noqa: E402
from aiq.errors import CredentialError  # noqa: E402
from tests.support import env, isolated_env  # noqa: E402


def provider(**kwargs):
    base = {"name": "p", "base_url": "https://x/"}
    base.update(kwargs)
    return Provider(**base)


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="aiq-dsh-"))

    def isolated(self, **extra):
        """Isolate the environment and point DSH_HOME at an empty scratch dir."""
        return isolated_env(DSH_HOME=str(self.home), **extra)

    def test_ask_api_key_wins(self):
        with self.isolated(AIQ_API_KEY="from-env"):
            self.assertEqual(credentials.resolve_api_key(provider()),
                             ("from-env", "env AIQ_API_KEY"))

    def test_named_environment_variable(self):
        with isolated_env(TEAM_KEY="from-team"):
            key, source = credentials.resolve_api_key(provider(api_key_env="TEAM_KEY"))
        self.assertEqual(key, "from-team")
        self.assertIn("TEAM_KEY", source)

    def test_key_file(self):
        path = self.home / "key"
        path.write_text("  sk-from-file  \n", encoding="utf-8")
        with self.isolated():
            key, source = credentials.resolve_api_key(provider(api_key_file=str(path)))
        self.assertEqual(key, "sk-from-file")
        self.assertIn("file", source)

    def test_key_command(self):
        with self.isolated():
            key, source = credentials.resolve_api_key(
                provider(api_key_command="printf sk-from-cmd"))
        self.assertEqual(key, "sk-from-cmd")
        self.assertIn("command", source)

    def test_dsh_env_file_fallback(self):
        (self.home / ".env").write_text("# comment\nTEAM_KEY=sk-from-dsh-env\n",
                                        encoding="utf-8")
        with self.isolated():
            key, source = credentials.resolve_api_key(provider(api_key_env="TEAM_KEY"))
        self.assertEqual(key, "sk-from-dsh-env")
        self.assertIn("DSH", source)

    def test_dsh_credentials_ref_fallback(self):
        (self.home / ".credentials.yaml").write_text(
            "version: 1\nrecords:\n  a/b:\n    kind: grant\nrefs:\n"
            "  OTHER: no\n  TEAM_KEY: sk-from-refs\n", encoding="utf-8")
        with self.isolated():
            key, _ = credentials.resolve_api_key(provider(api_key_env="TEAM_KEY"))
        self.assertEqual(key, "sk-from-refs")

    def test_dsh_fallback_can_be_disabled(self):
        (self.home / ".env").write_text("TEAM_KEY=sk-from-dsh-env\n", encoding="utf-8")
        with self.isolated():
            with self.assertRaises(CredentialError):
                credentials.resolve_api_key(
                    provider(api_key_env="TEAM_KEY", dsh_credentials=False))

    def test_error_lists_what_was_tried(self):
        with self.isolated():
            with self.assertRaises(CredentialError) as caught:
                credentials.resolve_api_key(provider(api_key_env="TEAM_KEY"))
        message = str(caught.exception)
        self.assertIn("TEAM_KEY", message)
        self.assertIn("DSH", message)

    def test_mask_hides_most_of_the_key(self):
        masked = credentials.mask("sk-abcdefghijklmnopqrstuvwxyz")
        self.assertTrue(masked.startswith("sk-a"))
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", masked)
        self.assertEqual(credentials.mask(None), "(not set)")

    def test_description_names_the_source_that_is_used(self):
        describe = credentials.describe_credential_source
        prov = provider(api_key_env="TEAM_KEY", api_key_file=str(self.home / "key"))
        with self.isolated():
            self.assertEqual(describe(prov), "env $TEAM_KEY (not set)")
            (self.home / ".env").write_text("TEAM_KEY=sk-dsh\n", encoding="utf-8")
            self.assertIn("DSH", describe(prov))
            (self.home / "key").write_text("sk-file", encoding="utf-8")
            self.assertTrue(describe(prov).startswith("file "))
        with self.isolated(TEAM_KEY="sk-env"):
            self.assertEqual(describe(prov), "env $TEAM_KEY")

    def test_description_mentions_the_source_only(self):
        with self.isolated():
            text = credentials.describe_credential_source(provider(api_key="sk-secret-one"))
        self.assertIn("config file", text)
        self.assertNotIn("sk-secret-one", text)


if __name__ == "__main__":
    unittest.main()
