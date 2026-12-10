import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import uc_log


class RedactionTests(unittest.TestCase):
    def test_password_flags(self):
        text = "tool --password hunter2 --passphrase='two words'"
        result = uc_log.redact(text)
        self.assertNotIn("hunter2", result)
        self.assertNotIn("two words", result)
        self.assertIn("--password [REDACTED]", result)
        self.assertIn("--passphrase=[REDACTED]", result)

    def test_environment_token(self):
        text = "SNAPCRAFT_STORE_CREDENTIALS=abc123"
        result = uc_log.redact(text)
        self.assertNotIn("abc123", result)
        self.assertIn("[REDACTED]", result)

    def test_private_key_block(self):
        text = "before\n-----BEGIN OPENSSH PRIVATE KEY-----\nMIIEsecret\n-----END OPENSSH PRIVATE KEY-----\nafter"
        result = uc_log.redact(text)
        self.assertNotIn("MIIEsecret", result)
        self.assertIn("[REDACTED PRIVATE KEY]", result)
        self.assertIn("before", result)
        self.assertIn("after", result)

    def test_identity_values(self):
        text = "brand-id: canonical\nauthority-id: canonical\nstore: https://acme.snapcraft.io"
        result = uc_log.redact(text)
        self.assertNotIn("canonical", result)
        self.assertNotIn("acme", result)
        self.assertIn("brand-id: [REDACTED]", result)

    def test_quoted_identity_values(self):
        text = '"brand-id": "canonical"\n"authority-id": "canonical"'
        result = uc_log.redact(text)
        self.assertNotIn("canonical", result)
        self.assertIn("[REDACTED]", result)

    def test_extra_secret(self):
        result = uc_log.redact("profile prod-123 and prod-123 again", extra_secrets=["prod-123"])
        self.assertNotIn("prod-123", result)
        self.assertEqual(result.count("[REDACTED]"), 2)

    def test_url_credentials(self):
        result = uc_log.redact("https://user:pass@example.com/path")
        self.assertNotIn("pass", result)
        self.assertIn("https://[REDACTED]@example.com/path", result)

    def test_authorization_header(self):
        result = uc_log.redact("Authorization: Bearer abc.def")
        self.assertNotIn("abc.def", result)
        self.assertIn("Bearer [REDACTED]", result)

    def test_inline_api_key(self):
        result = uc_log.redact("api_key=abc123")
        self.assertNotIn("abc123", result)
        self.assertIn("api_key=[REDACTED]", result)

    def test_mapping(self):
        value = {
            "brand_id": "canonical",
            "password": "hunter2",
            "nested": {"token": "abc", "model": "ubuntu-core-24-amd64"},
            "items": ["https://user:pass@example.com"],
        }
        result = uc_log.redact_mapping(value)
        self.assertEqual(result["brand_id"], "[REDACTED]")
        self.assertEqual(result["password"], "[REDACTED]")
        self.assertEqual(result["nested"]["token"], "[REDACTED]")
        self.assertEqual(result["nested"]["model"], "ubuntu-core-24-amd64")
        self.assertNotIn("pass", result["items"][0])

    def test_non_secret_values_preserved(self):
        text = "model: ubuntu-core-24-amd64\nsnap-id: abcDEF123\nsecret-name: not-a-secret-value"
        result = uc_log.redact(text)
        self.assertIn("ubuntu-core-24-amd64", result)
        self.assertIn("abcDEF123", result)


if __name__ == "__main__":
    unittest.main()
