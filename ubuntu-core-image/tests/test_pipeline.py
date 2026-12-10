import importlib.machinery
import importlib.util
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

import uc_lxd
import uc_model

REFERENCE = FIXTURES / "minimal-request.json"  # snap names resolvable through metadata.json
METADATA = FIXTURES / "metadata.json"
SIGNED = FIXTURES / "signed-assertion.model"


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def run(args):
    return subprocess.run([sys.executable, *map(str, args)], text=True, capture_output=True)


def make_snap(directory, name, snap_type="app", base="core24", arch="amd64"):
    root = Path(directory) / f"{name}-root"
    (root / "meta").mkdir(parents=True)
    lines = [f"name: {name}", "version: '1.0'", f"type: {snap_type}", f"architectures: [{arch}]"]
    if base:
        lines.append(f"base: {base}")
    (root / "meta" / "snap.yaml").write_text("\n".join(lines) + "\n")
    target = Path(directory) / f"{name}_1.0_{arch}.snap"
    subprocess.run(["mksquashfs", str(root), str(target), "-noappend", "-quiet"], check=True, capture_output=True)
    return target


class NewModelTests(unittest.TestCase):
    def new_model(self, out, *extra):
        return run([SCRIPTS / "new-model", "--reference-file", REFERENCE, "--metadata", METADATA,
                    "--name", "edge-box", "--out-dir", out, "--json", *extra])

    def test_store_snaps_make_a_signed_model_without_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--snap", "test-app@latest/stable")
            self.assertEqual(result.returncode, 0, result.stderr)
            model = json.loads((Path(directory) / "edge-box.json").read_text())
            self.assertEqual(model["grade"], "signed")
            self.assertEqual(model["model"], "edge-box")
            for field in ("authority-id", "brand-id", "sign-key-sha3-384", "profile"):
                self.assertNotIn(field, model)
            app = next(s for s in model["snaps"] if s["name"] == "test-app")
            self.assertEqual(app["id"], "a" * 32)
            self.assertTrue(all(len(s.get("id", "")) == 32 for s in model["snaps"]), model["snaps"])
            self.assertEqual([s["type"] for s in model["snaps"][:3]], ["snapd", "kernel", "gadget"])
            signing = (Path(directory) / "work" / "SIGNING.md").read_text()
            # No account ID yet: step 1 only, no sign command until the user supplies it.
            self.assertIn("snapcraft whoami", signing)
            self.assertIn("snapcraft keys", signing)
            self.assertNotIn("snap sign -k", signing)
            state = json.loads((Path(directory) / "work" / "pipeline.json").read_text())
            self.assertEqual(state["model_name"], "edge-box")

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools needed")
    def test_local_snap_forces_dangerous_and_has_no_id(self):
        with tempfile.TemporaryDirectory() as directory:
            snap = make_snap(directory, "my-local-app")
            out = Path(directory) / "out"
            result = self.new_model(out, "--local-snap", snap)
            self.assertEqual(result.returncode, 0, result.stderr)
            model = json.loads((out / "edge-box.json").read_text())
            self.assertEqual(model["grade"], "dangerous")
            entry = next(s for s in model["snaps"] if s["name"] == "my-local-app")
            self.assertNotIn("id", entry)
            state = json.loads((out / "work" / "pipeline.json").read_text())
            self.assertEqual(state["local_snaps"][0]["path"], str(snap.resolve()))
            self.assertEqual(len(state["local_snaps"][0]["sha256"]), 64)

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools needed")
    def test_local_gadget_replaces_reference_gadget(self):
        with tempfile.TemporaryDirectory() as directory:
            snap = make_snap(directory, "my-gadget", snap_type="gadget", base=None)
            out = Path(directory) / "out"
            result = self.new_model(out, "--local-snap", snap)
            self.assertEqual(result.returncode, 0, result.stderr)
            model = json.loads((out / "edge-box.json").read_text())
            gadgets = [s["name"] for s in model["snaps"] if s["type"] == "gadget"]
            self.assertEqual(gadgets, ["my-gadget"])
            self.assertIn("replaced gadget test-gadget with my-gadget", json.loads(result.stdout)["notes"])

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools needed")
    def test_local_snap_with_signed_grade_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            snap = make_snap(directory, "my-local-app")
            result = self.new_model(Path(directory) / "out", "--local-snap", snap, "--grade", "signed")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("dangerous", result.stderr)

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools needed")
    def test_local_snap_for_wrong_architecture_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            snap = make_snap(directory, "my-local-app", arch="arm64")
            result = self.new_model(Path(directory) / "out", "--local-snap", snap)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("arm64", result.stderr)

    PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeKeyForTestsOnlyFakeKeyForTests0000 ops@test"

    def test_no_system_user_adds_console_conf(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            self.assertTrue(summary["console_conf"])
            self.assertIn("console-conf", [s["name"] for s in summary["snaps"]])
            self.assertTrue(any("only way to log in" in n for n in summary["notes"]))

    def test_dropping_console_conf_without_system_user_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--no-console-conf")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no way to log in", result.stderr)

    def test_dangerous_system_user_is_seeded_and_signing_covers_both(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--grade", "dangerous", "--system-user", "--no-console-conf",
                                    "--username", "ops", "--email", "ops@example.com", "--ssh-key", self.PUBKEY,
                                    "--account-id", "acct123")
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual(summary["system_user_delivery"], "seed")
            self.assertFalse(summary["console_conf"])
            user = json.loads((Path(directory) / "edge-box.system-user.json").read_text())
            self.assertEqual(user["type"], "system-user")
            self.assertEqual(user["series"], ["16"])
            self.assertEqual(user["models"], ["edge-box"])
            self.assertEqual(user["ssh-keys"], [self.PUBKEY])
            self.assertNotIn("password", user)
            self.assertEqual(user["brand-id"], "acct123")
            signing = (Path(directory) / "work" / "SIGNING.md").read_text()
            self.assertIn("snap keys", signing)
            self.assertIn("snapcraft keys", signing)
            self.assertNotIn("list-keys", signing)
            self.assertIn("edge-box.system-user.assert", signing)
            self.assertIn("snap known --remote account account-id=acct123 >>", signing)
            self.assertIn("snap known --remote account-key", signing)
            self.assertIn("built into the image", signing)
            top = sorted(p.name for p in Path(directory).iterdir())
            self.assertEqual(top, ["edge-box.json", "edge-box.system-user.json", "work"])

    def test_signed_model_system_user_goes_on_usb(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--system-user", "--username", "ops",
                                    "--email", "ops@example.com", "--ssh-key", self.PUBKEY)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual(summary["grade"], "signed")
            self.assertEqual(summary["system_user_delivery"], "usb")
            self.assertTrue(summary["console_conf"])
            self.assertIn("whoami", (Path(directory) / "work" / "SIGNING.md").read_text())
            again = self.new_model(directory, "--force", "--system-user", "--username", "ops",
                                   "--email", "ops@example.com", "--ssh-key", self.PUBKEY, "--account-id", "acct123")
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("USB stick", (Path(directory) / "work" / "SIGNING.md").read_text())

    def test_system_user_needs_a_public_key(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--system-user", "--username", "ops", "--email", "ops@example.com")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--ssh-key", result.stderr)

    def test_signing_commands_are_snap_and_snapcraft_only(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--account-id", "acct123")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["ready_to_sign"])
            model = json.loads((Path(directory) / "edge-box.json").read_text())
            self.assertEqual((model["authority-id"], model["brand-id"]), ("acct123", "acct123"))
            self.assertTrue(uc_model.validate_timestamp(model["timestamp"]))
            signing = (Path(directory) / "work" / "SIGNING.md").read_text()
            commands = []
            in_block = False
            for line in signing.splitlines():
                if line.startswith("```"):
                    in_block = not in_block
                    continue
                if in_block and line.strip():
                    commands.append(line.split("#")[0].strip())
            self.assertTrue(commands)
            for command in commands:
                self.assertRegex(command, r"^(snap|snapcraft) ", command)
            self.assertIn(f"snap sign -k <key-name> {Path(directory).resolve() / 'edge-box.json'} > ", signing)
            self.assertIn("Use an existing key", signing)
            for banned in ("jq", "awk", "grep", "cd ", "date "):
                self.assertNotIn(banned, "\n".join(commands))

    def test_bad_account_id_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.new_model(directory, "--account-id", "not an id; rm -rf /")
            self.assertNotEqual(result.returncode, 0)

    def test_existing_json_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.new_model(directory).returncode, 0)
            second = self.new_model(directory)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("--force", second.stderr)


class SeedCheckTests(unittest.TestCase):
    def setUp(self):
        import uc_image
        self.uc_image = uc_image
        self.gadget = (FIXTURES / "gadget-amd64.yaml").read_text()

    def test_small_set_fits(self):
        result = self.uc_image.seed_check({"pc-kernel": 300 * 2**20, "core24": 70 * 2**20}, self.gadget)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["suggested_mib"])

    def test_large_set_is_refused_with_a_suggestion(self):
        sizes = {f"snap{i}": 400 * 2**20 for i in range(6)}
        result = self.uc_image.seed_check(sizes, self.gadget)
        self.assertFalse(result["ok"])
        self.assertGreater(result["need_mib"], result["have_mib"])
        self.assertEqual(result["suggested_mib"] % 512, 0)
        self.assertGreaterEqual(result["suggested_mib"], result["need_mib"])
        self.assertEqual(result["partition"], "ubuntu-seed")

    def test_unknown_sizes_are_listed(self):
        result = self.uc_image.seed_check({"a": None, "b": 2**20}, self.gadget)
        self.assertEqual(result["unknown"], ["a"])


class ImagecraftLayoutTests(unittest.TestCase):
    def test_pc_gadget_keeps_bios_boot_and_relabels_it(self):
        import uc_image
        gadget = (FIXTURES / "gadget-pc-24-amd64.yaml").read_text()
        structure = uc_image.parse_gadget(gadget)["pc"]["structure"]
        self.assertEqual([s["name"] for s in structure],
                         ["bios-boot", "ubuntu-seed", "ubuntu-boot", "ubuntu-save", "ubuntu-data"])
        for item in structure:
            self.assertEqual(set(item), {"name", "role", "type", "filesystem", "size"})
        self.assertEqual(uc_image.imagecraft_relabels(gadget), [(1, "BIOS Boot")])


class SignedModelCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipeline = load_script("image-pipeline")

    def request_for(self, directory):
        model = uc_model.load_model(SIGNED)
        for field in ("authority-id", "brand-id", "sign-key-sha3-384", "timestamp"):
            model.pop(field)
        model["series"] = "16"
        path = Path(directory) / "test-model.json"
        path.write_text(json.dumps(model))
        return path

    def test_matching_signed_model_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            _, checks = self.pipeline.check_signed_model(SIGNED, self.request_for(directory))
            failed = [c for c in checks if c["status"] != "passed"]
            self.assertEqual(failed, [])
            self.assertNotIn("test-account", json.dumps(checks))

    def test_signed_model_that_differs_from_request_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            request = self.request_for(directory)
            data = json.loads(request.read_text())
            data["grade"] = "signed"
            request.write_text(json.dumps(data))
            _, checks = self.pipeline.check_signed_model(SIGNED, request)
            match = next(c for c in checks if c["name"] == "matches-request")
            self.assertEqual(match["status"], "failed")

    def test_unsigned_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            request = self.request_for(directory)
            _, checks = self.pipeline.check_signed_model(request, request)
            signature = next(c for c in checks if c["name"] == "signature-present")
            self.assertEqual(signature["status"], "failed")


class SystemUserCheckTests(unittest.TestCase):
    PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeKeyForTestsOnlyFakeKeyForTests0000 ops@test"

    @classmethod
    def setUpClass(cls):
        cls.pipeline = load_script("image-pipeline")

    def chain(self, brand="test-account", password=False, extra_blank=False):
        user = [
            "type: system-user",
            f"authority-id: {brand}",
            f"brand-id: {brand}",
            "email: ops@example.com",
            "series:",
            "  - 16",
            "models:",
            "  - test-model",
            "name: ops",
            "username: ops",
            "ssh-keys:",
            f"  - {self.PUBKEY}",
            "since: 2026-01-01T00:00:00Z",
            "until: 2099-01-01T00:00:00Z",
        ]
        if password:
            user.append("password: $6$salt$hash")
        user.append("sign-key-sha3-384: key-sha")
        account = ["type: account", f"authority-id: canonical", f"account-id: {brand}", "sign-key-sha3-384: canonical-key"]
        key = ["type: account-key", "authority-id: canonical", f"account-id: {brand}", "sign-key-sha3-384: canonical-key"]
        sep = "\n\n\n" if extra_blank else "\n\n"
        return sep.join("\n".join(block) + "\n\nU0lHTkFUVVJF" for block in (user, account, key)) + "\n"

    def request(self, directory):
        path = Path(directory) / "test-model.system-user.json"
        path.write_text(json.dumps({
            "type": "system-user", "series": ["16"], "models": ["test-model"], "username": "ops",
            "email": "ops@example.com", "name": "ops", "ssh-keys": [self.PUBKEY],
            "since": "2026-01-01T00:00:00Z", "until": "2099-01-01T00:00:00Z"}))
        return path

    def run_check(self, text, model=None):
        model = model or uc_model.load_model(SIGNED)
        with tempfile.TemporaryDirectory() as directory:
            assertion = Path(directory) / "user.assert"
            assertion.write_text(text)
            return self.pipeline.check_system_user(assertion, self.request(directory), model)

    def test_matching_chain_passes_and_is_normalized(self):
        normalized, user, checks = self.run_check(self.chain(extra_blank=True))
        self.assertEqual([c for c in checks if c["status"] != "passed"], [])
        self.assertEqual(user["username"], "ops")
        self.assertNotIn("\n\n\n", normalized)
        self.assertNotIn("test-account", json.dumps(checks))

    def test_chain_appended_without_blank_lines_is_normalized(self):
        squashed = self.chain().replace("U0lHTkFUVVJF\n\ntype:", "U0lHTkFUVVJF\ntype:")
        normalized, _, checks = self.run_check(squashed)
        self.assertEqual([c for c in checks if c["status"] != "passed"], [])
        self.assertEqual(normalized.count("\n\ntype: "), 2)

    def test_user_signed_by_another_brand_fails(self):
        _, _, checks = self.run_check(self.chain(brand="someone-else"))
        brand = next(c for c in checks if c["name"] == "user-brand")
        self.assertEqual(brand["status"], "failed")
        self.assertNotIn("someone-else", brand["detail"])

    def test_password_user_cannot_be_seeded(self):
        _, _, checks = self.run_check(self.chain(password=True))
        self.assertEqual(next(c for c in checks if c["name"] == "user-no-password")["status"], "failed")

    def test_missing_account_key_fails_chain(self):
        text = self.chain()
        text = text[: text.index("type: account-key")]
        _, _, checks = self.run_check(text.rstrip() + "\n")
        self.assertEqual(next(c for c in checks if c["name"] == "user-chain")["status"], "failed")


class LxdHelperTests(unittest.TestCase):
    def test_names_are_prefixed_and_valid(self):
        name = uc_lxd.new_name("build", "My Device_01")
        self.assertTrue(name.startswith("uc-build-my-device-01-"))
        self.assertRegex(name, uc_lxd.NAME_RE)

    def test_unprefixed_instances_are_never_owned(self):
        with mock.patch.object(uc_lxd, "lxc") as lxc:
            self.assertFalse(uc_lxd.owned("ag-classic"))
            lxc.assert_not_called()
            with self.assertRaises(uc_lxd.LxdError):
                uc_lxd.delete_instance("belmar-vm")
            lxc.assert_not_called()

    def test_prefixed_instance_without_label_is_not_owned(self):
        with mock.patch.object(uc_lxd, "lxc", return_value=subprocess.CompletedProcess([], 0, "", "")):
            self.assertFalse(uc_lxd.owned("uc-build-someone-else"))

    def test_list_owned_needs_prefix_and_label(self):
        listing = json.dumps([
            {"name": "uc-test-a-1", "status": "Running", "config": {uc_lxd.LABEL_KEY: "test"}},
            {"name": "uc-other", "status": "Running", "config": {}},
            {"name": "ag-es", "status": "Running", "config": {uc_lxd.LABEL_KEY: "test"}},
        ])
        with mock.patch.object(uc_lxd, "lxc", return_value=subprocess.CompletedProcess([], 0, listing, "")):
            self.assertEqual([i["name"] for i in uc_lxd.list_owned()], ["uc-test-a-1"])

    def test_secureboot_key_follows_lxd_version(self):
        new = subprocess.CompletedProcess([], 0, '{"boot.mode": {}}', "")
        old = subprocess.CompletedProcess([], 0, '{"security.secureboot": {}}', "")
        with mock.patch.object(uc_lxd, "lxc", return_value=new):
            self.assertEqual(uc_lxd.secureboot_config(True), "boot.mode=uefi-secureboot")
            self.assertEqual(uc_lxd.secureboot_config(False), "boot.mode=uefi-nosecureboot")
        with mock.patch.object(uc_lxd, "lxc", return_value=old):
            self.assertEqual(uc_lxd.secureboot_config(True), "security.secureboot=true")

    def test_fat_listing_with_single_digit_hour(self):
        import uc_validate
        listing = (" Volume in drive : is ubuntu-seed\nDirectory for ::/snaps\n\n"
                   ".            <DIR>     2026-12-09   0:01 \n"
                   "snaps        <DIR>     2026-12-09   0:01 \n"
                   "PC_196~1 SNA   1802240 2026-12-09   0:01  pc_196.snap\n"
                   "CORE24~1 SNA  70086656 2026-12-09  13:45  core24_2322.snap\n")
        with mock.patch.object(uc_validate, "run", return_value=(0, listing, "")):
            entries, _ = uc_validate.list_fat("seed.img", "/snaps")
        self.assertEqual(entries, ["snaps", "pc_196.snap", "core24_2322.snap"])

    def test_cleanup_keeps_reusable_builder_unless_asked(self):
        listing = json.dumps([
            {"name": "uc-builder", "status": "Stopped", "config": {uc_lxd.LABEL_KEY: "builder-persistent"}},
            {"name": "uc-test-a-1", "status": "Running", "config": {uc_lxd.LABEL_KEY: "test"}},
        ])
        deleted = []
        with mock.patch.object(uc_lxd, "lxc", return_value=subprocess.CompletedProcess([], 0, listing, "")), \
             mock.patch.object(uc_lxd, "list_owned_images", return_value=[]), \
             mock.patch.object(uc_lxd, "delete_instance", side_effect=deleted.append):
            result = uc_lxd.cleanup_all()
            self.assertEqual(deleted, ["uc-test-a-1"])
            self.assertEqual(result["remaining"]["instances"], [i for i in result["remaining"]["instances"]
                                                                 if i["name"] != "uc-builder"])
            deleted.clear()
            uc_lxd.cleanup_all(include_builder=True)
            self.assertEqual(deleted, ["uc-builder", "uc-test-a-1"])

    def test_foreign_uc_builder_is_refused(self):
        responses = [subprocess.CompletedProcess([], 0, "Name: uc-builder", ""),  # lxc info: exists
                     subprocess.CompletedProcess([], 0, "", "")]                  # config get: no label
        with mock.patch.object(uc_lxd, "lxc", side_effect=responses):
            with self.assertRaises(uc_lxd.LxdError):
                uc_lxd.ensure_builder({"ubuntu-image"}, log=None)

    def test_lxc_never_inherits_stdin(self):
        with mock.patch.object(uc_lxd.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            uc_lxd.lxc(["init", "img", "uc-test-x", "--vm"])
            self.assertIs(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_parse_size(self):
        self.assertEqual(uc_lxd.parse_size("1.50GiB"), 1.5 * 1024 ** 3)
        self.assertEqual(uc_lxd.parse_size("512MiB"), 512 * 1024 ** 2)

    def test_boot_markers_survive_console_reset(self):
        frames = iter([
            "BdsDxe: loading\n",
            "Command line: snapd_recovery_mode=install\nInstalling\n",
            "Command line: snapd_recovery_mode=run\n",
            "Command line: snapd_recovery_mode=run\nPress enter to configure.\n",
        ])
        clock = iter(range(0, 1000, 5))
        result = uc_lxd.wait_for_boot("uc-test-x", timeout=500, read=lambda _: next(frames),
                                      clock=lambda: next(clock), sleep=lambda _: None)
        self.assertTrue(result["ready"])
        self.assertEqual(result["markers"], {"install-mode": True, "run-mode": True, "ready": True})

    def test_install_mode_prompt_is_not_ready(self):
        # UC26: console-conf prints its prompt in install mode, before the reboot into run mode.
        install = "Command line: snapd_recovery_mode=install\nPress enter to configure.\n"
        frames = iter([install, install, "Command line: snapd_recovery_mode=run\n",
                       "Command line: snapd_recovery_mode=run\nPress enter to configure.\n"])
        reads = []

        def read(_):
            reads.append(1)
            return next(frames)

        clock = iter(range(0, 1000, 5))
        result = uc_lxd.wait_for_boot("uc-test-x", timeout=500, read=read,
                                      clock=lambda: next(clock), sleep=lambda _: None)
        self.assertTrue(result["ready"])
        self.assertEqual(len(reads), 4, "stopped before the run-mode boot")
        self.assertEqual(result["markers"], {"install-mode": True, "run-mode": True, "ready": True})

    def test_quiet_console_after_install_stops_wait(self):
        frames = iter(["Command line: snapd_recovery_mode=install\n"] * 200)
        clock = iter(range(0, 10000, 5))
        result = uc_lxd.wait_for_boot("uc-test-x", timeout=900, read=lambda _: next(frames), quiet=60,
                                      clock=lambda: next(clock), sleep=lambda _: None)
        self.assertTrue(result["quiet"])
        self.assertFalse(result["ready"])
        self.assertTrue(result["markers"]["install-mode"])

    def test_failure_marker_stops_wait(self):
        frames = iter(["Kernel panic - not syncing\n"] * 5)
        clock = iter(range(0, 1000, 5))
        result = uc_lxd.wait_for_boot("uc-test-x", timeout=500, read=lambda _: next(frames),
                                      clock=lambda: next(clock), sleep=lambda _: None)
        self.assertFalse(result["ready"])
        self.assertEqual(result["failures"], ["kernel-panic"])


if __name__ == "__main__":
    unittest.main()
