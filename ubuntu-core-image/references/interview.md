# Plan first, ask only for gaps

Do the research yourself, fill every default, and show the user one plan. Ask only for
facts that cannot be inferred, and only stop on a choice that would break the device.
The user should usually answer once: "yes", or "yes, but change X".

## 1. Infer before asking

From the request alone, plus lookups (store API and `reference-model list`):

| Item | How to fill it | Default |
| --- | --- | --- |
| Reference model | Match named gadget/kernel or device to a Canonical reference: `aws-gadget` → `aws-core-<series>-amd64`, `pi` → `ubuntu-core-<series>-pi-arm64`, … | `ubuntu-core-24-amd64` |
| Release | The series the named gadget/kernel publish (`26/stable` → UC26) | 24 |
| Architecture | From the reference or the gadget's channel map | amd64 |
| Model name | The name the user gave; else derive one from the device | `<device>-<series>` |
| Channels | Reference channels for core snaps; each app snap's default track, stable. A snap with no default track and no `latest/stable` needs an explicit track (pick the one matching the series) | |
| Extra bases | From each app snap's `base` | added automatically |
| Grade | `dangerous` if any local snap or a seeded system user, else `signed` | `signed` |
| Login | console-conf; plus a system user if the user named one | console-conf |
| Encryption | Reference default | reference |
| Output | `~/uc-images/<name>/` | |

## 2. Ask only for real gaps

Ask, in one message, only for what is still unknown and needed:

- a snap that does not exist in the store, or has no channel for the architecture;
- nothing about signing up front: the account ID is asked for at the signing step (`snapcraft whoami`), after the user has a registered key;
- **system user** (only if the user asked for one): username, email, and the SSH public key
  line(s), pasted by the user. Do not read key files yourself. Never accept a private key; if one
  is pasted, refuse it and advise rotating it.

Do not ask about release, encryption, output folder, display name, validity window, or grade
when a default fits. Put them in the plan; the user can change them.

## 3. Stop only on a breaking choice

Ask one yes/no question, with the fix as the default, when the request as given would produce
a device nobody can use:

| Situation | Why it breaks | Offer |
| --- | --- | --- |
| No console-conf and no system user | nobody can ever log in | keep console-conf |
| System user + `signed`/`secured` grade | snapd will not seed it; it needs a USB stick at first boot | `dangerous` (seeded), or keep console-conf as a fallback |
| Cloud target (aws/azure/gce gadget) + USB-delivered user | clouds have no USB | `dangerous` (seeded), or rely on the reference's cloud-init |
| Local snap + `signed`/`secured` grade | refused at build time | `dangerous` |
| `secured` + `unencrypted` | invalid model | `encrypted` |


Not a stop: a **gadget change** (bigger seed because `new-model` exited 3 or the user asked for it, partition sizes, defaults, connections, kernel cmdline). Decide it yourself: grade `dangerous`, gadget repacked by the gadget-snap skill, seed sized to the larger of `new-model`'s suggestion and 3G. State it in the plan. Ask only if the user explicitly asked for `signed`, `secured` or production.

## 4. Show the plan once

```
Model      aws-test  (UC26, amd64, grade dangerous, from aws-core-26-amd64)
Snaps      snapd latest/stable, aws-kernel 26/stable, aws-gadget 26/stable,
           core26 cloud-init/stable, core24 (for vsingh-paperless),
           console-conf 26/stable, vsingh-actual, vsingh-paperless
Login      system user 'ops' built into the image (SSH key, valid 365 days) + console-conf
Output     ~/uc-images/aws-test/{aws-test.json, aws-test.model, aws-test.img}
You sign   aws-test.json -> aws-test.model; aws-test.system-user.json -> aws-test.system-user.assert
Boot test  LXD with --force-boot (aws-gadget is not known to boot in LXD)
Defaults   release, channels, encryption and output folder above: say if any should change
```

On "yes", run `new-model` with exactly this plan. Do not re-ask anything the user already
answered or accepted.
