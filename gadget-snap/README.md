# gadget-snap

Change an Ubuntu Core gadget without rebuilding it from source.

```
/gadget-snap resize ubuntu-seed of the pc gadget 24/stable amd64 to 3G
```

## What happens

1. **Fetch** — Claude downloads the gadget (any architecture) and checks its checksum.
2. **Show** — Claude shows the layout: partitions, defaults, connections, kernel command line.
3. **Edit** — Claude makes the smallest change and keeps comments and formatting.
4. **Check** — Claude validates and shows you the diff.
5. **Pack** — Claude builds a new `.snap` and gives you the path.

```
store gadget ─▶ unpack ─▶ edit gadget.yaml ─▶ validate + diff ─▶ new <gadget>.snap
```

## What it can change

1. Partition sizes (`ubuntu-seed`, `ubuntu-data`)
2. First-boot snap config (`defaults`) and auto-connections
3. Kernel command line (allow / append / remove)
4. Interface slots (gpio, i2c, spi, serial-port, pwm) and the store API key
5. Gadget name, version, and image file name

## Install

```bash
git clone https://github.com/Cruzh3r2107/vsingh-skills.git
ln -s "$PWD/vsingh-skills/gadget-snap" ~/.claude/skills/gadget-snap
sudo apt install python3-yaml squashfs-tools
```

## Good to know

- **The new gadget is unsigned** → use it in a `dangerous` model. The [ubuntu-core-image](../ubuntu-core-image/README.md) skill does this for you.
- **For a `signed` model** → upload the gadget under a store name you own.
- **Partition sizes are fixed at install** → changes only reach new devices.
- **API keys** → read from an env var or file, never printed.
