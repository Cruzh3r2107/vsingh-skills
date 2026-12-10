# Creating a new gadget

There are two routes. Choose with the user:

| | A. Fork a binary (Gadget Editor style) | B. Build from source (snapcraft) |
|---|---|---|
| Speed | minutes, no build | needs snapcraft + LXD (or remote build) |
| Cross-arch | trivial: fetch the other arch | `platforms` build-for, LXD/QEMU, or `snapcraft remote-build` |
| Boot assets | keeps Canonical-signed shim/grub/firmware as shipped | pulled fresh from Ubuntu archive at build |
| Reproducible/CI-friendly | no (hand-edited tree) | yes, keep in git |
| Best for | prototypes, PoCs, quick customisation of pc/pi | products, anything you'll maintain and refresh |

## A. Fork a binary

```bash
G=<skill-dir>/scripts/gadget_tool.py
python3 $G channels pc --arch arm64
python3 $G fetch pc --channel 26/stable --arch arm64 --dest gadget-work
python3 $G unpack gadget-work/pc_<rev>_arm64.snap --dest gadget-work/acme --keep-original
# edit name/version/summary in meta/snap.yaml, then gadget.yaml as needed (operations.md)
python3 $G validate gadget-work/acme
python3 $G pack gadget-work/acme --out gadget-work/out
diff -ru gadget-work/acme.orig/meta gadget-work/acme/meta
```

Always rename (`name:`) and bump `version` for a fork that'll be uploaded. The brand can't upload under `pc`. Update `summary`/`description` too.

For **both amd64 and arm64**, repeat with `--arch amd64` into a second directory and apply the same edits. The amd64 pc layout has two extra structures (mbr, BIOS Boot), so structure indexes differ. Edit by `name:`, not by index.

## B. Build from source

```bash
git clone -b 26 https://github.com/canonical/pc-gadget acme-gadget     # or canonical/pi-gadget
cd acme-gadget
# edit snapcraft.yaml: name, version, summary, slots, hooks; gadget/gadget-<arch>.yaml
snapcraft pack                                 # native arch, in LXD
snapcraft pack --build-for=arm64               # if platforms allow amd64 → arm64 (pi-gadget does)
snapcraft remote-build                         # Launchpad builders; needs the user's Launchpad login → user runs it
```

- pc-gadget copies `gadget/gadget-${CRAFT_ARCH_BUILD_FOR}.yaml` to `gadget.yaml` at build time. **Edit the per-arch files**, not the generated `gadget.yaml`.
- The pc-gadget `snapcraft.yaml` has no `platforms:`, so it builds for the host arch. To get arm64 from an amd64 host, add `platforms` with `build-on: [amd64]` / `build-for: [arm64]` (the parts use `CRAFT_ARCH_BUILD_FOR`), or build on arm64 or with remote-build.
- pi-gadget already declares `rpi-amd64: build-on amd64, build-for arm64`.
- Don't commit a real `MODEL_APIKEY` to a public repo. The pc-gadget comment says so too. Inject it at build time or by repacking.
- `inspect`/`validate` work on the source tree (they read snapcraft.yaml plus the gadget yaml). Run `validate` on the unpacked built snap as well.

### Minimal snapcraft.yaml skeleton (new board, u-boot/piboot style or custom assets)

```yaml
name: acme-gw-gadget
version: '26-1'
summary: Acme gateway gadget
description: Gadget for the Acme gateway (Ubuntu Core 26).
type: gadget
base: core26
confinement: strict
grade: stable
platforms:
  arm64:
    build-on: [amd64, arm64]
    build-for: [arm64]
# assumes: [kernel-assets]          # if gadget.yaml uses $kernel: content
hooks:
  prepare-device:
    environment:
      MODEL_APIKEY: ''
slots: {}                           # remove or fill (operations.md §6)
parts:
  gadget:
    plugin: dump
    source: gadget/                 # gadget.yaml, boot assets, marker file (grub.conf / piboot.conf / uboot.conf)
```

For a grub/UEFI device, don't hand-assemble shim and grub. Fork pc-gadget, because its `boot-assets` part fetches and verifies the Canonical-signed binaries (`sbverify ... 'Canonical Ltd. Secure Boot Signing (2022 v1)'`).

## After either route

1. `validate` → `pack` (route A) or `snapcraft pack` (B).
2. Model: grade `dangerous` for local testing with the local `.snap`. Otherwise register the name and upload, which the user does. Hand off to the `ubuntu-core-image` skill to write the model and build or boot-test the image. amd64 images can be boot-tested in QEMU or LXD VMs. arm64 board gadgets need hardware.
3. Store: `snapcraft register acme-gw-gadget`, `snapcraft upload --release=26/edge acme-gw-gadget_26-1_arm64.snap`. Give these to the user to run.
