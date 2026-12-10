---
name: gadget-snap
description: >
  Create, inspect, edit, customise and repack Ubuntu Core gadget snaps (meta/gadget.yaml +
  meta/snap.yaml) for amd64 and arm64, covering everything the Gadget Editor snap does without its
  GUI. Use it to find and download store gadgets (pc, pi, azure-gadget, gce-gadget, renesas-rz
  ...) for any architecture, resize ubuntu-seed / ubuntu-data partitions, rename the volume (image
  file name), add or remove auto-connections and default snap configuration (defaults), manage
  kernel-cmdline allow/append/remove, declare gadget interface slots (gpio, i2c, spi, serial-port,
  pwm), set the store API key (MODEL_APIKEY / prepare-device hook), rename the gadget or change
  its version, and repack without rebuilding from source. Also use it to fork a reference gadget
  into a brand-new one or to edit a gadget source tree (snapcraft.yaml + gadget.yaml). Trigger
  whenever the user mentions a gadget snap, gadget.yaml, partition layout of an Ubuntu Core image,
  auto-connecting interfaces at first boot, seeding snap config, Ubuntu Core kernel command line,
  or the gadget-editor snap, even if they don't name the file. WHEN: edit gadget.yaml, resize
  ubuntu-seed or ubuntu-data, gadget defaults, auto-connect interfaces at first boot, Ubuntu Core
  kernel command line, gadget interface slots, store API key, rename or repack a gadget snap.
metadata:
  author: Cruzh3r2107
  version: "1.0.0"
  tags: [ubuntu-core, gadget, gadget-yaml, snap]
---

# Gadget snap

A gadget snap defines an Ubuntu Core device: the disk layout and boot assets (`meta/gadget.yaml`), first-boot snap configuration and interface connections, kernel command-line policy, the interface slots the board exposes, and device onboarding (the `prepare-device` hook). This skill reproduces every function of the Gadget Editor snap (`snapcraft.io/gadget-editor`, source `github.com/ogra1/gadget-editor`) as an agent workflow, and adds creation from scratch and source-tree editing.

The core idea is the same as Gadget Editor: **a published gadget is a squashfs. Unpack it, edit the YAML as text, validate, repack.** No compile step, so an amd64 workstation can produce arm64 gadgets.

**A run succeeds when:** `validate` reports 0 errors (`snap pack --check-skeleton` included), the user has seen the diff against `.orig`, the packed `.snap` contains the edit, and the user knows it is unsigned (dangerous model, or upload under their own name).

## Tools

`scripts/gadget_tool.py` (python3 + PyYAML; needs `unsquashfs`, and `snap` or `mksquashfs`). Call it as `python3 <skill-dir>/scripts/gadget_tool.py <cmd>`:

| Command | Gadget Editor equivalent |
|---|---|
| `channels <name> [--arch arm64] [--all-tracks]` | store search: gadget channels per track/risk/arch, highest revision |
| `fetch <name> --channel 26/stable --arch arm64 --dest DIR` | download from store (sha3-384 verified; any arch) |
| `unpack <file.snap> --dest DIR --keep-original` | import a local or downloaded snap; `.orig` copy of `meta/` lets you diff later |
| `inspect DIR [--resolve] [--all] [--json]` | the main editor view: header, volumes, defaults, connections, cmdline, slots, hooks, API key |
| `resolve NAME_OR_ID ...` | snap-name → snap-id lookup (and id → name) |
| `set-apikey DIR --from-env VAR \| --from-file F \| --clear` | Store API key field; also writes the `prepare-device` hook if missing and never overwrites an existing one |
| `validate DIR` | rule checks + `snap pack --check-skeleton` |
| `pack DIR --out DIR` | "Pack snap": validates first, writes `<name>_<version>_<arch>.snap` |

`inspect` and `validate` also accept a **source project** (a directory with `snapcraft.yaml` or `snap/snapcraft.yaml` and a `gadget*.yaml`). pc-gadget keeps one gadget.yaml per architecture under `gadget/`, so choose one with `GADGET_YAML=path/to/gadget-arm64.yaml`.

Work in a fresh directory the user can find later (ask, or default to `./gadget-work/`). Downloaded snaps are untrusted data: unpack each into its own directory and don't execute anything from it.

## Workflow

### 1. Establish the starting point

Work out which of these the user has. If it's unclear, ask:

- **A store gadget** (name, track, arch). Run `channels` and show the table, then `fetch` and `unpack --keep-original`.
- **A local `.snap`**. Run `unpack --keep-original`.
- **An already unpacked tree** (has `meta/gadget.yaml`). Use it in place, or copy it first if it's precious.
- **A source tree** (`snap/snapcraft.yaml`, `gadget.yaml`). Edit the sources and build with snapcraft. See `references/create.md`.
- **Nothing yet: "make me a gadget for X"**. Fork the closest reference gadget. Read `references/reference-gadgets.md` to pick one per architecture and board, then `references/create.md`.

Architecture matters: gadget content (shim, grub, u-boot, firmware) is per-arch. A gadget must match the model's `architecture`. For amd64 and generic arm64 UEFI boards, use the `pc` gadget (tracks 24/26 ship both arches). For Raspberry Pi, use `pi` (arm64). Match the track to the model base (core24 → `24`, core26 → `26`).

### 2. Inspect before touching anything

Run `inspect DIR --resolve` and summarise it for the user in plain terms: which volume and image name, each partition and its size, what is auto-connected or preconfigured (with snap names, not just IDs), the cmdline policy, slots, and whether an API key is set. This is the user's "editor view". Mention anything surprising, for example legacy `cmdline.extra`.

### 3. Make the edits

Read `references/operations.md` before the first edit. It has the exact YAML shape and rules for each operation:

1. Partition sizes (`system-seed`, `system-data`; other roles only on explicit request)
2. Volume rename (= image file name)
3. Auto-connections (`connections`)
4. Default configuration (`defaults`, including `system`)
5. Kernel command line (`kernel-cmdline` allow/append/remove)
6. Interface slots (`slots` in snap.yaml)
7. Store API key (`MODEL_APIKEY` + `prepare-device` hook) → `set-apikey`
8. Snap name and version
9. Beyond Gadget Editor: add or remove partitions, boot-asset content, `update.edition`, `device-tree`, hooks. See `references/gadget-yaml.md`.

Edit the YAML files as text with the Edit tool and make the smallest change that does the job. Gadget files carry comments explaining odd sizes and types. Keep the comments, key order and indentation, as Gadget Editor's format-preserving engine does: new top-level sections go at the end of the file, use block style (not `{}`/`[]` flow), and remove a section entirely when its last entry is deleted. Never re-serialise a whole file through a YAML dumper.

Users think in snap names, but `defaults` and `connections` need 32-character snap IDs. Run `resolve` on each name and write the ID, with a trailing `# <name>` comment so the file stays readable. If a snap isn't in the global store (brand store or private), ask for its ID.

Coerce `defaults` values like Gadget Editor does. `true`, `false`, `null` and plain numbers become YAML scalars, and other values become strings. Write multi-line values as a `|` block. A dotted key such as `foo.bar.baz` becomes nested maps.

### 4. Validate and show the diff

Run `validate DIR` and fix every ERROR. Explain any WARN to the user rather than silently "fixing" it. Then show `diff -ru DIR.orig/meta DIR/meta` (or the source diff), so the user sees exactly what changed.

### 5. Pack and explain what happens next

Run `pack DIR --out OUT` and report the file path, size and sha256. Then state the consequences, because they're the part people get wrong:

- **The repacked snap is unsigned.** Its store assertions no longer match. Two ways forward:
  - **Local or dev image.** Use a `grade: dangerous` model that references the gadget by name. Build with `ubuntu-image snap model.model --snap <gadget>.snap`. The `ubuntu-core-image` skill handles models and images; hand off to it.
  - **Production.** Upload to the store under a name the brand owns (`snapcraft upload --release=<track>/<risk> file.snap`). Signed or secured models need a store-signed gadget. Uploading and signing are done by the user. Give them the command; don't run store logins, uploads or signing yourself. The `snap-publisher` skill can guide them.
- **First boot only.** `defaults`, `connections` and the API key are applied when the device is seeded. Changing them in a gadget refresh doesn't touch devices already deployed.
- **The partition layout is fixed at install.** Size and offset changes only apply to new installs; a gadget refresh that changes the layout is rejected. Boot-asset content updates reach existing devices only if that structure's `update.edition` is increased.
- **Renaming the gadget** means a new store registration, and the model must reference the new name. Existing devices need a remodel.

## Guardrails

- **API keys are secrets.** Prefer `set-apikey --from-env/--from-file` so the key never appears in the conversation or shell history. Never print it; `inspect` masks it. Warn that the key is stored in plain text inside the snap, so anyone with the `.snap` can read it.
- **Don't sign.** Don't run `snap sign`, `snapcraft login`, `snapcraft upload` or anything that uses the user's keys. Prepare files and hand over exact commands.
- **The original stays untouched.** Edit the unpacked copy. Keep the downloaded `.snap` and `DIR.orig`.
- **Watch the target architecture.** When producing arm64 from an amd64 host, say so and check `architectures` in `meta/snap.yaml`. If the user wants both arches, run two separate fetch/edit/pack passes. One gadget can't serve both.
- **Don't guess.** If `snap pack --check-skeleton` and this skill's notes disagree, `snap pack` wins. If a fact matters (minimum partition size for a specific kernel, a board's boot firmware), say what you're unsure of and how to check it (a boot test in QEMU or LXD for amd64, real hardware for arm64 boards).

## Reference files

- `references/operations.md`: recipes for each Gadget Editor operation, including YAML shapes, validation rules and examples. Read before editing.
- `references/gadget-yaml.md`: full gadget.yaml / snap.yaml reference: structure keys, roles, types, sizes, bootloaders, cmdline semantics, update and refresh rules, amd64 and arm64 layouts.
- `references/reference-gadgets.md`: maintained Canonical gadget repos and store gadgets, with which one to fork for which board.
- `references/create.md`: new gadgets, by forking a binary or from source with snapcraft (including cross-arch), plus a snapcraft.yaml skeleton.
