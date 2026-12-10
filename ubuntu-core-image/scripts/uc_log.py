import re
import sys

REDACTED = "[REDACTED]"

PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
URL_CREDENTIALS_RE = re.compile(r"(https?://)([^/\s@:]+):([^/\s@]+)@")
AUTHORIZATION_RE = re.compile(
    r"(?i)\b(authorization\s*[:=]\s*)(bearer|basic)\s+([^\s,;]+)"
)
AUTHORIZATION_PLAIN_RE = re.compile(
    r"(?i)\b(authorization\s*[:=]\s*)(?!(?:bearer|basic)\b)([^\s,;]+)"
)
FLAG_RE = re.compile(
    r"(?i)(--(?:password|passphrase|passwd|token|secret|api[_-]?key|access[_-]?key|"
    r"client[_-]?secret|private[_-]?key|store[_-]?credentials|"
    r"snapcraft[_-]?store[_-]?credentials)(?:=|\s+))(\"[^\"]*\"|'[^']*'|[^\s]+)"
)
INLINE_SECRET_RE = re.compile(
    r"(?i)\b(pass(?:word|phrase|wd)|token|secret|api[_-]?key|access[_-]?key|"
    r"client[_-]?secret|private[_-]?key|store[_-]?credentials|"
    r"snapcraft[_-]?store[_-]?credentials)(\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
IDENTITY_RE = re.compile(
    r"(?i)((?:brand[-_]id|authority[-_]id)[\"']?\s*[:=]\s*[\"']?)([^\s\"',}]+)"
)
STORE_LINE_RE = re.compile(r"(?im)^(\s*[\"']?store[\"']?\s*:\s*)([^\n]+)")
STORE_URL_RE = re.compile(
    r"https?://(?!api\.snapcraft\.io(?:/|$))[A-Za-z0-9.-]+\.snapcraft\.io[^\s\"']*"
)


def _replace_flags(match):
    return f"{match.group(1)}{REDACTED}"


def _replace_inline_secret(match):
    return f"{match.group(1)}{match.group(2)}{REDACTED}"


def _replace_authorization(match):
    return f"{match.group(1)}{match.group(2)} {REDACTED}"


def _replace_authorization_plain(match):
    return f"{match.group(1)}{REDACTED}"


def _replace_identity(match):
    return f"{match.group(1)}{REDACTED}"


def _replace_store_line(match):
    return f"{match.group(1)}{REDACTED}"


def _replace_store_url(match):
    return REDACTED


def redact(text, extra_secrets=None):
    if not isinstance(text, str):
        text = str(text)

    result = PEM_RE.sub("[REDACTED PRIVATE KEY]", text)
    result = URL_CREDENTIALS_RE.sub(r"\1[REDACTED]@", result)
    result = AUTHORIZATION_RE.sub(_replace_authorization, result)
    result = AUTHORIZATION_PLAIN_RE.sub(_replace_authorization_plain, result)
    result = FLAG_RE.sub(_replace_flags, result)
    result = INLINE_SECRET_RE.sub(_replace_inline_secret, result)
    result = IDENTITY_RE.sub(_replace_identity, result)
    result = STORE_LINE_RE.sub(_replace_store_line, result)
    result = STORE_URL_RE.sub(_replace_store_url, result)

    for secret in sorted(extra_secrets or [], key=len, reverse=True):
        if secret:
            result = result.replace(secret, REDACTED)
    return result


def redact_mapping(value, extra_secrets=None):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            normalized = str(key).lower().replace("-", "_")
            if normalized in {
                "password",
                "passphrase",
                "passwd",
                "token",
                "secret",
                "api_key",
                "access_key",
                "client_secret",
                "private_key",
                "store_credentials",
                "snapcraft_store_credentials",
                "authorization",
            }:
                result[key] = REDACTED
            elif normalized in {"brand_id", "authority_id", "store"}:
                result[key] = REDACTED
            else:
                result[key] = redact_mapping(item, extra_secrets)
        return result
    if isinstance(value, list):
        return [redact_mapping(item, extra_secrets) for item in value]
    if isinstance(value, str):
        return redact(value, extra_secrets)
    return value


def safe_log(message, stream=None, extra_secrets=None):
    target = stream or sys.stderr
    target.write(redact(message, extra_secrets))
    if not str(message).endswith("\n"):
        target.write("\n")
    target.flush()
