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


def ssh_command(host, command, key=None, timeout=30):
    base = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", f"ConnectTimeout={timeout}"]
    if key:
        base.extend(["-i", str(key)])
    base.append(host)
    base.append(command)
    return run(base, timeout=timeout + 5)


def parse_snap_model(text):
    try:
        return uc_model.parse_assertion_headers(text)
    except Exception as exc:
        raise ValidationError(f"snap model output is not parseable: {exc}") from exc


def remote_model_check(host, model, report, key=None):
    code, out, err = ssh_command(host, "snap model --assertion", key=key)
    if code != 0:
        report.add("remote-reachable", False, detail=(err or out).strip())
        return
    report.add("remote-reachable", True)
    try:
        actual = parse_snap_model(out)
    except ValidationError as exc:
        report.add("model-assertion", False, detail=str(exc))
        return
    fields = ["brand-id", "model", "series", "base", "grade", "architecture"]
    mismatches = [field for field in fields if model.get(field) != actual.get(field)]
    report.add("model-assertion", not mismatches, detail="mismatched " + ", ".join(mismatches) if mismatches else "matches signed model")


def remote_snaps(host, model, report, key=None, build_revisions=None):
    code, out, err = ssh_command(host, "snap list --json", key=key)
    if code != 0:
        report.add("snap-list", False, detail=(err or out).strip())
        return {}
    try:
        snaps = json.loads(out)
    except json.JSONDecodeError as exc:
        report.add("snap-list", False, detail=f"snap list is not JSON: {exc}")
        return {}
    installed = {item.get("name"): item for item in snaps if isinstance(item, dict)}
    expected = [snap.get("name") for snap in model.get("snaps", [])]
    missing = [name for name in expected if name not in installed]
    report.add("snap-list", not missing, detail="missing " + ", ".join(missing) if missing else f"{len(installed)} snaps")
    revisions = {name: item.get("revision") for name, item in installed.items()}
    if build_revisions:
        drift = {name: (build_revisions.get(name), value) for name, value in revisions.items() if name in build_revisions and build_revisions[name] != value}
        report.add("revision-drift", not drift, required=False, detail=json.dumps(drift, sort_keys=True) if drift else "matches build record")
    return installed


def remote_services(host, report, key=None):
    code, out, err = ssh_command(host, "snap services --json", key=key)
    if code != 0:
        report.add("services", False, required=False, detail=(err or out).strip())
        return
    try:
        services = json.loads(out)
    except json.JSONDecodeError:
        report.add("services", False, required=False, detail="snap services is not JSON")
        return
    bad = [item for item in services if isinstance(item, dict) and item.get("current") not in {"active", "enabled", None}]
    report.add("services", not bad, required=False, detail=json.dumps(bad, sort_keys=True) if bad else "all services healthy")


def remote_store(host, model, report, key=None):
    code, out, err = ssh_command(host, "snap refresh --list", key=key)
    if code != 0:
        report.add("store-connectivity", False, detail=(err or out).strip())
        return
    report.add("store-connectivity", True, detail="store refresh listing succeeded (no refresh applied)")
    store = model.get("store")
    if store:
        code, out, err = ssh_command(host, "snap model --verbose", key=key)
        if code == 0:
            report.add("brand-store", store in out or model.get("brand-id", "") in out, required=False, detail="store/brand visible in model output")


DENIAL_RE = re.compile(r'apparmor="DENIED".*?operation="([^"]+)".*?profile="([^"]+)"', re.IGNORECASE)
SECCOMP_RE = re.compile(r"type=1326.*?(?:comm|exe)=\"([^\"]+)\"")


def parse_denials(text):
    groups = {}
    for operation, profile in DENIAL_RE.findall(text):
        snap = profile.split(".")[1] if profile.startswith("snap.") and "." in profile else profile
        key = (snap, operation)
        groups.setdefault(key, 0)
        groups[key] += 1
    for comm in SECCOMP_RE.findall(text):
        key = (comm, "seccomp")
        groups.setdefault(key, 0)
        groups[key] += 1
    suggestions = {
        "capability": "review snap interfaces and connect the required interface",
        "file": "review the app's file access and connect home/system-files interfaces",
        "network": "connect network or network-bind as appropriate",
        "ptrace": "review the process-control interface",
    }
    return [
        {"snap": snap, "operation": operation, "count": count, "suggestion": suggestions.get(operation, "review the denial and connect the narrowest interface")}
        for (snap, operation), count in sorted(groups.items())
    ]


def remote_denials(host, report, key=None):
    code, out, err = ssh_command(host, "journalctl -k --no-pager -n 2000", key=key)
    if code != 0:
        code, out, err = ssh_command(host, "dmesg", key=key)
    if code != 0:
        report.add("denial-scan", False, required=False, detail=(err or out).strip())
        return
    denials = parse_denials(out)
    report.add("denial-scan", not denials, required=False, detail=json.dumps(denials, sort_keys=True) if denials else "no recent denials")
    report.artifacts.append({"denials": denials})


def remote_first_boot(host, report, user=None, console_conf_expected=None, key=None):
    if user:
        code, out, err = ssh_command(host, f"getent passwd {user}", key=key)
        report.add("seeded-user", code == 0 and bool(out.strip()), detail=user)
    code, out, err = ssh_command(host, "systemctl is-active console-conf", key=key)
    present = code == 0 and out.strip() == "active"
    if console_conf_expected is True:
        report.add("console-conf", present, detail="expected and active" if present else "expected but not active")
    elif console_conf_expected is False and not present and not user:
        report.add("console-conf", False, required=False, detail="console-conf absent and no seeded user; device has no onboarding path")
    else:
        report.add("console-conf", True, required=False, detail="active" if present else "absent")


def free_port():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def qemu_boot(image, architecture, serial_log, timeout=180, qemu=None, port=None, keep_running=False, marker="Ubuntu Core", snapshot=True):
    default_binary = {"amd64": "qemu-system-x86_64", "arm64": "qemu-system-aarch64"}.get(
        architecture, f"qemu-system-{architecture}"
    )
    binary = qemu or default_binary
    if port is None:
        port = free_port()
    if not shutil.which(binary):
        raise ValidationError(f"{binary} is not installed")
    command = [
        binary,
        *(["-snapshot"] if snapshot else []),
        "-drive", f"file={image},format=raw,if=virtio",
        "-nographic",
        "-serial", f"file:{serial_log}",
        "-netdev", f"user,id=net0,hostfwd=tcp::{port}-:22",
        "-device", "virtio-net-pci,netdev=net0",
    ]
    if architecture == "amd64":
        firmware = "/usr/share/ovmf/OVMF.fd"
        if Path(firmware).is_file():
            command.extend(["-bios", firmware])
    if architecture == "arm64":
        firmware = "/usr/share/qemu-efi-aarch64/QEMU_EFI.fd"
        if Path("/usr/share/qemu-efi-aarch64/QEMU_EFI.fd").is_file():
            command.extend(["-bios", "/usr/share/qemu-efi-aarch64/QEMU_EFI.fd"])
        command.extend(["-machine", "virt", "-cpu", "cortex-a57"])
    Path(serial_log).parent.mkdir(parents=True, exist_ok=True)
    try:
        process = subprocess.Popen(command, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    except OSError as exc:
        raise ValidationError(str(exc)) from exc
    deadline = time.monotonic() + timeout
    ssh_ready = False
    marker_seen = False
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        log = Path(serial_log).read_text(errors="replace") if Path(serial_log).is_file() else ""
        marker_seen = marker in log if marker else False
        if marker_seen:
            break
        try:
            import socket
            with socket.create_connection(("127.0.0.1", port), timeout=1) as connection:
                connection.settimeout(1)
                banner = connection.recv(64)
                if banner.startswith(b"SSH-"):
                    ssh_ready = True
                    break
        except OSError:
            pass
        time.sleep(2)
    log = Path(serial_log).read_text(errors="replace") if Path(serial_log).is_file() else ""
    marker_seen = marker in log if marker else False
    ready = ssh_ready or marker_seen
    process_pid = process.pid
    if process.poll() is None and not keep_running:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    tail = "\n".join(log.splitlines()[-20:])
    return {
        "ready": ready,
        "ssh_ready": ssh_ready,
        "marker_seen": marker_seen,
        "port": port,
        "pid": process_pid if process.poll() is None else None,
        "command": command,
        "serial_log": str(serial_log),
        "tail": tail,
        "returncode": process.returncode,
    }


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
