import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import uc_model
import uc_validate

MODEL = FIXTURES / "signed-assertion.model"
DENIALS = '''audit: type=1400 audit(1.0:1): apparmor="DENIED" operation="capability" profile="snap.test-app.hook" pid=1 comm="test"
audit: type=1326 audit(1.0:2): auid=0 uid=0 gid=0 ses=1 pid=2 comm="badseccomp" exe="/snap/test-app" sig=0 arch=c000003e syscall=1 compat=0 ip=0 code=0x50000
'''


def make_seed_image(path):
    total = 64 * 1024 * 1024
    with open(path, "wb") as handle:
        handle.truncate(total)
    script = "label: dos\nstart=2048, size=32768, type=c\nstart=34816, size=32768, type=83\n"
    subprocess.run(["sfdisk", str(path)], input=script, text=True, check=True, capture_output=True)
    seed = Path(str(path) + ".seed")
    seed.write_bytes(b"")
    with open(seed, "wb") as handle:
        handle.truncate(32768 * 512)
    subprocess.run(["mkfs.vfat", str(seed)], check=True, capture_output=True)
    subprocess.run(["mmd", "-i", str(seed), "::/snaps"], check=True, capture_output=True)
    subprocess.run(["mmd", "-i", str(seed), "::/assertions"], check=True, capture_output=True)
    snap = Path(str(path) + ".snap")
    snap.write_text("snap")
    subprocess.run(["mcopy", "-i", str(seed), str(snap), "::/snaps/test-app_7.snap"], check=True, capture_output=True)
    with open(path, "r+b") as handle:
        handle.seek(2048 * 512)
        handle.write(seed.read_bytes())
    seed.unlink()
    snap.unlink()


class OfflineTests(unittest.TestCase):
    def test_known_good_image_and_seed(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "image.img"
            make_seed_image(image)
            report = uc_validate.inspect_image(image)
            self.assertTrue(report.checks, report.result())
            names = {item["name"]: item for item in report.checks}
            self.assertEqual(names["partition-table"]["status"], "pass")
            self.assertEqual(names["seed-found"]["status"], "pass")

    def test_long_fat_snap_name_and_optional_presence(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "image.img"
            make_seed_image(image)
            model = {"snaps": [
                {"name": "test-app"},
                {"name": "console-conf", "presence": "optional"},
            ]}
            report = uc_validate.inspect_image(image, model)
            names = {item["name"]: item for item in report.checks}
            self.assertEqual(names["model-snaps-in-seed"]["status"], "pass")
            self.assertEqual(names["snap-revisions"]["status"], "pass")

    def test_truncated_image_fails_structure(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "bad.img"
            image.write_bytes(b"x" * 100)
            report = uc_validate.inspect_image(image)
            self.assertFalse(report.ok)
            self.assertTrue(any("too small" in item["detail"] for item in report.failed))

class ReportTests(unittest.TestCase):
    def test_pass_fail_skip(self):
        report = uc_validate.Report(image="x")
        report.add("a", True)
        report.skip("b", "no hardware")
        report.add("c", False, required=False)
        self.assertTrue(report.ok)
        report.add("d", False)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.skipped), 1)
        with tempfile.TemporaryDirectory() as directory:
            json_path, md_path = report.write(directory)
            self.assertTrue(json_path.is_file())
            self.assertIn("FAIL", md_path.read_text())

class HardwareTests(unittest.TestCase):
    def test_bundle_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "image.img"
            image.write_bytes(b"image")
            out = Path(directory) / "bundle"
            bundle = uc_validate.hardware_bundle(image, out)
            self.assertTrue((out / "hardware-handoff.json").is_file())
            self.assertTrue((out / "hardware-handoff.md").is_file())
            self.assertIn("dd if=", bundle["flash_sd"])
            self.assertTrue(bundle["post_boot"])


if __name__ == "__main__":
    unittest.main()
