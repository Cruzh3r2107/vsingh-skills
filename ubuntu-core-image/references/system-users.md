# System users

System-user assertions create a local account without console-conf on an unmanaged Ubuntu Core device. The broker signs the assertion chain; the agent never handles the signing key.

## Author and sign

Start from the target model and account details:

```bash
ubuntu-core-image/scripts/system-user \
  --profile prod-pi \
  --model my-device \
  --model-assertion models/my-device.model \
  --signer-account "$ACCOUNT_ID" \
  --username operator \
  --email operator@example.com \
  --display-name "Operator" \
  --since 2026-01-01T00:00:00Z \
  --until 2027-01-01T00:00:00Z \
  --ssh-key "$(cat operator.pub)" \
  --out models/operator.system-user.json
```

`--signer-account` is used only for the local `system-user-authority` decision and is never written to the request or logs. When `--model-assertion` is omitted, the tool warns that only broker policy can enforce authority; do not rely on that path for a brand-owned model.

Authorize a password-based removable-media user through the local no-echo prompt:

```bash
ubuntu-core-image/scripts/hash-password --out models/operator.password
```

The helper uses `mkpasswd -m sha512crypt` when available and falls back to OpenSSL's SHA-512 crypt. It writes mode `0600`, never accepts a plaintext password argument, and prints only the output path. Add `--password-hash-file models/operator.password` to `system-user`. If a plaintext password appears in chat or a log, refuse it and advise changing it.

Sign through the broker:

```bash
ubuntu-core-image/scripts/request-signature models/operator.system-user.json \
  --assertion-type system-user \
  --profile prod-pi \
  --key-alias prod-pi-key \
  --out models/auto-import.assert
```

The broker injects `authority-id`/`brand-id` and, with a chain-enabled profile, appends the account and account-key assertions. On denial, expiry, timeout, validation failure, or chain verification failure, no `auto-import.assert` is written.

## Authority rules

`system-user-authority` comes from the model assertion:

- absent: only the model's brand account may issue the assertion;
- `"*"`: any authorized broker signer may issue it; show the relaxed-authority warning;
- a list: only a listed account may issue it.

Check the signed chain offline (structure, order, signature blocks, model, identity consistency):

```bash
ubuntu-core-image/scripts/verify-assertion models/auto-import.assert --model my-device.model
```

`verify-assertion` currently targets model assertions; use `uc_system_user.verify_chain` or the client's built-in check for a system-user chain. Offline checks do not replace signature trust on the device.

## Seed into an image

For a `dangerous` model and a public-key-only system-user assertion:

```bash
ubuntu-core-image/scripts/seed-assertion models/auto-import.assert \
  --model models/my-device.model \
  --seed-dir seed/assertions
```

This validates the chain, refuses password assertions, copies `auto-import.assert`, records its SHA-256, and prints:

- imagecraft `uc-prepare.assertions` configuration;
- an `ubuntu-image snap --assertion ...` command.

Use `--image-root <mounted-root>` after a build to confirm `auto-import.assert` is present in the image. Signed or secured models cannot use a seeded unasserted system user; the signed assertion path is required.

## Removable media

For an ext4 or FAT32 drive:

```bash
ubuntu-core-image/scripts/removable-media models/auto-import.assert --mount /media/user/UCUSB
```

Insert the drive before or during the device's first boot. The file is consumed while the device is unmanaged. Adding a user to an already managed device is not supported by this workflow; the script warns when `--managed` is passed.

## Verification after boot

On a reachable device:

```bash
snap known system-user
```

Confirm the expected username, model, and validity window. Remove the assertion from removable media after provisioning and retain it with the build records.
