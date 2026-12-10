import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
INIT = SKILL_ROOT / "scripts" / "init-workspace"
DIRECTORIES = ["models", "keys", "system-users", "images", "reports"]


def run_init(path, *args):
    return subprocess.run(
        [sys.executable, str(INIT), str(path), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class WorkspaceTests(unittest.TestCase):
    def test_creates_expected_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            result = run_init(workspace)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertTrue(report["ok"])
            self.assertEqual(report["created"], DIRECTORIES)
            for name in DIRECTORIES:
                self.assertTrue((workspace / name).is_dir())

    def test_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            first = json.loads(run_init(workspace).stdout)
            second = json.loads(run_init(workspace).stdout)
            self.assertEqual(first["created"], DIRECTORIES)
            self.assertEqual(second["created"], [])
            self.assertEqual(second["existing"], DIRECTORIES)
            self.assertTrue(second["ok"])

    def test_refuses_file_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            (workspace / "models").write_text("not a directory")
            result = run_init(workspace)
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertFalse(report["ok"])
            self.assertIn("not a directory", report["error"])
            self.assertTrue((workspace / "models").is_file())

    def test_does_not_create_private_key_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            result = run_init(workspace)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((workspace / ".snap").exists())
            self.assertFalse((workspace / "keys" / "private-keys-v1.d").exists())
            self.assertEqual(list((workspace / "keys").iterdir()), [])

    def test_pretty_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            result = run_init(workspace, "--pretty")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.startswith("{\n  "))


if __name__ == "__main__":
    unittest.main()
