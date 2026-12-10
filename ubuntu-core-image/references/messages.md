# Messages to the user

Two moments need the user: signing, and the finished image. Write both in the
`i-have-adhd` style (load that skill with the Skill tool if it is available):
the action first, numbered steps, at most 5 items per list, no preamble, no recap,
one concrete next action at the end. Everything else (snap tables, notes, check
details) stays in `work/` unless something failed or the user asks.

## When the user must sign

Lead with the command. Only what is needed to run it.

````
Sign the model. Run in your own terminal:

```bash
snap sign -k <key-name> <abs path>/<name>.json > <abs path>/<name>.model
```

<only if a system user is included:>
Then the system user:

```bash
snap sign -k <key-name> <abs path>/<name>.system-user.json > <abs path>/<name>.system-user.assert
snap known --remote account account-id=<id> >> <abs path>/<name>.system-user.assert
snap known --remote account-key public-key-sha3-384=<SHA3-384 from snap keys> >> <abs path>/<name>.system-user.assert
```

Next: tell me when `<name>.model` exists. Build + boot test take about 5 min.
````

If the account ID is not known yet, send step 1 instead, same shape:

````
Find a key and your account ID:

1. `snap keys` and `snapcraft keys`: pick a name in both lists
2. `snapcraft whoami`: copy the `id:`

Next: send me the id.
````

Do not repeat the snap list, grade or plan here; the user already approved them.
Mention a key only if none exists (`snap create-key`, `snapcraft register-key`).

## When the image is ready

Lead with the image path and pass/fail. Then the three files, then only what failed
or was skipped, then one next action.

````
Image ready, all checks passed: `<abs path>/<name>.img`

Files in `<abs path>/`:
1. `<name>.json`
2. `<name>.model`
3. `<name>.img`

Skipped: <one line each, only if any; e.g. "login prompt: not shown on this kernel's serial console">

Next: <one action: flash with `dd` to <device>, or import as an AMI, or `scripts/hardware-handoff` for a board>
````

On failure, the first line is the failed check, its cause and the fix:

````
Build failed at <phase>/<check>: <cause>. Fix: <one action>.

Log: `<abs path>/work/<file>`
````

Never list passing checks one by one in the message; the report in `work/` has them.
