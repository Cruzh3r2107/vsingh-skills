"""Imagecraft/ubuntu-image project generation and build helpers."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

import uc_model


class ImageError(ValueError):
    pass


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_checked(command, cwd=None, timeout=60):
    try:
        result = subprocess.run(command, cwd=cwd, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImageError(str(exc)) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ImageError(detail or f"{' '.join(command)} failed")
    return result


def extract_gadget_yaml(snap_path):
    try:
        result = run_checked(["unsquashfs", "-cat", str(snap_path), "meta/gadget.yaml"])
    except ImageError as exc:
        raise ImageError(f"cannot read gadget snap {snap_path}: {exc}") from exc
    return result.stdout


def parse_gadget(text):
    try:
        gadget = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ImageError(f"gadget.yaml is not valid YAML: {exc}") from exc
    if not isinstance(gadget, dict) or not isinstance(gadget.get("volumes"), dict):
        raise ImageError("gadget.yaml has no volumes map")
    volumes = {}
    for name, volume in gadget["volumes"].items():
        if not isinstance(volume, dict):
            continue
        structure = []
        for item in volume.get("structure", []):
            if not isinstance(item, dict):
                continue
            entry = {key: item[key] for key in ("name", "role", "type", "filesystem", "size", "offset") if key in item}
            structure.append(entry)
        volumes[name] = {"schema": volume.get("schema", "gpt"), "structure": structure}
    if not volumes:
        raise ImageError("gadget.yaml contains no usable volumes")
    return volumes


def find_partition(volumes, role):
    for volume_name, volume in volumes.items():
        for entry in volume["structure"]:
            if entry.get("role") == role:
                return volume_name, entry
    return None, None


def gadget_layout(volumes):
    data_volume, data = find_partition(volumes, "system-data")
    seed_volume, seed = find_partition(volumes, "system-seed")
    if not data or not seed:
        raise ImageError("gadget volumes must define system-data and system-seed partitions")
    return {"data": (data_volume, data), "seed": (seed_volume, seed)}


def merge_dict(base, incoming):
    result = copy.deepcopy(base)
    for key, value in incoming.items():
        if key not in result:
            result[key] = copy.deepcopy(value)
        elif isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = merge_dict(result[key], value)
        elif isinstance(result[key], list) and isinstance(value, list):
            existing = {json.dumps(item, sort_keys=True) for item in result[key]}
            for item in value:
                marker = json.dumps(item, sort_keys=True)
                if marker not in existing:
                    result[key].append(copy.deepcopy(item))
                    existing.add(marker)
    return result


def seed_snap_entry(value):
    """imagecraft's uc-prepare-snaps takes strings: a name, 'name@channel', or a local .snap path."""
    if value.endswith(".snap") or value.startswith(("/", "./", "../")):
        return str(value)
    name, _, channel = value.partition("@")
    return f"{name}@{channel}" if channel else name


def scaffold(name, version, model_path, gadget_yaml, platforms, seed_snaps=None, revisions=None,
             preseed=False, preseed_key=None, channel=None, summary=None, description=None,
             volume_name=None, existing=None):
    model = uc_model.load_model(model_path)
    model_name = model.get("model")
    grade = model.get("grade")
    if channel and grade != "dangerous":
        raise ImageError("channel overrides require a dangerous model")
    volumes = parse_gadget(gadget_yaml)
    layout = gadget_layout(volumes)
    selected_volume = volume_name or layout["data"][0]
    if selected_volume not in volumes:
        raise ImageError(f"volume {selected_volume} is not in gadget.yaml")
    if seed_snaps is None:
        seed_snaps = []
    part = {
        "plugin": "uc-prepare",
        "uc-prepare-model-assert": "model.assertion",
    }
    if seed_snaps:
        part["uc-prepare-snaps"] = [seed_snap_entry(value) for value in seed_snaps]
    if revisions:
        part["uc-prepare-revisions"] = "revisions.json" if isinstance(revisions, dict) else str(revisions)
    if channel:
        part["uc-prepare-channel"] = channel
    if preseed:
        if not preseed_key:
            raise ImageError("preseeding requires a broker-provisioned preseed key alias")
        part["uc-prepare-preseed"] = True
        part["uc-prepare-preseed-sign-key"] = preseed_key
    volume = copy.deepcopy(volumes[selected_volume])
    seed_volume, seed_partition = layout["seed"]
    data_volume, data_partition = layout["data"]
    # uc-prepare fills only the seed; snapd creates boot, save and data at install time.
    seed_ref = f"(volume/{seed_volume}/{seed_partition['name']})"
    part["source"] = "."
    part["organize"] = {"system-seed": seed_ref}
    filesystems = [{"mount": "/", "device": seed_ref}]
    generated = {
        "name": name,
        "version": str(version),
        "summary": summary or f"Ubuntu Core image for {model_name or name}",
        "description": description or "Ubuntu Core image generated from a signed model assertion.",
        "base": "bare",
        "build-base": "ubuntu@24.04",
        "platforms": {
            architecture: {
                "build-on": ["amd64", "arm64"],
                "build-for": [architecture],
            }
            for architecture in platforms
        },
        "volumes": {selected_volume: volume},
        "filesystems": {"default": filesystems},
        "parts": {"uc-prepare": part},
    }
    return merge_dict(existing or {}, generated)


def write_model_assertion(target_dir, model_path):
    target = Path(target_dir) / "model.assertion"
    source = Path(model_path)
    if target.exists():
        if sha256_file(target) != sha256_file(source):
            raise ImageError("project already contains a different model.assertion")
        return target
    shutil.copyfile(source, target)
    return target


def ubuntu_image_command(model_path, output_dir=None, snaps=None, assertions=None, image_size=None,
                         allow_snapd_kernel_mismatch=False, channel=None, offline=False):
    command = ["ubuntu-image", "snap", str(model_path)]
    for snap in snaps or []:
        command.extend(["--snap", str(snap)])
    for assertion in assertions or []:
        command.extend(["--assertion", str(assertion)])
    if output_dir:
        command.extend(["-O", str(output_dir)])
    if image_size:
        command.extend(["--image-size", str(image_size)])
    if channel:
        command.extend(["--channel", str(channel)])
    if allow_snapd_kernel_mismatch:
        command.append("--allow-snapd-kernel-mismatch")
    return command


def local_snap_metadata(path):
    try:
        result = run_checked(["unsquashfs", "-cat", str(path), "meta/snap.yaml"])
    except ImageError as exc:
        raise ImageError(f"cannot inspect local snap {path}: {exc}") from exc
    try:
        snap = yaml.safe_load(result.stdout)
    except yaml.YAMLError as exc:
        raise ImageError(f"local snap metadata is invalid: {exc}") from exc
    if not isinstance(snap, dict):
        raise ImageError("local snap metadata is not an object")
    return {"name": snap.get("name"), "type": snap.get("type", "app"), "architecture": snap.get("architectures", [])}


def check_local_snaps(model, paths):
    grade = model.get("grade")
    if grade not in {"dangerous"} and paths:
        raise ImageError(f"local snaps require a dangerous model, not {grade or 'unknown'}")
    model_arch = model.get("architecture")
    results = []
    for path in paths:
        metadata = local_snap_metadata(path)
        if model_arch and metadata["architecture"] and model_arch not in metadata["architecture"]:
            raise ImageError(f"local snap {path} does not support architecture {model_arch}")
        results.append({"path": str(path), **metadata})
    return results


def tool_version(command):
    try:
        result = subprocess.run(command, text=True, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (result.stdout or result.stderr).strip().splitlines()[0] if (result.stdout or result.stderr).strip() else None


def build_record(model_path, command, image_path, snap_manifest=None, extra=None):
    record = {
        "model": str(model_path),
        "model_sha256": sha256_file(model_path),
        "command": list(command),
        "image": str(image_path),
        "image_sha256": sha256_file(image_path) if Path(image_path).is_file() else None,
        "snaps": snap_manifest or [],
        "tools": {
            "imagecraft": tool_version(["imagecraft", "--version"]),
            "ubuntu-image": tool_version(["ubuntu-image", "--version"]),
        },
    }
    if extra:
        record.update(extra)
    return record


def check_offline_inputs(model, local_snaps, assertions):
    missing = []
    for path in local_snaps:
        if not Path(path).is_file():
            missing.append(str(path))
    for path in assertions:
        if not Path(path).is_file():
            missing.append(str(path))
    for snap in model.get("snaps", []):
        if snap.get("source") and not Path(snap["source"]).is_file():
            missing.append(str(snap["source"]))
    return missing


def input_digest(model_path, project_dir=None, local_snaps=None, assertions=None):
    parts = [sha256_file(model_path)]
    if project_dir:
        yaml_path = Path(project_dir) / "imagecraft.yaml"
        if yaml_path.is_file():
            parts.append(sha256_file(yaml_path))
    for path in list(local_snaps or []) + list(assertions or []):
        if Path(path).is_file():
            parts.append(sha256_file(path))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def write_build_state(path, data):
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_build_state(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


SEED_OVERHEAD = 64 * 1024 ** 2   # boot assets (shim, grub), recovery-system dir, assertions
SEED_HEADROOM = 0.10             # filesystem slack and slightly larger revisions at build time


def seed_check(snap_sizes, gadget_yaml):
    """Compare the snaps to be seeded with the gadget's ubuntu-seed partition.

    snap_sizes: {name: bytes or None}. Returns a dict with need/have in MiB, ok,
    unknown snap names, and the volume/partition to resize when it does not fit.
    """
    volumes = parse_gadget(gadget_yaml)
    volume, seed = find_partition(volumes, "system-seed")
    if not seed or "size" not in seed:
        raise ImageError("gadget has no sized system-seed partition")
    have = uc_model.parse_size(seed["size"])
    known = sum(size for size in snap_sizes.values() if size)
    need = int(known * (1 + SEED_HEADROOM)) + SEED_OVERHEAD
    mib = 1024 ** 2
    suggestion = None
    if need > have:
        # round up to the next 512 MiB so a couple of extra snaps still fit
        suggestion = -(-need // (512 * mib)) * 512
    return {
        "volume": volume,
        "partition": seed.get("name"),
        "have_mib": have // mib,
        "need_mib": need // mib,
        "snaps_mib": known // mib,
        "ok": need <= have,
        "unknown": sorted(name for name, size in snap_sizes.items() if not size),
        "suggested_mib": suggestion,
    }
