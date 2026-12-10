"""Author, validate, and inspect system-user assertion chains."""

from __future__ import annotations

import copy
import re
from datetime import datetime, timedelta, timezone

import uc_model


SYSTEM_USER_ORDER = [
    "type",
    "series",
    "models",
    "model",
    "authority-id",
    "brand-id",
    "username",
    "email",
    "display-name",
    "since",
    "until",
    "password",
    "ssh-keys",
    "sign-key-sha3-384",
]

IDENTITY_FIELDS = ("authority-id", "brand-id", "sign-key-sha3-384")


class SystemUserError(ValueError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def format_time(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value: str, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise SystemUserError(f"{field} is required in RFC 3339 format")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise SystemUserError(f"{field} is not valid RFC 3339: {value}") from exc
    if parsed.tzinfo is None:
        raise SystemUserError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def ordered_system_user(payload: dict) -> dict:
    result = {}
    for field in SYSTEM_USER_ORDER:
        if field in payload:
            value = payload[field]
            if field == "ssh-keys" and isinstance(value, list):
                value = list(value)
            result[field] = value
    for field in sorted(payload):
        if field not in result:
            result[field] = payload[field]
    return result


def validate_system_user(payload, now=None, max_years=5):
    errors = []
    warnings = []
    if not isinstance(payload, dict):
        return {"ok": False, "errors": ["system-user payload must be an object"], "warnings": [], "payload": None}
    model = copy.deepcopy(payload)
    if model.get("type") != "system-user":
        errors.append("type must be 'system-user'")
    series = model.get("series", "")
    if isinstance(series, list):
        if [str(item) for item in series] != ["16"]:
            errors.append("series must be [\"16\"]")
    elif str(series) != "16":
        errors.append("series must be 16")
    models = model.get("models")
    if models is None and isinstance(model.get("model"), str):
        models = [model["model"]]
    if not isinstance(models, list) or not models:
        errors.append("models must contain the target model name")
        models = []
    else:
        for name in models:
            if not isinstance(name, str) or not name.strip():
                errors.append("models entries must be non-empty strings")
    username = model.get("username")
    if not isinstance(username, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", username or ""):
        errors.append("username must start with a lowercase letter and use lowercase letters, digits, '_' or '-'")
    email = model.get("email")
    if not isinstance(email, str) or "@" not in email or len(email) > 254:
        errors.append("email must be a valid-looking address")
    display = model.get("display-name")
    if display is not None and (not isinstance(display, str) or not display.strip()):
        errors.append("display-name must be a non-empty string when supplied")
    password = model.get("password")
    keys = model.get("ssh-keys") or []
    if not isinstance(keys, list):
        errors.append("ssh-keys must be a list")
        keys = []
    for key in keys:
        if not isinstance(key, str) or not re.match(r"^(ssh-(rsa|ed25519)|ecdsa-sha2-nistp(256|384|521)) ", key):
            errors.append("ssh-keys entries must be OpenSSH public keys")
    if not password and not keys:
        errors.append("at least one of password or ssh-keys is required")
    if password and not str(password).startswith(("$6$", "$y$", "$5$")):
        errors.append("password must be a crypt(3) hash, not plaintext")
    since = until = None
    try:
        since = parse_time(model.get("since"), "since")
    except SystemUserError as exc:
        errors.append(str(exc))
    try:
        until = parse_time(model.get("until"), "until")
    except SystemUserError as exc:
        errors.append(str(exc))
    if since and until:
        if until <= since:
            errors.append("until must be after since")
        if until - since > timedelta(days=365 * max_years):
            warnings.append(f"validity window exceeds {max_years} years")
    reference = now or utc_now()
    if until and until <= reference:
        errors.append("until is already in the past")
    if since and since > reference + timedelta(days=366 * max_years):
        warnings.append("since is far in the future")
    for field in IDENTITY_FIELDS:
        if field in payload:
            errors.append(f"{field} is added when the user signs; remove it from the unsigned request")
    model["models"] = models
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "payload": ordered_system_user(model),
    }


def split_chain(text):
    """Split a signed assertion chain into header blocks and assertions."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]
    if len(blocks) % 2:
        raise SystemUserError("assertion chain is incomplete: missing a signature block")
    assertions = []
    for index in range(0, len(blocks), 2):
        headers = uc_model.parse_assertion_headers(blocks[index] + "\n\n" + blocks[index + 1])
        assertions.append({"headers": headers, "text": blocks[index] + "\n\n" + blocks[index + 1]})
    return assertions


def verify_chain(text, expected_models=None):
    errors = []
    warnings = []
    try:
        assertions = split_chain(text)
    except SystemUserError as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "assertions": []}
    if not assertions:
        return {"ok": False, "errors": ["assertion chain is empty"], "warnings": [], "assertions": []}
    expected = ["system-user", "account", "account-key"]
    types = [entry["headers"].get("type") for entry in assertions]
    if types != expected:
        errors.append(f"assertion chain order is {types}, expected {expected}")
    user = assertions[0]["headers"]
    if user.get("type") == "system-user":
        unsigned = {key: value for key, value in user.items() if key not in IDENTITY_FIELDS and key != "sign-key-sha3-384"}
        report = validate_system_user(unsigned, now=None)
        errors.extend(report["errors"])
        warnings.extend(report["warnings"])
        models = user.get("models") or ([user.get("model")] if user.get("model") else [])
        if expected_models and not set(expected_models).issubset(set(models)):
            errors.append("system-user assertion does not target the expected model")
        if not user.get("authority-id") or not user.get("brand-id"):
            errors.append("system-user assertion is missing authority-id or brand-id")
    for entry in assertions:
        if not entry["headers"].get("sign-key-sha3-384"):
            errors.append(f"{entry['headers'].get('type', 'unknown')} assertion has no sign-key-sha3-384")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "assertions": assertions}


def default_window(days=365, now=None):
    start = (now or utc_now()).replace(microsecond=0)
    return format_time(start), format_time(start + timedelta(days=days))
