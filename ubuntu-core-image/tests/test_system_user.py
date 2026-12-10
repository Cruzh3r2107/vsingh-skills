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


if __name__ == "__main__":
    unittest.main()
