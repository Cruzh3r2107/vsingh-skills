# Image validation

Validation has two gates: offline inspection of the artifact, then checks on a booted target. A skipped hardware check is never a pass.

## Offline inspection

```bash
ubuntu-core-image/scripts/inspect-image build/out/image.img \
  --model models/my-device.model \
  --out reports/offline --json
```

The inspector:

- reads the partition table with `sfdisk`; a truncated or unparsable image fails before any boot attempt;
- extracts each partition to a temporary slice and identifies its filesystem;
- finds the `system-seed` partition by its `snaps`, `assertions`, or `model` entries;
- lists seed snaps and revisions and, with `--model`, checks that every model snap is present.

It does not require root and does not mount the image. Large images use per-partition temporary copies, so keep free temporary space or use a build host with room.

## Boot validation in QEMU

```bash
ubuntu-core-image/scripts/boot-image build/out/image.img \
  --architecture amd64 \
  --serial-log reports/serial.log \
  --timeout 180 --json
```

The runner starts `qemu-system-<arch>` with the image as a raw virtio drive under QEMU's `-snapshot` overlay, captures serial output, and waits for an SSH banner or boot marker on a dynamically allocated port. The image file is not modified. On timeout it terminates QEMU, keeps the serial log, and prints the last boot lines. amd64 uses OVMF when present; arm64 needs a supported `virt` machine and firmware. A UC installer image may stop at its GRUB install menu without a seeded system user; that is reported from the serial log rather than treated as SSH readiness. If the target cannot boot in QEMU, use the hardware handoff instead.

## Live checks over SSH

```bash
ubuntu-core-image/scripts/validate-image \
  --host ubuntu@192.0.2.10 \
  --model models/my-device.model \
  --key ~/.ssh/validation \
  --user operator \
  --console-conf no \
  --build-record build/out/build-record.json \
  --out reports/device --json
```

The command is non-destructive and read-only:

- `snap model --assertion` is compared with the signed model's brand, model, series, base, grade, and architecture;
- `snap list --json` checks every model snap and compares revisions with the build record;
- `snap services --json` reports failed or inactive services;
- `snap refresh --list` checks store connectivity without applying refreshes; the store/brand is checked against the model;
- `journalctl -k` (falling back to `dmesg`) is scanned for AppArmor and seccomp denials, grouped by snap and operation with suggested interfaces;
- `getent passwd <user>` checks a seeded user and `systemctl is-active console-conf` checks onboarding.

SSH uses `BatchMode=yes` and `StrictHostKeyChecking=accept-new`. Provide a key with `--key`; never place a password or private key in the command line history.

The reports are written as `validation-report.json` and `validation-report.md`. Required failures exit non-zero. Optional checks (revision drift, service health, denial scan) still appear in the report but do not by themselves fail the run.

## Hardware handoff

When QEMU cannot represent the target, write a bundle:

```bash
ubuntu-core-image/scripts/hardware-handoff build/out/image.img \
  --out-dir reports/handoff \
  --json
```

The bundle contains the image path and SHA-256, exact `dd` flash commands with a placeholder device, boot markers, and the post-boot command list. It never selects a block device automatically. The operator must confirm the device with `lsblk` and obtain a second confirmation before flashing.

## Limitations

- Offline inspection validates structure and seed content, not bootability or cryptographic trust.
- The live checks require SSH access, a reachable device, and an image that completed first boot.
- QEMU support depends on the gadget, firmware, and kernel; a failed boot in QEMU does not prove the image is bad on hardware.
- Denial suggestions identify likely interfaces, not a guaranteed fix. Confirm the snap's intended function before connecting an interface.
- Store checks list refreshes only; applying updates is outside validation and outside this skill.

Run `scripts/preflight --pretty` first and read `references/environment.md` for missing tools. The current host has QEMU and `sfdisk`; real hardware checks require a device and credentials supplied by the user.
