import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import uc_broker
import uc_model
import uc_verify


class VerifyAssertionTests(unittest.TestCase):
    def setUp(self):
        self.text = (FIXTURES / "signed-assertion.model").read_text()
        headers, _ = uc_verify.split_assertion(self.text)
        self.model = uc_model.parse_assertion_headers(headers)
        self.approved_hash = uc_verify.verification_hash(self.model)

    def test_valid_assertion_and_hash(self):
        report = uc_verify.verify(self.text, expected_hash=self.approved_hash)
        self.assertTrue(report["ok"], report["errors"])
        self.assertTrue(report["headers"]["signature_present"])
        self.assertEqual(report["headers"]["key_fingerprint"], "test-key-fingerprint")

    def test_wrong_approved_hash(self):
        report = uc_verify.verify(self.text, expected_hash="0" * 64)
        self.assertFalse(report["ok"])
        self.assertTrue(any("approved hash" in error for error in report["errors"]))

    def test_wrong_key_fingerprint(self):
        report = uc_verify.verify(self.text, expected_fingerprint="other-key")
        self.assertFalse(report["ok"])
        self.assertTrue(any("fingerprint" in error for error in report["errors"]))

    def test_missing_signature(self):
        headers, _ = uc_verify.split_assertion(self.text)
        report = uc_verify.verify(headers)
        self.assertFalse(report["ok"])
        self.assertTrue(any("signature block is missing" in error for error in report["errors"]))

    def test_missing_required_header(self):
        tampered = self.text.replace("timestamp: 2024-01-01T00:00:00+00:00\n", "")
        report = uc_verify.verify(tampered)
        self.assertFalse(report["ok"])
        self.assertTrue(any("timestamp" in error for error in report["errors"]))

    def test_tampered_payload_does_not_match_approved_hash(self):
        tampered = self.text.replace("grade: dangerous", "grade: signed")
        report = uc_verify.verify(tampered, expected_hash=self.approved_hash)
        self.assertFalse(report["ok"])
        self.assertTrue(any("approved hash" in error for error in report["errors"]))

    def test_cli_json(self):
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "verify-assertion"),
                str(FIXTURES / "signed-assertion.model"),
                "--approved-hash", self.approved_hash,
                "--json",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])

    def test_cli_rejects_tampered_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.model"
            path.write_text(self.text.replace("test-model", "other-model"))
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "verify-assertion"),
                    str(path),
                    "--approved-hash", self.approved_hash,
                    "--json",
                ],
                text=True,
                capture_output=True,
            )
        self.assertEqual(result.returncode, 1)
        self.assertTrue(any("approved hash" in error for error in json.loads(result.stdout)["errors"]))


if __name__ == "__main__":
    unittest.main()
