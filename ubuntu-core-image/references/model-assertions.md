# Model assertion fields

`new-model` writes these. Use this page to explain or hand-edit a field before signing.

## Headers

| Field | Required | Rules |
| --- | --- | --- |
| `type` | yes | `model` |
| `series` | yes | `16` |
| `authority-id`, `brand-id` | signed | The user's account ID from `snapcraft whoami`; `new-model --account-id` writes both, equal. |
| `model` | yes | 1–40 lowercase letters, digits, single hyphens. |
| `architecture` | yes | `amd64`, `arm64`, `armhf`, `riscv64`, `i386`, `ppc64el`, `s390x`; must match the gadget. |
| `base` | yes | `core20`, `core22`, `core24`, `core26` for UC20+. |
| `grade` | yes | `dangerous`, `signed` or `secured` (see below). |
| `storage-safety` | no | `encrypted`, `prefer-encrypted`, `unencrypted`; `secured` cannot be `unencrypted`. |
| `system-user-authority` | no | `*` or a list of account IDs allowed to sign system users; absent means the brand only. |
| `validation-sets` | no | `[{name, mode: enforce/monitor, sequence}]` |
| `timestamp` | yes | RFC 3339 UTC; `new-model` sets it, later than the signing key. |
| `snaps` | yes | Exactly one gadget, kernel and snapd snap; one base matching `base` (extra bases for apps are allowed). |

## Snap entries

| Field | Required | Rules |
| --- | --- | --- |
| `name` | yes | Unique in the model. |
| `type` | yes | `gadget`, `kernel`, `base`, `snapd`, `app` |
| `id` | signed/secured | 32-character store ID. Absent = local or unasserted snap (`dangerous` only). |
| `default-channel` | no | e.g. `24/stable`, `latest/stable`. The model base's track must match the series. |
| `presence` | no | `required` or `optional` |
| `modes` | no | `run`, `ephemeral` |
| `components` | no | `[{name, presence, modes}]` |

## Grades

| Grade | Store snaps | Local snaps | Seeded system user | Use |
| --- | --- | --- | --- | --- |
| `dangerous` | IDs optional | yes | yes | development, local or changed gadget/kernel |
| `signed` | IDs required | no | no (USB stick only) | production |
| `secured` | IDs required | no | no (USB stick only) | production with full-disk encryption |

## Reference models

`scripts/reference-model list` shows Canonical's published models (from `snapcore/models`); `new-model --device` picks one: `pc`, `arm64`, `pi`, `jetson`, `renesas-rz`, `kria`, `aws`, `azure`, or a full reference name.
