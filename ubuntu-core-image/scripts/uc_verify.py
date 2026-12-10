import re

import uc_broker
import uc_model

REQUIRED_HEADERS = {
    "type",
    "series",
    "model",
    "architecture",
    "base",
    "grade",
    "snaps",
    "timestamp",
    "authority-id",
    "brand-id",
    "sign-key-sha3-384",
}
BASE64_RE = re.compile(r"^[A-Za-z0-9+/=\s]+$")


def split_assertion(text):
    normalized = text.replace("\r\n", "\n")
    if "\n\n" not in normalized:
        return normalized, ""
    headers, signature = normalized.split("\n\n", 1)
    return headers, signature.strip()


def verification_hash(model):
    value = dict(model)
    value.pop("sign-key-sha3-384", None)
    return uc_broker.payload_hash(value)


def verify(text, expected_fingerprint=None, expected_hash=None, expected_authority=None, expected_brand=None, allow_delegated=False):
    errors = []
    warnings = []
    headers, signature = split_assertion(text)
    if not signature:
        errors.append("signature block is missing")
    elif not BASE64_RE.match(signature):
        errors.append("signature block is not base64 text")
    try:
        model = uc_model.parse_assertion_headers(headers)
    except Exception as exc:
        return {"ok": False, "errors": [f"headers are not parseable: {exc}"], "warnings": warnings, "headers": {}}

    missing = sorted(field for field in REQUIRED_HEADERS if field not in model)
    if missing:
        errors.append("required headers are missing: " + ", ".join(missing))
    report = uc_model.validate_model(model, allow_delegated=allow_delegated)
    errors.extend(report["errors"])
    warnings.extend(report["warnings"])

    fingerprint = model.get("sign-key-sha3-384")
    if expected_fingerprint and fingerprint != expected_fingerprint:
        errors.append("signing key fingerprint does not match the expected key")
    if expected_authority and model.get("authority-id") != expected_authority:
        errors.append("authority-id does not match the expected authority")
    if expected_brand and model.get("brand-id") != expected_brand:
        errors.append("brand-id does not match the expected brand")
    if (
        not allow_delegated
        and model.get("authority-id")
        and model.get("brand-id")
        and model["authority-id"] != model["brand-id"]
    ):
        errors.append("authority-id and brand-id differ for a self-signed model")

    actual_hash = verification_hash(model) if model else None
    if expected_hash and actual_hash != expected_hash:
        errors.append("assertion payload does not match the approved hash")

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "headers": {
            "model": model.get("model"),
            "architecture": model.get("architecture"),
            "grade": model.get("grade"),
            "signature_present": bool(signature),
            "key_fingerprint": fingerprint,
            "approved_hash": actual_hash,
        },
    }
