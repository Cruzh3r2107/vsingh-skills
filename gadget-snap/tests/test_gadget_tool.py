"""Offline tests for gadget_tool.py: validate, unpack/pack round trip, the seed resize the
ubuntu-core-image skill asks for, and API key handling. Store commands (channels, fetch,
resolve) need the network and are not covered here."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "gadget_tool.py"
PC = Path(__file__).resolve().parent / "fixtures" / "pc-24-amd64"
FAKE_KEY = "fake-key-for-tests-only"
SNAP_ID = "mDxT0cGOHKSs62MOHSK5Ype0Na5UU2LB"  # mosquitto's public snap ID


def tool(*args, env=None):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], text=True, capture_output=True,
                          env={**os.environ, **(env or {})})


class GadgetTree:
    """A copy of the pc gadget's meta/ plus empty boot-asset files its content: entries name."""

    def __init__(self, directory):
        self.root = Path(directory) / "pc"
        shutil.copytree(PC, self.root)
        for volume in self.gadget()["volumes"].values():
            for item in volume["structure"]:
                for content in item.get("content") or []:
                    for key in ("source", "image"):  # files: source; raw structures: image
                        if key in content:
                            (self.root / content[key]).touch()

    @property
    def gadget_file(self):
        return self.root / "meta" / "gadget.yaml"

    def gadget(self):
        return yaml.safe_load(self.gadget_file.read_text())

    def replace(self, old, new, path=None):
        path = path or self.gadget_file
        text = path.read_text()
        assert text.count(old) == 1, f"{old!r} found {text.count(old)} times"
        path.write_text(text.replace(old, new))

    def append(self, text):
        self.gadget_file.write_text(self.gadget_file.read_text().rstrip("\n") + "\n" + text)


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tree = GadgetTree(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def validate(self):
        return tool("validate", self.tree.root)

    def test_stock_pc_gadget_is_valid(self):
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("0 error(s)", result.stdout)

    def test_seed_resize_to_3g_stays_valid(self):
        self.tree.replace("size: 1200M", "size: 3G")
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        seed = next(s for s in self.tree.gadget()["volumes"]["pc"]["structure"] if s.get("role") == "system-seed")
        self.assertEqual(seed["size"], "3G")

    def test_decimal_size_warns(self):
        self.tree.replace("size: 1200M", "size: 1.5G")
        self.assertIn("use whole bytes", self.validate().stdout)

    def test_defaults_need_snap_ids_not_names(self):
        self.tree.append("defaults:\n  mosquitto:\n    port: 1883\n")
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("32-char snap-id", result.stdout)

    def test_defaults_with_snap_id_are_accepted(self):
        self.tree.append(f"defaults:\n  {SNAP_ID}:\n    port: 1883\n")
        self.assertEqual(self.validate().returncode, 0)

    def test_connections_must_be_id_colon_name(self):
        self.tree.append("connections:\n  - plug: mosquitto:network\n")
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not a snap-id", result.stdout)

    def test_system_data_must_be_last(self):
        gadget = self.tree.gadget()
        structure = gadget["volumes"]["pc"]["structure"]
        data = next(s for s in structure if s.get("role") == "system-data")
        structure.remove(data)
        structure.insert(2, data)
        self.tree.gadget_file.write_text(yaml.safe_dump(gadget, sort_keys=False))
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("system-data (ubuntu-data) must be the last structure", result.stdout)

    def test_missing_boot_asset_is_an_error(self):
        (self.tree.root / "grubx64.efi").unlink()
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("grubx64.efi", result.stdout)


@unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools needed")
class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        tree = GadgetTree(self.dir)
        self.snap = self.dir / "pc_test.snap"
        subprocess.run(["mksquashfs", str(tree.root), str(self.snap), "-noappend", "-quiet", "-all-root"],
                       check=True, capture_output=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unpack_edit_pack_keeps_the_edit(self):
        unpacked = self.dir / "work" / "pc"
        result = tool("unpack", self.snap, "--dest", unpacked, "--keep-original")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.dir / "work" / "pc.orig" / "meta" / "gadget.yaml").is_file())
        gadget = unpacked / "meta" / "gadget.yaml"
        gadget.write_text(gadget.read_text().replace("size: 1200M", "size: 3G"))
        out = self.dir / "out"
        result = tool("pack", unpacked, "--out", out)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        built = list(out.glob("*.snap"))
        self.assertEqual(len(built), 1, result.stdout)
        packed = subprocess.run(["unsquashfs", "-cat", str(built[0]), "meta/gadget.yaml"],
                                text=True, capture_output=True, check=True).stdout
        self.assertIn("size: 3G", packed)
        self.assertNotIn("size: 1200M", packed)
        self.assertIn("unsigned", result.stdout)

    def test_pack_refuses_an_invalid_gadget(self):
        unpacked = self.dir / "work" / "pc"
        tool("unpack", self.snap, "--dest", unpacked)
        gadget = unpacked / "meta" / "gadget.yaml"
        gadget.write_text(gadget.read_text().rstrip("\n") + "\ndefaults:\n  mosquitto:\n    port: 1883\n")
        result = tool("pack", unpacked, "--out", self.dir / "out")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("validation failed", result.stderr)
        self.assertFalse(list((self.dir / "out").glob("*.snap")) if (self.dir / "out").exists() else [])

    def test_unpack_rejects_a_non_gadget(self):
        plain = self.dir / "plain"
        (plain / "meta").mkdir(parents=True)
        (plain / "meta" / "snap.yaml").write_text("name: plain\nversion: '1'\n")
        snap = self.dir / "plain.snap"
        subprocess.run(["mksquashfs", str(plain), str(snap), "-noappend", "-quiet"], check=True, capture_output=True)
        result = tool("unpack", snap, "--dest", self.dir / "plain-out")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a gadget snap", result.stderr)


class ApiKeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tree = GadgetTree(self.tmp.name)
        (self.tree.root / "meta" / "hooks" / "prepare-device").unlink()

    def tearDown(self):
        self.tmp.cleanup()

    def test_key_comes_from_env_and_is_never_printed(self):
        result = tool("set-apikey", self.tree.root, "--from-env", "TEST_MODEL_APIKEY",
                      env={"TEST_MODEL_APIKEY": FAKE_KEY})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(FAKE_KEY, result.stdout + result.stderr)
        snap = yaml.safe_load((self.tree.root / "meta" / "snap.yaml").read_text())
        self.assertEqual(snap["hooks"]["prepare-device"]["environment"]["MODEL_APIKEY"], FAKE_KEY)
        hook = self.tree.root / "meta" / "hooks" / "prepare-device"
        self.assertTrue(hook.stat().st_mode & stat.S_IXUSR)
        shown = tool("inspect", self.tree.root, "--json")
        self.assertNotIn(FAKE_KEY, shown.stdout + shown.stderr)

    def test_key_is_never_taken_from_the_command_line(self):
        result = tool("set-apikey", self.tree.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("never taken on the command line", result.stderr)


if __name__ == "__main__":
    unittest.main()
