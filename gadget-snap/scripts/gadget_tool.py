#!/usr/bin/env python3
"""gadget_tool: find, fetch, unpack, inspect, validate and repack Ubuntu Core gadget snaps.

Mirrors the non-UI half of the gadget-editor snap (github.com/ogra1/gadget-editor):
store channel search, download, unsquashfs extraction, snap-name <-> snap-id
lookup, prepare-device hook + MODEL_APIKEY handling, and repacking an edited
tree into a .snap without rebuilding from source (so it works cross-arch).

Edits to meta/gadget.yaml themselves are done as text edits (they keep comments
and key order); this tool validates the result before packing.

Only needs python3 + PyYAML, plus unsquashfs and either `snap` or mksquashfs.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: sudo apt install python3-yaml")

API = "https://api.snapcraft.io/v2"
HDRS = {"Snap-Device-Series": "16", "User-Agent": "gadget-tool/1"}
SNAP_ID_RE = re.compile(r"^[A-Za-z0-9]{32}$")
SNAP_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
VERSION_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9:.+~-]{0,30}[a-zA-Z0-9+~])?$")
SLOT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SIZE_RE = re.compile(r"^\d+[MG]?$")
KNOWN_ROLES = {"mbr", "system-seed", "system-seed-null", "system-boot", "system-save",
               "system-data", "system-boot-image", "system-boot-select", "system-boot-state",
               "system-recovery-select", "system-recovery-image"}
KNOWN_BOOTLOADERS = {"grub", "u-boot", "piboot", "android-boot", "lk"}
LIST_ATTR_IFACES = {"custom-device", "content", "mount-control", "kernel-module-load", "system-files",
                    "personal-files", "dbus", "serial-port", "posix-mq", "shared-memory"}
KNOWN_FS = {"none", "vfat", "vfat-16", "vfat-32", "fat16", "ext4"}

# Same script the pc gadget and gadget-editor ship. Static: reads the key from its env.
PREPARE_DEVICE_HOOK = r'''#! /bin/sh
set -eu

if [ -z "$MODEL_APIKEY" ] ; then
    exit 0
fi

exec >> $SNAP_COMMON/prepare-device-hook.log 2>&1

# If you are forking and building your own gadget:
# implement your preferred way of generating a serial number for this device here
snapctl set registration.proposed-serial="\"$(date -u)\""
snapctl set device-service.url="https://serial-vault-partners.canonical.com/v1/"
snapctl set device-service.headers="{\"api-key\": \"$MODEL_APIKEY\"}"
'''


# ---------------------------------------------------------------- store ----
def _get(url, accept="application/json"):
    req = urllib.request.Request(url, headers={**HDRS, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _store_error(body):
    try:
        msgs = [e.get("message") for e in json.loads(body).get("error-list", [])]
        return "; ".join(m for m in msgs if m) or body.decode(errors="replace")
    except Exception:
        return body.decode(errors="replace")


def store_info(name):
    code, body = _get(f"{API}/snaps/info/{name}?fields=type,version,revision,download,publisher,summary")
    if code != 200:
        raise SystemExit(f"store: snap '{name}' not found ({_store_error(body)})")
    return json.loads(body)


def gadget_channels(name, all_tracks=False):
    """One entry per track/risk/arch (highest revision), gadget type only."""
    info = store_info(name)
    groups = {}
    for c in info.get("channel-map", []):
        if c.get("type") != "gadget":
            continue
        ch = c["channel"]
        if not all_tracks and "." in ch["track"]:  # skip classic-24.04 style tracks, like gadget-editor
            continue
        key = (ch["track"], ch["risk"], ch["architecture"])
        if key not in groups or c["revision"] > groups[key]["revision"]:
            groups[key] = c
    if not groups:
        raise SystemExit(f"store: '{name}' has no gadget-type channels"
                         + ("" if all_tracks else " (try --all-tracks)"))
    return info, [groups[k] for k in sorted(groups)]


def cmd_channels(a):
    info, chans = gadget_channels(a.name, a.all_tracks)
    pub = info.get("snap", {}).get("publisher", {})
    if a.json:
        print(json.dumps({"name": info["name"], "snap-id": info["snap-id"], "publisher": pub.get("display-name"),
                          "channels": [{"channel": f'{c["channel"]["track"]}/{c["channel"]["risk"]}',
                                        "architecture": c["channel"]["architecture"], "revision": c["revision"],
                                        "version": c["version"]} for c in chans]}, indent=2))
        return
    print(f'{info["name"]}  snap-id={info["snap-id"]}  publisher={pub.get("display-name")} ({pub.get("validation")})')
    print(f'{"CHANNEL":<26}{"ARCH":<9}{"REV":<7}VERSION')
    for c in chans:
        ch = c["channel"]
        if a.arch and ch["architecture"] != a.arch:
            continue
        print(f'{ch["track"] + "/" + ch["risk"]:<26}{ch["architecture"]:<9}{c["revision"]:<7}{c["version"]}')


def cmd_fetch(a):
    track, _, risk = a.channel.rpartition("/")
    if not track:
        track, risk = "latest", a.channel
    info, chans = gadget_channels(a.name, all_tracks=True)
    match = [c for c in chans if c["channel"]["track"] == track and c["channel"]["risk"] == risk
             and c["channel"]["architecture"] == a.arch]
    if not match:
        avail = sorted({f'{c["channel"]["track"]}/{c["channel"]["risk"]}:{c["channel"]["architecture"]}' for c in chans})
        raise SystemExit(f"no {a.name} gadget in {track}/{risk} for {a.arch}. Available: {', '.join(avail)}")
    c = match[0]
    dest = Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / f'{a.name}_{c["revision"]}_{a.arch}.snap'
    code, body = _get(c["download"]["url"], accept="application/octet-stream")
    if code != 200:
        raise SystemExit(f"download failed: HTTP {code}")
    want = c["download"].get("sha3-384")
    got = hashlib.sha3_384(body).hexdigest()
    if want and want != got:
        raise SystemExit("download failed: sha3-384 mismatch")
    out.write_bytes(body)
    print(f'fetched {out}  ({len(body)} bytes, rev {c["revision"]}, version {c["version"]}, sha3-384 verified)')


def lookup_name(name):
    code, body = _get(f"{API}/snaps/info/{name}?fields=publisher,summary")
    if code != 200:
        return None
    d = json.loads(body)
    pub = d.get("snap", {}).get("publisher", {})
    return {"name": d.get("name", name), "snap-id": d.get("snap-id"),
            "publisher": pub.get("display-name"), "validation": pub.get("validation"),
            "summary": d.get("snap", {}).get("summary")}


def lookup_id(snap_id):
    code, body = _get(f"{API}/assertions/snap-declaration/16/{snap_id}", accept="application/x.ubuntu.assertion")
    if code != 200:
        return None
    m = re.search(r"^snap-name: (\S+)$", body.decode(errors="replace"), re.M)
    return m.group(1) if m else None


def cmd_resolve(a):
    for item in a.items:
        if item == "system":
            print("system  ->  system (snapd/core configuration)")
        elif SNAP_ID_RE.match(item) and not SNAP_NAME_RE.match(item):
            n = lookup_id(item)
            print(f"{item}  ->  {n or '(unknown: private/brand-store snap or bad id)'}")
        else:
            r = lookup_name(item)
            if r:
                print(f'{r["name"]}  ->  {r["snap-id"]}   [{r["publisher"]}, {r["validation"]}] {r["summary"] or ""}')
            elif SNAP_ID_RE.match(item):
                n = lookup_id(item)
                print(f"{item}  ->  {n or '(unresolvable)'}")
            else:
                print(f"{item}  ->  (not in the global store; if it lives in a brand store, get its snap-id "
                      f"from the store dashboard and use it verbatim)")


# --------------------------------------------------------------- unpack ----
def cmd_unpack(a):
    snap = Path(a.snap)
    dest = Path(a.dest) if a.dest else snap.with_name(snap.stem + "_extracted")
    if dest.exists():
        if not a.force:
            raise SystemExit(f"{dest} exists; pass --force to replace it")
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)  # unsquashfs only creates the last level
    r = subprocess.run(["unsquashfs", "-q", "-n", "-d", str(dest), str(snap)], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"unsquashfs failed: {r.stderr.strip()}")
    for f in ("meta/snap.yaml", "meta/gadget.yaml"):
        if not (dest / f).exists():
            raise SystemExit(f"{snap} is not a gadget snap: {f} missing")
    if a.keep_original:
        orig = dest.with_name(dest.name + ".orig")
        if orig.exists():
            shutil.rmtree(orig)
        shutil.copytree(dest / "meta", orig / "meta")
        print(f"pristine copy of meta/ kept in {orig} (for diff -ru)")
    print(f"unpacked {snap} -> {dest}")


# -------------------------------------------------------------- loading ----
def load_tree(path):
    root = Path(path)
    if root.is_file() and root.suffix == ".snap":
        raise SystemExit("unpack the .snap first (gadget_tool.py unpack)")
    if _snapcraft_yaml(root) and not (root / "meta" / "snap.yaml").exists():
        return load_source(root)
    sy, gy = root / "meta" / "snap.yaml", root / "meta" / "gadget.yaml"
    if not gy.exists():
        raise SystemExit(f"{gy} not found (point at the directory that contains meta/)")
    return {"kind": "binary", "root": root,
            "snap": yaml.safe_load(sy.read_text()) if sy.exists() else {},
            "gadget": yaml.safe_load(gy.read_text()) or {}, "snap_file": sy, "gadget_file": gy}


def _snapcraft_yaml(root):
    return next((p for p in (root / "snap" / "snapcraft.yaml", root / "snapcraft.yaml", root / ".snapcraft.yaml")
                 if p.exists()), None)


def load_source(root):
    sc = _snapcraft_yaml(root)
    want = os.environ.get("GADGET_YAML")
    cands = [Path(want)] if want else sorted(
        {*root.glob("gadget*.yaml"), *root.glob("gadget/gadget*.yaml"), *root.glob("*/gadget*.yaml")})
    if not cands:
        raise SystemExit("source project: no gadget*.yaml found (set GADGET_YAML=path)")
    gy = cands[0]
    if len(cands) > 1:
        print(f"note: using {gy.relative_to(root)}; others: "
              f"{', '.join(str(c.relative_to(root)) for c in cands[1:])} (pick with GADGET_YAML=path)",
              file=sys.stderr)
    return {"kind": "source", "root": root, "snap": yaml.safe_load(sc.read_text()) or {},
            "gadget": yaml.safe_load(gy.read_text()) or {}, "snap_file": sc, "gadget_file": gy}


# -------------------------------------------------------------- inspect ----
def _apikey(snap):
    return (((snap.get("hooks") or {}).get("prepare-device") or {}).get("environment") or {}).get("MODEL_APIKEY")


def cmd_inspect(a):
    t = load_tree(a.dir)
    s, g, root = t["snap"], t["gadget"], t["root"]
    names = {}
    if a.resolve:
        ids = set((g.get("defaults") or {}).keys())
        for c in g.get("connections") or []:
            for side in ("plug", "slot"):
                if isinstance(c, dict) and isinstance(c.get(side), str):
                    ids.add(c[side].split(":", 1)[0])
        for i in ids:
            if i != "system" and SNAP_ID_RE.match(str(i)):
                names[i] = lookup_id(i)
    if a.json:
        out = {"kind": t["kind"], "snap": s, "gadget": g, "resolved-ids": names,
               "legacy-cmdline-files": [f for f in ("cmdline.extra", "cmdline.full") if (root / f).exists()]}
        if _apikey(s):
            out["snap"] = json.loads(json.dumps(s))
            out["snap"]["hooks"]["prepare-device"]["environment"]["MODEL_APIKEY"] = "<set, hidden>"
        print(json.dumps(out, indent=2, default=str))
        return
    nm = lambda i: f"{i} ({names[i]})" if names.get(i) else str(i)
    print(f'[{t["kind"]}] {s.get("name")}  version={s.get("version")}  base={s.get("base")}  '
          f'arch={s.get("architectures") or s.get("platforms") or "?"}  grade={s.get("grade")}')
    for vname, v in (g.get("volumes") or {}).items():
        print(f'\nvolume "{vname}"  schema={v.get("schema", "gpt")}  bootloader={v.get("bootloader", "-")}'
              f'   (image file: {vname}.img)')
        print(f'  {"#":<3}{"NAME":<16}{"ROLE":<16}{"FS":<7}{"SIZE":<8}{"MIN":<7}{"OFFSET":<8}TYPE')
        for i, st in enumerate(v.get("structure") or []):
            print(f'  {i:<3}{str(st.get("name", "-")):<16}{str(st.get("role", "-")):<16}'
                  f'{str(st.get("filesystem", "-")):<7}{str(st.get("size", "?")):<8}{str(st.get("min-size", "")):<7}'
                  f'{str(st.get("offset", "")):<8}{st.get("type")}')
    d = g.get("defaults") or {}
    print("\ndefaults:" + ("" if d else " (none)"))
    for sid, conf in d.items():
        print(f"  {nm(sid)}:")
        for k, val in _flatten(conf):
            print(f"    {k} = {val!r}")
    cs = g.get("connections") or []
    print("connections:" + ("" if cs else " (none)"))
    for i, c in enumerate(cs):
        p = c.get("plug", "?")
        sl = c.get("slot", f"system:{p.split(':', 1)[-1]} (implicit)")
        ps, pi_ = p.split(":", 1) if ":" in p else (p, "?")
        print(f"  [{i}] plug {nm(ps)}:{pi_}  ->  slot {sl}")
    kc = g.get("kernel-cmdline") or {}
    print("kernel-cmdline:" + ("" if kc else " (none)"))
    for sec in ("allow", "append", "remove"):
        for i, item in enumerate(kc.get(sec) or []):
            print(f"  {sec}[{i}]: {item}")
    for f in ("cmdline.extra", "cmdline.full"):
        if (root / f).exists():
            print(f"  legacy {f}: {(root / f).read_text().strip()!r}")
    slots = s.get("slots") or {}
    print(f"slots: {len(slots) or '(none)'}")
    for sn, attrs in list(slots.items())[: (None if a.all else 12)]:
        attrs = attrs or {}
        extra = ", ".join(f"{k}={v}" for k, v in attrs.items() if k != "interface")
        print(f"  {sn}: {attrs.get('interface')}" + (f" ({extra})" if extra else ""))
    if len(slots) > 12 and not a.all:
        print(f"  ... {len(slots) - 12} more (use --all)")
    hooks_dir = root / "meta" / "hooks" if t["kind"] == "binary" else root / "snap" / "hooks"
    hooks = sorted(p.name for p in hooks_dir.glob("*")) if hooks_dir.exists() else []
    print(f"hooks: {', '.join(hooks) or '(none)'}")
    key = _apikey(s)
    print(f"store API key (MODEL_APIKEY): {'set (hidden)' if key else 'not set'}")


def _flatten(conf, prefix=""):
    if isinstance(conf, dict):
        for k, v in conf.items():
            yield from _flatten(v, f"{prefix}{k}.")
    else:
        yield (prefix.rstrip(".") or "(value)", conf)


# ------------------------------------------------------------- validate ----
def validate(t):
    errs, warns = [], []
    E, W = errs.append, warns.append
    s, g, root, kind = t["snap"], t["gadget"], t["root"], t["kind"]

    name = s.get("name")
    if not isinstance(name, str) or not SNAP_NAME_RE.match(name) or "--" in name or not re.match(r"^[a-z]", name or ""):
        E(f"snap name {name!r}: lowercase letters, digits and single hyphens, start with a letter, max 40 chars")
    ver = s.get("version")
    if kind == "binary" or ver is not None:
        if not isinstance(ver, (str, int, float)) or not VERSION_RE.match(str(ver)):
            E(f"version {ver!r}: 1-32 chars of [A-Za-z0-9:.+~-], start alnum, end alnum/+/~")
    if s.get("type") != "gadget":
        E(f"type is {s.get('type')!r}, must be 'gadget'")
    if not s.get("base"):
        W("no base: set the base the model uses (core24, core26, ...)")
    if s.get("summary") and len(str(s["summary"])) > 78:
        E("summary longer than 78 chars")
    if kind == "binary" and not s.get("architectures"):
        W("meta/snap.yaml has no architectures (gadget content is arch specific)")

    for sn, attrs in (s.get("slots") or {}).items():
        if not SLOT_NAME_RE.match(str(sn)):
            E(f"slot name {sn!r} invalid")
        if not isinstance(attrs, dict) or not attrs.get("interface"):
            E(f"slot {sn!r} has no interface")
            continue
        for k, v in attrs.items():
            if isinstance(v, (list, dict)) and attrs.get("interface") not in LIST_ATTR_IFACES:
                W(f"slot {sn}.{k} is not a scalar (allowed by snapd for some interfaces, check it)")

    key = _apikey(s)
    hook = root / ("meta/hooks/prepare-device" if kind == "binary" else "snap/hooks/prepare-device")
    if key is not None and not hook.exists():
        E(f"MODEL_APIKEY is declared but {hook.relative_to(root)} is missing (run: gadget_tool.py set-apikey ...)")
    if hook.exists() and not os.access(hook, os.X_OK):
        E(f"{hook.relative_to(root)} is not executable")

    vols = g.get("volumes")
    if not isinstance(vols, dict) or not vols:
        E("gadget.yaml: 'volumes' is required")
        vols = {}
    bootloaders = [v.get("bootloader") for v in vols.values() if isinstance(v, dict) and v.get("bootloader")]
    if len(bootloaders) != 1:
        E(f"exactly one volume must set 'bootloader' (found {len(bootloaders)})")
    for b in bootloaders:
        if b not in KNOWN_BOOTLOADERS:
            W(f"bootloader {b!r} unknown to this checker (snap pack decides)")
    labels, roles_all = {}, []
    for vn, v in vols.items():
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9-]*$", str(vn)):
            E(f"volume name {vn!r}: letters, digits and '-' only (it becomes the image file name)")
        elif not re.match(r"^[a-z0-9-]+$", str(vn)):
            W(f"volume name {vn!r}: prefer lowercase (docs show [a-z-]+; snapd also accepts digits)")
        sts = (v or {}).get("structure") or []
        if not sts:
            E(f"volume {vn}: 'structure' list is required")
        roles = []
        for i, st in enumerate(sts):
            where = f"volume {vn} structure #{i} ({st.get('name', '-')})"
            role = st.get("role")
            if role:
                roles.append(role)
                if role not in KNOWN_ROLES:
                    E(f"{where}: unknown role {role!r}")
            if "type" not in st:
                E(f"{where}: 'type' is required")
            for fld in ("size", "min-size", "offset"):
                if fld in st and not SIZE_RE.match(str(st[fld])):
                    W(f"{where}: {fld}={st[fld]!r}; use whole bytes, <n>M or <n>G (no decimals or K)")
            if "size" not in st and "min-size" not in st:
                E(f"{where}: 'size' is required")
            if role == "mbr" and _bytes(st.get("size")) and _bytes(st["size"]) > 446:
                E(f"{where}: mbr role size must be <= 446")
            fs = st.get("filesystem")
            if fs and fs not in KNOWN_FS:
                W(f"{where}: filesystem {fs!r} unusual")
            if role == "system-boot" and fs == "vfat" and bootloaders and bootloaders[0] == "grub":
                W(f"{where}: grub ubuntu-boot is normally ext4")
            for key_ in ("name", "filesystem-label"):
                if st.get(key_):
                    if st[key_] in labels and labels[st[key_]] != where:
                        E(f"{where}: {key_} {st[key_]!r} duplicates {labels[st[key_]]}")
                    labels.setdefault(st[key_], where)
            for c in st.get("content") or []:
                src = c.get("source") or c.get("image")
                if src and not str(src).startswith("$kernel:") and kind == "binary" and not (root / src).exists():
                    E(f"{where}: content {src!r} not found in gadget tree")
        roles_all += roles
        if "system-data" in roles and roles[-1] != "system-data":
            E(f"volume {vn}: system-data (ubuntu-data) must be the last structure")
    if "system-seed" in roles_all:
        for r in ("system-boot", "system-data"):
            if r not in roles_all:
                E(f"UC20+ layout (has system-seed) is missing role {r}")
        if "system-save" not in roles_all:
            W("no system-save (ubuntu-save): required for encrypted (FDE) devices")
    elif roles_all:
        W("no system-seed role: this is a pre-UC20 (UC16/18) layout")

    d = g.get("defaults")
    if d is not None:
        if not isinstance(d, dict):
            E("defaults must be a map")
        else:
            for sid, conf in d.items():
                if sid != "system" and not SNAP_ID_RE.match(str(sid)):
                    E(f"defaults key {sid!r} must be a 32-char snap-id or 'system' (resolve names first)")
                if not isinstance(conf, dict) or not conf:
                    E(f"defaults[{sid}] must be a non-empty map of settings")
    cs = g.get("connections")
    if cs is not None:
        if not isinstance(cs, list):
            E("connections must be a list")
        else:
            for i, c in enumerate(cs):
                if not isinstance(c, dict) or "plug" not in c:
                    E(f"connections[{i}] needs a 'plug'")
                    continue
                for side in ("plug", "slot"):
                    if side in c:
                        sid, sep, iface = str(c[side]).partition(":")
                        if not sep or not iface:
                            E(f"connections[{i}].{side} {c[side]!r} must be '<snap-id>:<name>'")
                        elif sid != "system" and not SNAP_ID_RE.match(sid):
                            E(f"connections[{i}].{side}: {sid!r} is not a snap-id or 'system'")
                if str(c["plug"]).startswith("system:"):
                    W(f"connections[{i}]: plug side is 'system'; plugs normally belong to an app snap")
    kc = g.get("kernel-cmdline")
    legacy = [f for f in ("cmdline.extra", "cmdline.full") if (root / f).exists()]
    if len(legacy) == 2:
        E("gadget ships both cmdline.extra and cmdline.full; keep only one")
    if kc is not None:
        if not isinstance(kc, dict):
            E("kernel-cmdline must be a map with allow/append/remove lists")
        else:
            for k, v in kc.items():
                if k not in ("allow", "append", "remove"):
                    E(f"kernel-cmdline.{k} unknown (allow, append, remove)")
                elif not isinstance(v, list):
                    E(f"kernel-cmdline.{k} must be a list")
                else:
                    for item in v:
                        val = str(item).partition("=")[2]
                        if "*" in str(item) and val != "*":
                            E(f"kernel-cmdline.{k}: {item!r}: '*' only allowed as the whole value (param=*)")
            if legacy and (kc.get("append") or kc.get("remove")):
                E(f"kernel-cmdline append/remove cannot be combined with {', '.join(legacy)}; move it into gadget.yaml")
        if bootloaders and bootloaders[0] != "grub":
            W(f"kernel-cmdline is documented for grub; check how '{bootloaders[0]}' handles it on the target")
    known = {"volumes", "defaults", "connections", "kernel-cmdline", "device-tree", "device-tree-origin",
             "format", "volume-assignments"}
    for k in g:
        if k not in known:
            W(f"gadget.yaml top-level key {k!r} is unusual")
    return errs, warns


def _bytes(v):
    m = re.match(r"^(\d+)([MG]?)$", str(v))
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "M": 1 << 20, "G": 1 << 30}[m.group(2)]


def snap_pack_check(root):
    if not shutil.which("snap"):
        return None, "snap command not available; skipped snap pack --check-skeleton"
    r = subprocess.run(["snap", "pack", "--check-skeleton", str(root)], capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def cmd_validate(a):
    t = load_tree(a.dir)
    errs, warns = validate(t)
    if t["kind"] == "binary":
        ok, msg = snap_pack_check(t["root"])
        if ok is False:
            errs.append(f"snap pack --check-skeleton: {msg}")
        elif ok is None:
            warns.append(msg)
    for w in warns:
        print(f"WARN  {w}")
    for e in errs:
        print(f"ERROR {e}")
    print(f"{'FAIL' if errs else 'OK'}: {len(errs)} error(s), {len(warns)} warning(s)"
          + ("  [snap pack --check-skeleton passed]" if t["kind"] == "binary" and not errs and shutil.which("snap") else ""))
    sys.exit(1 if errs else 0)


# ----------------------------------------------------------------- pack ----
def cmd_pack(a):
    t = load_tree(a.dir)
    if t["kind"] != "binary":
        raise SystemExit("source project: build with snapcraft (see references/create.md)")
    errs, _ = validate(t)
    if errs and not a.force:
        raise SystemExit("validation failed, not packing:\n  " + "\n  ".join(errs))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if shutil.which("snap"):
        r = subprocess.run(["snap", "pack", str(t["root"]), str(out)], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"snap pack failed: {(r.stdout + r.stderr).strip()}")
        m = re.search(r"built: (.+\.snap)", r.stdout)
        built = Path(m.group(1)) if m else None
    else:
        s = t["snap"]
        archs = s.get("architectures") or ["all"]
        arch = archs[0] if len(archs) == 1 else "multi-arch"
        built = out / f'{s["name"]}_{s["version"]}_{arch}.snap'
        if built.exists():
            built.unlink()
        r = subprocess.run(["mksquashfs", str(t["root"]), str(built), "-noappend", "-comp", "xz",
                            "-no-fragments", "-no-progress", "-all-root", "-no-xattrs"], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"mksquashfs failed: {r.stderr.strip()}")
    if built and built.exists():
        h = hashlib.sha256(built.read_bytes()).hexdigest()
        print(f"built {built}  ({built.stat().st_size} bytes, sha256 {h[:16]}...)")
        print("This snap is unsigned: use it with a grade: dangerous model (ubuntu-image --snap), "
              "or upload it to the store under its name to get a signed revision.")
    else:
        print(r.stdout)


# --------------------------------------------------------------- apikey ----
def ensure_hook(root, kind):
    hook = root / ("meta/hooks/prepare-device" if kind == "binary" else "snap/hooks/prepare-device")
    if hook.exists():
        print(f"{hook.relative_to(root)} exists; left unchanged")
    else:
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(PREPARE_DEVICE_HOOK)
        print(f"wrote {hook.relative_to(root)}")
    hook.chmod(0o755)


def cmd_set_apikey(a):
    t = load_tree(a.dir)
    if a.clear:
        key = ""
    elif a.from_env:
        key = os.environ.get(a.from_env)
        if key is None:
            raise SystemExit(f"environment variable {a.from_env} is not set")
    elif a.from_file:
        key = Path(a.from_file).read_text().strip()
    else:
        raise SystemExit("give --from-env VAR, --from-file PATH or --clear (the key is never taken on the command line)")
    f = t["snap_file"]
    text = f.read_text()
    m = re.search(r"^(\s+MODEL_APIKEY:)[^\n]*$", text, re.M)
    if m:
        text = text[:m.start()] + f"{m.group(1)} {json.dumps(key)}" + text[m.end():]
    else:
        data = yaml.safe_load(text) or {}
        if "#" in text:
            print("note: snap.yaml has comments; adding hooks block as text at the end")
        if "hooks" in data:
            raise SystemExit("hooks: exists without MODEL_APIKEY; add it by hand under "
                             "hooks.prepare-device.environment, then rerun to set the value")
        text = text.rstrip("\n") + "\nhooks:\n  prepare-device:\n    environment:\n" \
               f"      MODEL_APIKEY: {json.dumps(key)}\n"
    yaml.safe_load(text)  # still parses
    f.write_text(text)
    print(f"MODEL_APIKEY {'cleared' if not key else 'set (value not shown)'} in {f.relative_to(t['root'])}")
    ensure_hook(t["root"], t["kind"])


# ----------------------------------------------------------------- main ----
def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("channels", help="list gadget channels of a store snap")
    c.add_argument("name"); c.add_argument("--arch"); c.add_argument("--all-tracks", action="store_true")
    c.add_argument("--json", action="store_true"); c.set_defaults(fn=cmd_channels)
    c = sub.add_parser("fetch", help="download a gadget snap for any architecture")
    c.add_argument("name"); c.add_argument("--channel", required=True, help="e.g. 26/stable")
    c.add_argument("--arch", required=True, help="amd64, arm64, ..."); c.add_argument("--dest", default=".")
    c.set_defaults(fn=cmd_fetch)
    c = sub.add_parser("unpack", help="unsquashfs a gadget .snap")
    c.add_argument("snap"); c.add_argument("--dest"); c.add_argument("--force", action="store_true")
    c.add_argument("--keep-original", action="store_true", help="also copy meta/ to <dest>.orig for diffing")
    c.set_defaults(fn=cmd_unpack)
    c = sub.add_parser("inspect", help="summarise an unpacked gadget or a gadget source project")
    c.add_argument("dir"); c.add_argument("--resolve", action="store_true", help="map snap-ids to names")
    c.add_argument("--all", action="store_true"); c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_inspect)
    c = sub.add_parser("resolve", help="snap name <-> snap-id")
    c.add_argument("items", nargs="+"); c.set_defaults(fn=cmd_resolve)
    c = sub.add_parser("validate", help="check snap.yaml/gadget.yaml rules (+ snap pack --check-skeleton)")
    c.add_argument("dir"); c.set_defaults(fn=cmd_validate)
    c = sub.add_parser("pack", help="validate and repack an unpacked gadget into a .snap")
    c.add_argument("dir"); c.add_argument("--out", default=".")
    c.add_argument("--force", action="store_true", help="pack despite validation errors"); c.set_defaults(fn=cmd_pack)
    c = sub.add_parser("set-apikey", help="set MODEL_APIKEY for prepare-device and ensure the hook exists")
    c.add_argument("dir"); g = c.add_mutually_exclusive_group()
    g.add_argument("--from-env"); g.add_argument("--from-file"); g.add_argument("--clear", action="store_true")
    c.set_defaults(fn=cmd_set_apikey)
    c = sub.add_parser("ensure-hook", help="add the standard prepare-device hook if missing")
    c.add_argument("dir"); c.set_defaults(fn=lambda a: ensure_hook(*(lambda t: (t["root"], t["kind"]))(load_tree(a.dir))))
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
