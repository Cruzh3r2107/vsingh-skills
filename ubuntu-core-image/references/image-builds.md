# Image builds

Build a bootable image only after the model and any system-user chain are signed and verified. For the usual case, a device description to a tested image, use `scripts/image-pipeline`, which builds inside a throwaway LXD VM; see `device-to-image.md`. This page covers building on the host.

**Builder choice.** ubuntu-image reads the gadget's `gadget.yaml` and writes its bootloader `content:` (for pc: shim and grub on ubuntu-seed), so it is the default. imagecraft's `uc-prepare` plugin only fills the seed partition from `snap prepare-image`; imagecraft does not copy gadget content, and its EFI files come from apt packages in a classic rootfs. Treat imagecraft Ubuntu Core images as experimental until a boot test passes.

`uc-prepare-snaps` entries are strings: `name`, `name@channel`, or a local `.snap` path. The seed reaches the image through `organize: {system-seed: (volume/<vol>/ubuntu-seed)}`.

## 1. Scaffold an imagecraft project

```bash
ubuntu-core-image/scripts/scaffold-image \
  --out-dir build/uc-image \
  --model models/my-device.model \
  --gadget-snap downloads/my-device-gadget.snap \
  --platform amd64 \
  --platform arm64 \
  --seed-snap my-app@latest/stable
```

The command:

- extracts `meta/gadget.yaml` with `unsquashfs` and maps every partition's name, role, type, filesystem, and size;
- requires both `system-data` and `system-seed` roles; it does not guess a layout if the gadget is unavailable;
- writes `imagecraft.yaml` with `base: bare`, `build-base: ubuntu@24.04`, one platform per target, volumes, filesystems, and the `uc-prepare` part;
- copies the signed model assertion to `model.assertion`;
- preserves unrelated keys and parts when `imagecraft.yaml` already exists, writing `imagecraft.yaml.bak` first.

Use `--gadget-yaml <file>` instead of a snap during development. For a second gadget, use a separate project directory or pass `--volume` to choose its volume. A channel override (`--channel edge`) is accepted only for a `dangerous` model.

`--seed-snap name@channel` entries become `uc-prepare-snaps`; a local `.snap` path is recorded as a path. A revisions manifest (`--revisions revisions.json`) is copied into the project and referenced as `uc-prepare-revisions`.

Check the generated project when imagecraft is installed:

```bash
ubuntu-core-image/scripts/scaffold-image ... --check
# runs: imagecraft pack --dry-run
```

## 2. Preseeding

Preseeding needs a scoped key provisioned by the broker; the agent never receives private key material or a passphrase. Request/create it in the broker terminal, then:

```bash
ubuntu-core-image/scripts/scaffold-image \
  ... \
  --preseed \
  --preseed-key-alias preseed-build-2026
```

If the broker cannot provide an isolated key, omit `--preseed` and report that the build proceeds without preseeding. Cross-architecture preseeding stops unless `--confirm-cross-arch` is supplied, because AppArmor features and sysfs overlays may not match the target. Review those overrides before confirming.

The generated part includes:

```yaml
uc-prepare-preseed: true
uc-prepare-preseed-sign-key: preseed-build-2026
```

After a build, verify the preseed assertion exists in the seed.

## 3. Build with imagecraft

```bash
ubuntu-core-image/scripts/build-image \
  --builder imagecraft \
  --project build/uc-image \
  --out-dir build/out \
  --json
```

The runner checks `lxc info` before starting. If LXD is missing, not initialized, or inaccessible, it stops and tells the user to run `lxd init --minimal` and join the `lxd` group. It runs `imagecraft pack` in the project, writes `build.log`, discovers the `.img`, and emits `build-record.json` and `build-state.json`.

A failed build keeps the log and state and reports the failing phase; it never reports an image that does not exist.

## 4. ubuntu-image fallback

```bash
ubuntu-core-image/scripts/build-image \
  --builder ubuntu-image \
  --model models/my-device.model \
  --out-dir build/out \
  --snap downloads/my-gadget.snap \
  --assertion models/auto-import.assert \
  --image-size 8G
```

This builds:

```bash
ubuntu-image snap models/my-device.model --snap downloads/my-gadget.snap \
  --assertion models/auto-import.assert -O build/out --image-size 8G
```

Add `--allow-snapd-kernel-mismatch` only after explicitly accepting the version mismatch; it is recorded in the build record.

## 5. Custom snaps and architectures

Local gadget/kernel/app snaps are accepted only for `dangerous` models. The runner inspects each snap with `unsquashfs -cat meta/snap.yaml`, checks its type and architecture against the model, and refuses a `signed` or `secured` model.

Each `--platform` produces one platform entry:

```yaml
platforms:
  arm64:
    build-on: [amd64, arm64]
    build-for: [arm64]
```

Use a gadget revision appropriate for each target. Report one artifact per target; do not reuse an amd64 gadget for arm64.

## 6. Build records and rebuilds

`build-record.json` contains:

- model path and SHA-256;
- exact command line;
- image path and SHA-256;
- local snap paths, names, and types;
- tool versions from `imagecraft --version` and `ubuntu-image --version`;
- builder, duration, and input digest.

Rebuild with the recorded command:

```bash
ubuntu-core-image/scripts/build-image \
  --from-record build/out/build-record.json \
  --project build/uc-image \
  --out-dir build/out-2
```

If the model checksum differs, the rebuild stops and names the differing input. A record cannot reproduce a changed gadget, imagecraft.yaml, or local snap silently.

## 7. Resume and offline builds

`--resume` adds the builder's resume flag and requires a matching input digest. A changed model, `imagecraft.yaml`, or local snap invalidates the checkpoint:

```bash
ubuntu-core-image/scripts/build-image --builder imagecraft \
  --project build/uc-image --out-dir build/out --resume
```

For an air-gapped build, put every model snap and required assertion on disk first and pass `--offline`. The runner lists every missing input before starting:

```bash
ubuntu-core-image/scripts/build-image --builder ubuntu-image \
  --model models/my-device.model --out-dir build/offline \
  --offline --snap /media/archive/my-kernel.snap \
  --snap /media/archive/my-app.snap \
  --assertion /media/archive/auto-import.assert
```

## 8. Outputs

A successful build reports the image path, size, SHA-256, build log, build record, and state file. Keep the record, log, seed manifest, and assertions with the image. The example project is in `examples/uc-image/`.

The current host lacks imagecraft, so `--check` and a real imagecraft build must run on a prepared build host. `ubuntu-image` is available for the fallback path.
