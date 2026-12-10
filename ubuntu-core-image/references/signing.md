# Signing

The user signs; the agent prepares files and hands over `snap` / `snapcraft` commands only.

## Step 1: key and account ID

```bash
snap keys                          # keys on this machine: name and SHA3-384
snapcraft keys                     # keys registered to the account; any name in both lists can sign
snap create-key <key-name>         # only if no key is in both lists
snapcraft register-key <key-name>
snapcraft whoami                   # the id: line -> tell the agent
```

## Step 2: sign

The agent runs `new-model ... --account-id <id> --force`, which writes `authority-id`, `brand-id` and a fresh timestamp into the JSON. The timestamp is set after the key exists, because a model older than its signing key is rejected on the device. Then the user runs the form from the Ubuntu Core docs:

```bash
snap sign -k <key-name> <workspace>/<name>.json > <workspace>/<name>.model
```

With a system user:

```bash
snap sign -k <key-name> <workspace>/<name>.system-user.json > <workspace>/<name>.system-user.assert
snap known --remote account account-id=<id> >> <workspace>/<name>.system-user.assert
snap known --remote account-key public-key-sha3-384=<SHA3-384 from snap keys> >> <workspace>/<name>.system-user.assert
```

`image-pipeline` puts one blank line between the appended assertions before checking and seeding them.

## Rules

- Never run these commands, in any shell, including `snapcraft whoami`.
- Never ask for the passphrase or a `snapcraft export-login` file.
- If the user creates a new key after step 2, rerun step 2 to refresh the timestamp.
- If `image-pipeline` reports `matches-request` failed, the user signed a different JSON: ask for a re-sign; never edit a signed `.model`.
