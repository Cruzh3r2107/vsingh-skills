"""LXD helpers for building and boot-testing Ubuntu Core images.

Every instance and image this module creates carries the config key
``user.ubuntu-core-image`` and a ``uc-`` name prefix. Cleanup only ever
touches resources that carry both, so unrelated instances on the host are
never stopped or deleted.
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

LABEL_KEY = "user.ubuntu-core-image"
PREFIX = "uc-"
BUILDER_IMAGE = "ubuntu:24.04"
NAME_RE = re.compile(r"^uc-[a-z0-9-]{1,55}$")

HOST_ARCH = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
LXD_ARCH = {"amd64": "x86_64", "arm64": "aarch64"}

# Serial-console markers for a UC20+ boot: install mode, reboot into run
# mode, then a console-conf or login prompt.
BOOT_MARKERS = {
    "install-mode": re.compile(r"snapd_recovery_mode=install|handlers_install\.go:\d+: make system runnable"),
    "run-mode": re.compile(r"snapd_recovery_mode=run"),
    "ready": re.compile(r"(Press enter to configure|Ubuntu Core \d+ on .*tty|\blogin: *$)", re.M),
}
FAILURE_MARKERS = {
    "kernel-panic": re.compile(r"Kernel panic"),
    "secure-boot-violation": re.compile(r"Security Violation|Access Denied", re.I),
    "no-boot-device": re.compile(r"No bootable (device|option)|BdsDxe: failed to load", re.I),
    "emergency-mode": re.compile(r"You are in emergency mode"),
    "seeding-failed": re.compile(r"cannot (seed|install)|error: cannot"),
}


class LxdError(RuntimeError):
    pass


def lxc(args, timeout=120, check=True, input_text=None):
    command = ["lxc", *args]
    try:
        # `lxc init/launch` read instance config from stdin when it is not a terminal; an
        # inherited, never-closed pipe makes them wait forever. Always give them an empty stdin.
        proc = subprocess.run(command, text=True, capture_output=True, timeout=timeout, input=input_text,
                              stdin=None if input_text is not None else subprocess.DEVNULL)
    except FileNotFoundError as exc:
        raise LxdError("lxc is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise LxdError(f"timed out after {timeout}s: {' '.join(command)}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise LxdError(f"{' '.join(command)} failed: {detail}")
    return proc


def new_name(kind, model_name):
    slug = re.sub(r"[^a-z0-9-]", "-", model_name.lower()).strip("-")[:30].strip("-") or "image"
    name = f"{PREFIX}{kind}-{slug}-{secrets.token_hex(3)}"
    if not NAME_RE.match(name):
        raise LxdError(f"generated an invalid instance name: {name}")
    return name


def preflight():
    if not shutil.which("lxc"):
        raise LxdError("LXD is not installed; run 'sudo snap install lxd && lxd init --minimal'")
    try:
        lxc(["info"], timeout=20)
    except LxdError as exc:
        raise LxdError("LXD is not initialized or not accessible; run 'lxd init --minimal' "
                       "and join the lxd group: " + str(exc)) from exc


def free_gib(path):
    target = Path(path)
    while not target.exists():
        target = target.parent
    usage = shutil.disk_usage(target)
    return usage.free / (1024 ** 3)


def pool_free_gib(pool="default"):
    """Free space in an LXD pool, or None when LXD does not report it."""
    proc = lxc(["storage", "info", pool], check=False, timeout=30)
    if proc.returncode != 0:
        return None
    total = used = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("space used:"):
            used = parse_size(line.split(":", 1)[1])
        elif line.startswith("total space:"):
            total = parse_size(line.split(":", 1)[1])
    if total is None or used is None:
        return None
    return (total - used) / (1024 ** 3)


def parse_size(text):
    match = re.match(r"\s*([\d.]+)\s*([KMGTP]?i?B)?", text.strip())
    if not match:
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "B").upper().replace("I", "")
    scale = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4, "PB": 1024 ** 5}
    return value * scale.get(unit, 1)


def check_space(out_dir, need_gib, pool="default"):
    """Return a dict describing free space; raise when either side is short."""
    host = free_gib(out_dir)
    pool_free = pool_free_gib(pool)
    result = {"out_dir_free_gib": round(host, 1), "pool": pool,
              "pool_free_gib": round(pool_free, 1) if pool_free is not None else None,
              "needed_gib": need_gib}
    short = []
    if host < need_gib:
        short.append(f"{out_dir} has {host:.1f} GiB free")
    if pool_free is not None and pool_free < need_gib:
        short.append(f"LXD pool '{pool}' has {pool_free:.1f} GiB free")
    if short:
        raise LxdError("not enough disk space (need about %d GiB): %s" % (need_gib, "; ".join(short)))
    return result


def owned(name):
    """True only for instances this skill created (prefix and label both present)."""
    if not NAME_RE.match(name):
        return False
    proc = lxc(["config", "get", name, LABEL_KEY], check=False, timeout=30)
    return proc.returncode == 0 and proc.stdout.strip() != ""


def list_owned():
    proc = lxc(["list", "--format", "json"], timeout=60)
    items = json.loads(proc.stdout or "[]")
    found = []
    for item in items:
        if item.get("name", "").startswith(PREFIX) and LABEL_KEY in (item.get("config") or {}):
            found.append({"name": item["name"], "role": item["config"][LABEL_KEY], "status": item.get("status")})
    return found


def list_owned_images():
    proc = lxc(["image", "list", "--format", "json"], timeout=60)
    found = []
    for item in json.loads(proc.stdout or "[]"):
        aliases = [alias.get("name", "") for alias in item.get("aliases") or []]
        props = item.get("properties") or {}
        if props.get("ubuntu-core-image") == "test" and any(a.startswith(PREFIX) for a in aliases):
            found.append({"fingerprint": item.get("fingerprint"), "aliases": aliases})
    return found


def delete_instance(name):
    if not owned(name):
        raise LxdError(f"refusing to delete {name}: not created by this skill")
    lxc(["delete", "--force", name], timeout=300)


def delete_image(fingerprint):
    for image in list_owned_images():
        if image["fingerprint"] == fingerprint:
            lxc(["image", "delete", fingerprint], timeout=120)
            return
    raise LxdError(f"refusing to delete image {fingerprint}: not created by this skill")


def cleanup_all(include_builder=False):
    removed = {"instances": [], "images": [], "errors": []}
    for item in list_owned():
        if item["role"] == "builder-persistent" and not include_builder:
            continue
        try:
            delete_instance(item["name"])
            removed["instances"].append(item["name"])
        except LxdError as exc:
            removed["errors"].append(str(exc))
    for image in list_owned_images():
        try:
            delete_image(image["fingerprint"])
            removed["images"].append(image["aliases"])
        except LxdError as exc:
            removed["errors"].append(str(exc))
    removed["remaining"] = {"instances": [i for i in list_owned()
                                          if include_builder or i["role"] != "builder-persistent"],
                            "images": list_owned_images()}
    return removed


# --- builder VM -------------------------------------------------------------

PERSISTENT_BUILDER = "uc-builder"
BUILDER_READY = "/root/.uc-builder-ready"


def launch_builder(name, cpus=4, memory="8GiB", disk="40GiB", image=BUILDER_IMAGE, role="builder"):
    lxc([
        "launch", image, name, "--vm",
        "-c", f"limits.cpu={cpus}",
        "-c", f"limits.memory={memory}",
        "-c", f"{LABEL_KEY}={role}",
        "-d", f"root,size={disk}",
    ], timeout=1200)  # a first launch or an image refresh downloads ~600 MB


def wait_for_agent(name, timeout=300):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if lxc(["exec", name, "--", "true"], check=False, timeout=30).returncode == 0:
            return
        time.sleep(5)
    raise LxdError(f"{name}: LXD agent did not come up within {timeout}s")


def vm_exec(name, script, timeout=600, log=None, check=True):
    proc = subprocess.run(
        ["lxc", "exec", name, "--", "bash", "-euo", "pipefail", "-c", script],
        text=True, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
    )
    if log is not None:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"$ {script}\n{proc.stdout}{proc.stderr}\n[exit {proc.returncode}]\n")
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-25:])
        raise LxdError(f"{name}: command failed (exit {proc.returncode}):\n{tail}")
    return proc


def push(name, local, remote):
    lxc(["file", "push", "-p", str(local), f"{name}{remote}"], timeout=1800)


def pull(name, remote, local):
    lxc(["file", "pull", f"{name}{remote}", str(local)], timeout=3600)


def prepare_builder(name, builders, log):
    vm_exec(name, "cloud-init status --wait >/dev/null || true; snap wait system seed.loaded", timeout=900, log=log)
    vm_exec(name, "apt-get -qq update && DEBIAN_FRONTEND=noninteractive apt-get -qq install -y squashfs-tools qemu-utils zstd >/dev/null",
            timeout=900, log=log)
    tools = {}
    for snap in ["ubuntu-image", "imagecraft"]:
        proc = vm_exec(name, f"snap install {snap} --classic", timeout=900, log=log, check=snap in builders)
        if proc.returncode == 0:
            version = vm_exec(name, f"{snap} --version 2>&1 | head -1", log=log, check=False).stdout.strip()
            tools[snap] = version
        else:
            tools[snap] = None
    return tools


def ensure_builder(builders, log, cpus=4, memory="8GiB", disk="30GiB", fresh=False):
    """Start the reusable builder VM, creating and provisioning it only the first time.

    The first build pays ~5 minutes for launch, apt and snap installs; later builds
    start the stopped VM in ~20 seconds. Returns (name, tools, created_now).
    """
    name = PERSISTENT_BUILDER
    exists = lxc(["info", name], check=False, timeout=60).returncode == 0
    if exists and not owned(name):
        raise LxdError(f"an instance named {name} exists but was not created by this skill")
    if exists and fresh:
        lxc(["delete", "--force", name], timeout=300)
        exists = False
    if not exists:
        launch_builder(name, cpus=cpus, memory=memory, disk=disk, role="builder-persistent")
    elif "RUNNING" not in lxc(["list", f"^{name}$", "-f", "csv", "-c", "s"], timeout=60).stdout:
        lxc(["start", name], timeout=300)
    wait_for_agent(name)
    marker = vm_exec(name, f"cat {BUILDER_READY} 2>/dev/null || true", log=log, check=False).stdout.strip()
    tools = json.loads(marker) if marker.startswith("{") else None
    if tools is None or any(not tools.get(b) for b in builders):
        tools = prepare_builder(name, builders, log)
        vm_exec(name, f"echo {shlex.quote(json.dumps(tools))} > {BUILDER_READY}", log=log)
    vm_exec(name, "rm -rf /root/build && mkdir -p /root/build/snaps /root/build/out", log=log)
    return name, tools, not exists


def stop_builder(name):
    if owned(name):
        lxc(["stop", name], check=False, timeout=300)


# --- boot test VM -----------------------------------------------------------

def import_test_image(image_path, alias, architecture, workdir):
    """Convert a raw UC image to qcow2 and import it as an LXD VM image."""
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    qcow = work / "disk.qcow2"
    subprocess.run(["qemu-img", "convert", "-O", "qcow2", str(image_path), str(qcow)],
                   check=True, capture_output=True, timeout=3600)
    metadata = {
        "architecture": LXD_ARCH.get(architecture, architecture),
        "creation_date": int(time.time()),
        "properties": {
            "description": f"Ubuntu Core boot test {alias}",
            "os": "ubuntu-core",
            "ubuntu-core-image": "test",
        },
    }
    meta_dir = work / "meta"
    meta_dir.mkdir(exist_ok=True)
    (meta_dir / "metadata.yaml").write_text(json.dumps(metadata), encoding="utf-8")
    meta_tar = work / "metadata.tar.gz"
    with tarfile.open(meta_tar, "w:gz") as tar:
        tar.add(meta_dir / "metadata.yaml", arcname="metadata.yaml")
    proc = lxc(["image", "import", str(meta_tar), str(qcow), "--alias", alias], timeout=1800)
    qcow.unlink(missing_ok=True)
    match = re.search(r"fingerprint:\s*([0-9a-f]{64})", proc.stdout + proc.stderr)
    if match:
        return match.group(1)
    info = lxc(["image", "info", alias], timeout=60).stdout
    match = re.search(r"Fingerprint:\s*([0-9a-f]{64})", info)
    if not match:
        raise LxdError("imported test image but could not read its fingerprint")
    return match.group(1)


def secureboot_config(secureboot):
    """LXD 6.x uses boot.mode; older releases use security.secureboot."""
    proc = lxc(["query", "/1.0/metadata/configuration"], check=False, timeout=30)
    if proc.returncode == 0 and '"boot.mode"' in proc.stdout:
        return f"boot.mode={'uefi-secureboot' if secureboot else 'uefi-nosecureboot'}"
    return f"security.secureboot={'true' if secureboot else 'false'}"


def launch_test_vm(name, alias, memory="2GiB", disk="6GiB", secureboot=True, tpm=False):
    args = [
        "init", alias, name, "--vm",
        "-c", "limits.cpu=2",
        "-c", f"limits.memory={memory}",
        "-c", secureboot_config(secureboot),
        "-c", f"{LABEL_KEY}=test",
        "-d", f"root,size={disk}",
    ]
    lxc(args, timeout=600)
    if tpm:
        lxc(["config", "device", "add", name, "vtpm", "tpm"], timeout=60)
    lxc(["start", name], timeout=300)


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Z0-9]")


def clean_console(raw):
    text = ANSI_RE.sub("", raw.replace("\r", ""))
    return "\n".join(line for line in text.splitlines() if not line.startswith(("Script started", "Script done")))


class ConsoleStream:
    """Stream a VM's serial console to files for the whole boot, with no gaps.

    `lxc console --show-log` is container-only on current LXD and `lxc console`
    needs a TTY, so it runs under `script`. Polling in short attaches misses lines
    printed between attaches (the console buffer is not always reset by a guest
    reboot), so one attach is kept open and restarted if it drops at a reboot.
    """

    def __init__(self, name, directory):
        if not NAME_RE.match(name):
            raise LxdError(f"refusing to attach to {name}: not created by this skill")
        self.name = name
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.parts = []
        self.proc = None

    def _start(self):
        path = self.dir / f"console-{len(self.parts)}.log"
        self.parts.append(path)
        self.proc = subprocess.Popen(
            ["script", "-qfc", f"lxc console {self.name} --type=console", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def read(self, _name=None):
        if self.proc is None or self.proc.poll() is not None:
            self._start()
        raw = "".join(p.read_text(encoding="utf-8", errors="replace") for p in self.parts if p.exists())
        return clean_console(raw)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        for part in self.parts:
            part.unlink(missing_ok=True)


def scan_markers(text):
    seen = {key: bool(pattern.search(text)) for key, pattern in BOOT_MARKERS.items()}
    failures = [key for key, pattern in FAILURE_MARKERS.items() if pattern.search(text)]
    return seen, failures


class ConsoleCollector:
    """Accumulates console output across VM resets, which can clear LXD's buffer."""

    def __init__(self):
        self.segments = []
        self.current = ""

    def update(self, text):
        if not text:
            return
        if self.current and not text.startswith(self.current[: min(len(self.current), 200)]):
            self.segments.append(self.current)
        self.current = text

    @property
    def text(self):
        return "\n".join(self.segments + [self.current])


def last_boot(text):
    """Console text from the most recent kernel start."""
    index = text.rfind("Command line:")
    return text[index:] if index >= 0 else text


def wait_for_boot(name, timeout=900, poll=5, serial_log=None, clock=time.time, sleep=time.sleep, read=None, quiet=None):
    """Watch the console until a run-mode prompt, a failure marker, the timeout, or, once
    install mode was seen, `quiet` seconds without new output (some kernels stop writing
    to the serial console early; the caller then checks the disk)."""
    stream = None
    if read is None:
        stream = ConsoleStream(name, Path(tempfile.mkdtemp(prefix="uc-console-")))
        read = stream.read
    collector = ConsoleCollector()
    seen = {key: False for key in BOOT_MARKERS}
    failures = []
    deadline = clock() + timeout
    went_quiet = False
    last_size, last_change = -1, clock()
    try:
        while clock() < deadline:
            collector.update(read(name))
            size = len(collector.text)
            if size != last_size:
                last_size, last_change = size, clock()
            current, failures = scan_markers(collector.text)
            # "ready" counts only in a run-mode boot: UC26 console-conf already prints
            # "Press enter to configure." during install mode, before the reboot.
            boot = last_boot(collector.text)
            current["ready"] = bool(BOOT_MARKERS["run-mode"].search(boot) and BOOT_MARKERS["ready"].search(boot))
            seen = {key: seen[key] or current[key] for key in seen}
            if serial_log:
                Path(serial_log).write_text(collector.text, encoding="utf-8", errors="replace")
            if seen["ready"] or failures:
                break
            if quiet and seen["install-mode"] and clock() - last_change >= quiet:
                went_quiet = True
                break
            sleep(poll)
    finally:
        if stream:
            stream.close()
            shutil.rmtree(stream.dir, ignore_errors=True)
    tail = "\n".join(collector.text.strip().splitlines()[-30:])
    return {"markers": seen, "failures": failures, "ready": seen["ready"] and not failures,
            "quiet": went_quiet, "tail": tail}


def sparse_tar_pull(name, remote_file, local_dir, log=None):
    """Pull a large sparse file from a VM without inflating it on the host."""
    remote = Path(remote_file)
    archive = f"/root/{remote.name}.tar"
    vm_exec(name, f"tar -C {remote.parent} -cSf {archive} {remote.name}", timeout=3600, log=log)
    local_dir = Path(local_dir)
    with tempfile.TemporaryDirectory(dir=local_dir) as tmp:
        local_tar = Path(tmp) / "image.tar"
        pull(name, archive, local_tar)
        subprocess.run(["tar", "-C", str(local_dir), "-xSf", str(local_tar)], check=True, timeout=3600)
    vm_exec(name, f"rm -f {archive}", log=log, check=False)
    return local_dir / remote.name


def host_can_boot(architecture):
    return architecture == HOST_ARCH and os.path.exists("/dev/kvm")


# --- after-boot inspection without a shell ---------------------------------

def export_disk(name, workdir, timeout=3600):
    """Stop a test VM, export it, and unpack its root disk sparse. Returns the disk path.

    Ubuntu Core has no LXD agent, so `lxc exec` cannot reach it, and the pipeline does
    not log in to the device; the booted system is read from its disk instead.
    """
    if not owned(name):
        raise LxdError(f"refusing to export {name}: not created by this skill")
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    lxc(["stop", "--force", name], timeout=300)
    archive = work / "export.tar.zst"
    lxc(["export", name, str(archive), "--instance-only", "--compression", "zstd"], timeout=timeout)
    listing = subprocess.run(["tar", "--zstd", "-tf", str(archive)], text=True, capture_output=True, timeout=timeout)
    members = [m for m in listing.stdout.splitlines() if m.endswith(".img")]
    if not members:
        archive.unlink(missing_ok=True)
        raise LxdError("exported instance has no disk image")
    disk = work / "disk.img"
    with open(disk, "wb") as out:
        tar = subprocess.Popen(["tar", "--zstd", "-xOf", str(archive), members[0]], stdout=subprocess.PIPE)
        dd = subprocess.run(["dd", "bs=1M", "conv=sparse", "status=none", f"of={disk}"], stdin=tar.stdout)
        tar.stdout.close()
        tar.wait(timeout=timeout)
    archive.unlink(missing_ok=True)
    if tar.returncode != 0 or dd.returncode != 0:
        raise LxdError("could not unpack the exported disk")
    return disk


def extract_partition(disk, label, target):
    """Copy the GPT partition named `label` out of `disk` (sparse). Returns target or None."""
    proc = subprocess.run(["sfdisk", "-d", str(disk)], text=True, capture_output=True, timeout=60)
    for line in proc.stdout.splitlines():
        match = re.search(r"start=\s*(\d+),\s*size=\s*(\d+),.*name=\"([^\"]+)\"", line)
        if match and match.group(3) == label:
            start, size = int(match.group(1)), int(match.group(2))
            subprocess.run(["dd", f"if={disk}", f"of={target}", "bs=1M", f"skip={start * 512}", f"count={size * 512}",
                            "iflag=skip_bytes,count_bytes", "conv=sparse", "status=none"],
                           check=True, timeout=1800)
            return Path(target)
    return None


def debugfs_cat(partition, path):
    proc = subprocess.run(["debugfs", "-R", f"cat {path}", str(partition)], text=True, capture_output=True, timeout=120)
    return proc.stdout if proc.returncode == 0 else ""


def debugfs_ls(partition, path):
    proc = subprocess.run(["debugfs", "-R", f"ls -p {path}", str(partition)], text=True, capture_output=True, timeout=120)
    names = []
    for line in proc.stdout.splitlines():
        parts = line.split("/")
        if len(parts) >= 6 and parts[5] not in {"", ".", ".."}:
            names.append(parts[5])
    return names
