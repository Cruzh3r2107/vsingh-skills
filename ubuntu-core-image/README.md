# ubuntu-core-image

Ask for an image in plain words; get three files: `<name>.json`, `<name>.model`, `<name>.img`.

```
/ubuntu-core-image UC24 image for a pc with mosquitto and node-red
```

## What happens

1. **Plan** — Claude picks the reference model, looks up every snap, fills in defaults, and shows one plan. You reply `yes`.
2. **Model** — Claude writes `<name>.json`.
3. **Sign** — you run `snapcraft whoami`, send Claude the ID, then run one command:
   `snap sign -k <key-name> <name>.json > <name>.model`
4. **Build** — Claude builds the image in a reusable LXD VM. `IMAGE READY` prints about 2 minutes in.
5. **Test** — Claude boots the image in a second LXD VM, checks install, run mode, and installed snaps, then deletes the VM.

```
plan ─▶ <name>.json ─▶ you sign ─▶ <name>.model ─▶ build ─▶ boot test ─▶ <name>.img
```

## Install

```bash
git clone https://github.com/Cruzh3r2107/vsingh-skills.git
ln -s "$PWD/vsingh-skills/ubuntu-core-image" ~/.claude/skills/ubuntu-core-image
sudo apt install python3-yaml squashfs-tools mtools e2fsprogs qemu-utils zstd
sudo snap install lxd && lxd init --minimal
```

Check: `ubuntu-core-image/scripts/preflight` prints `ok`.

## You need

1. A Snap Store account with a registered key (`snap keys`, `snapcraft keys`)
2. About 10 GB free disk and KVM
3. The [gadget-snap](../gadget-snap/README.md) skill, only if the gadget must change

## Good to know

- **Local snaps or a changed gadget** → model becomes `dangerous` (development only).
- **No system user** → console-conf is added so someone can log in.
- **System user + `signed` model** → it goes on a USB stick, not in the image.
- **arm64 boards** (Pi, Jetson) → no boot test here; you get a flash-and-check bundle.
- **Builder** → ubuntu-image now; `--builder imagecraft` works for pc and is the planned default.

Claude never signs or reads your keys. You run every `snap sign` yourself.
