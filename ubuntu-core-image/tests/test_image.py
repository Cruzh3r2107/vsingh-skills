import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import uc_image

MODEL = FIXTURES / "signed-assertion.model"


def run(args, env=None, cwd=None):
    return subprocess.run([sys.executable, *args], text=True, capture_output=True, env=env, cwd=cwd)


class ScaffoldTests(unittest.TestCase):
    def test_scaffold_derives_volumes_and_multi_arch(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "project"
            result = run([
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(out),
                "--model", str(MODEL),
                "--gadget-yaml", str(FIXTURES / "gadget-amd64.yaml"),
                "--platform", "amd64",
                "--platform", "arm64",
                "--seed-snap", "test-app@latest/stable",
                "--channel", "edge",
                "--json",
            ])
            self.assertEqual(result.returncode, 0, result.stderr)
            import yaml
            config = yaml.safe_load((out / "imagecraft.yaml").read_text())
            self.assertEqual(config["base"], "bare")
            self.assertEqual(config["volumes"]["pc"]["structure"][0]["role"], "system-seed")
            self.assertEqual(config["platforms"]["arm64"]["build-for"], ["arm64"])
            self.assertIn("amd64", config["platforms"]["arm64"]["build-on"])
            self.assertEqual(config["parts"]["uc-prepare"]["uc-prepare-channel"], "edge")
            self.assertEqual(config["parts"]["uc-prepare"]["uc-prepare-snaps"][0], "test-app@latest/stable")
            self.assertEqual(config["parts"]["uc-prepare"]["organize"], {"system-seed": "(volume/pc/ubuntu-seed)"})
            self.assertTrue((out / "model.assertion").is_file())
            self.assertEqual([{"mount": "/", "device": "(volume/pc/ubuntu-seed)"}], config["filesystems"]["default"])

    def test_existing_project_is_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "project"
            out.mkdir()
            (out / "imagecraft.yaml").write_text("name: keep-me\nparts:\n  custom:\n    plugin: nil\n")
            result = run([
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(out),
                "--model", str(MODEL),
                "--gadget-yaml", str(FIXTURES / "gadget-amd64.yaml"),
                "--platform", "amd64",
            ])
            self.assertEqual(result.returncode, 0, result.stderr)
            import yaml
            config = yaml.safe_load((out / "imagecraft.yaml").read_text())
            self.assertEqual(config["name"], "keep-me")
            self.assertIn("custom", config["parts"])
            self.assertIn("uc-prepare", config["parts"])
            self.assertTrue((out / "imagecraft.yaml.bak").is_file())

    def test_arm64_gadget_uses_its_own_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "project"
            result = run([
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(out),
                "--model", str(MODEL),
                "--gadget-yaml", str(FIXTURES / "gadget-arm64.yaml"),
                "--platform", "arm64",
            ])
            self.assertEqual(result.returncode, 0, result.stderr)
            import yaml
            config = yaml.safe_load((out / "imagecraft.yaml").read_text())
            self.assertIn("pi", config["volumes"])
            self.assertEqual(config["volumes"]["pi"]["structure"][-1]["size"], "4G")

    def test_preseed_requires_broker_key(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "project"
            result = run([
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(out),
                "--model", str(MODEL),
                "--gadget-yaml", str(FIXTURES / "gadget-amd64.yaml"),
                "--platform", "amd64",
                "--preseed",
            ])
            self.assertEqual(result.returncode, 1)
            self.assertIn("preseed key", result.stderr)
            result = run([
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(out),
                "--model", str(MODEL),
                "--gadget-yaml", str(FIXTURES / "gadget-amd64.yaml"),
                "--platform", "amd64",
                "--preseed",
                "--preseed-key-alias", "preseed-test",
            ])
            self.assertEqual(result.returncode, 0, result.stderr)
            import yaml
            config = yaml.safe_load((out / "imagecraft.yaml").read_text())
            self.assertTrue(config["parts"]["uc-prepare"]["uc-prepare-preseed"])
            self.assertEqual(config["parts"]["uc-prepare"]["uc-prepare-preseed-sign-key"], "preseed-test")

    def test_cross_arch_preseed_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "project"
            base = [
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(out),
                "--model", str(MODEL),
                "--gadget-yaml", str(FIXTURES / "gadget-amd64.yaml"),
                "--platform", "does-not-exist",
                "--preseed",
                "--preseed-key-alias", "preseed-test",
            ]
            result = run(base)
            self.assertEqual(result.returncode, 1)
            self.assertIn("cross-architecture", result.stderr)
            result = run(base + ["--confirm-cross-arch"])
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_channel_override_requires_dangerous(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model.assertion"
            text = MODEL.read_text().replace("grade: dangerous", "grade: signed")
            model.write_text(text)
            result = run([
                str(SCRIPTS / "scaffold-image"),
                "--out-dir", str(Path(directory) / "project"),
                "--model", str(model),
                "--gadget-yaml", str(FIXTURES / "gadget-amd64.yaml"),
                "--platform", "amd64",
                "--channel", "edge",
            ])
            self.assertEqual(result.returncode, 1)
            self.assertIn("dangerous", result.stderr)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "imagecraft.yaml").write_text("name: test\n")
        (self.project / "model.assertion").write_text(MODEL.read_text())
        self.env = dict(os.environ)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        for name, body in {
            "lxc": "#!/bin/sh\nexit 0\n",
            "imagecraft": "#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then echo fake-imagecraft; exit 0; fi\nif [ -n \"$FAKE_FAIL\" ]; then exit 7; fi\nhead -c 16 /dev/zero > build.img\n",
        }.items():
            path = self.bin / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def test_successful_imagecraft_build_records_outputs(self):
        out = self.root / "out"
        result = run([
            str(SCRIPTS / "build-image"),
            "--builder", "imagecraft",
            "--project", str(self.project),
            "--out-dir", str(out),
            "--json",
        ], env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(Path(report["image"]).is_file())
        self.assertEqual(report["size"], 16)
        record = json.loads((out / "build-record.json").read_text())
        self.assertEqual(record["image_sha256"], report["sha256"])
        self.assertEqual(record["builder"], "imagecraft")
        self.assertTrue((out / "build-state.json").is_file())

    def test_failed_build_preserves_log_and_state(self):
        out = self.root / "out"
        env = dict(self.env)
        env["FAKE_FAIL"] = "1"
        result = run([
            str(SCRIPTS / "build-image"),
            "--builder", "imagecraft",
            "--project", str(self.project),
            "--out-dir", str(out),
        ], env=env)
        self.assertEqual(result.returncode, 1)
        self.assertTrue((out / "build.log").is_file())
        state = json.loads((out / "build-state.json").read_text())
        self.assertEqual(state["status"], "failed")
        self.assertFalse(list(out.glob("*.img")))

    def test_ubuntu_image_command_arguments(self):
        out = self.root / "out"
        assertion = self.root / "extra.assert"
        assertion.write_text("x")
        result = run([
            str(SCRIPTS / "build-image"),
            "--builder", "ubuntu-image",
            "--model", str(MODEL),
            "--out-dir", str(out),
            "--assertion", str(assertion),
            "--image-size", "4G",
            "--allow-snapd-kernel-mismatch",
            "--dry-run",
        ], env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        command = json.loads(result.stdout)["command"]
        self.assertEqual(command[0:2], ["ubuntu-image", "snap"])
        self.assertIn("--assertion", command)
        self.assertIn("--image-size", command)
        self.assertIn("--allow-snapd-kernel-mismatch", command)

    def test_rebuild_from_record_and_resume_invalidation(self):
        out = self.root / "out"
        first = run([
            str(SCRIPTS / "build-image"),
            "--builder", "imagecraft",
            "--project", str(self.project),
            "--out-dir", str(out),
            "--json",
        ], env=self.env)
        self.assertEqual(first.returncode, 0, first.stderr)
        record = out / "build-record.json"
        out2 = self.root / "out2"
        rebuilt = run([
            str(SCRIPTS / "build-image"),
            "--from-record", str(record),
            "--project", str(self.project),
            "--out-dir", str(out2),
            "--json",
        ], env=self.env)
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
        self.assertTrue(Path(json.loads(rebuilt.stdout)["image"]).is_file())
        (self.project / "imagecraft.yaml").write_text("name: changed\n")
        resumed = run([
            str(SCRIPTS / "build-image"),
            "--builder", "imagecraft",
            "--project", str(self.project),
            "--out-dir", str(out),
            "--resume",
        ], env=self.env)
        self.assertEqual(resumed.returncode, 1)
        self.assertIn("inputs changed", resumed.stderr)

    def test_offline_missing_inputs_are_reported_before_build(self):
        out = self.root / "out"
        result = run([
            str(SCRIPTS / "build-image"),
            "--builder", "ubuntu-image",
            "--model", str(MODEL),
            "--out-dir", str(out),
            "--offline",
            "--snap", str(self.root / "missing.snap"),
        ], env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing.snap", result.stderr)


class ImageHelpersTests(unittest.TestCase):
    def test_local_snap_grade_check(self):
        model = {"grade": "signed", "architecture": "amd64"}
        with self.assertRaises(uc_image.ImageError):
            uc_image.check_local_snaps(model, ["fake.snap"])

    def test_dangerous_model_accepts_local_snap(self):
        from unittest import mock
        with mock.patch.object(uc_image, "local_snap_metadata", return_value={"name": "test-app", "type": "app", "architecture": ["amd64"]}):
            result = uc_image.check_local_snaps({"grade": "dangerous", "architecture": "amd64"}, ["fake.snap"])
        self.assertEqual(result[0]["name"], "test-app")

    def test_offline_inputs_include_model_sources(self):
        model = {"snaps": [{"name": "x", "source": "/missing/local.snap"}]}
        missing = uc_image.check_offline_inputs(model, [], [])
        self.assertIn("/missing/local.snap", missing)

    def test_input_digest_changes_with_project(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model"
            model.write_text("one")
            first = uc_image.input_digest(model)
            model.write_text("two")
            self.assertNotEqual(first, uc_image.input_digest(model))


if __name__ == "__main__":
    unittest.main()
