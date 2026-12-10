"""Offline and online Ubuntu Core image validation helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import uc_model


class ValidationError(ValueError):
    pass


class Report:
    def __init__(self, image=None, device=None):
        self.image = image
        self.device = device
        self.checks = []
        self.started = time.time()
        self.artifacts = []

    def add(self, name, ok, required=True, detail="", evidence=None):
        self.checks.append(
            {
                "name": name,
                "status": "pass" if ok else "fail",
                "required": required,
                "detail": detail,
                "evidence": evidence,
            }
        )

    def skip(self, name, reason, required=True):
        self.checks.append({"name": name, "status": "skipped", "required": required, "detail": reason, "evidence": None})

    @property
    def ok(self):
        return not any(item["status"] == "fail" and item["required"] for item in self.checks)

    @property
    def failed(self):
        return [item for item in self.checks if item["status"] == "fail"]

    @property
    def skipped(self):
        return [item for item in self.checks if item["status"] == "skipped"]

    def result(self):
        return {
            "ok": self.ok,
            "image": self.image,
            "device": self.device,
            "started_at": datetime.fromtimestamp(self.started, timezone.utc).isoformat(),
            "duration_seconds": round(time.time() - self.started, 2),
            "checks": self.checks,
            "artifacts": self.artifacts,
        }

    def write(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        result = self.result()
        json_path = directory / "validation-report.json"
        json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        lines = [f"# Validation report", "", f"Image: `{self.image}`", f"Device: `{self.device}`", ""]
        lines.append("| Check | Status | Detail |")
        lines.append("| --- | --- | --- |")
        for item in self.checks:
            lines.append(f"| {item['name']} | {item['status']} | {str(item['detail']).replace('|', '/')} |")
        lines.append("")
        lines.append("Overall: " + ("PASS" if self.ok else "FAIL"))
        markdown_path = directory / "validation-report.md"
        markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return json_path, markdown_path


def run(command, timeout=60):
    try:
        result = subprocess.run(command, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return result.returncode, result.stdout, result.stderr


def parse_sfdisk(text):
    partitions = []
    for line in text.splitlines():
        if ":" not in line or "start=" not in line:
            continue
        device, fields = line.split(":", 1)
        values = dict(re.findall(r"(\w+)=\s*([^,]+)", fields))
        try:
            start = int(values["start"])
            size = int(values["size"])
        except (KeyError, ValueError):
            continue
        partitions.append(
            {
                "device": device.strip(),
                "start_sector": start,
                "size_sectors": size,
                "type": values.get("type", "").strip(),
            }
        )
    return partitions


def file_type(path):
    code, out, err = run(["file", "-b", str(path)])
    if code != 0:
        return None, err
    return out.strip(), None


def read_partition(image, partition, workspace):
    start = partition["start_sector"] * 512
    length = partition["size_sectors"] * 512
    if start < 0 or length <= 0:
        raise ValidationError("partition has an invalid offset or size")
    target = Path(workspace) / f"partition-{partition['start_sector']}.img"
    with open(image, "rb") as source, open(target, "wb") as destination:
        source.seek(0, os.SEEK_END)
        if start >= source.tell():
            raise ValidationError("partition starts beyond the end of the image")
        source.seek(start)
        remaining = length
        while remaining > 0:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            destination.write(chunk)
            remaining -= len(chunk)
    return target


def list_ext(path, directory):
    code, out, err = run(["debugfs", "-R", f"ls -p {directory}", str(path)])
    if code != 0:
        return None, err
    entries = []
    for line in out.splitlines():
        parts = line.split("/")
        if len(parts) < 6:
            continue
        name = parts[5]
        if name and name not in {".", "..", "lost+found"}:
            entries.append(name)
    return entries, None


def list_fat(path, directory):
    code, out, err = run(["mdir", "-i", str(path), f"::/{directory.lstrip('/')}"])
    if code != 0:
        return None, err
    entries = []
    for line in out.splitlines():
        directory = re.match(r"^\s*(\S+)\s+<DIR>\s+\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}\s*(.*)$", line)
        file_entry = re.match(r"^\s*(\S+)\s+(\S+)\s+\d+\s+\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}\s*(.*)$", line)
        name = None
        if directory:
            name = directory.group(2).strip() or directory.group(1)
        elif file_entry:
            name = file_entry.group(3).strip() or f"{file_entry.group(1)}.{file_entry.group(2)}"
        if name and name not in {".", ".."}:
            entries.append(name)
    return entries, None


def partition_inventory(path, fstype):
    fstype_lower = (fstype or "").lower()
    if "ext" in fstype_lower:
        return list_ext(path, "/")
    if "fat" in fstype_lower or "vfat" in fstype_lower:
        root, err = list_fat(path, "/")
        if root is None:
            return None, err
        return root, None
    return None, None


def inspect_image(path, model=None):
    image = Path(path)
    report = Report(image=str(image))
    if not image.is_file():
        report.add("image-present", False, detail="image file is missing")
        return report
    size = image.stat().st_size
    if size < 512:
        report.add("image-size", False, detail=f"image is too small ({size} bytes)")
        return report
    report.add("image-size", True, detail=f"{size} bytes")
    code, out, err = run(["sfdisk", "-d", str(image)])
    partitions = parse_sfdisk(out) if code == 0 else []
    if not partitions:
        detail = (err or out).strip() or "no partition table found"
        report.add("partition-table", False, detail=detail)
        return report
    report.add("partition-table", True, detail=f"{len(partitions)} partitions")
    with tempfile.TemporaryDirectory() as workspace:
        seed_found = False
        seed_snaps = []
        for index, partition in enumerate(partitions):
            try:
                slice_path = read_partition(image, partition, workspace)
            except (OSError, ValidationError) as exc:
                report.add(f"partition-{index}", False, detail=str(exc))
                continue
            fstype, _ = file_type(slice_path)
            partition["filesystem"] = fstype
            report.add(f"partition-{index}", True, detail=f"{fstype}; {partition['size_sectors'] * 512} bytes")
            entries, _ = partition_inventory(slice_path, fstype)
            if not entries:
                continue
            if "snaps" in entries or "assertions" in entries or "model" in entries:
                seed_found = True
                if "snaps" in entries:
                    if "ext" in (fstype or "").lower():
                        snap_entries, _ = list_ext(slice_path, "/snaps")
                    else:
                        snap_entries, _ = list_fat(slice_path, "/snaps")
                    seed_snaps.extend(snap_entries or [])
                if "systems" in entries and "ext" not in (fstype or "").lower():
                    # UC20+: snaps outside the model live in systems/<label>/snaps/
                    # as name_<version>.snap (unasserted) rather than name_<rev>.snap.
                    labels, _ = list_fat(slice_path, "/systems")
                    for label in labels or []:
                        extra, _ = list_fat(slice_path, f"/systems/{label}/snaps")
                        for name in extra or []:
                            extra_match = re.match(r"([^_]+)_(.+)\.snap$", name)
                            if extra_match and not extra_match.group(2).isdigit():
                                seed_snaps.append(f"{extra_match.group(1)}_x-{extra_match.group(2)}.snap")
                            elif extra_match:
                                seed_snaps.append(name)
                report.add("seed-partition", True, detail=f"partition {index} ({fstype})")
        report.add("seed-found", seed_found, detail="system-seed partition with snaps/assertions" if seed_found else "no seed partition")
        report.image = str(image)
        if model:
            expected = [
                snap.get("name")
                for snap in model.get("snaps", [])
                if isinstance(snap, dict) and snap.get("presence") != "optional"
            ]
            names = set()
            revisions = {}
            for entry in seed_snaps:
                match = re.match(r"([^_]+)_(x-.+|x?\d+)\.snap$", entry)
                if match:
                    names.add(match.group(1))
                    revision = match.group(2)
                    # Local (unasserted) snaps are seeded as name_x1.snap.
                    revisions[match.group(1)] = revision if revision.startswith("x") else int(revision)
            missing = [name for name in expected if name not in names]
            report.add("model-snaps-in-seed", not missing, detail="missing " + ", ".join(missing) if missing else "all model snaps present")
            report.add("snap-revisions", bool(revisions), detail=json.dumps(revisions, sort_keys=True))
    return report


SECCOMP_RE = re.compile(r"type=1326.*?(?:comm|exe)=\"([^\"]+)\"")


def hardware_bundle(image, output_dir, model=None, checksum=None):
    image = Path(image)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    if checksum is None:
        import hashlib
        digest = hashlib.sha256()
        with open(image, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        checksum = digest.hexdigest()
    bundle = {
        "image": str(image.resolve()),
        "image_sha256": checksum,
        "flash_sd": f"sudo dd if={image.resolve()} of=/dev/sdX bs=4M status=progress conv=fsync",
        "flash_usb": f"sudo dd if={image.resolve()} of=/dev/sdX bs=4M status=progress conv=fsync",
        "boot_markers": ["Ubuntu Core", "snapd", "system-seed"],
        "post_boot": ["snap model --assertion", "snap list", "snap services", "snap refresh --list", "journalctl -k | grep -i denied"],
        "note": "Replace /dev/sdX with the exact target device after checking lsblk; never infer a default device.",
    }
    (output / "hardware-handoff.json").write_text(json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "hardware-handoff.md").write_text(
        "# Hardware validation handoff\n\n"
        f"Image: `{bundle['image']}`\n\nSHA-256: `{checksum}`\n\n"
        "## Flash\n\n"
        f"```bash\n{bundle['flash_sd']}\n```\n\n"
        "Confirm the exact block device with `lsblk` first. Never use a guessed device.\n\n"
        "## Boot markers\n\n" + "\n".join(f"- {item}" for item in bundle["boot_markers"]) + "\n\n"
        "## Post-boot checks\n\n```bash\n" + "\n".join(bundle["post_boot"]) + "\n```\n",
        encoding="utf-8",
    )
    return bundle
