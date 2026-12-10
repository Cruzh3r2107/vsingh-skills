import json
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

SERIES = "16"
GRADES = {"dangerous", "signed", "secured"}
ARCHITECTURES = {"amd64", "arm64", "armhf", "riscv64", "i386", "ppc64el", "s390x"}
SNAP_TYPES = {"gadget", "kernel", "base", "snapd", "app"}
REQUIRED_SNAP_TYPES = {"gadget", "kernel", "base", "snapd"}
PRESENCE = {"required", "optional"}
MODES = {"run", "ephemeral"}
VALIDATION_MODES = {"enforce", "monitor"}
STORAGE_SAFETY = {"encrypted", "prefer-encrypted", "unencrypted"}
IDENTITY_FIELDS = {"authority-id", "brand-id", "sign-key-sha3-384", "store"}
HEADER_ORDER = [
    "type",
    "series",
    "profile",
    "model",
    "architecture",
    "base",
    "grade",
    "system-user-authority",
    "validation-sets",
    "storage-safety",
    "serial-authority",
    "timestamp",
]
MODEL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SNAP_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SNAP_ID_RE = re.compile(r"^[A-Za-z0-9]{32}$")
PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
BASE_RE = re.compile(r"^core(?:[0-9]+)?$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


def load_yaml_block(text):
    if yaml is None:
        raise ValueError("PyYAML is required to parse assertion block values")
    return yaml.safe_load(text)


def parse_scalar(value):
    value = value.strip()
    if value == "*":
        return "*"
    if value.startswith(("[", "{", '"', "'")):
        try:
            return load_yaml_block(value)
        except Exception:
            return value
    if value in {"true", "false"}:
        return value == "true"
    if value.isdigit():
        return int(value)
    return value


def parse_assertion_headers(text):
    headers = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            break
        if line[0].isspace() or line.startswith("-"):
            index += 1
            continue
        if ":" not in line:
            index += 1
            continue
        key, raw_value = line.split(":", 1)
        key = key.strip()
        raw_value = raw_value.strip()
        if raw_value:
            headers[key] = parse_scalar(raw_value)
            index += 1
            continue
        block = [f"{key}:"]
        index += 1
        while index < len(lines) and (not lines[index].strip() or lines[index][0].isspace() or lines[index].startswith("-")):
            block.append(lines[index])
            index += 1
        block_text = "\n".join(block).rstrip()
        headers[key] = load_yaml_block(block_text).get(key)
    return headers


def load_model(path):
    text = Path(path).read_text()
    stripped = text.lstrip()
    if stripped.startswith("{"):
        value = json.loads(text)
    else:
        value = parse_assertion_headers(text)
    if not isinstance(value, dict):
        raise ValueError(f"{path} does not contain a model object")
    return value


SNAP_ORDER = ["name", "type", "id", "default-channel", "presence", "modes", "components"]


def ordered_snap(snap):
    if not isinstance(snap, dict):
        return snap
    result = {}
    for key in SNAP_ORDER:
        if key in snap:
            result[key] = snap[key]
    for key in sorted(snap):
        if key not in result:
            result[key] = snap[key]
    return result


def ordered_model(model):
    result = {}
    for key in HEADER_ORDER:
        if key in model:
            result[key] = model[key]
    for key in sorted(model):
        if key not in result and key != "snaps":
            result[key] = model[key]
    if "snaps" in model:
        result["snaps"] = [ordered_snap(snap) for snap in model["snaps"]]
    return result


def normalize_request(reference=None, overrides=None, profile=None, timestamp=None):
    source = dict(reference or {})
    for field in IDENTITY_FIELDS:
        source.pop(field, None)
    source.pop("timestamp", None)
    source.pop("sign-key-sha3-384", None)
    if overrides:
        for key, value in overrides.items():
            if key in IDENTITY_FIELDS:
                raise ValueError(f"{key} is resolved by the broker profile; use --profile instead")
            source[key] = value
    source.setdefault("type", "model")
    source.setdefault("series", SERIES)
    if profile:
        source["profile"] = profile
    if timestamp:
        source["timestamp"] = timestamp
    return ordered_model(source)


def render_json(model):
    return json.dumps(model, indent=2, sort_keys=False) + "\n"


def validate_timestamp(value):
    if not isinstance(value, str) or not TIMESTAMP_RE.match(value):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() == timezone.utc.utcoffset(parsed)


def validate_model(model, require_identity=False, allow_delegated=False):
    errors = []
    warnings = []

    def error(message):
        errors.append(message)

    def warn(message):
        warnings.append(message)

    if not isinstance(model, dict):
        return {"ok": False, "errors": ["model is not an object"], "warnings": []}

    if model.get("type") != "model":
        error("type must be 'model'")
    if str(model.get("series")) != SERIES:
        error("series must be '16'")

    profile = model.get("profile")
    brand = model.get("brand-id")
    authority = model.get("authority-id")
    if profile is not None:
        if not isinstance(profile, str) or not PROFILE_RE.match(profile):
            error("profile must be a lowercase alias such as 'prod-pi'")
    elif require_identity and not brand:
        error("a broker profile or brand-id is required before signing")
    if brand is not None and (not isinstance(brand, str) or not brand.strip()):
        error("brand-id must be a non-empty string")
    if authority is not None and (not isinstance(authority, str) or not authority.strip()):
        error("authority-id must be a non-empty string")
    if brand and authority and brand != authority and not allow_delegated:
        error("authority-id and brand-id must match for a self-signed model")

    name = model.get("model")
    if not isinstance(name, str) or not MODEL_NAME_RE.match(name) or len(name) > 40:
        error("model must be 1-40 lowercase letters, digits, and single hyphens")

    architecture = model.get("architecture")
    if architecture not in ARCHITECTURES:
        error(f"architecture must be one of {', '.join(sorted(ARCHITECTURES))}")

    base = model.get("base")
    if not isinstance(base, str) or not BASE_RE.match(base):
        error("base must be a base snap name such as core24")

    grade = model.get("grade")
    if grade not in GRADES:
        error("grade must be dangerous, signed, or secured")

    timestamp = model.get("timestamp")
    if timestamp is not None and not validate_timestamp(timestamp):
        error("timestamp must be RFC 3339 in UTC")

    storage_safety = model.get("storage-safety")
    if storage_safety is not None and storage_safety not in STORAGE_SAFETY:
        error("storage-safety must be encrypted, prefer-encrypted, or unencrypted")
    if grade == "secured":
        if storage_safety == "unencrypted":
            error("secured models cannot use unencrypted storage")
        elif storage_safety is None:
            warn("secured models normally set storage-safety to encrypted or prefer-encrypted")

    validation_sets = model.get("validation-sets")
    if validation_sets is not None:
        if not isinstance(validation_sets, list):
            error("validation-sets must be a list")
        else:
            for item in validation_sets:
                if not isinstance(item, dict):
                    error("each validation set must be an object")
                    continue
                if not isinstance(item.get("name"), str) or not item.get("name"):
                    error("each validation set needs a name")
                if item.get("mode") not in VALIDATION_MODES:
                    error("validation set mode must be enforce or monitor")
                if "sequence" in item and (not isinstance(item["sequence"], int) or item["sequence"] < 0):
                    error("validation set sequence must be a non-negative integer")

    user_authority = model.get("system-user-authority")
    if user_authority is not None:
        if user_authority != "*" and not (
            isinstance(user_authority, list) and all(isinstance(item, str) and item for item in user_authority)
        ):
            error("system-user-authority must be '*' or a list of account IDs")

    serial_authority = model.get("serial-authority")
    if serial_authority is not None and not (
        isinstance(serial_authority, list) and all(isinstance(item, str) and item for item in serial_authority)
    ):
        error("serial-authority must be a list of account IDs")

    snaps = model.get("snaps")
    if not isinstance(snaps, list) or not snaps:
        error("snaps must be a non-empty list")
        return {"ok": not errors, "errors": errors, "warnings": warnings}

    names = set()
    type_counts = {}
    base_snap_names = []
    has_console_conf = False
    for index, snap in enumerate(snaps):
        label = f"snaps[{index}]"
        if not isinstance(snap, dict):
            error(f"{label} must be an object")
            continue
        snap_name = snap.get("name")
        if not isinstance(snap_name, str) or not SNAP_NAME_RE.match(snap_name):
            error(f"{label}.name must be lowercase letters, digits, and single hyphens")
        elif snap_name in names:
            error(f"duplicate snap name {snap_name}")
        else:
            names.add(snap_name)
        snap_type = snap.get("type")
        if snap_type not in SNAP_TYPES:
            error(f"{label}.type must be one of {', '.join(sorted(SNAP_TYPES))}")
        else:
            type_counts[snap_type] = type_counts.get(snap_type, 0) + 1
            if snap_type == "base":
                base_snap_names.append(snap_name)
        snap_id = snap.get("id")
        if snap_id is not None and (not isinstance(snap_id, str) or not SNAP_ID_RE.match(snap_id)):
            error(f"{label}.id must be a 32-character alphanumeric snap ID")
        if snap_id is None and grade in {"signed", "secured"}:
            error(f"{label}.id is required for a {grade} model")
        if snap_id is None and grade == "dangerous":
            warn(f"{label} has no snap ID and will be treated as local or unasserted")
        channel = snap.get("default-channel")
        if channel is not None and (not isinstance(channel, str) or not channel.strip()):
            error(f"{label}.default-channel must be a non-empty string")
        if snap_type == "base" and snap_name == base and isinstance(channel, str):
            track = channel.split("/", 1)[0]
            base_match = re.match(r"^core([0-9]+)$", str(base or ""))
            if track.isdigit() and base_match and track != base_match.group(1):
                error(f"{label}.default-channel track {track} does not match model base {base}")
        presence = snap.get("presence")
        if presence is not None and presence not in PRESENCE:
            error(f"{label}.presence must be required or optional")
        modes = snap.get("modes")
        if modes is not None and (
            not isinstance(modes, list) or any(mode not in MODES for mode in modes)
        ):
            error(f"{label}.modes must contain only run or ephemeral")
        components = snap.get("components")
        if components is not None:
            if not isinstance(components, list):
                error(f"{label}.components must be a list")
            else:
                for component in components:
                    if not isinstance(component, dict) or not isinstance(component.get("name"), str):
                        error(f"{label}.components entries need a name")
                        continue
                    if component.get("presence") not in (None, *PRESENCE):
                        error(f"{label}.components presence must be required or optional")
                    component_modes = component.get("modes")
                    if component_modes is not None and (
                        not isinstance(component_modes, list)
                        or any(mode not in MODES for mode in component_modes)
                    ):
                        error(f"{label}.components modes must contain only run or ephemeral")
        if snap_name == "console-conf":
            has_console_conf = True

    for required in sorted(REQUIRED_SNAP_TYPES):
        count = type_counts.get(required, 0)
        if required == "base":
            # Extra bases (e.g. core22 for an app) are allowed; the model base must be one of them.
            if count < 1:
                error("model must contain at least one base snap")
        elif count != 1:
            error(f"model must contain exactly one {required} snap")
    if base_snap_names and base and base not in base_snap_names:
        error("the base snap name must match the model base header")
    if base in {"core24", "core26"} and not has_console_conf:
        warn("console-conf is absent; the device may have no interactive onboarding path")

    return {"ok": not errors, "errors": errors, "warnings": warnings}


def channel_matches(requested, entry_channel):
    if requested is None:
        return False
    name = entry_channel.get("name")
    track = entry_channel.get("track", "latest")
    risk = entry_channel.get("risk")
    candidates = {name, f"{track}/{risk}", f"{track}/{name}", risk}
    if "/" not in str(requested):
        candidates.add(f"latest/{requested}")
    return requested in candidates


def metadata_lookup(name, channel, architecture, metadata_file):
    data = json.loads(Path(metadata_file).read_text())
    if isinstance(data, dict) and name in data:
        record = data[name]
        channels = record.get("channels", [])
        snap_id = record.get("snap-id") or record.get("id")
        snap_type = record.get("type")
        base = record.get("base")
    else:
        record = data
        channels = record.get("channel-map", [])
        snap_id = record.get("snap-id")
        snap_type = None
        base = None
    matches = []
    for entry in channels:
        entry_channel = entry.get("channel", {})
        if architecture and entry_channel.get("architecture") != architecture:
            continue
        if channel and not channel_matches(channel, entry_channel):
            continue
        matches.append(entry)
    if not matches:
        raise ValueError(f"no metadata for {name} on {channel or 'default'} {architecture or 'any architecture'}")
    if channel:
        entry = matches[0]
    else:
        stable = [
            entry
            for entry in matches
            if entry.get("channel", {}).get("risk") == "stable"
            and entry.get("channel", {}).get("track", "latest") == "latest"
        ]
        entry = stable[0] if stable else matches[0]
    entry_channel = entry.get("channel", {})
    download = entry.get("download", {})
    return {
        "name": name,
        "snap-id": snap_id,
        "type": snap_type or entry.get("type"),
        "base": base or entry.get("base"),
        "channel": channel or entry_channel.get("name"),
        "architecture": entry_channel.get("architecture"),
        "revision": entry.get("revision"),
        "version": entry.get("version"),
        "size": download.get("size"),
    }


def store_lookup(name, channel=None, architecture=None, timeout=15):
    url = f"https://api.snapcraft.io/v2/snaps/info/{name}?fields=base,type,revision,version,download"
    request = urllib.request.Request(
        url,
        headers={
            "Snap-Device-Series": SERIES,
            "User-Agent": "ubuntu-core-image-skill",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ValueError(f"store lookup failed for {name}: {exc}") from exc
    snap_id = data.get("snap-id") or data.get("snap", {}).get("snap-id")
    default_track = data.get("default-track") or "latest"
    entries = data.get("channel-map", [])
    for entry in entries:
        entry_channel = entry.get("channel", {})
        if architecture and entry_channel.get("architecture") != architecture:
            continue
        if channel:
            if not channel_matches(channel, entry_channel):
                continue
        elif entry_channel.get("track", "latest") != default_track or entry_channel.get("risk") != "stable":
            continue
        download = entry.get("download", {})
        return {
            "name": name,
            "snap-id": snap_id,
            "type": entry.get("type"),
            "base": entry.get("base"),
            "channel": channel or f"{default_track}/stable",
            "architecture": entry_channel.get("architecture"),
            "revision": entry.get("revision"),
            "version": entry.get("version"),
            "size": download.get("size"),
        }
    raise ValueError(f"no revision for {name} on {channel or 'default'} {architecture or 'any architecture'}")


def lookup_snap(name, channel=None, architecture=None, metadata_file=None):
    if metadata_file:
        return metadata_lookup(name, channel, architecture, metadata_file)
    return store_lookup(name, channel, architecture)


def resolve_snap(name, channel=None, architecture=None, metadata_file=None, fallback_id=None):
    try:
        result = lookup_snap(name, channel, architecture, metadata_file)
        result["resolved"] = True
        return result
    except ValueError as exc:
        if not fallback_id:
            raise
        return {
            "name": name,
            "snap-id": fallback_id,
            "channel": channel,
            "architecture": architecture,
            "revision": None,
            "resolved": False,
            "warning": f"using the supplied snap ID after lookup failed: {exc}",
        }


def parse_size(value):
    if isinstance(value, int):
        return value
    text = str(value).strip().upper()
    match = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?)I?B?$", text)
    if not match:
        raise ValueError(f"cannot parse size {value}")
    number = float(match.group(1))
    unit = match.group(2)
    multiplier = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[unit]
    return int(number * multiplier)


def estimate_seed_size(model, metadata_file=None, architecture=None):
    target_architecture = architecture or model.get("architecture")
    entries = []
    total = 0
    unknown = []
    for snap in model.get("snaps", []):
        name = snap.get("name")
        source = snap.get("source")
        if source and Path(source).is_file():
            size = Path(source).stat().st_size
            entry = {
                "name": name,
                "size": size,
                "channel": None,
                "revision": None,
                "source": "local",
            }
        else:
            try:
                info = lookup_snap(
                    name,
                    channel=snap.get("default-channel"),
                    architecture=target_architecture,
                    metadata_file=metadata_file,
                )
                size = info.get("size")
                entry = {
                    "name": name,
                    "size": size,
                    "channel": info.get("channel"),
                    "revision": info.get("revision"),
                    "source": "store",
                }
            except ValueError as exc:
                entry = {"name": name, "size": None, "error": str(exc), "source": "unknown"}
                unknown.append(name)
        entries.append(entry)
        if entry.get("size") is not None:
            total += entry["size"]
    return {
        "architecture": target_architecture,
        "entries": entries,
        "total_bytes": total,
        "unknown": unknown,
    }


def diff_models(left, right):
    changes = []
    header_keys = (set(left) | set(right)) - {"snaps"}
    for key in sorted(header_keys):
        before = left.get(key)
        after = right.get(key)
        if before != after:
            changes.append({"kind": "header", "name": key, "before": before, "after": after})

    left_snaps = {snap.get("name"): snap for snap in left.get("snaps", [])}
    right_snaps = {snap.get("name"): snap for snap in right.get("snaps", [])}
    for name in sorted(set(left_snaps) | set(right_snaps)):
        if name not in left_snaps:
            changes.append({"kind": "snap-added", "name": name, "before": None, "after": right_snaps[name]})
            continue
        if name not in right_snaps:
            changes.append({"kind": "snap-removed", "name": name, "before": left_snaps[name], "after": None})
            continue
        fields = (set(left_snaps[name]) | set(right_snaps[name])) - {"name"}
        for field in sorted(fields):
            before = left_snaps[name].get(field)
            after = right_snaps[name].get(field)
            if before != after:
                changes.append(
                    {
                        "kind": "snap-changed",
                        "name": name,
                        "field": field,
                        "before": before,
                        "after": after,
                    }
                )
    return changes
