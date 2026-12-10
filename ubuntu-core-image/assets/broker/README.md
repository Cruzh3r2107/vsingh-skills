# Signing broker deployment

The broker is the only component that holds signing keys, store credentials, or raw brand identities. Deploy it under a different OS identity from the agent. The agent submits requests over a Unix socket and cannot approve them.

## Separate identities

Create a broker user and a shared socket group:

```bash
sudo useradd --system --home /var/lib/uc-sign-broker --shell /usr/sbin/nologin uc-broker
sudo groupadd --system uc-sign-broker
sudo usermod -aG uc-sign-broker uc-broker
```

Add the human who approves requests to `uc-broker`. Add the agent identity only if it must connect and submit requests; do not add it to any key-owning group. The broker socket is mode `0660`, owned by `uc-broker:uc-broker`.

## Install

```bash
sudo install -d -o root -g uc-broker -m 0750 /etc/uc-sign-broker
sudo install -d -o uc-broker -g uc-broker -m 0700 /var/lib/uc-sign-broker
sudo install -m 0640 -o root -g uc-broker policy.example.json /etc/uc-sign-broker/policy.json
sudo install -m 0755 uc-sign-broker /usr/local/libexec/uc-sign-broker
sudo install -m 0755 ../../scripts/uc_broker.py /usr/local/libexec/uc_broker.py
sudo install -m 0755 ../../scripts/uc_model.py /usr/local/libexec/uc_model.py
sudo install -m 0644 uc-sign-broker.service /etc/systemd/system/uc-sign-broker.service
```

Edit `/etc/uc-sign-broker/policy.json` before starting. Replace every `replace-with-*` value, scope models and required snaps to the intended device family, and keep the CI profile on a non-production key. The policy is never readable by the agent.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now uc-sign-broker
sudo -u uc-broker UC_SIGN_BROKER_SOCKET=/run/uc-sign-broker/broker.sock \
  ubuntu-core-image/scripts/isolation-preflight --json
```

The preflight must report `ok: true` from an agent session before the skill prepares a signing request. A writable snapd socket, store configuration, snap keyring, signing secret in the environment, or a broker running as the agent identity is a hard failure.

## Approval

The agent submits a request and prints the request ID and payload hash. The human runs this in the broker's own terminal as an authorized approver:

```bash
UC_SIGN_BROKER_SOCKET=/run/uc-sign-broker/broker.sock \
  uc-sign-broker approve --request-id <request-id>
```

The command prints the broker-derived model summary, profile, payload hash, and key fingerprint. The human must type the full payload hash. The approval is one-shot, expires after the policy TTL, and is bound to the exact hash. The agent cannot approve through stdin, an environment variable, or a claimed prior approval; the broker checks the peer UID and the command requires a TTY.

## Policy

Each profile is a narrow capability:

- `kind: human` requires console approval; `kind: ci` may auto-approve only when a CI identity is supplied.
- `allowed_assertion_types`, `allowed_models`, `allowed_grades`, `allowed_snap_sources`, and `required_snaps` constrain the payload.
- `key_alias` and `key_fingerprint` select the broker key; the agent never sees private key material.
- `production_key` must be `false` for CI profiles; policy validation rejects the configuration otherwise.
- `max_validity_seconds` rejects requests that ask for an excessive future timestamp.
- `chain: true` makes `snap sign --chain` append the account and account-key assertions; use a dedicated system-user profile rather than enabling it for model signing.

The broker derives its own summary from the payload. It ignores the agent's summary text.

## Keys

Create and register keys with the human present, using the broker's keyring or hardware token:

```bash
sudo -u uc-broker snap create-key prod-pi-key
sudo -u uc-broker snap register-key prod-pi-key
```

Do not pass a passphrase as an argument or environment variable. `snap sign` prompts through the broker's terminal or pinentry. The broker returns only public metadata and the key fingerprint.

## Audit

Every request, approval, denial, expiry, signature, and error appends a JSON line to `/var/lib/uc-sign-broker/audit.jsonl`. Entries contain request IDs, hashes, profile aliases, key fingerprints, approver class, and timestamps, but never private keys, passphrases, tokens, or store credentials. If the audit file cannot be written, the broker refuses to sign.

## Store prefetch

For snaps from an authenticated brand store, configure a broker-side download command in the policy:

```json
"store_prefetch": {
  "command": ["/usr/local/libexec/uc-store-download", "--name", "{name}", "--channel", "{channel}"],
  "output_dir": "/var/lib/uc-sign-broker/prefetch"
}
```

The command runs in the broker's environment with its store credentials. It writes `.snap` files to `output_dir`; the broker returns only local paths, sizes, and checksums. Agents must never receive a store token or session.

## CI

Use a separate CI profile with a dedicated key. The broker auto-approves a matching request only when the client supplies a CI identity, records that identity in the audit log, and denies any request for a human profile. Do not copy a production key into the CI profile or into a CI secret store.

## Uninstall

Stop the service, remove `/etc/uc-sign-broker` and `/var/lib/uc-sign-broker`, and revoke any keys created for this broker. Revoking keys is a store operation performed by the human, not the agent.
