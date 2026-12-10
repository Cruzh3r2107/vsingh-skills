import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import uc_model
import uc_reference


def run_script(name, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args],
        text=True,
        capture_output=True,
    )


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class RenderModelTests(unittest.TestCase):
    def test_minimal_model_golden(self):
        proc = run_script(
            "render-model",
            "--profile", "test-profile",
            "--model", "test-model",
            "--architecture", "amd64",
            "--base", "core24",
            "--grade", "dangerous",
            "--snap", "type=gadget,name=test-gadget",
            "--snap", "type=kernel,name=test-kernel",
            "--snap", "type=base,name=core24",
            "--snap", "type=snapd,name=snapd",
            "--snap", "type=app,name=test-app",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, (FIXTURES / "minimal-request.json").read_text())

    def test_validation_sets_golden(self):
        proc = run_script(
            "render-model",
            "--profile", "test-profile",
            "--model", "test-model",
            "--architecture", "arm64",
            "--base", "core24",
            "--grade", "secured",
            "--set", 'validation-sets=[{"name":"canonical","mode":"enforce","sequence":1}]',
            "--set", "storage-safety=encrypted",
            "--set", "system-user-authority=*",
            "--set", 'serial-authority=["test-account"]',
            "--snap", "name=test-gadget,type=gadget,id=gadget00000000000000000000000000",
            "--snap", "name=test-kernel,type=kernel,id=kernel00000000000000000000000000",
            "--snap", "name=core24,type=base,id=core2400000000000000000000000000",
            "--snap", "name=snapd,type=snapd,id=snapd000000000000000000000000000",
            "--snap", "name=test-app,type=app,id=testapp0000000000000000000000000",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, (FIXTURES / "validation-sets-request.json").read_text())

    def test_all_documented_fields_golden(self):
        proc = run_script(
            "render-model",
            "--profile", "test-profile",
            "--model", "test-model",
            "--architecture", "arm64",
            "--base", "core24",
            "--grade", "secured",
            "--set", 'system-user-authority=["test-account"]',
            "--set", 'validation-sets=[{"name":"canonical","mode":"monitor","sequence":2}]',
            "--set", "storage-safety=prefer-encrypted",
            "--set", 'serial-authority=["test-account"]',
            "--timestamp", "2024-01-01T00:00:00+00:00",
            "--snap", '{"name":"test-gadget","type":"gadget","id":"gggggggggggggggggggggggggggggggg","default-channel":"24/stable","presence":"required"}',
            "--snap", '{"name":"test-kernel","type":"kernel","id":"kkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkk","default-channel":"24/stable","presence":"required"}',
            "--snap", '{"name":"core24","type":"base","id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","default-channel":"24/stable","presence":"required"}',
            "--snap", '{"name":"snapd","type":"snapd","id":"ssssssssssssssssssssssssssssssss","default-channel":"latest/stable","presence":"required"}',
            "--snap", '{"name":"test-app","type":"app","id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","default-channel":"latest/stable","presence":"optional","modes":["run","ephemeral"],"components":[{"name":"test-component","presence":"optional","modes":["run"]}]}',
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, (FIXTURES / "all-fields-request.json").read_text())
        report = uc_model.validate_model(json.loads(proc.stdout))
        self.assertTrue(report["ok"], report["errors"])

    def test_assertion_input_drops_identity_and_signature(self):
        proc = run_script(
            "render-model",
            "--input", str(FIXTURES / "signed-assertion.model"),
            "--profile", "test-profile",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        for field in ("authority-id", "brand-id", "sign-key-sha3-384", "store", "timestamp"):
            self.assertNotIn(field, result)
        self.assertEqual(result["profile"], "test-profile")
        self.assertEqual(result["system-user-authority"], "*")

    def test_identity_override_is_rejected(self):
        proc = run_script(
            "render-model",
            "--profile", "test-profile",
            "--set", "brand-id=other-account",
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("resolved by the broker", proc.stderr)

    def test_profile_is_required(self):
        proc = run_script("render-model", "--model", "test-model")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("profile alias is required", proc.stderr)

    def test_local_snap_entry_preserves_source(self):
        proc = run_script(
            "render-model",
            "--profile", "test-profile",
            "--snap", '{"name":"local-app","type":"app","source":"/tmp/local-app.snap","presence":"optional"}',
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        snap = json.loads(proc.stdout)["snaps"][-1]
        self.assertEqual(snap["source"], "/tmp/local-app.snap")
        self.assertEqual(snap["presence"], "optional")


class ValidateModelTests(unittest.TestCase):
    def setUp(self):
        self.model = fixture("minimal-request.json")

    def assert_error(self, model, text):
        report = uc_model.validate_model(model)
        self.assertFalse(report["ok"])
        self.assertTrue(any(text in error for error in report["errors"]), report["errors"])

    def test_minimal_model_is_valid_with_warnings(self):
        report = uc_model.validate_model(self.model)
        self.assertTrue(report["ok"], report["errors"])
        self.assertTrue(any("no snap ID" in warning for warning in report["warnings"]))
        self.assertTrue(any("console-conf" in warning for warning in report["warnings"]))

    def test_for_signing_requires_profile_or_brand(self):
        model = copy.deepcopy(self.model)
        model.pop("profile")
        report = uc_model.validate_model(model, require_identity=True)
        self.assertFalse(report["ok"])
        self.assertTrue(any("profile or brand-id" in error for error in report["errors"]))

    def test_invalid_fields_are_rejected(self):
        cases = [
            ("type", "not-a-model", "type must be 'model'"),
            ("series", "18", "series must be '16'"),
            ("model", "Test_Model", "model must be"),
            ("architecture", "x86", "architecture must be"),
            ("base", "ubuntu-core", "base must be a base snap"),
            ("grade", "unstable", "grade must be"),
            ("system-user-authority", ["ok", 3], "system-user-authority"),
            ("validation-sets", [{"name": "canonical", "mode": "warn"}], "validation set mode"),
            ("storage-safety", "plain", "storage-safety must be"),
            ("serial-authority", "test-account", "serial-authority must be a list"),
            ("timestamp", "2024-01-01T00:00:00", "timestamp must be RFC 3339"),
            ("timestamp", "2024-01-01T00:00:00+02:00", "timestamp must be RFC 3339"),
        ]
        for field, value, expected in cases:
            with self.subTest(field=field):
                model = copy.deepcopy(self.model)
                model[field] = value
                self.assert_error(model, expected)

    def test_secured_model_rejects_unencrypted_storage(self):
        model = fixture("validation-sets-request.json")
        model["storage-safety"] = "unencrypted"
        self.assert_error(model, "secured models cannot use unencrypted storage")

    def test_required_snap_types(self):
        for snap_type in ("gadget", "kernel", "base", "snapd"):
            with self.subTest(snap_type=snap_type):
                model = copy.deepcopy(self.model)
                model["snaps"] = [snap for snap in model["snaps"] if snap["type"] != snap_type]
                expected = "at least one base snap" if snap_type == "base" else f"exactly one {snap_type} snap"
                self.assert_error(model, expected)

    def test_extra_base_for_app_is_allowed(self):
        model = copy.deepcopy(self.model)
        model["snaps"].append({"name": "core22", "type": "base", "default-channel": "latest/stable"})
        report = uc_model.validate_model(model)
        self.assertTrue(report["ok"], report["errors"])

    def test_extra_base_does_not_replace_model_base(self):
        model = copy.deepcopy(self.model)
        model["snaps"] = [s for s in model["snaps"] if s["type"] != "base"]
        model["snaps"].append({"name": "core22", "type": "base"})
        self.assert_error(model, "must match the model base")

    def test_duplicate_snap_name(self):
        model = copy.deepcopy(self.model)
        model["snaps"].append(copy.deepcopy(model["snaps"][-1]))
        self.assert_error(model, "duplicate snap name")

    def test_signed_model_requires_snap_ids(self):
        model = fixture("validation-sets-request.json")
        del model["snaps"][-1]["id"]
        self.assert_error(model, "snaps[4].id is required")

    def test_base_channel_must_match_base_header(self):
        model = copy.deepcopy(self.model)
        model["snaps"][2]["default-channel"] = "22/stable"
        self.assert_error(model, "does not match model base core24")

    def test_non_object_model_is_rejected(self):
        report = uc_model.validate_model([])
        self.assertFalse(report["ok"])


class AssertionTests(unittest.TestCase):
    def test_signed_assertion_is_parsed_and_star_is_a_string(self):
        model = uc_model.load_model(FIXTURES / "signed-assertion.model")
        self.assertEqual(model["system-user-authority"], "*")
        self.assertEqual(model["brand-id"], "test-account")
        self.assertEqual(len(model["snaps"]), 5)

    def test_timestamp_validation(self):
        self.assertTrue(uc_model.validate_timestamp("2024-01-01T00:00:00Z"))
        self.assertTrue(uc_model.validate_timestamp("2024-01-01T00:00:00.123+00:00"))
        self.assertFalse(uc_model.validate_timestamp("2024-01-01T00:00:00"))
        self.assertFalse(uc_model.validate_timestamp("2024-01-01T00:00:00+02:00"))
        self.assertFalse(uc_model.validate_timestamp("not-a-date"))


class StoreResolutionTests(unittest.TestCase):
    def test_metadata_lookup(self):
        result = uc_model.lookup_snap(
            "test-app",
            channel="latest/stable",
            architecture="amd64",
            metadata_file=FIXTURES / "metadata.json",
        )
        self.assertEqual(result["size"], 5000000)
        self.assertEqual(result["revision"], 50)
        self.assertEqual(result["type"], "app")

    def test_metadata_lookup_prefers_latest_stable(self):
        result = uc_model.lookup_snap(
            "test-app",
            architecture="amd64",
            metadata_file=FIXTURES / "metadata.json",
        )
        self.assertEqual(result["channel"], "latest/stable")

    def test_fallback_to_supplied_id(self):
        result = uc_model.resolve_snap(
            "missing-snap",
            channel="latest/stable",
            architecture="amd64",
            metadata_file=FIXTURES / "metadata.json",
            fallback_id="ffffffffffffffffffffffffffffffff",
        )
        self.assertFalse(result["resolved"])
        self.assertEqual(result["snap-id"], "ffffffffffffffffffffffffffffffff")
        self.assertIn("using the supplied snap ID", result["warning"])

    def test_resolution_without_fallback_raises(self):
        with self.assertRaises(ValueError):
            uc_model.lookup_snap(
                "missing-snap",
                metadata_file=FIXTURES / "metadata.json",
            )

    def test_store_lookup_uses_no_credentials(self):
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, *args):
                return json.dumps(
                    {
                        "snap-id": "a" * 32,
                        "default-track": "latest",
                        "channel-map": [
                            {
                                "channel": {
                                    "name": "latest/stable",
                                    "track": "latest",
                                    "risk": "stable",
                                    "architecture": "amd64",
                                },
                                "revision": 1,
                                "version": "1.0",
                                "download": {"size": 10},
                            }
                        ],
                    }
                ).encode()

        def fake_urlopen(request, timeout):
            captured["headers"] = dict(request.header_items())
            return Response()

        with mock.patch("uc_model.urllib.request.urlopen", fake_urlopen):
            result = uc_model.store_lookup("test-app", architecture="amd64")
        self.assertEqual(result["size"], 10)
        headers = {key.lower() for key in captured["headers"]}
        self.assertIn("snap-device-series", headers)
        self.assertNotIn("authorization", headers)


class SeedSizeTests(unittest.TestCase):
    def test_known_and_unknown_sizes(self):
        model = fixture("minimal-request.json")
        report = uc_model.estimate_seed_size(model, metadata_file=FIXTURES / "metadata.json")
        self.assertEqual(report["total_bytes"], 15000000)
        self.assertEqual(report["unknown"], [])

        model["snaps"].append({"name": "missing-snap", "type": "app"})
        report = uc_model.estimate_seed_size(model, metadata_file=FIXTURES / "metadata.json")
        self.assertEqual(report["total_bytes"], 15000000)
        self.assertEqual(report["unknown"], ["missing-snap"])
        self.assertIsNone(report["entries"][-1]["size"])

    def test_local_snap_size(self):
        model = fixture("minimal-request.json")
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory) / "local.snap"
            local.write_bytes(b"x" * 123)
            model["snaps"].append({"name": "local-snap", "type": "app", "source": str(local)})
            report = uc_model.estimate_seed_size(model, metadata_file=FIXTURES / "metadata.json")
        self.assertEqual(report["total_bytes"], 15000000 + 123)
        self.assertEqual(report["entries"][-1]["source"], "local")

    def test_parse_size(self):
        self.assertEqual(uc_model.parse_size("1GiB"), 1024**3)
        self.assertEqual(uc_model.parse_size("20M"), 20 * 1024**2)
        self.assertEqual(uc_model.parse_size("512"), 512)

    def test_seed_size_cli_reports_fits(self):
        proc = run_script(
            "seed-size",
            str(FIXTURES / "minimal-request.json"),
            "--metadata", str(FIXTURES / "metadata.json"),
            "--seed-partition", "20M",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["fits"])
        self.assertEqual(report["planned_bytes"], 20 * 1024**2)


class DiffTests(unittest.TestCase):
    def test_diff_headers_and_snaps(self):
        left = fixture("minimal-request.json")
        right = copy.deepcopy(left)
        right["grade"] = "signed"
        right["snaps"][-1]["default-channel"] = "latest/stable"
        right["snaps"].append({"name": "extra", "type": "app"})
        right["snaps"] = [snap for snap in right["snaps"] if snap["name"] != "test-kernel"]
        changes = uc_model.diff_models(left, right)
        kinds = {(change["kind"], change["name"]) for change in changes}
        self.assertIn(("header", "grade"), kinds)
        self.assertIn(("snap-changed", "test-app"), kinds)
        self.assertIn(("snap-added", "extra"), kinds)
        self.assertIn(("snap-removed", "test-kernel"), kinds)

    def test_model_diff_cli(self):
        proc = run_script(
            "model-diff",
            str(FIXTURES / "minimal-request.json"),
            str(FIXTURES / "validation-sets-request.json"),
            "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        changes = json.loads(proc.stdout)["changes"]
        self.assertTrue(changes)


class ReferenceModelTests(unittest.TestCase):
    def test_list_and_cache_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            shutil.copy(FIXTURES / "reference-models" / "ubuntu-core-24-amd64.json", source)
            shutil.copy(FIXTURES / "reference-models" / "ubuntu-core-24-raspberry-pi-arm64.model", source)
            cache = root / "cache"

            proc = run_script("reference-model", "list", "--source", str(source), "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            entries = json.loads(proc.stdout)["references"]
            by_name = {entry["name"]: entry for entry in entries}
            self.assertEqual(by_name["ubuntu-core-24-amd64"]["architecture"], "amd64")
            self.assertEqual(by_name["ubuntu-core-24-raspberry-pi-arm64"]["device"], "raspberry-pi")
            self.assertEqual(by_name["ubuntu-core-24-amd64"]["series"], 24)

            proc = run_script(
                "reference-model", "get", "ubuntu-core-24-amd64",
                "--source", str(source), "--cache-dir", str(cache), "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            first = json.loads(proc.stdout)
            self.assertTrue((cache / first["filename"]).is_file())
            self.assertFalse(first["cached"])
            index = json.loads((cache / "index.json").read_text())
            self.assertEqual(index["ubuntu-core-24-amd64"]["sha256"], first["sha256"])

            proc = run_script(
                "reference-model", "get", "ubuntu-core-24-amd64",
                "--source", str(source), "--cache-dir", str(cache), "--json",
            )
            second = json.loads(proc.stdout)
            self.assertTrue(second["cached"])
            self.assertEqual(second["sha256"], first["sha256"])

            (source / "ubuntu-core-24-amd64.json").write_text('{"model": "changed"}')
            proc = run_script(
                "reference-model", "get", "ubuntu-core-24-amd64",
                "--source", str(source), "--cache-dir", str(cache), "--refresh", "--json",
            )
            third = json.loads(proc.stdout)
            self.assertFalse(third["cached"])
            self.assertFalse(third["unchanged"])
            self.assertNotEqual(third["sha256"], first["sha256"])

            proc = run_script(
                "reference-model", "get", "ubuntu-core-24-amd64",
                "--source", str(source), "--cache-dir", str(cache), "--offline", "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(json.loads(proc.stdout)["cached"])

    def test_offline_cache_miss(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = run_script(
                "reference-model", "get", "missing",
                "--cache-dir", directory, "--offline",
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("offline cache miss", proc.stderr)

    def test_copy_to(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            shutil.copy(FIXTURES / "reference-models" / "ubuntu-core-24-amd64.json", source)
            target = root / "out" / "model.json"
            proc = run_script(
                "reference-model", "get", "ubuntu-core-24-amd64",
                "--source", str(source), "--cache-dir", str(root / "cache"),
                "--out", str(target), "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(target.read_bytes(), (source / "ubuntu-core-24-amd64.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
