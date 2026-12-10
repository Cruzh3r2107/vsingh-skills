import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

PREFLIGHT = Path(__file__).resolve().parents[1] / "scripts" / "preflight"


def run(env):
    return subprocess.run([sys.executable, str(PREFLIGHT), "--json"], text=True, capture_output=True, env=env)


class PreflightTests(unittest.TestCase):
    def test_reports_missing_tools_with_packages(self):
        result = run({**os.environ, "PATH": "/nonexistent"})
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        self.assertTrue(any("unsquashfs missing (apt: squashfs-tools)" in p for p in report["problems"]))
        self.assertTrue(any(p.startswith("lxc missing") for p in report["problems"]))

    def test_output_is_json(self):
        report = json.loads(run(dict(os.environ)).stdout)
        self.assertIn("ok", report)
        self.assertIsInstance(report["problems"], list)


if __name__ == "__main__":
    unittest.main()
