# Ubuntu Core model assertions

A model assertion describes one device image: the brand, model name, architecture, base, grade, and the snaps that make up the seed. The signed assertion is the input to imagecraft or ubuntu-image.

This skill works in two forms:

- **Unsigned request** — JSON made by `scripts/render-model`. It contains a broker profile alias instead of `authority-id`, `brand-id`, `store`, `sign-key-sha3-384`, or a signature.
- **Signed assertion** — the broker returns the canonical payload with identity headers and a signature. `scripts/validate-model` and `scripts/model-diff` read both forms.

## Profile alias flow

The agent must not hold or choose the real brand identity. Use a profile alias:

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
  --snap name=my-app,type=app
```

The JSON output contains `"profile": "prod-pi"` and no raw identity fields. The broker resolves the profile to `authority-id`, `brand-id`, `store`, and a key alias, and records the mapping in its own configuration. A request with any identity field is rejected before it reaches the broker.

For signing, the payload must validate with `--for-signing`: it needs either a valid profile alias or a brand identity supplied by the broker, plus the required snap set.

## Headers

| Field | Required | Rules and meaning |
| --- | --- | --- |
| `type` | yes | Must be `model`. |
| `series` | yes | Must be `16` for Ubuntu Core model assertions. |
| `profile` | unsigned request | Lowercase alias such as `prod-pi`. Resolved by the broker; never a raw brand or account ID. |
| `model` | yes | 1–40 lowercase letters, digits, and single hyphens; no leading, trailing, or doubled hyphen. |
| `architecture` | yes | One of `amd64`, `arm64`, `armhf`, `riscv64`, `i386`, `ppc64el`, `s390x`. Use an architecture supported by the chosen gadget and image builder. |
| `base` | yes | A base snap name: `core`, `core16`, `core18`, `core20`, `core22`, `core24`, or `core26`. |
| `grade` | yes | `dangerous`, `signed`, or `secured`. `dangerous` permits unasserted or locally built snaps; `signed` and `secured` require IDs for every app snap. |
| `system-user-authority` | no | `*` to allow any authority, or a list of account IDs allowed to sign system-user assertions for this model. The literal `*` is parsed as a string, not a YAML alias. |
| `validation-sets` | no | List of objects with `name`, `mode` (`enforce` or `monitor`), and optional non-negative integer `sequence`. |
| `storage-safety` | no | `encrypted`, `prefer-encrypted`, or `unencrypted`. Secured models must not use `unencrypted`; prefer `encrypted` or `prefer-encrypted`. |
| `serial-authority` | no | List of account IDs allowed to sign serial assertions. |
| `timestamp` | broker | RFC 3339 timestamp in UTC, for example `2024-01-01T00:00:00+00:00`. The broker sets it; a caller-supplied value must be valid if present. |
| `snaps` | yes | Non-empty list of snap entries. Must contain exactly one gadget, one kernel, one base, and one snapd snap. Apps are optional. |

### Validation-set example

```json
{
  "validation-sets": [
    { "name": "canonical", "mode": "enforce", "sequence": 1 }
  ]
}
```

### System-user authority example

```yaml
system-user-authority: *
```

or:

```json
{ "system-user-authority": ["account-id-1", "account-id-2"] }
```

## Snap entries

| Field | Required | Rules and meaning |
| --- | --- | --- |
| `name` | yes | Lowercase snap name with single hyphens. Must be unique in the model. |
| `type` | yes | `gadget`, `kernel`, `base`, `snapd`, or `app`. Exactly one of the first four is required. |
| `id` | signed/secured | 32-character alphanumeric store ID. Optional for `dangerous`; without an ID the snap is treated as local or unasserted. |
| `default-channel` | no | Non-empty channel such as `24/stable` or `latest/stable`. A base snap's numeric track must match the model `base`, for example `core24` with `24/stable`. |
| `presence` | no | `required` or `optional`. |
| `modes` | no | List containing `run`, `ephemeral`, or both. |
| `components` | no | List of component objects with `name`, optional `presence` (`required`/`optional`), and optional `modes`. |
| `source` | local builds | Local `.snap` path used by seed-size estimation. It is not part of a signed assertion. |

Example with every snap field:

```json
{
  "name": "my-app",
  "type": "app",
  "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "default-channel": "latest/stable",
  "presence": "optional",
  "modes": ["run", "ephemeral"],
  "components": [
    { "name": "my-component", "presence": "optional", "modes": ["run"] }
  ]
}
```

## Identity constraints

- `authority-id` and `brand-id` must match for a self-signed model. A brand can delegate to an authority, but the broker is responsible for that policy.
- The signing key fingerprint (`sign-key-sha3-384`) must belong to the resolved authority and must be authorized by the broker profile. The agent only sees the profile alias and public key metadata.
- `store` is resolved by the broker. The agent never receives store credentials, sessions, or a store URL containing credentials.
- Brand IDs are public in signed artifacts but remain sensitive-by-policy. Keep them out of chat, logs, generated reports, and test fixtures that are committed.
- If a brand must be hidden inside the artifact, build it under a separate identity; redaction alone cannot remove a brand from a signed assertion.

## Reference models

List the known reference models or fetch one into the checksum-recorded cache:

```bash
ubuntu-core-image/scripts/reference-model list
ubuntu-core-image/scripts/reference-model get ubuntu-core-24-amd64 --out models/reference.json
```

`UC_REFERENCE_SOURCE` can point at a local directory of `.json` or `.model` files, or at a raw GitHub base URL. `UC_REFERENCE_CACHE` changes the cache directory. A cache hit returns the cached checksum; `--refresh` re-fetches and records a changed checksum, invalidating the old entry. `--offline` never touches the network.

## Commands

```bash
# Render an unsigned request from a reference and explicit answers
scripts/render-model --reference models/reference.json --profile prod-pi \
  --model my-device --snap name=my-app,type=app

# Validate structure and signing prerequisites
scripts/validate-model models/request.json --for-signing

# Resolve a snap through unauthenticated store metadata or a local fixture
scripts/resolve-snap --name my-app --channel latest/stable --architecture arm64 \
  --metadata tests/fixtures/metadata.json

# Estimate seed size; unresolved snaps are listed rather than guessed
scripts/seed-size models/request.json --metadata tests/fixtures/metadata.json \
  --seed-partition 2G

# Review changes between two requests or signed models
scripts/model-diff models/before.json models/after.json
```

## Parsing rules and limits

- Signed `.model` files are parsed by their header block. The blank line before the base64 signature ends the headers.
- `system-user-authority: *` is handled explicitly because YAML would treat `*` as an alias.
- The validator checks structure, required snap types, base compatibility, grade and snap-ID constraints, timestamps, and validation-set shapes. It does not verify a signature; use `scripts/verify-assertion` for signature and approval-hash checks.
- The validator does not replace the broker's independent parse and policy checks. The broker must re-parse the canonical payload before approval.
