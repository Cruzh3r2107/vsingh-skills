# Reference gadgets (store + GitHub), checked 2026-12-09

Rerun `gadget_tool.py channels <name>` for live data. Tracks map to Ubuntu Core releases: `24` → core24, `26` → core26. Tracks with dots (`classic-24.04`) are for classic Ubuntu images; `channels` hides them unless you pass `--all-tracks`.

## Store gadgets (type: gadget)

| Snap | Publisher | Stable tracks : arches | Use for |
|---|---|---|---|
| `pc` | Canonical | 20: amd64 · 22, 22-fips: amd64, arm64 · **24, 26: amd64, arm64** · classic-*: amd64 | generic x86 PCs/VMs; generic arm64 UEFI (SystemReady) boards and arm64 VMs |
| `pi` | Canonical | 20, 22: arm64, armhf · **24, 26: arm64** | Raspberry Pi 2B/3/4/5, Zero 2 W, CM3/4/5 |
| `pc-desktop` | Canonical | 22, 24: amd64 | Ubuntu Core Desktop |
| `pi-desktop` | Canonical | latest: arm64 | Core Desktop on Pi |
| `azure-gadget` | Canonical | 24, 26: amd64 | Azure VMs |
| `gce-gadget` | Canonical | 24, 26: amd64, arm64 | Google Cloud instances |
| `renesas-rz` | Canonical | 24, 26: arm64 | Renesas RZ boards |
| `dragonwing` | Canonical | **24 only**: arm64 (rev 5) | Qualcomm Dragonwing QCS6490 boards (RB3 Gen2, Thundercomm Rubik Pi 3). UEFI, shim and grub; UFS (4096-byte sectors); `persist` partition; QTEE daemons; `custom-device` slots. Kernel: `dragonwing-kernel` (24 only, 6.8-qcom). No UC26 gadget or kernel yet (Dec 2026). Its binaries need only libc/libstdc++ from the base, so retargeting to core26 works for userspace |
| `xinyi-pc-classic` | Canonical | 22: amd64 | vendor example |
| `pc-nimbus`, `pc-turtlebot-kyrofa`, `test-snapd-pc` | community / test | latest: amd64 | examples only, not for products |
| `pi2`, `pi3`, `cm3`, `dragonboard` | Canonical | legacy (UC16/18) | don't start new work from these |

Most gadgets aren't searchable in the store, so look them up by exact name. A brand's own gadgets live in its brand store, which needs the user's credentials. Ask for the `.snap` file instead.

## Canonical GitHub (maintained, not archived)

| Repo | Branches of interest | Notes |
|---|---|---|
| `canonical/pc-gadget` | `24`, `26` (default 24), `22`, `22-fips`, `20`, `classic-*`, `24-custom-splash` | one tree, `gadget/gadget-amd64.yaml` and `gadget/gadget-arm64.yaml` chosen by `CRAFT_ARCH_BUILD_FOR`; shim/grub from signed Ubuntu packages |
| `canonical/pi-gadget` | `24`, `26` (arm64), `24-armhf`, `26-armhf`, `desktop` | firmware from `linux-firmware-raspi`; `configs/config.txt`, `configs/cmdline.txt`; platforms allow building arm64 on amd64 |
| `canonical/renesas-rz-ubuntu` | | image and gadget definitions for Renesas RZ |
| `canonical/qualcomm-dragonwing-gadget` | | Qualcomm Dragonwing |
| `canonical/risc-v-gadget` | | RISC-V boards (riscv64) |
| `canonical/bluefield-gadget` | | NVIDIA BlueField-3 DPU |
| `canonical/kria-core-gadget` | | AMD/Xilinx Kria (older) |
| `canonical/iot-field-gadget-snap` | | IoT Field team custom gadgets (internal examples) |

## Which one to fork

| Device | Start from |
|---|---|
| x86_64 PC, industrial PC, VM | `pc` 24 or 26, amd64 |
| arm64 board with UEFI firmware (SystemReady, Ampere, many NXP/Qualcomm dev kits with EDK2), arm64 VM | `pc` 24 or 26, arm64 |
| Raspberry Pi | `pi` 24 or 26, arm64 |
| Qualcomm QCS6490 boards (Rubik Pi 3, RB3 Gen2). "Rubik Pi" is **not** a Raspberry Pi | `dragonwing` 24, arm64 (fork and retarget the base for 26; you still need a matching kernel) |
| arm64 board with U-Boot only | the vendor's gadget if one exists (renesas-rz, dragonwing, kria), else `pi` as a u-boot/mbr pattern plus a vendor BSP. Needs real boot work, so say so |
| Cloud | `azure-gadget` / `gce-gadget` |

Forking a binary keeps the vendor's signed boot chain (shim/grub signed by Canonical) intact, which is why it's the fastest safe route for pc-class devices.
