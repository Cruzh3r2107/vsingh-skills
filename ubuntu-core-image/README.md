# ubuntu-core-image

Turn a device description into a signed, built and boot-tested Ubuntu Core image.

You get three files: `<name>.json` (model), `<name>.model` (signed by you), `<name>.img`.

## Install

```bash
git clone https://github.com/Cruzh3r2107/vsingh-skills.git
ln -s "$PWD/vsingh-skills/ubuntu-core-image" ~/.claude/skills/ubuntu-core-image
sudo apt install python3-yaml squashfs-tools mtools e2fsprogs qemu-utils zstd jq
sudo snap install lxd && lxd init --minimal
```

## Use

In Claude Code:

```
/ubuntu-core-image create a uc24 image for a pc with mosquitto and node-red
```

1. Claude shows a plan. Reply `yes` or change it.
2. Claude asks for your account ID (`snapcraft whoami`).
3. You sign: `snap sign -k <key-name> <name>.json > <name>.model`
4. Claude builds the image with ubuntu-image (or imagecraft) in an LXD VM, boots it in another, and gives you the `.img`.

Claude never signs anything; you run the `snap sign` command yourself.

## Needs

- A Snap Store account with a registered key (`snap keys`, `snapcraft keys`)
- About 10 GB free disk
- `gadget-snap` skill, if the image needs a changed gadget (bigger seed, defaults, connections)
