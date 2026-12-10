import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import uc_system_user

SSH_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKeyOnly user@test"


def valid_payload(**overrides):
    payload = {
        "type": "system-user",
        "profile": "test-profile",
        "series": "16",
        "models": ["test-model"],
        "username": "testuser",
        "email": "user@example.com",
        "display-name": "Test User",
        "since": "2024-01-01T00:00:00Z",
        "until": "2025-01-01T00:00:00Z",
        "ssh-keys": [SSH_KEY],
    }
    payload.update(overrides)
    return payload


def load_script(name):
    path = SCRIPTS / name
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class SystemUserValidationTests(unittest.TestCase):
    def test_accepts_public_key_user(self):
        report = uc_system_user.validate_system_user(valid_payload(), now=datetime(2024, 6, 1, tzinfo=timezone.utc))
        self.assertTrue(report["ok"], report["errors"])
        self.assertNotIn("profile", report["payload"])
        self.assertEqual(report["payload"]["models"], ["test-model"])

    def test_missing_model_and_identity_cannot_be_smuggled(self):
        payload = valid_payload()
        payload.pop("models")
        report = uc_system_user.validate_system_user(payload)
        self.assertFalse(report["ok"])
        self.assertTrue(any("models" in error for error in report["errors"]))
        payload = valid_payload(**{"brand-id": "smuggled"})
        report = uc_system_user.validate_system_user(payload)
        self.assertFalse(report["ok"])
        self.assertTrue(any("brand-id" in error for error in report["errors"]))

    def test_password_must_be_hashed(self):
        report = uc_system_user.validate_system_user(valid_payload(**{"password": "plaintext"}))
        self.assertFalse(report["ok"])
        self.assertTrue(any("crypt" in error for error in report["errors"]))

    def test_validity_window_is_checked(self):
        report = uc_system_user.validate_system_user(valid_payload(until="2023-01-01T00:00:00Z"))
        self.assertFalse(report["ok"])
        self.assertTrue(any("until" in error for error in report["errors"]))


class SystemUserAuthorityTests(unittest.TestCase):
    def test_absent_rule_requires_brand(self):
        self.assertTrue(uc_system_user.check_system_user_authority(None, "brand", "brand")["allowed"])
        self.assertFalse(uc_system_user.check_system_user_authority(None, "brand", "other")["allowed"])

    def test_wildcard_warns(self):
        decision = uc_system_user.check_system_user_authority("*", "brand", "other")
        self.assertTrue(decision["allowed"])
        self.assertIn("warning", decision)

    def test_list_only_allows_listed_accounts(self):
        self.assertTrue(uc_system_user.check_system_user_authority(["one", "two"], "brand", "two")["allowed"])
        self.assertFalse(uc_system_user.check_system_user_authority(["one", "two"], "brand", "three")["allowed"])

    def test_inspect_model_authority(self):
        text = (
            "type: model\n"
            "series: 16\n"
            "model: test-model\n"
            "brand-id: test-brand\n"
            "system-user-authority: [one, two]\n"
            "sign-key-sha3-384: fingerprint\n\nSIGNATURE\n"
        )
        inspected = uc_system_user.inspect_model_authority(text)
        self.assertEqual(inspected["brand_id"], "test-brand")
        self.assertEqual(inspected["system_user_authority"], ["one", "two"])


class PasswordHashTests(unittest.TestCase):
    def test_hash_is_sha512_crypt_and_contains_no_plaintext(self):
        module = load_script("hash-password")
        hashed = module.hash_password("correct horse", salt="abcdefghijklmnop")
        self.assertTrue(hashed.startswith("$6$"), hashed)
        self.assertNotIn("correct horse", hashed)


class SeedAssertionTests(unittest.TestCase):
    def chain(self, password=None):
        user = {
            "type": "system-user",
            "series": "16",
            "models": ["test-model"],
            "authority-id": "test-brand",
            "brand-id": "test-brand",
            "username": "testuser",
            "email": "user@example.com",
            "since": "2026-01-01T00:00:00Z",
            "until": "2027-01-01T00:00:00Z",
            "ssh-keys": [SSH_KEY],
            "sign-key-sha3-384": "fingerprint",
        }
        if password:
            user["password"] = password
        account = {
            "type": "account",
            "authority-id": "test-brand",
            "account-id": "test-account",
            "sign-key-sha3-384": "fingerprint",
        }
        account_key = {
            "type": "account-key",
            "authority-id": "test-brand",
            "account-id": "test-account",
            "name": "test",
            "sign-key-sha3-384": "fingerprint",
        }
        import yaml
        return "\n\n".join(
            yaml.safe_dump(item, sort_keys=False) + "\nSIGNATURE" for item in (user, account, account_key)
        )

    def model(self, grade="dangerous"):
        return (
            "type: model\n"
            "series: 16\n"
            "model: test-model\n"
            "brand-id: test-brand\n"
            f"grade: {grade}\n"
            "sign-key-sha3-384: fingerprint\n\nSIGNATURE\n"
        )

    def test_public_key_chain_is_staged_for_dangerous_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chain = root / "auto-import.assert"
            chain.write_text(self.chain())
            model = root / "model.assertion"
            model.write_text(self.model())
            seed = root / "seed"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "seed-assertion"),
                    str(chain),
                    "--model", str(model),
                    "--seed-dir", str(seed),
                    "--json",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((seed / "auto-import.assert").is_file())
            output = json.loads(result.stdout)
            self.assertEqual(output["sha256"], __import__("hashlib").sha256(chain.read_bytes()).hexdigest())

    def test_password_chain_and_signed_model_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chain = root / "auto-import.assert"
            chain.write_text(self.chain(password="$6$abcdef$hash"))
            model = root / "model.assertion"
            model.write_text(self.model())
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "seed-assertion"), str(chain), "--model", str(model)],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("removable-media", result.stderr)
            chain.write_text(self.chain())
            model.write_text(self.model(grade="signed"))
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "seed-assertion"), str(chain), "--model", str(model)],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("dangerous", result.stderr)


class RemovableMediaTests(unittest.TestCase):
    def test_stages_assertion_and_warns_for_managed_device(self):
        helper = SeedAssertionTests()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chain = root / "auto-import.assert"
            chain.write_text(helper.chain())
            mount = root / "usb"
            mount.mkdir()
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "removable-media"), str(chain), "--mount", str(mount), "--managed", "--json"],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((mount / "auto-import.assert").is_file())
            self.assertIn("managed", result.stderr)
            output = json.loads(result.stdout)
            self.assertEqual(len(output["sha256"]), 64)


class SystemUserCliTests(unittest.TestCase):
    def test_author_request(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "user.json"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "system-user"),
                    "--profile", "test-profile",
                    "--model", "test-model",
                    "--username", "testuser",
                    "--email", "user@example.com",
                    "--ssh-key", SSH_KEY,
                    "--since", "2026-01-01T00:00:00Z",
                    "--until", "2027-01-01T00:00:00Z",
                    "--out", str(out),
                    "--json",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(out.read_text())
            self.assertEqual(payload["type"], "system-user")
            self.assertEqual(payload["models"], ["test-model"])
            self.assertNotIn("profile", payload)
            self.assertNotIn("authority-id", payload)


if __name__ == "__main__":
    unittest.main()
