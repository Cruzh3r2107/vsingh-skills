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

    def test_cli_writes_report(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "image.img"
            make_seed_image(image)
            out = Path(directory) / "report"
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "inspect-image"), str(image), "--model", str(MODEL), "--out", str(out), "--json"],
                text=True, capture_output=True,
            )
            self.assertIn(result.returncode, (0, 1))
            self.assertTrue((out / "validation-report.json").is_file())
            report = json.loads((out / "validation-report.json").read_text())
            self.assertIn("checks", report)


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

    def test_denials_grouped(self):
        denials = uc_validate.parse_denials(DENIALS)
        self.assertTrue(any(item["snap"] == "test-app" and item["operation"] == "capability" for item in denials))
        self.assertTrue(any(item["operation"] == "seccomp" for item in denials))
        self.assertTrue(all(item["suggestion"] for item in denials))


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bin = Path(self.temp.name) / "bin"
        self.bin.mkdir()
        model_text = MODEL.read_text()
        snaps = json.loads((FIXTURES / "minimal-request.json").read_text())["snaps"]
        for item in snaps:
            item["revision"] = 7
        self.env = dict(os.environ)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        self.env["FAKE_MODEL"] = model_text
        self.env["FAKE_SNAPS"] = json.dumps(snaps)
        self.env["FAKE_DENIALS"] = DENIALS
        self.saved_path = os.environ.get("PATH")
        os.environ["PATH"] = self.env["PATH"]
        for key in ("FAKE_MODEL", "FAKE_SNAPS", "FAKE_DENIALS"):
            os.environ[key] = self.env[key]
        self.addCleanup(self.restore_path)
        path = self.bin / "ssh"
        path.write_text('''#!/bin/sh
for last; do :; done
case "$last" in
  "snap model --assertion") printf '%s' "$FAKE_MODEL" ;;
  "snap list --json") printf '%s' "$FAKE_SNAPS" ;;
  "snap services --json") printf '[]' ;;
  "snap refresh --list") printf 'All snaps up to date.\\n' ;;
  "snap model --verbose") printf 'store: https://store.example/\\nbrand: test-account\\n' ;;
  "journalctl -k --no-pager -n 2000") printf '%s' "$FAKE_DENIALS" ;;
  "systemctl is-active console-conf") printf 'active\\n' ;;
  "getent passwd testuser") printf 'testuser:x:1000:1000::/home/testuser:/bin/bash\\n' ;;
  *) exit 255 ;;
esac
''')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def restore_path(self):
        for key in ("FAKE_MODEL", "FAKE_SNAPS", "FAKE_DENIALS"):
            os.environ.pop(key, None)
        if self.saved_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = self.saved_path

    def test_remote_checks_with_stub(self):
        model = uc_model.load_model(MODEL)
        report = uc_validate.Report(device="device")
        uc_validate.remote_model_check("device", model, report)
        self.assertTrue(report.ok, report.result())
        uc_validate.remote_snaps("device", model, report)
        uc_validate.remote_services("device", report)
        uc_validate.remote_store("device", model, report)
        uc_validate.remote_denials("device", report)
        uc_validate.remote_first_boot("device", report, user="testuser")
        names = {item["name"]: item for item in report.checks}
        self.assertEqual(names["model-assertion"]["status"], "pass")
        self.assertEqual(names["seeded-user"]["status"], "pass")
        self.assertEqual(names["denial-scan"]["status"], "fail")

    def test_unreachable_host_fails(self):
        model = uc_model.load_model(MODEL)
        report = uc_validate.Report(device="unreachable")
        path = self.bin / "ssh"
        path.write_text("#!/bin/sh\nexit 255\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        uc_validate.remote_model_check("unreachable", model, report)
        self.assertFalse(report.ok)
        self.assertEqual(report.checks[0]["name"], "remote-reachable")


class QemuTests(unittest.TestCase):
    def test_missing_qemu_is_reported(self):
        with self.assertRaises(uc_validate.ValidationError):
            uc_validate.qemu_boot("/tmp/none.img", "amd64", "/tmp/serial.log", qemu="/definitely/missing-qemu")

    def test_architecture_maps_to_real_qemu_binary(self):
        from unittest import mock
        with mock.patch.object(uc_validate.shutil, "which", return_value=None):
            with self.assertRaises(uc_validate.ValidationError) as raised:
                uc_validate.qemu_boot("/tmp/none.img", "amd64", "/tmp/serial.log")
            self.assertIn("qemu-system-x86_64", str(raised.exception))
            with self.assertRaises(uc_validate.ValidationError) as raised:
                uc_validate.qemu_boot("/tmp/none.img", "arm64", "/tmp/serial.log")
            self.assertIn("qemu-system-aarch64", str(raised.exception))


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
