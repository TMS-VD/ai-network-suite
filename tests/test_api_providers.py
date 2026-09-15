"""api_providers 提供商注册表的单元测试。

覆盖：预设 Base/模型、提供商推断、自定义入口、Ollama 动态拉取回退。
"""

import unittest
from unittest import mock

from ai_network_suite import api_providers as ap


class TestProviderRegistry(unittest.TestCase):
    def test_has_known_providers(self):
        ids = ap.provider_ids()
        for pid in ("deepseek", "openai", "ollama", "custom"):
            self.assertIn(pid, ids)

    def test_deepseek_preset(self):
        p = ap.provider_by_id("deepseek")
        self.assertEqual(p["base"], "https://api.deepseek.com/v1")
        self.assertIn("deepseek-chat", p["models"])

    def test_model_lists_follow_provider(self):
        self.assertIn("gpt-4o", ap.models_for("openai"))
        self.assertIn("glm-4-flash", ap.models_for("zhipu"))

    def test_custom_provider_is_custom(self):
        p = ap.provider_by_id("custom")
        self.assertTrue(p["custom"])
        self.assertEqual(p["base"], "")

    def test_infer_provider_from_base(self):
        self.assertEqual(ap.infer_provider("https://api.deepseek.com/v1"), "deepseek")
        self.assertEqual(ap.infer_provider("https://api.openai.com/v1"), "openai")
        self.assertEqual(ap.infer_provider("https://unknown.example.com/v1"), ap.PROVIDER_DEFAULT)

    def test_provider_by_name_roundtrip(self):
        p = ap.provider_by_name("DeepSeek 官方")
        self.assertEqual(p["id"], "deepseek")

    def test_ollama_fallback_when_fetch_fails(self):
        with mock.patch("ai_network_suite.api_providers._fetch_ollama_models", return_value=[]):
            models = ap.models_for("ollama")
        self.assertIsInstance(models, list)
        self.assertGreater(len(models), 0)  # 回退到内置列表


if __name__ == "__main__":
    unittest.main(verbosity=2)
