#!/usr/bin/env python3
"""Unit tests for translation key loading and Gemini -> SiliconFlow -> OpenRouter failover."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.keys import load_keys, redact  # noqa: E402
from lib.translate_common import provider_chain, translate_with_fallback  # noqa: E402


def always_ok(parsed):
    mapping = {item["id"]: item["zh"] for item in parsed}
    return True, "ok", mapping


class TranslateFailoverTests(unittest.TestCase):
    def test_provider_chain_order(self):
        keys = {
            "GEMINI_API_KEY": "gemini-secret-key",
            "SILICONFLOW_API_KEY": "silicon-secret-key",
            "OPENROUTER_API_KEY": "openrouter-secret",
        }
        chain = provider_chain(keys)
        providers = [name for name, _model in chain]
        self.assertEqual(providers[0], "gemini")
        self.assertIn("siliconflow", providers)
        self.assertIn("openrouter", providers)
        self.assertLess(providers.index("gemini"), providers.index("siliconflow"))
        self.assertLess(providers.index("siliconflow"), providers.index("openrouter"))

    def test_failover_gemini_then_siliconflow_then_openrouter(self):
        calls = []

        def gemini(_key, model, _prompt):
            calls.append(("gemini", model))
            raise RuntimeError("gemini down")

        def siliconflow(_key, model, _prompt):
            calls.append(("siliconflow", model))
            raise RuntimeError("siliconflow down")

        def openrouter(_key, model, _prompt):
            calls.append(("openrouter", model))
            return '[{"id": 1, "zh": "你好世界，这是一段完整的中文译文。"}]'

        keys = {
            "GEMINI_API_KEY": "gemini-secret-key",
            "SILICONFLOW_API_KEY": "silicon-secret-key",
            "OPENROUTER_API_KEY": "openrouter-secret",
        }
        mapping, used = translate_with_fallback(
            keys=keys,
            system_prompt="sys",
            build_prompt=lambda _ref, _note: "prompt",
            validate=always_ok,
            full_ref="",
            delay=0,
            callers={"gemini": gemini, "siliconflow": siliconflow, "openrouter": openrouter},
            sleeper=lambda _s: None,
        )
        self.assertEqual(mapping[1], "你好世界，这是一段完整的中文译文。")
        self.assertTrue(used.startswith("openrouter:"))
        self.assertEqual(calls[0][0], "gemini")
        self.assertTrue(any(name == "siliconflow" for name, _ in calls))
        self.assertEqual(calls[-1][0], "openrouter")
        gemini_idx = next(i for i, item in enumerate(calls) if item[0] == "gemini")
        silicon_idx = next(i for i, item in enumerate(calls) if item[0] == "siliconflow")
        openrouter_idx = next(i for i, item in enumerate(calls) if item[0] == "openrouter")
        self.assertLess(gemini_idx, silicon_idx)
        self.assertLess(silicon_idx, openrouter_idx)

    def test_env_vars_beat_env_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "api_keys.env"
            path.write_text("GEMINI_API_KEY=from-file-gemini\nSILICONFLOW_API_KEY=from-file-silicon\n", encoding="utf-8")
            with patch.dict(os.environ, {"GEMINI_API_KEY": "from-env-gemini", "SILICONFLOW_API_KEY": "", "OPENROUTER_API_KEY": ""}, clear=False):
                keys = load_keys(env_file=path)
        self.assertEqual(keys["GEMINI_API_KEY"], "from-env-gemini")
        self.assertEqual(keys["SILICONFLOW_API_KEY"], "from-file-silicon")

    def test_redact_hides_keys(self):
        keys = {"GEMINI_API_KEY": "super-secret-gemini-key"}
        text = redact("failed with super-secret-gemini-key", keys)
        self.assertNotIn("super-secret-gemini-key", text)
        self.assertIn("***", text)

    def test_no_hardcoded_secret_path_in_scripts(self):
        for rel in ("scripts/translate_podcast.py", "scripts/translate_article.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("/workspace/translator-secrets", text)
            self.assertNotIn("/workspace/", text)


if __name__ == "__main__":
    unittest.main()
