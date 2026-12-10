# Environment

## Supported hosts

- Ubuntu 24.04 LTS or 26.04 LTS on amd64 or arm64.
- snapd enabled and reachable through `/run/snapd.socket`.
- At least 20 GiB free for imagecraft, LXD, and image artifacts.
- Network access to the Snap Store for public snap downloads, unless the build is offline.
- A signing broker reachable from the human's session, not from the agent's.

Cross-architecture builds need LXD. QEMU validation needs the QEMU system emulator for the target architecture and the matching firmware. Hardware validation needs physical access or a serial console.

## Agent and broker isolation

Run the agent as an unprivileged identity that cannot read the signing keyring or store credentials, cannot write the snapd socket, and cannot modify the broker's policy or audit log. A container or a dedicated Unix user is the normal way to do this. The broker runs under a different identity, owns the key material and policy, and requires approval that the agent cannot satisfy.

The skill can detect obvious mistakes, such as a readable keyring path or store variables in its environment, but it cannot sandbox itself. If the boundary is not deployed, stop before requesting a signature. Do not fall back to direct `snap sign`.

## Tools

| Tool | Needed for | Install |
| --- | --- | --- |
| snapd and snap | snap metadata, local device checks | `sudo apt install snapd` |
| imagecraft | preferred image builds | `sudo snap install imagecraft --classic` |
| ubuntu-image | fallback image builds | `sudo snap install ubuntu-image --classic` |
| LXD | imagecraft isolation and cross-builds | `sudo snap install lxd` |
| QEMU | local boot validation | `sudo apt install qemu-system-x86 qemu-system-arm qemu-efi-aarch64 ovmf` |
| mkpasswd | preferred password hashing for removable-media users | `sudo apt install whois` |
| OpenSSL | SHA-512 crypt fallback, checksums, key inspection | `sudo apt install openssl` |
| sfdisk, unsquashfs | image partition inspection, gadget extraction | `sudo apt install fdisk squashfs-tools` |
| mtools, e2fsprogs | FAT/ext4 seed inspection | `sudo apt install mtools e2fsprogs` |
| OpenSSH client | live device validation | `sudo apt install openssh-client` |
| signing broker | model and system-user signatures | deployed separately; see `signing-broker.md` |
| Python 3 with PyYAML | model assertion block parsing | `sudo apt install python3-yaml` |

Initialize LXD once:

```bash
sudo lxd init --minimal
sudo usermod -aG lxd "$USER"
```

Log out and back in after changing group membership. Confirm access with `lxc info`.

Install the optional snapcraft CLI only when the human needs store administration outside this skill:

```bash
sudo snap install snapcraft --classic
```

## Broker configuration

The broker client looks for the broker binary through `UC_SIGN_BROKER_BIN` and the local socket through `UC_SIGN_BROKER_SOCKET`. Profile aliases are selected per request; the broker resolves the brand, store, and key. Never place a profile's raw identities or credentials in the workspace.

## Reduced capability

| Missing capability | What still works | What stops |
| --- | --- | --- |
| Broker | Reference discovery, model authoring, validation, seed sizing, image project scaffolding | All signing, system-user chain signing, preseed key provisioning |
| snapd socket | Cached or user-supplied snap metadata, explicit model fields | Store lookups, live device checks, snapd-backed verification |
| imagecraft or LXD | ubuntu-image fallback builds, offline image inspection | imagecraft builds, cross-architecture builds that need LXD |
| QEMU | Offline inspection, hardware handoff bundle | Local boot validation |
| mkpasswd | SHA-512 crypt through the OpenSSL fallback; SSH-key system users | Password-based users when OpenSSL is also missing |
| Network | Offline builds with local snaps and assertions | Store downloads and store connectivity checks |

## Preflight

```bash
ubuntu-core-image/scripts/preflight --pretty
ubuntu-core-image/scripts/preflight --require snap --require imagecraft --require uc-sign-broker
```

The report lists each tool's availability, path, and version, the snapd socket state, and warnings. A non-zero exit means a required tool is missing. A writable snapd socket or a missing PyYAML module appears as a warning; both block model parsing or signing work in an isolated session. Read the report before claiming a phase can run.
