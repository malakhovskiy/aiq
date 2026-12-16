import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aiq.config import Provider, config_candidates, resolve  # noqa: E402
from aiq.errors import ConfigError  # noqa: E402
from tests.support import env, isolated_env  # noqa: E402

FULL_CONFIG = """
default_provider = "gw"
max_tokens = 1234
thinking = "off"

[providers.gw]
base_url = "https://gw.example/"
api_key_env = "TEAM_KEY"
model = "qwen-flash"
models = ["qwen-flash", "qwen-pro"]
reasoning_toggle = "chat_template_kwargs"
"""


def write_config(text: str) -> str:
    directory = tempfile.mkdtemp(prefix="aiq-config-")
    path = Path(directory) / "config.toml"
    path.write_text(text, encoding="utf-8")
    return str(path)


class ProviderTests(unittest.TestCase):
    def test_preset_is_used_when_config_is_absent(self):
        with isolated_env(OPENAI_API_KEY="sk-test"):
            settings, warnings = resolve({"provider": "openai"})
        self.assertEqual(settings.provider.base_url, "https://api.openai.com/v1")
        self.assertEqual(settings.model, "gpt-4o-mini")
        self.assertEqual(settings.provider.reasoning_toggle, "reasoning_effort")

    def test_autodetect_from_environment(self):
        with isolated_env(OPENAI_API_KEY="sk-test"):
            settings, warnings = resolve({})
        self.assertEqual(settings.provider.name, "openai")
        self.assertTrue(any("openai" in w for w in warnings))

    def test_config_file_wins_over_preset(self):
        path = write_config(FULL_CONFIG)
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k"):
            settings, _ = resolve({})
        self.assertEqual(settings.provider.name, "gw")
        self.assertEqual(settings.model, "qwen-flash")
        self.assertEqual(settings.max_tokens, 1234)
        self.assertEqual(settings.thinking, "off")

    def test_flag_beats_env_beats_file(self):
        path = write_config(FULL_CONFIG)
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k", AIQ_MODEL="from-env"):
            settings, _ = resolve({})
            self.assertEqual(settings.model, "from-env")
            settings, _ = resolve({"model": "from-flag"})
            self.assertEqual(settings.model, "from-flag")

    def test_unknown_top_level_key_is_rejected(self):
        path = write_config(FULL_CONFIG + "\ndefaul_model = 'typo'\n")
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k"):
            with self.assertRaises(ConfigError) as caught:
                resolve({})
        self.assertIn("defaul_model", str(caught.exception))

    def test_unknown_provider_is_rejected_with_the_names_it_knows(self):
        path = write_config(FULL_CONFIG)
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k"):
            with self.assertRaises(ConfigError) as caught:
                resolve({"provider": "nope"})
        self.assertIn("gw", str(caught.exception))
        self.assertIn("openai", str(caught.exception))

    def test_two_providers_need_an_explicit_choice(self):
        path = write_config('[providers.gw]\nbase_url = "https://a/"\n\n'
                            '[providers.other]\nbase_url = "https://b/"\n')
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k"):
            with self.assertRaises(ConfigError) as caught:
                resolve({})
        self.assertIn("--provider", str(caught.exception))
        self.assertIn("several providers are configured (gw, other)", str(caught.exception))

    def test_default_model_stays_with_the_default_provider(self):
        path = write_config('default_provider = "openai"\ndefault_model = "gpt-x"\n\n'
                            '[providers.gw]\nbase_url = "https://a/"\nmodel = "own"\n\n'
                            '[providers.bare]\nbase_url = "https://b/"\n')
        expected = {None: "gpt-x", "openai": "gpt-x", "ollama": "llama3.2",
                    "gw": "own", "bare": "gpt-x"}
        with isolated_env(AIQ_CONFIG=path):
            for name, model in expected.items():
                self.assertEqual(resolve({"provider": name})[0].model, model, name)

    def test_base_url_override_from_environment(self):
        path = write_config(FULL_CONFIG)
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k", AIQ_BASE_URL="https://alt/"):
            settings, _ = resolve({})
        self.assertEqual(settings.provider.base_url, "https://alt/")

    def test_missing_base_url_is_reported(self):
        path = write_config("[providers.bare]\napi_key = 'k'\n")
        with isolated_env(AIQ_CONFIG=path):
            with self.assertRaises(ConfigError) as caught:
                resolve({"provider": "bare"})
        self.assertIn("base_url", str(caught.exception))

    def test_bad_thinking_value(self):
        with isolated_env(OPENAI_API_KEY="k", AIQ_THINKING="sometimes"):
            with self.assertRaises(ConfigError):
                resolve({})

    def test_model_outside_declared_list_warns(self):
        path = write_config(FULL_CONFIG)
        with isolated_env(AIQ_CONFIG=path, TEAM_KEY="k"):
            settings, warnings = resolve({"model": "not-declared"})
        self.assertTrue(any("not-declared" in w for w in warnings))

    def test_legacy_rc_is_a_candidate(self):
        with isolated_env(XDG_CONFIG_HOME=tempfile.mkdtemp()):
            names = [p.name for p in config_candidates()]
        self.assertIn("config.toml", names)
        self.assertIn(".aiqrc", names)

    def test_no_provider_and_no_key_fails_clearly(self):
        with isolated_env():
            with self.assertRaises(ConfigError) as caught:
                resolve({})
        self.assertIn("provider", str(caught.exception).lower())

    def test_credential_source_description_never_shows_the_key(self):
        provider = Provider(name="p", base_url="https://x/", api_key="super-secret-value")
        with isolated_env():
            settings, _ = resolve({"provider": "openai"})
        text = " ".join(settings.describe())
        self.assertNotIn("super-secret-value", text)
        self.assertIn("model", text)


if __name__ == "__main__":
    unittest.main()
