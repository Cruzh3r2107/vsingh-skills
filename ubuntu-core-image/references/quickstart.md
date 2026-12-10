# Quick start

This is the shortest path from a device intent to a signed model. The broker is a separate trust domain; do not run signing commands in the agent session.

## 1. Prepare the host

```bash
ubuntu-core-image/scripts/preflight --pretty
ubuntu-core-image/scripts/isolation-preflight --json
```

Stop if isolation is not `ok: true`. A host where the agent user can write `/run/snapd.socket`, read a keyring, or reach store credentials is not an acceptable signing host. The agent only prepares requests.

Initialize a workspace if artifacts should be kept together:

```bash
ubuntu-core-image/scripts/init-workspace uc-build
cd uc-build
```

## 2. Set up the broker (human, separate terminal)

Install the service from `assets/broker/`, copy `policy.example.json` to the broker host, and replace the example profile values. Start the broker as its own user:

```bash
uc-sign-broker check --policy /etc/uc-sign-broker/policy.json
sudo systemctl enable --now uc-sign-broker
uc-sign-broker ping
```

Create or register the profile key in the broker terminal:

```bash
uc-sign-broker key create --profile prod-pi
uc-sign-broker key list --profile prod-pi
```

Agents must not read the broker policy, audit log, keyring, or environment. Approvals are typed by a human into the broker terminal.

## 3. Author a model request

Pick a reference model or start from the minimum fields:

```bash
ubuntu-core-image/scripts/reference-model --list
ubuntu-core-image/scripts/render-model \
  --profile prod-pi \
  --model my-device \
  --architecture amd64 \
  --base core24 \
  --grade dangerous \
  --snap name=my-gadget,type=gadget \
  --snap name=my-kernel,type=kernel \
  --snap name=core24,type=base \
  --snap name=snapd,type=snapd \
  --snap name=my-app,type=app \
  --out models/my-device.request.json
```

```bash
ubuntu-core-image/scripts/validate-model models/my-device.request.json --for-signing
```

The request carries a profile alias, never a raw authority or brand identity.

## 4. Sign with approval

```bash
ubuntu-core-image/scripts/sign-model models/my-device.request.json \
  --profile prod-pi \
  --key-alias prod-pi-key \
  --out-dir models/my-device
```

The client waits for the broker. In the broker terminal, the human runs:

```bash
uc-sign-broker approve --request-id <request-id>
```

Read the broker's own summary and payload hash, then type the full hash. Approval is one-shot and hash-bound. The agent cannot approve.

## 5. Verify and build

```bash
ubuntu-core-image/scripts/verify-assertion models/my-device/my-device.model \
  --key-fingerprint <public fingerprint> \
  --approved-hash <broker-approved hash>
```

Do not build until the assertion matches the request and the broker's approved hash. Then scaffold and build:

```bash
ubuntu-core-image/scripts/scaffold-image \
  --out-dir build/uc-image \
  --model models/my-device/my-device.model \
  --gadget-snap downloads/my-gadget.snap \
  --platform amd64

ubuntu-core-image/scripts/build-image \
  --builder imagecraft --project build/uc-image --out-dir build/out --json
```

If imagecraft or LXD is unavailable, use the ubuntu-image fallback in `references/image-builds.md`.

## 6. Validate

```bash
ubuntu-core-image/scripts/inspect-image build/out/image.img \
  --model models/my-device/my-device.model --out reports/offline --json
```

Boot in QEMU when supported, then run `validate-image` and keep both reports. Use `hardware-handoff` for targets QEMU cannot represent.

## What must not happen

- No `snap sign`, `snap create-key`, or `snapcraft login` in the agent session.
- No private key, passphrase, store token, raw brand identity, or broker policy in chat or logs.
- No approval by the agent, no profile switching to bypass a denial, and no flashing a guessed block device.
- No build from an unverified assertion.
