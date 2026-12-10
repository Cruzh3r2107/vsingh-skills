import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = SKILL_ROOT / "scripts" / "preflight"
EXPECTED_TOOLS = {
    "snap",
    "snapd",
    "imagecraft",
    "ubuntu-image",
    "lxd",
    "qemu",
    "mkpasswd",
    "openssl",
    "uc-sign-broker",
}


def run_preflight(path_value, *args):
    env = os.environ.copy()
    env["PATH"] = path_value
    env.pop("UC_SIGN_BROKER_BIN", None)
    env.pop("UC_SIGN_BROKER_SOCKET", None)
    return subprocess.run(
        [sys.executable, str(PREFLIGHT), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


class PreflightTests(unittest.TestCase):
    def test_reports_all_tool_sections(self):
        result = run_preflight(os.environ.get("PATH", ""))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(set(report["tools"]), EXPECTED_TOOLS)
        self.assertIn("generated_at", report)
        self.assertIn("warnings", report)

    def test_missing_tools_when_path_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_preflight(tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            unavailable = [name for name, tool in report["tools"].items() if not tool["available"]]
            self.assertEqual(set(unavailable), EXPECTED_TOOLS)

    def test_required_tool_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_preflight(tmp, "--require", "snap")
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertFalse(report["ok"])
            self.assertEqual(report["missing_required"], ["snap"])

    def test_required_tool_success(self):
        if shutil.which("openssl") is None:
            self.skipTest("openssl is not installed")
        result = run_preflight(os.environ.get("PATH", ""), "--require", "openssl")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["missing_required"], [])

    def test_pretty_output(self):
        result = run_preflight(os.environ.get("PATH", ""), "--pretty")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("{\n  "))


if __name__ == "__main__":
    unittest.main()
