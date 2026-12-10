import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
ASSETS = ROOT / "assets" / "broker"
sys.path.insert(0, str(SCRIPTS))

import uc_broker


class BrokerAssetTests(unittest.TestCase):
    def test_example_policy_is_valid_and_ci_is_non_production(self):
        policy = uc_broker.load_policy(ASSETS / "policy.example.json")
        self.assertEqual(sorted(policy["profiles"]), ["ci-test", "prod-pi", "prod-pi-users"])
        self.assertFalse(policy["profiles"]["ci-test"]["production_key"])
        self.assertEqual(policy["profiles"]["ci-test"]["approval"], "auto")
        self.assertEqual(policy["profiles"]["prod-pi"]["approval"], "human")
        self.assertTrue(policy["_digest"])

    def test_service_unit_uses_separate_identity_and_hardening(self):
        text = (ASSETS / "uc-sign-broker.service").read_text()
        for line in ("User=uc-broker", "NoNewPrivileges=yes", "ProtectSystem=strict", "RuntimeDirectory=uc-sign-broker"):
            self.assertIn(line, text)
        self.assertIn("/var/lib/uc-sign-broker/audit.jsonl", text)
        self.assertIn("/etc/uc-sign-broker/policy.json", text)

    def test_deployment_readme_covers_isolation_approval_and_keys(self):
        text = (ASSETS / "README.md").read_text()
        for phrase in ("different OS identity", "approve --request-id", "snap create-key", "audit.jsonl", "store_prefetch"):
            self.assertIn(phrase, text)

    def test_key_create_requires_a_terminal(self):
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "uc-sign-broker"),
                "key", "create",
                "--profile", "prod-pi",
                "--policy", str(ASSETS / "policy.example.json"),
            ],
            input="",
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("broker's terminal", result.stderr)

    def test_key_create_stops_for_unconfigured_profile(self):
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "uc-sign-broker"),
                "key", "create",
                "--profile", "nope",
                "--policy", str(ASSETS / "policy.example.json"),
            ],
            input="",
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("profile is not configured", result.stderr)

    def test_approve_requires_a_terminal(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "uc-sign-broker"), "approve", "--request-id", "req-1"],
            input="",
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("broker's own terminal", result.stderr)

    def test_policy_check_cli(self):
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "uc-sign-broker"),
                "check",
                "--policy", str(ASSETS / "policy.example.json"),
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["profiles"], ["ci-test", "prod-pi", "prod-pi-users"])


if __name__ == "__main__":
    unittest.main()
