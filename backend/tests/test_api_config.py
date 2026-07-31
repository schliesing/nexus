import unittest

from nexus_api.main import resolve_webhook_secret


class APIConfigTests(unittest.TestCase):
    def test_local_env_allows_default_webhook_secret_for_development(self):
        self.assertEqual(resolve_webhook_secret(env="local", secret="change-me"), "change-me")

    def test_production_rejects_default_webhook_secret(self):
        with self.assertRaises(RuntimeError):
            resolve_webhook_secret(env="production", secret="change-me")

    def test_production_accepts_configured_webhook_secret(self):
        self.assertEqual(resolve_webhook_secret(env="production", secret="safe-secret"), "safe-secret")


if __name__ == "__main__":
    unittest.main()
