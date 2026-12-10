# gadget.yaml and gadget snap.yaml reference

Sources: Ubuntu Core docs "Gadget snap format" (documentation.ubuntu.com/core/reference/gadget-snap-format/), the snapcraft gadget schema reference, "Modify kernel options", "Gadget boot assets", and the shipped `pc` 24/26 and `pi` 26 gadgets (checked Dec 2026). If this file and `snap pack --check-skeleton` disagree, trust `snap pack`.

## Contents
1. Files in a gadget
2. Top-level keys
3. Volumes
4. Structures
5. Ubuntu Core (UC20+) partition rules
6. Reference layouts: amd64, arm64 UEFI, Raspberry Pi
7. defaults / connections / kernel-cmdline semantics
8. snap.yaml for gadgets
9. Refresh, remodel and update rules

## 1. Files in a gadget

| File | Purpose |
|---|---|
| `meta/snap.yaml` | `type: gadget`, name, version, base, architectures, `slots`, `hooks` env, `assumes` |
| `meta/gadget.yaml` | layout and device policy (this document) |
| `meta/hooks/prepare-device` | device registration and serial (optional) |
| `meta/hooks/configure`, `install-device`, `prepare-serial` | optional hooks |
| `grub.conf` / `piboot.conf` / `uboot.conf` (`u-boot.conf`) | empty marker telling snapd which bootloader |
| `cmdline.extra` or `cmdline.full` | legacy static cmdline (at most one) |
| boot assets | shim/grub EFI binaries (pc), `boot-assets/` firmware + `config.txt` + `cmdline.txt` (pi), `mbr.img` (pc amd64) |
| `cloud.conf` | optional; cloud-init is disabled if missing (not for production) |

## 2. Top-level gadget.yaml keys

| Key | Notes |
|---|---|
| `volumes` | **required**. Map: volume-name → volume |
| `defaults` | map `<snap-id>` or `system` → settings. First boot only. `system` since snapd 2.33 |
| `connections` | list of `{plug, slot?}`. First boot only. Since 2.34 |
| `kernel-cmdline` | `allow` / `append` / `remove` lists |
| `device-tree`, `device-tree-origin` | u-boot boards: dtb name, and whether it comes from `gadget` or `kernel` |
| `format` | int, default 0 |
| `volume-assignments` | list of `{assignment-name, assignment: {<vol>: {device: /dev/disk/by-path/...}}}`, which picks a disk per volume on multi-disk devices |

## 3. Volumes

| Key | Values |
|---|---|
| (key) | volume name → output `<name>.img`. Use `[a-z-]+` |
| `schema` | `gpt` (default), `mbr`, `mbr,gpt`, `emmc` (boot0/boot1 raw images only) |
| `bootloader` | `grub`, `u-boot`, `piboot`, `android-boot`, `lk`. **Exactly one volume** sets it |
| `id` | GPT disk GUID or 2-hex MBR id (optional) |
| `partial` | list (`schema`, `structure`, `filesystem`, `size`) of parts left for the installer to decide (newer snapd) |
| `structure` | **required** list |

## 4. Structures

| Key | Notes |
|---|---|
| `name` | GPT partition name (≤36 chars); must be unique |
| `filesystem-label` | defaults to name; unique |
| `type` | **required**. GPT GUID, 2-hex MBR type, hybrid `XX,GUID` (for `mbr,gpt` or arch-neutral gadgets), `mbr` for the MBR area, or `bare` (raw, no partition) |
| `role` | `mbr`, `system-seed`, `system-seed-null`, `system-boot`, `system-save`, `system-data`, plus u-boot/lk roles `system-boot-image`, `system-boot-select`, `system-boot-state`, `system-recovery-select`, `system-recovery-image` |
| `size` | **required**. Bytes, `<n>M`, `<n>G`. Upper bound and default |
| `min-size` | lower bound, used to stay compatible with older layouts (pc 26 ubuntu-save: `min-size: 16M`, `size: 32M`) |
| `offset` | default: right after the previous structure. First partition usually at `1M` |
| `offset-write` | `[<name>+]<bytes>`: writes this structure's offset into another location (MBR-era boards) |
| `filesystem` | `none` (default), `vfat`, `ext4` (also `vfat-16`/`fat16`, `vfat-32`) |
| `content` | list of `{source, target}` (filesystem structures; dirs end with `/`; `$kernel:<ref>/...` for kernel assets) or `{image, offset?, size?}` (bare/raw) |
| `update` | `{edition: <int>, preserve: [paths]}`: content changes reach devices only if `edition` increases |
| `id` | GPT partition GUID (not for MBR) |

Common type values:

| Use | GPT GUID | MBR |
|---|---|---|
| EFI System (ubuntu-seed on UEFI) | `C12A7328-F81F-11D2-BA4B-00A0C93EC93B` | `EF` |
| Linux filesystem (boot/save/data) | `0FC63DAF-8483-4772-8E79-3D69D8477DE4` | `83` |
| BIOS boot (legacy grub, amd64 only) | `21686148-6449-6E6F-744E-656564454649` | n/a |
| FAT32 LBA (pi seed/boot) | n/a | `0C` |

## 5. Ubuntu Core (UC20+) partition rules

| Partition | Role | FS | Notes |
|---|---|---|---|
| ubuntu-seed | system-seed | vfat (UEFI ESP on pc) | recovery systems + boot assets; read-only at runtime. Reference 1200M |
| ubuntu-boot | system-boot | ext4 (grub), vfat (piboot/u-boot) | run-mode kernel; reference 750M (~300M is enough on new installs) |
| ubuntu-save | system-save | ext4 | device identity/keys; required with FDE; 16–32M |
| ubuntu-data | system-data | ext4 | writable; **must be last**; grown to fill the disk at install |

- `system-seed`, `system-boot` and `system-data` are required on UC20+. `system-save` is optional when there is no encryption. The pi gadget comments say it can be dropped there, because MBR only has 4 primary partitions.
- Extra partitions go **before** ubuntu-boot. Nothing goes between boot, save and data.
- Labels and names must be unique. snapd finds partitions by label or partlabel.
- FDE (TPM on amd64, or the arm64 FDE hooks) encrypts ubuntu-save and ubuntu-data. The layout itself doesn't change.

## 6. Reference layouts

**amd64 (`pc`, track 24/26):** gpt, grub. `mbr` (type mbr, 440, `mbr.img`) → `BIOS Boot` (1M at offset 1M) → ubuntu-seed (vfat, ESP GUID, 1200M, shim/grub/fb/boot.csv → `EFI/ubuntu`, `EFI/boot`) → ubuntu-boot (ext4, 750M, `grubx64.efi` → `EFI/boot/`) → ubuntu-save (ext4, 32M, min 16M) → ubuntu-data (ext4, 1G).

**arm64 UEFI (`pc`, track 24/26, arm64):** gpt, grub. No mbr or BIOS boot structures. ubuntu-seed (type `EF,C12A…`, `grubaa64.efi`, `shimaa64.efi`, `fbaa64.efi`, `bootaa64.csv`) → ubuntu-boot (`83,0FC6…`) → ubuntu-save → ubuntu-data. Types are hybrid so the same layout works under mbr tools.

**Raspberry Pi (`pi`, track 24/26, arm64):** mbr, `bootloader: piboot`, `assumes: [kernel-assets]`. ubuntu-seed (vfat `0C`, 1200M, content `$kernel:dtbs/dtbs/overlays/` → `/overlays`, `boot-assets/` → `/`) → ubuntu-boot (vfat `0C`, 750M) → ubuntu-save (ext4) → ubuntu-data (ext4, 1500M). Boot config lives in `boot-assets/config.txt` and `cmdline.txt`. Many gadget slots (gpio, i2c, spi, serial-port, pwm).

## 7. defaults / connections / kernel-cmdline semantics

- **defaults**: system keys behave like `snap set system k=v` at seeding. App keys are given to that snap's install-time `configure` / `default-configure` hook. They're ignored on gadget refresh and remodel.
- **connections**: `plug: <id>:<plug>`, `slot: <id>:<slot>` (default `system:<plug>`). Made after seeding on first boot. A missing plug or slot is logged and skipped. Gadget refresh doesn't re-apply.
- **kernel-cmdline**:
  - `allow`: what `snap set system system.kernel.cmdline-append=...` may add later (`param`, `param=value`, `param=*`).
  - `append` / `remove`: static changes to snapd's built-in cmdline.
  - `system.kernel.dangerous-cmdline-append` bypasses the allow list (meant for dangerous models).
  - A reboot is needed to apply changes.
  - Documented for GRUB.
  - Legacy `cmdline.extra` / `cmdline.full` files: at most one, and don't mix them with append/remove.

## 8. snap.yaml for gadgets

```yaml
name: acme-gw-gadget
version: 26-1
summary: Acme gateway gadget      # ≤78 chars
description: |
  ...
type: gadget
base: core26                      # match model base
architectures: [arm64]            # exactly the target arch
assumes: [snapd2.63]              # pc 26 (shim 15.7); pi uses [kernel-assets]
confinement: strict
grade: stable
slots: { ... }                    # optional, see operations.md §6
hooks:
  prepare-device:
    environment:
      MODEL_APIKEY: ''
```

In a source tree, snapcraft generates this from snapcraft.yaml: `platforms` (or `architectures` with `build-on`/`build-for`) becomes `architectures`.

## 9. Refresh, remodel and update rules

- A gadget refresh **can't change** structure count, order, offsets, types, roles or sizes on an installed device. snapd refuses an incompatible layout. A `min-size`/`size` range can keep an older layout compatible.
- Boot-asset `content` is rewritten only if that structure's `update.edition` is higher than on the device. `preserve` keeps listed files.
- `defaults`, `connections` and `prepare-device` apply at first boot (registration). Changes affect new installs only.
- Changing the gadget **name**, or moving to a different brand's gadget, needs a remodel (new model assertion with a higher revision, or a new model).
- Changing seed size for an existing fleet isn't possible. Plan seed headroom (≈2 recovery systems) up front.
