import hashlib
import json
import os
import re
import shutil
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REFERENCE_RAW_BASE = "https://raw.githubusercontent.com/canonical/models/main"
REFERENCE_API_TREE = "https://api.github.com/repos/canonical/models/git/trees/main?recursive=1"
CACHE_ENV = "UC_REFERENCE_CACHE"
SOURCE_ENV = "UC_REFERENCE_SOURCE"
ARCHITECTURES = {"amd64", "arm64", "armhf", "riscv64"}


def default_cache_dir():
    return Path(os.environ.get(CACHE_ENV, Path.home() / ".cache" / "ubuntu-core-image" / "reference-models"))


def parse_reference_name(filename):
    stem = re.sub(r"\.(json|model)$", "", Path(filename).name)
    series = None
    device = None
    architecture = None
    parts = stem.split("-")
    if parts and parts[0] == "ubuntu" and len(parts) > 1 and parts[1] == "core":
        index = 2
        if index < len(parts) and parts[index].isdigit():
            series = int(parts[index])
            index += 1
        if part_is_architecture(parts[-1]):
            architecture = parts[-1]
            middle = parts[index:-1]
        else:
            middle = parts[index:]
        device = "-".join(middle) if middle else "generic"
    return {"name": stem, "series": series, "device": device, "architecture": architecture}


def part_is_architecture(value):
    return value in ARCHITECTURES


def entry_for_path(path):
    path = Path(path)
    metadata = parse_reference_name(path.name)
    metadata.update(
        {
            "format": path.suffix.lstrip("."),
            "source": str(path),
            "path": str(path),
        }
    )
    return metadata


def discover(source=None, api_url=None, timeout=20):
    source = source or os.environ.get(SOURCE_ENV)
    raw_base = REFERENCE_RAW_BASE
    if source and not source.startswith(("http://", "https://")):
        root = Path(source).expanduser()
        if not root.is_dir():
            raise ValueError(f"reference source is not a directory: {root}")
        entries = []
        for path in sorted(root.iterdir()):
            if path.is_file() and path.suffix in {".json", ".model"}:
                entries.append(entry_for_path(path))
        return entries
    if source:
        if "api.github.com" in source and "trees" in source:
            api_url = source
        else:
            raw_base = source.rstrip("/")

    request = urllib.request.Request(
        api_url or REFERENCE_API_TREE,
        headers={"User-Agent": "ubuntu-core-image-skill", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ValueError(f"reference catalog lookup failed: {exc}") from exc
    entries = []
    for item in data.get("tree", []):
        path = item.get("path", "")
        if item.get("type") != "blob" or not path.endswith((".json", ".model")):
            continue
        metadata = parse_reference_name(path)
        metadata.update(
            {
                "format": Path(path).suffix.lstrip("."),
                "source": f"{raw_base}/{path}",
                "path": path,
            }
        )
        entries.append(metadata)
    return entries


def read_index(cache_dir):
    path = Path(cache_dir) / "index.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def write_index(cache_dir, index):
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / "index.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n")
    temp.replace(path)


def checksum_bytes(data):
    return hashlib.sha256(data).hexdigest()


def fetch_bytes(entry, timeout=30):
    source = entry["source"]
    if source.startswith(("http://", "https://")):
        request = urllib.request.Request(source, headers={"User-Agent": "ubuntu-core-image-skill"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ValueError(f"download failed for {entry['name']}: {exc}") from exc
    path = Path(source)
    if not path.is_file():
        raise ValueError(f"reference file is missing: {path}")
    return path.read_bytes()


def choose_entry(name, entries):
    matches = [entry for entry in entries if entry["name"] == name]
    if not matches:
        raise ValueError(f"reference model not found: {name}")
    matches.sort(key=lambda entry: (entry["format"] != "json", entry.get("source", "")))
    return matches[0]


def get_reference(name, source=None, cache_dir=None, refresh=False, offline=False, api_url=None):
    cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
    index = read_index(cache_dir)
    cached_path = None
    if name in index:
        cached_path = cache_dir / index[name]["filename"]
    if not refresh and cached_path and cached_path.is_file():
        data = cached_path.read_bytes()
        record = dict(index[name])
        record.update(
            {
                "name": name,
                "path": str(cached_path),
                "sha256": checksum_bytes(data),
                "cached": True,
                "unchanged": True,
            }
        )
        return record
    if offline:
        if cached_path and cached_path.is_file():
            return {
                "name": name,
                "path": str(cached_path),
                "sha256": checksum_bytes(cached_path.read_bytes()),
                "cached": True,
                "unchanged": True,
            }
        raise ValueError(f"offline cache miss for {name}")

    previous_digest = None
    if cached_path and cached_path.is_file():
        previous_digest = checksum_bytes(cached_path.read_bytes())

    entries = discover(source=source, api_url=api_url)
    entry = choose_entry(name, entries)
    data = fetch_bytes(entry)
    digest = checksum_bytes(data)
    cache_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{name}.{entry['format']}"
    target = cache_dir / filename
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_bytes(data)
    temp.replace(target)
    record = {
        "name": name,
        "path": str(target),
        "sha256": digest,
        "cached": False,
        "unchanged": previous_digest == digest,
        "filename": filename,
        "format": entry["format"],
        "source": entry["source"],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    index[name] = record
    write_index(cache_dir, index)
    return record


def copy_to(reference, output):
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    if str(Path(reference["path"]).resolve()) != str(target.resolve()):
        shutil.copyfile(reference["path"], target)
    return target
