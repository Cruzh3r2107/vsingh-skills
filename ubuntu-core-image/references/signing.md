# Signing and verification

The agent never signs. It prepares an unsigned model, has the broker (§1–5) or the human (§6) sign it, and verifies the returned assertion before a build.

## 1. Inspect the public profile

Read the profile's public metadata without touching the keyring:

```bash
ubuntu-core-image/scripts/key-info --profile prod-pi --json
```

The response contains the profile alias, key alias, public fingerprint, approval mode, and allowed model/grade/source rules. It never contains `authority-id`, `brand-id`, `store`, private keys, or passphrases. A profile with no registered key reports `has_key: false` and signing stops with `key_unavailable`.

## 2. Prepare the unsigned request

```bash
ubuntu-core-image/scripts/render-model \
  --profile prod-pi \
  --model my-device \
  --architecture arm64 \
  --base core24 \
  --grade dangerous \
  --snap name=my-gadget,type=gadget \
  --snap name=my-kernel,type=kernel \
  --snap name=core24,type=base \
  --snap name=snapd,type=snapd \
  --snap name=my-app,type=app \
  --out models/my-device.request.json
```

Validate before submitting:

```bash
ubuntu-core-image/scripts/isolation-preflight --json
ubuntu-core-image/scripts/validate-model models/my-device.request.json --for-signing
```

Do not submit if either command fails. The request contains a profile alias and no identity fields.

## 3. Submit and wait

```bash
ubuntu-core-image/scripts/request-signature models/my-device.request.json \
  --profile prod-pi \
  --key-alias prod-pi-key \
  --out models/my-device.model
```

The client prints the request ID and waits for the broker. It exits non-zero on denial, expiry, timeout, an unavailable broker, a hash mismatch, or an existing output file. It never overwrites a signed artifact.

Use `sign-model` to retain the request, signed assertion, and checksums together and to reuse an unchanged signed result:

```bash
ubuntu-core-image/scripts/sign-model models/my-device.request.json \
  --profile prod-pi \
  --key-alias prod-pi-key \
  --out-dir models/my-device
```

A rerun with the same request hash and a valid signed artifact returns `status: reused` without contacting the broker. A changed request requires a new signature; use `--force` only after reviewing the replacement.

## 4. Approve out of band

The human runs this in the broker terminal, not in the agent session:

```bash
uc-sign-broker approve --request-id <request-id>
```

The broker displays its own model summary, profile, payload hash, and key fingerprint. The human types the full hash. Approval is one-shot, expires, and is bound to that hash. The agent cannot approve through stdin, environment variables, or a claimed prior approval.

## 5. Verify the result

```bash
ubuntu-core-image/scripts/verify-assertion models/my-device.model \
  --key-fingerprint <public fingerprint> \
  --approved-hash <broker-approved hash> \
  --authority-id <expected authority> \
  --brand-id <expected brand>
```

Checks:

- required headers and a non-empty base64 signature block;
- model schema, required snaps, grade, base, and snapshot shape;
- `sign-key-sha3-384` matches the expected public fingerprint;
- `authority-id`/`brand-id` consistency for a self-signed model;
- the payload hash matches the broker's approved hash.

The local verifier does not fetch account keys or prove the signature cryptographically. It catches tampering, wrong keys, missing signatures, and mismatched approvals; signature trust still comes from the broker keyring and the target's assertion verification. Do not describe a structurally valid assertion as cryptographically trusted without that check.

## 6. Human handoff (no broker)

When no broker is set up, the human signs, with `snap` and `snapcraft` commands only.

Step 1, before the JSON carries an identity:

```bash
snap keys                          # local keys: name and SHA3-384
snapcraft keys                     # registered keys; any name in both lists can sign as-is
snap create-key <key-name>         # only if no key is in both lists
snapcraft register-key <key-name>
snapcraft whoami                   # the id: line -> tell the agent
```

Step 2: the agent runs `new-model ... --account-id <id> --force`, which writes `authority-id`, `brand-id` and a fresh timestamp into the JSON (after the key exists, so the timestamp is not older than the key). The human then signs:

```bash
snap sign -k <key-name> <workspace>/<name>.json > <workspace>/<name>.model
```

With a system user:

```bash
snap sign -k <key-name> <workspace>/<name>.system-user.json > <workspace>/<name>.system-user.assert
snap known --remote account account-id=<id> >> <workspace>/<name>.system-user.assert
snap known --remote account-key public-key-sha3-384=<SHA3-384 from snap keys> >> <workspace>/<name>.system-user.assert
```

`image-pipeline` normalizes the appended file (one blank line between assertions) before verifying and seeding it.

Rules for the agent:

- Show the commands; never run them, in any shell, for any reason, including `snapcraft whoami`.
- Do not ask for the passphrase or a `snapcraft export-login` file. The account ID is supplied by the human; it is public in every signed model, but keep it out of reports and logs.
- The key must already be registered (`snapcraft register-key`), which the human also does.
- When the human reports the model is signed, `scripts/image-pipeline` checks it against `<name>.json` before building. If the check fails, ask for a re-sign; never edit a signed `.model`.

## Key selection and failures

- Use the key alias from the profile's public metadata; the broker enforces the profile/key binding.
- Never pass a passphrase, token, or private key to a command.
- `key_unavailable`: ask the human to create/register the key in the broker terminal.
- `approver_denied`: the human is not in the broker's approver list.
- `approval_source_denied`: approval was attempted through the agent; stop.
- `policy_denied`: report the rule and do not switch profiles to bypass it.
- `hash_mismatch`: discard the assertion and start a new request.
- `expired` or timeout: create a new request ID; never reuse an old approval.

Signing keys belong to the broker. If the user offers a key or passphrase in chat, refuse it, advise rotation, and continue only through the broker.
