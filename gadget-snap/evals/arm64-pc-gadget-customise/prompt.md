---
tags: [gadget-snap]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

I need a gadget for an arm64 UEFI gateway box on Ubuntu Core 26. Grab the stock pc gadget for arm64, make ubuntu-data 4G, call the image file acme-gw, auto-connect network-manager's modem-manager plug, disable ssh by default, and add console=ttyAMA0,115200 to the kernel cmdline. Rename it acme-gw-gadget. Give me the .snap.
