# gadget-snap

Fetch, edit and repack Ubuntu Core gadget snaps: partition sizes, default config, auto-connections, kernel command line, slots, API key.

## Install

```bash
git clone https://github.com/Cruzh3r2107/vsingh-skills.git
ln -s "$PWD/vsingh-skills/gadget-snap" ~/.claude/skills/gadget-snap
sudo apt install python3-yaml squashfs-tools
```

## Use

In Claude Code:

```
/gadget-snap resize ubuntu-seed of the pc gadget 24/stable amd64 to 3G
```

1. Claude downloads the gadget and shows its layout.
2. Claude makes the edit, validates it and shows the diff.
3. Claude packs a new `.snap` and gives you the path.

The new gadget is unsigned: use it with a `dangerous` model (the `ubuntu-core-image` skill does this for you).
