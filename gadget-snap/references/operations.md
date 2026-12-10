# Gadget Editor operations, as edit recipes

Each section maps one Gadget Editor feature to the exact change in the files. The paths below are for a binary (unpacked) gadget. For a **source tree**, use this table instead:

| Item | Binary (unpacked .snap) | Source tree |
|---|---|---|
| gadget.yaml | `meta/gadget.yaml` | `gadget.yaml` (or `gadget-<arch>.yaml` copied by a part), see snapcraft.yaml |
| name, version, slots, hooks env | `meta/snap.yaml` | `snap/snapcraft.yaml` (top-level `name`, `version`/`adopt-info`, `slots:`, `hooks:`) |
| hook scripts | `meta/hooks/<hook>` | `snap/hooks/<hook>` |
| legacy cmdline files | `cmdline.extra` / `cmdline.full` at the snap root | wherever the part installs them |

General rules (these are what the Gadget Editor's YAML service enforces):

- Edit as text, keeping comments, order and indentation. Use the indentation step the file already uses, usually 2.
- New top-level keys go at the **end** of the file. New keys inside a map go after its last entry.
- Use block style only. Never leave an empty `{}` or `[]`. When you remove the last item of a list or map, remove its parent key too: the defaults snap entry, then `defaults` itself; a `kernel-cmdline` sub-list, then `kernel-cmdline` itself; the last connection, then `connections`; the last slot, then `slots`.
- Run `gadget_tool.py validate DIR` after each batch of edits.

---

## 1. Partition sizes

The Gadget Editor only offers resizing for `role: system-seed` (ubuntu-seed) and `role: system-data` (ubuntu-data). Do the same by default. Resize other structures only when the user asks explicitly, and explain the risk.

Edit the `size:` line of the structure, found by its `name:` inside `volumes.<vol>.structure`.

- Accepted forms: whole bytes (`440`), `<n>M` or `<n>G`. Gadget Editor's input box also accepts `K`, `B` and decimals (`1.5G`), but the documented units are bytes, M and G. Convert to these, for example `1.5G` → `1536M`.
- If the structure has a `min-size`, the new `size` must be ≥ `min-size`.
- **ubuntu-seed** holds the recovery systems: the snaps for each seeded system, the kernel, gadget, base and apps. Canonical's pc and pi gadgets use 1200M ("around two seeds to allow for remodeling"). Grow it if the model seeds many or large apps. Estimate: sum the `.snap` sizes in the model ×2, plus EFI assets, plus margin. Don't shrink below the reference size unless the user knows the seed size.
- **ubuntu-data** is the writable partition. In install mode snapd creates it and grows it to fill the disk, so the gadget `size` is mainly the minimum and the size used in the image file. A bigger value makes a bigger `.img` file, not a bigger installed system.
- Sizes are frozen once a device is installed (see gadget-yaml.md §Refresh). Say this when someone resizes a gadget that is already in production.

## 2. Volume rename = image file name

ubuntu-image names the output `<volume-name>.img`. Rename the key under `volumes:` (for example `pc:` → `acme-gw:`) and keep everything below it. Names use `[a-z-]+` per the docs (snapd also accepts digits). Exactly one volume carries `bootloader:`, and a rename doesn't change that. If the gadget has several volumes, ask which one to rename.

## 3. Auto-connections (`connections`)

Shape (top-level in gadget.yaml):

```yaml
connections:
  - plug: <plug-snap-id>:<plug-name>
    slot: <slot-snap-id>:<slot-name>   # optional; omitted = system:<plug-name>
```

- Each side is `<snap-id>:<interface-or-plug-name>`. The snap-id is the 32-char store ID, or the literal `system` (snapd/core slots). If only an interface name is given, Gadget Editor qualifies it as `system:<name>`.
- A snap ID must always come with a name after `:`. Reject `plug: abc...xyz` without one.
- The plug side is almost always an app snap's ID. `plug: system:...` is unusual; warn.
- To connect an app to the gadget's own slot (for example a gpio line), use the **gadget's** snap-id as the slot side: `slot: <gadget-snap-id>:bcm-gpio-17`. A brand-new gadget has no ID until it's registered in the store. Tell the user.
- Applied **once, on first boot**, after seeding. If the plug or slot doesn't exist then, snapd logs and skips it. The snaps must be in the model.
- Removing: delete the list item by index (show the user `inspect`'s `[i]` numbering first). Delete `connections:` when the list becomes empty.

Example, with resolved IDs and readable comments:

```yaml
connections:
  - plug: RmBXKl6HO6YOC2DE4G2q1JzWImC04EUy:modem-manager  # network-manager
  - plug: <my-app-id>:serial                               # my-app
    slot: <this-gadget-id>:uart1                           # this gadget's uart1 slot
```

## 4. Default configuration (`defaults`)

```yaml
defaults:
  system:                         # snapd/core options, like `snap set system ...`
    service.ssh.disable: true
    system.timezone: Europe/Berlin
  <snap-id>:                      # an app snap: what `snap set <snap> ...` would do, at install time
    mqtt:
      broker: tcp://10.0.0.5:1883
    banner: |
      line one
      line two
```

- The key is a 32-char snap-id or `system`. Use `resolve` to turn names into IDs. Gadget Editor's Snap ID field accepts a name and resolves it, and so should you.
- A setting key may be dotted (`foo.bar.baz`). Write it as nested maps, creating levels as needed and appending inside an existing snap-id block rather than creating a second block for the same snap.
- Coerce values: `true`/`false`/`null`/numbers stay unquoted. Multi-line text becomes a `|` literal block. Everything else is a string; quote it if YAML would otherwise misread it (`"on"`, `"0x10"`, `"1e3"`, leading `*`, `:` followed by a space).
- `system` options apply immediately at seeding. App snap values are only seen by snaps whose `configure` or `default-configure` hook reads them. Check that the app documents the key.
- Commonly used `system` keys: `service.ssh.disable`, `service.console-conf.disable`, `system.timezone`, `system.hostname`, `system.power-key-action`, `watchdog.runtime-timeout`, `refresh.timer`, `refresh.retain`, `system.network.disable-ipv6`, `swap.size`, `system.kernel.printk.console-loglevel`. Check the current list in the Ubuntu Core "system options" docs before inventing one.
- Removing: delete one setting (its leaf, then any parents left empty), or the whole snap-id block. Remove `defaults:` when it becomes empty.
- Applied on first boot only.

## 5. Kernel command line (`kernel-cmdline`)

```yaml
kernel-cmdline:
  allow:            # params a user may add later with `snap set system system.kernel.cmdline-append=...`
    - quiet
    - loglevel=*    # '*' only as the whole value
  append:           # always appended to the built-in cmdline
    - console=ttyAMA0,115200
  remove:           # removed from the built-in cmdline
    - console=ttyS0
```

- Gadget Editor builds each entry as `param` or `param=value`. It adds an entry to the end of the chosen list (creating it if needed) and deletes by index, pruning empty lists and then `kernel-cmdline`.
- Wildcard: `param=*` only. `param=a*` is invalid.
- The built-in default is roughly `console=ttyS0 console=tty1 panic=-1` plus snapd's mode arguments. Don't remove `snapd_recovery_mode`-type args.
- Legacy files: `cmdline.extra` (appends) and `cmdline.full` (replaces). A gadget may hold at most one of them, and they shouldn't be mixed with `kernel-cmdline` append/remove. Migrate the content into `append` and delete the file.
- Documented for **GRUB** gadgets (pc). For `piboot` and `u-boot` gadgets (Pi and many arm64 boards), the effective cmdline usually lives in boot assets (for example `boot-assets/cmdline.txt` on pi). Tell the user and edit the asset if that's what they need.
- With TPM-backed FDE on grub, changes made this way stay inside the measured-boot policy. Hand-editing grub.cfg doesn't.

## 6. Interface slots (`slots`, in snap.yaml)

The gadget declares the hardware interfaces it exposes. These live in **`meta/snap.yaml`** (binary) or `snapcraft.yaml` (source), not in gadget.yaml.

```yaml
slots:
  bcm-gpio-17:
    interface: gpio
    number: 529          # sysfs/global gpio number
  i2c-1:
    interface: i2c
    path: /dev/i2c-1
  uart1:
    interface: serial-port
    path: /dev/ttyAMA1
  spidev0:
    interface: spi
    path: /dev/spidev0.0
  pwm0:
    interface: pwm
    chip-number: 0
    channel: 0
```

- Slot name and attribute names: `^[A-Za-z0-9][A-Za-z0-9._-]*$`. The `interface` attribute is required. Other attributes are scalars specific to the interface. Gadget Editor rejects list or map values, so don't use them unless that interface requires it.
- Add a new slot at the end of `slots:` (create the section at the end of snap.yaml). Editing a slot replaces its attributes in place, and attributes you don't set again are dropped. A renamed slot moves to the end. Delete `slots:` when it becomes empty.
- Common attributes: gpio `number`; i2c/spi `path`; serial-port `path` (or `usb-vendor`/`usb-product`/`path` for USB serial); pwm `chip-number` + `channel`; iio `path`; custom-device `custom-device`, `devices`, `files`. Real examples: pi gadget, `bcm-gpio-512..539`, `i2c-0..6`, `spidev*`, `serial*`, `pwm0/1`.
- Gadget slots are auto-connectable only for some interfaces. To connect an app automatically, add a `connections` entry (§3).

## 7. Store API key (`MODEL_APIKEY`)

Gadget Editor's "Store API Key" sets `hooks.prepare-device.environment.MODEL_APIKEY` in snap.yaml and makes sure `meta/hooks/prepare-device` exists (it writes the standard script if missing and never overwrites one that exists). Use:

```bash
python3 gadget_tool.py set-apikey DIR --from-env SERIAL_VAULT_KEY   # or --from-file key.txt, or --clear
```

The standard hook (same as Canonical's pc gadget) does nothing when the key is empty. Otherwise it sets `registration.proposed-serial` (to the date, which is a placeholder; real products should derive a unique serial), `device-service.url=https://serial-vault-partners.canonical.com/v1/` and the `api-key` header. Users with their own serial vault or device service should edit those lines. The key is visible to anyone who has the `.snap`. Source trees: the same structure goes under `hooks:` in snapcraft.yaml, and the script goes in `snap/hooks/prepare-device`.

## 8. Snap name and version

- **name** (`meta/snap.yaml` `name:`): lowercase letters, digits and hyphens, start with a letter, no leading, trailing or double hyphen, max 40. It must be registered by the brand to upload, and the model's `gadget` must match.
- **version**: 1–32 chars of `[A-Za-z0-9:.+~-]`, starting alphanumeric and ending alphanumeric, `+` or `~`, on a single line. Bump it on every repack meant for upload, for example `26-0.1` → `26-0.1+acme1`.
- Output file is `<name>_<version>_<arch>.snap`, where arch is the single `architectures` entry, `all`, or `multi-arch`.
- In a source tree, change `name:` and `version:` in snapcraft.yaml. If `adopt-info` sets the version, change the part that sets it.

## 9. Extras Gadget Editor shows but doesn't edit

Gadget Editor shows other sections read-only. When asked, edit them carefully using `gadget-yaml.md`:
- `content:` entries (boot assets): the source must exist in the gadget tree, or be `$kernel:<ref>` for kernel-provided assets (needs `assumes: [kernel-assets]`). Bump the structure's `update.edition` if the change has to reach deployed devices.
- New partitions: these go **before** ubuntu-boot. ubuntu-data stays last, and nothing goes between boot, save and data.
- `device-tree` / `device-tree-origin` (u-boot boards), `volume-assignments`, `format`.
- Other hooks (`configure`, `install-device`, `prepare-serial`).
