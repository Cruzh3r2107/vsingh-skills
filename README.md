# vsingh-skills

Claude Code skills that turn "I want an Ubuntu Core image for this device" into a signed, tested image.

```bash
git clone https://github.com/Cruzh3r2107/vsingh-skills.git
ln -s "$PWD/vsingh-skills/ubuntu-core-image" ~/.claude/skills/ubuntu-core-image
ln -s "$PWD/vsingh-skills/gadget-snap" ~/.claude/skills/gadget-snap
```

## Skills

| Skill | Use it to |
| --- | --- |
| [ubuntu-core-image](ubuntu-core-image/README.md) | Go from a device description to a signed, built and boot-tested image |
| [gadget-snap](gadget-snap/README.md) | Change a gadget: bigger seed, defaults, auto-connections, kernel command line |

## How they fit

```
you: "UC24 image for a pc with mosquitto"
        │
        ▼
ubuntu-core-image ── plan ──▶ you say yes
        │
        ├── seed too small / gadget change? ──▶ gadget-snap ──▶ repacked gadget
        │
        ▼
<name>.json ──▶ you run `snap sign` ──▶ <name>.model
        │
        ▼
build in LXD VM ──▶ boot test in LXD VM ──▶ <name>.img
```

You always sign. Claude never touches your keys.
