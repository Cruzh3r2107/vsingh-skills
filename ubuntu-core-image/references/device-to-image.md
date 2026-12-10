# Device to tested image

Interview (`interview.md`), then two scripts with the user signing in between:

```
interview ─► new-model ─► <name>.json (+ <name>.system-user.json) ─► user signs ─► <name>.model (+ .system-user.assert) ─► image-pipeline ─► <name>.img
```

Deliverables sit at the top of the workspace (`~/uc-images/<name>/` unless `--out-dir` says otherwise); everything else is in `work/`.

| File | Written by | What it is |
| --- | --- | --- |
| `<name>.json` | new-model | Unsigned model, no `authority-id`/`brand-id`; input to `snap sign` |
| `<name>.model` | user | Signed model assertion |
| `<name>.img` | image-pipeline | Bootable image, pulled back sparse |
| `<name>.system-user.json` | new-model | Unsigned system user (only with `--system-user`) |
| `<name>.system-user.assert` | user | Signed system-user + account + account-key chain |
| `work/SIGNING.md` | new-model | Commands the user runs to find a key and sign |
| `work/pipeline.json` | new-model | Reference used, local snap paths and SHA-256s, system-user delivery, notes |
| `work/build-record.json`, `work/build.log` | image-pipeline | Command, tool versions in the builder VM, model and image SHA-256 |
| `work/serial.log` | image-pipeline | Serial console from the boot test |
| `work/<name>.report.json`, `.report.md` | image-pipeline | Every check: passed, failed or skipped |

## 1. Write the model

```bash
scripts/new-model --device <device> --series 24 --name <name> \
  [--snap NAME[@CHANNEL]]... [--local-snap PATH]... \
  [--grade dangerous|signed|secured] [--storage-safety ...] [--no-console-conf] \
  [--out-dir DIR]
```

Devices map to Canonical reference models in `snapcore/models`:

| `--device` | Reference | Notes |
| --- | --- | --- |
| `pc`, `amd64` | `ubuntu-core-<series>-amd64` | UEFI; boot-testable in LXD on an amd64 host |
| `arm64` | `ubuntu-core-<series>-arm64` | generic arm64 UEFI; boot-testable only on an arm64 host |
| `pi`, `raspberry-pi` | `ubuntu-core-<series>-pi-arm64` | hardware handoff only |
| `jetson` | `ubuntu-core-24-tegra-jetson` | hardware handoff only |
| `renesas-rz` | `ubuntu-core-<series>-renesas-rz-arm64` | hardware handoff only |
| `kria` | `ubuntu-core-24-amd-kria-arm64-beta` | hardware handoff only |

Any other reference name (`ubuntu-core-24-amd64-dangerous`) or `--reference-file` also works. `reference-model list` shows them all.

What it does:

- drops identity headers (`authority-id`, `brand-id`, `sign-key-sha3-384`, `revision`) from the reference and sets a fresh `timestamp`;
- resolves each `--snap` against the store for the model's architecture and records its `id` and channel (default: the snap's default track, stable);
- adds a base snap when an app needs a different one (for example `core22` or `core26` in a `core24` model);
- reads each `--local-snap` with `unsquashfs`, checks its architecture, and adds it with no `id`; a local gadget, kernel, base or snapd snap replaces the reference one of that type;
- fills in missing snap IDs from the store for `signed` and `secured` grades;
- makes sure someone can log in: without `--system-user`, console-conf is added if the reference lacks it and `--no-console-conf` is refused;
- with `--system-user`, writes `<name>.system-user.json` (`series: ["16"]`, `models: [<name>]`, username, email, display name, the pasted SSH public keys, and a `since`/`until` window, 365 days by default) and records whether it will be seeded or go on USB;
- checks that the snaps fit the gadget's `ubuntu-seed` partition (store download sizes + 64 MiB for boot files + 10%), reading `meta/gadget.yaml` from the local gadget or the store revision on the model's channel; when they do not fit it writes nothing and exits 3 with the size to set, to be done with the gadget-snap skill (`--skip-seed-check` to bypass);
- validates the result and refuses to overwrite an existing `<name>.json` without `--force`.

### System users and console-conf

| Model grade | System user reaches the device by | Why |
| --- | --- | --- |
| `dangerous` | the image: `ubuntu-image --assertion` writes it to `systems/<label>/auto-import.assert` and snapd creates the user at first boot | snapd seeds system users only for dangerous models (`seed/seed20.go`, `image/image_linux.go`) |
| `signed`, `secured` | a USB stick holding `auto-import.assert`, inserted at first boot | snapd refuses a seeded system user for these grades |

A seeded system user cannot carry a password (snapd rejects it at build time), so this flow takes SSH public keys only. Keep console-conf with a USB-delivered user unless the user accepts that the device is unreachable without the stick.

### Grades

| Grade | Store snaps | Local snaps | Channel overrides | Typical use |
| --- | --- | --- | --- | --- |
| `dangerous` | yes, IDs optional | yes | yes | development, local or unpublished snaps |
| `signed` | yes, IDs required | no | no | production without FDE requirement |
| `secured` | yes, IDs required | no | no | production; FDE required, `storage-safety` cannot be `unencrypted` |

The grade defaults to `dangerous` when any local snap is given, otherwise `signed`. Asking for `signed` or `secured` with local snaps is an error, not a silent downgrade.

A dangerous model's image is for development. Say so when reporting it.

## 2. Hand off for signing

Two steps, `snap` and `snapcraft` commands only:

1. Show the snap table and notes, then `snap keys` / `snapcraft keys`: any key name in both lists is used as-is (`snap create-key` / `snapcraft register-key` only if none is), and `snapcraft whoami`. Wait for the account ID.
2. Rerun `new-model` with the same answers plus `--account-id <id> --force`. The JSON now carries `authority-id`, `brand-id` and a timestamp later than the key, so signing is the documented `snap sign -k <key-name> <name>.json > <name>.model`. With a system user, add `snap sign` for the user JSON and two `snap known --remote ... >> <name>.system-user.assert` lines for the account and account-key. Show these from `work/SIGNING.md` and wait.

If the user creates a new key after step 2, rerun step 2: a model timestamp older than its signing key is rejected on the device.

When the user says it is signed, do not read `SIGNING.md` output they paste back for identity values; `image-pipeline` checks the assertion itself.

## 3. Build, boot and clean up

```bash
scripts/image-pipeline <workspace> [--builder ubuntu-image|imagecraft] [--image-size 8G] \
  [--skip-boot] [--no-secureboot] [--tpm] [--keep-vms] [--force]
```

Phases, each recorded in the report:

1. **verify**: login path exists (console-conf, or a system user); `<name>.model` has a signature block and `sign-key-sha3-384`; `authority-id` equals `brand-id` (the value is not printed); it passes schema validation; and, ignoring identity, timestamp and revision, it is identical to `<name>.json`. Local snaps still exist and still match the SHA-256 recorded by `new-model`. With a system user, `<name>.system-user.assert` must be a system-user, account, account-key chain, signed by the model's brand, without a password, and matching `<name>.system-user.json`; a hand-concatenated file is normalized to one blank line between assertions. Any failure stops before an LXD VM is created.
2. **preflight**: LXD is reachable, `<name>.img` does not already exist (or `--force`), and both the workspace filesystem and the LXD pool have roughly 10 GiB free plus twice the size of the local snaps (`--min-free-gib` to override).
3. **build**: start the reusable `uc-builder` VM, creating it from `ubuntu:24.04` the first time (4 vCPU, 8 GiB, 30 GiB root; `ubuntu-image` and `imagecraft` installed once; `--fresh-builder` recreates it), push the model and local snaps, and run the builder. A VM is used rather than a container because image builds need loop devices and FUSE. The image is tarred sparse in the VM and unpacked sparse on the host, then the builder VM is stopped (kept for the next build).
4. **inspect**: offline partition, filesystem and seed checks (`uc_validate.inspect_image`). Model snaps sit in the seed's `snaps/` as `name_<rev>.snap`; on UC20+ a local snap that is not in the model (`image-pipeline --local-snap`) is seeded under `systems/<label>/snaps/` as `name_<version>.snap` and listed in that system's `options.yaml`. Each local snap gets its own `local-snap-<name>` check, and a seeded system user must appear as `systems/<label>/auto-import.assert`.
5. **boot**: convert the image to qcow2, import it as LXD image `uc-img-*`, start VM `uc-test-*` with secure boot on (`boot.mode=uefi-secureboot` on LXD 6.x, `security.secureboot` on older releases; `--no-secureboot` to turn it off, `--tpm` to add a vTPM so install mode can encrypt), and watch the serial console until it shows install mode (`make system runnable`), run mode (`snapd_recovery_mode=run`) and a console-conf or `login:` prompt, or a failure marker (kernel panic, secure boot violation, no boot device, emergency mode). `lxc console --show-log` is container-only and `lxc console` needs a TTY, so one `script`-wrapped attach streams the console for the whole wait and reattaches if a reboot drops it. Some kernels (UC26 `aws-kernel`) go quiet on the serial console after early install; after `--console-quiet` seconds the run-mode check is made on the disk instead (`modeenv` `mode=run`). A full install and first run-mode boot takes about two minutes on a laptop.
6. **post-boot**: wait `--settle` seconds (default 90) for first-boot seeding, stop the test VM, `lxc export` it, unpack its disk sparse, copy out the `ubuntu-data` partition and read it with `debugfs`: `state.json` must say `"seeded": true`, `/var/lib/snapd/snaps` must hold every required model snap and every local snap, and a seeded system user must be in `/var/lib/extrausers/passwd`. Skipped with `--tpm` (encrypted data) or `--no-post-boot`.
7. **cleanup**: delete the test VM and the imported image, then list again to confirm none remain. Runs even when an earlier phase fails, unless `--keep-vms`.

### Builders

**ubuntu-image is the default for now**: it lays the image out straight from the gadget's `gadget.yaml`. **imagecraft** (`--builder imagecraft`) is the planned main builder. Following imagecraft's "craft a Core image" how-to, the pipeline downloads the model's gadget in the builder VM, copies its `volumes` into `imagecraft.yaml` keeping only `name`, `role`, `type`, `filesystem` and `size`, adds one `uc-prepare` part (seed organised into `ubuntu-seed`), and runs `imagecraft pack --destructive-mode` (the builder is Ubuntu 24.04, matching `build-base: ubuntu@24.04`). Three adjustments make the result install, each needed for the pc gadget and verified by boot test:

1. The gadget's raw `BIOS Boot` region is kept (as `bios-boot`, role `system-boot`, never formatted) so `ubuntu-seed` sits at the 2 MiB offset the gadget declares; the 440-byte `mbr` structure is dropped (imagecraft writes the MBR).
2. After packing, partitions imagecraft had to rename (lowercase only) get their gadget names back with `sfdisk --part-label`, because snapd matches disk partitions to the gadget by name.
3. The GPT `first-lba` is rewritten from 2048 to 34 (as ubuntu-image writes it); otherwise, once the disk is grown at install, snapd cannot place `ubuntu-data` at the end.

Fixes 1–3 work around imagecraft 1.1.0 behaviour (raw partitions are on `latest/edge` via #523/#544; names and first-lba are not reported upstream yet). Make imagecraft the default once they are fixed upstream or the workarounds are accepted.

### What the boot test does not cover

Ubuntu Core images have no LXD agent, so `lxc exec` cannot open a shell in the test VM, and the pipeline does not log in to the device (no SSH keys or passwords are seeded for testing). The post-boot disk read covers seeding, installed snaps and the system user; service state, store reachability and AppArmor denials need a running shell and are recorded as **skipped** with that reason.

## Failures

- **verify fails**: report which check and stop. A `matches-request` failure means the human signed a different JSON; re-sign, do not edit the `.model`.
- **disk space**: report both numbers. Do not lower `--min-free-gib` without the user agreeing.
- **build fails**: the tail of the builder output is printed and the full log is in `work/build.log`. Store download hiccups are retried twice automatically; the builder VM is stopped, not deleted.
- **boot fails**: report which markers were seen and the serial tail. Secure boot violations on custom gadgets usually mean an unsigned bootloader; retry with `--no-secureboot` only if the user agrees and record it.
- **interrupted run**: `scripts/lxd-cleanup` lists what was left; `scripts/lxd-cleanup --delete` removes test VMs and images and keeps the reusable builder; add `--include-builder` to remove it too.

### Timing

| Phase | First build | Later builds |
| --- | --- | --- |
| Builder VM ready | ~5–7 min (launch, apt, ubuntu-image, imagecraft) | ~30 s (start the stopped `uc-builder`) |
| ubuntu-image (imagecraft: ~1 min) | 1–3 min | 1–3 min |
| `IMAGE READY` printed | ~10 min | ~4 min |
| Boot test + disk read | ~5–6 min | ~5–6 min |

The image is usable as soon as `IMAGE READY` prints; the boot test reports after.
