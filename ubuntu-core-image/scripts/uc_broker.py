import copy
import fnmatch
import hashlib
import hmac
import json
import os
import pwd
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uc_model
import uc_system_user

VERSION = "0.1.0"
ASSERTION_TYPES = {"model", "system-user"}
IDENTITY_FIELDS = {"authority-id", "brand-id", "store", "sign-key-sha3-384"}
MAX_MESSAGE = 1024 * 1024
DEFAULT_SOCKET = "/run/uc-sign-broker/broker.sock"


class BrokerError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self):
        return {"code": self.code, "message": self.message, "details": self.details}


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def payload_hash(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def policy_digest(raw):
    return hashlib.sha256(raw).hexdigest()


def load_policy(path):
    data = Path(path).read_bytes()
    try:
        config = json.loads(data)
    except json.JSONDecodeError as exc:
        raise BrokerError("policy_invalid", f"policy is not valid JSON: {exc}") from exc
    validate_policy(config)
    config["_digest"] = policy_digest(data)
    config["_source"] = str(Path(path).resolve())
    return config


def validate_policy(config):
    if not isinstance(config, dict):
        raise BrokerError("policy_invalid", "policy must be an object")
    if config.get("version") != 1:
        raise BrokerError("policy_invalid", "policy version must be 1")
    broker = config.get("broker")
    if not isinstance(broker, dict):
        raise BrokerError("policy_invalid", "broker section is required")
    if not isinstance(broker.get("approvers"), list) or not broker["approvers"]:
        raise BrokerError("policy_invalid", "broker.approvers must be a non-empty list")
    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise BrokerError("policy_invalid", "at least one profile is required")

    for alias, profile in profiles.items():
        if not isinstance(alias, str) or not alias:
            raise BrokerError("policy_invalid", "profile aliases must be non-empty strings")
        if not isinstance(profile, dict):
            raise BrokerError("policy_invalid", f"profile {alias} must be an object")
        for field in ("authority_id", "brand_id", "key_alias"):
            if not isinstance(profile.get(field), str) or not profile[field]:
                raise BrokerError("policy_invalid", f"profile {alias} needs {field}")
        if not isinstance(profile.get("key_fingerprint"), str):
            raise BrokerError("policy_invalid", f"profile {alias} needs key_fingerprint")
        kind = profile.get("kind")
        if kind not in {"human", "ci"}:
            raise BrokerError("policy_invalid", f"profile {alias} kind must be human or ci")
        approval = profile.get("approval")
        expected = "auto" if kind == "ci" else "human"
        if approval != expected:
            raise BrokerError("policy_invalid", f"profile {alias} must use {expected} approval")
        if kind == "ci" and profile.get("production_key"):
            raise BrokerError("policy_invalid", f"CI profile {alias} cannot use a production key")
        types = profile.get("allowed_assertion_types")
        if not isinstance(types, list) or not types or any(item not in ASSERTION_TYPES for item in types):
            raise BrokerError("policy_invalid", f"profile {alias} has invalid allowed_assertion_types")
        models = profile.get("allowed_models")
        if models != "*" and (not isinstance(models, list) or not models):
            raise BrokerError("policy_invalid", f"profile {alias} allowed_models must be '*' or a non-empty list")
        grades = profile.get("allowed_grades")
        if not isinstance(grades, list) or not grades or any(item not in uc_model.GRADES for item in grades):
            raise BrokerError("policy_invalid", f"profile {alias} has invalid allowed_grades")
        sources = profile.get("allowed_snap_sources")
        if not isinstance(sources, list) or not sources or any(item not in {"store", "local", "brand-store"} for item in sources):
            raise BrokerError("policy_invalid", f"profile {alias} has invalid allowed_snap_sources")
        required = profile.get("required_snaps", [])
        if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
            raise BrokerError("policy_invalid", f"profile {alias} required_snaps must be a list of names")
        max_validity = profile.get("max_validity_seconds", 86400)
        if not isinstance(max_validity, int) or max_validity <= 0:
            raise BrokerError("policy_invalid", f"profile {alias} max_validity_seconds must be positive")
        if "chain" in profile and not isinstance(profile["chain"], bool):
            raise BrokerError("policy_invalid", f"profile {alias} chain must be a boolean")

    signer = config.get("signer")
    if not isinstance(signer, dict) or signer.get("type") not in {"snap", "command"}:
        raise BrokerError("policy_invalid", "signer.type must be snap or command")
    if signer["type"] == "command":
        command = signer.get("command")
        if not isinstance(command, list) or not command or any(not isinstance(item, str) for item in command):
            raise BrokerError("policy_invalid", "signer.command must be a non-empty argument list")

    prefetch = config.get("store_prefetch")
    if prefetch is not None:
        if not isinstance(prefetch, dict):
            raise BrokerError("policy_invalid", "store_prefetch must be an object")
        command = prefetch.get("command")
        if not isinstance(command, list) or not command:
            raise BrokerError("policy_invalid", "store_prefetch.command must be a non-empty argument list")
        if not isinstance(prefetch.get("output_dir"), str) or not prefetch["output_dir"]:
            raise BrokerError("policy_invalid", "store_prefetch.output_dir is required")


def now_utc():
    return datetime.now(timezone.utc)


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def summarize_payload(payload, assertion_type="model"):
    if assertion_type == "system-user":
        models = payload.get("models") or [payload.get("model", "unnamed")]
        parts = ["system-user", "models=" + ",".join(str(item) for item in models)]
        if payload.get("username"):
            parts.append("user=" + str(payload["username"]))
        if payload.get("since"):
            parts.append("since=" + str(payload["since"]))
        if payload.get("until"):
            parts.append("until=" + str(payload["until"]))
        return " ".join(parts)
    parts = [str(payload.get("model", "unnamed")), str(payload.get("architecture", "?"))]
    if payload.get("base"):
        parts.append(str(payload["base"]))
    if payload.get("grade"):
        parts.append(str(payload["grade"]))
    snaps = payload.get("snaps", [])
    if isinstance(snaps, list):
        snap_parts = []
        for snap in snaps:
            if isinstance(snap, dict) and snap.get("name"):
                channel = snap.get("default-channel")
                snap_parts.append(f"{snap['name']}@{channel}" if channel else str(snap["name"]))
        if snap_parts:
            parts.append("snaps=" + ",".join(snap_parts))
    return " ".join(parts)


def matches_any(value, patterns):
    if patterns == "*":
        return True
    return any(fnmatch.fnmatch(str(value), str(pattern)) for pattern in patterns)


class BaseSigner:
    def sign(self, payload, key_alias, profile):
        raise NotImplementedError


class SnapSigner(BaseSigner):
    def __init__(self, chain=False):
        self.chain = bool(chain)

    def sign(self, payload, key_alias, profile):
        command = ["snap", "sign", "-k", key_alias]
        if self.chain or profile.get("chain"):
            command.append("--chain")
        try:
            result = subprocess.run(
                command,
                input=json.dumps(payload, sort_keys=True).encode(),
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            raise BrokerError("signer_unavailable", f"snap sign could not start: {exc}") from exc
        if result.returncode != 0:
            raise BrokerError("signing_failed", "snap sign failed")
        signed = result.stdout.decode()
        if not signed.strip():
            raise BrokerError("signing_failed", "signer returned an empty assertion")
        return signed


class CommandSigner(BaseSigner):
    def __init__(self, command, chain=False):
        self.command = list(command)
        self.chain = bool(chain)

    def sign(self, payload, key_alias, profile):
        try:
            result = subprocess.run(
                self.command,
                input=json.dumps(payload, sort_keys=True).encode(),
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            raise BrokerError("signer_unavailable", f"sign command could not start: {exc}") from exc
        if result.returncode != 0:
            raise BrokerError("signing_failed", "external signer failed")
        signed = result.stdout.decode()
        if not signed.strip():
            raise BrokerError("signing_failed", "external signer returned an empty assertion")
        return signed


def build_signer(config):
    signer = config["signer"]
    chain = bool(signer.get("chain", False))
    if signer["type"] == "snap":
        return SnapSigner(chain=chain)
    return CommandSigner(signer["command"], chain=chain)


class Broker:
    def __init__(self, config, audit_path, signer=None, clock=None, request_ttl=None):
        self.config = config
        self.policy_digest = config.get("_digest", policy_digest(canonical_bytes(config)))
        self.audit_path = Path(audit_path)
        self.signer = signer or build_signer(config)
        self.clock = clock or now_utc
        self.request_ttl = request_ttl or config.get("broker", {}).get("request_ttl_seconds", 300)
        self.requests = {}
        self.lock = threading.RLock()

    def ping(self):
        return {
            "ok": True,
            "version": VERSION,
            "policy_digest": self.policy_digest,
            "policy_path": self.config.get("_source"),
            "audit_path": str(self.audit_path),
            "broker_uid": os.geteuid(),
            "profiles": sorted(self.config["profiles"]),
            "approval_required": [
                alias for alias, profile in self.config["profiles"].items() if profile["approval"] == "human"
            ],
        }

    def profile_info(self, alias):
        profile = self._profile(alias)
        return {
            "ok": True,
            "profile": alias,
            "kind": profile["kind"],
            "key_alias": profile["key_alias"],
            "key_fingerprint": profile.get("key_fingerprint") or None,
            "has_key": bool(profile.get("key_fingerprint")),
            "approval": profile["approval"],
            "allowed_assertion_types": profile["allowed_assertion_types"],
            "allowed_models": profile["allowed_models"],
            "allowed_grades": profile["allowed_grades"],
            "allowed_snap_sources": profile["allowed_snap_sources"],
        }

    def _audit(self, event, record=None, **fields):
        entry = {
            "timestamp": self.clock().isoformat(),
            "event": event,
        }
        if record:
            entry.update(
                {
                    "request_id": record.get("request_id"),
                    "profile": record.get("profile"),
                    "request_hash": record.get("request_hash"),
                    "approved_hash": record.get("approved_hash"),
                    "key_fingerprint": record.get("key_fingerprint"),
                }
            )
        entry.update({key: value for key, value in fields.items() if value is not None})
        line = json.dumps(entry, sort_keys=True) + "\n"
        try:
            fd = os.open(self.audit_path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            try:
                os.write(fd, line.encode())
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            raise BrokerError("audit_unavailable", f"audit log is not writable: {exc}") from exc

    def _profile(self, alias):
        profile = self.config["profiles"].get(alias)
        if profile is None:
            raise BrokerError(
                "unknown_profile",
                "profile is not configured",
                {"available_profiles": sorted(self.config["profiles"])},
            )
        return profile

    def _validate_payload(self, assertion_type, payload):
        if not isinstance(payload, dict):
            raise BrokerError("invalid_payload", "payload must be an object")
        if assertion_type not in ASSERTION_TYPES:
            raise BrokerError("unknown_assertion_type", "assertion type is not supported")
        if any(field in payload for field in IDENTITY_FIELDS):
            raise BrokerError("identity_in_payload", "identity fields must be resolved by the broker")
        if assertion_type == "system-user":
            report = uc_system_user.validate_system_user(payload)
        else:
            report = uc_model.validate_model(payload, require_identity=False)
        if not report["ok"]:
            raise BrokerError("invalid_payload", "payload failed validation", {"errors": report["errors"]})
        return report

    def _check_policy(self, profile, payload, request):
        rules = []
        assertions = profile["allowed_assertion_types"]
        if request["assertion_type"] not in assertions:
            raise BrokerError("policy_denied", "assertion type is not allowed for this profile", {"rule": "assertion-type"})
        rules.append("assertion-type")
        if request["assertion_type"] == "system-user":
            models = payload.get("models") or ([payload.get("model")] if payload.get("model") else [])
            for model in models:
                if not matches_any(model, profile["allowed_models"]):
                    raise BrokerError("policy_denied", "model is not allowed for this profile", {"rule": "model"})
            rules.append("model")
            return rules
        if not matches_any(payload.get("model"), profile["allowed_models"]):
            raise BrokerError("policy_denied", "model is not allowed for this profile", {"rule": "model"})
        rules.append("model")
        if payload.get("grade") not in profile["allowed_grades"]:
            raise BrokerError("policy_denied", "grade is not allowed for this profile", {"rule": "grade"})
        rules.append("grade")

        snap_names = {snap.get("name") for snap in payload.get("snaps", []) if isinstance(snap, dict)}
        missing = [name for name in profile.get("required_snaps", []) if name not in snap_names]
        if missing:
            raise BrokerError("policy_denied", "required snaps are absent", {"rule": "required-snaps", "missing": missing})
        rules.append("required-snaps")

        for snap in payload.get("snaps", []):
            source = "local" if snap.get("source") else ("store" if snap.get("id") else "local")
            if source not in profile["allowed_snap_sources"]:
                raise BrokerError(
                    "policy_denied",
                    "snap source is not allowed for this profile",
                    {"rule": "snap-source", "snap": snap.get("name"), "source": source},
                )
            if payload.get("grade") in {"signed", "secured"} and not snap.get("id"):
                raise BrokerError(
                    "policy_denied",
                    "signed and secured models cannot include unasserted snaps",
                    {"rule": "custom-snap", "snap": snap.get("name")},
                )
        rules.append("snap-source")

        timestamp = payload.get("timestamp")
        if timestamp:
            try:
                requested = parse_time(timestamp)
            except ValueError as exc:
                raise BrokerError("invalid_payload", "timestamp is not parseable") from exc
            delta = (requested - self.clock()).total_seconds()
            if delta > profile["max_validity_seconds"]:
                raise BrokerError("policy_denied", "requested validity window is too long", {"rule": "validity"})
            rules.append("validity")
        return rules

    def _final_payload(self, profile, payload, assertion_type="model"):
        final = copy.deepcopy(payload)
        final.pop("profile", None)
        final["authority-id"] = profile["authority_id"]
        final["brand-id"] = profile["brand_id"]
        if assertion_type == "system-user":
            return uc_system_user.ordered_system_user(final)
        if profile.get("store"):
            final["store"] = profile["store"]
        final["timestamp"] = self.clock().isoformat(timespec="seconds")
        return uc_model.ordered_model(final)

    def _public_order(self, record):
        result = {
            "ok": True,
            "request_id": record["request_id"],
            "status": record["status"],
            "assertion_type": record["assertion_type"],
            "profile": record["profile"],
            "request_hash": record["request_hash"],
            "approved_hash": record["approved_hash"],
            "key_fingerprint": record["key_fingerprint"],
            "created_at": record["created_at"],
            "expires_at": record["expires_at"],
            "policy_rules": record["policy_rules"],
            "summary": record["summary"],
        }
        if record.get("signed_assertion"):
            result["signed_assertion"] = record["signed_assertion"]
            result["assertion_hash"] = record["assertion_hash"]
            result["approved_at"] = record.get("approved_at")
            result["approver"] = record.get("approver_kind")
        if record.get("reason"):
            result["reason"] = record["reason"]
        return result

    def _expire_if_needed(self, record):
        if record["status"] == "pending" and self.clock() >= parse_time(record["expires_at"]):
            record["status"] = "expired"
            record["reason"] = "approval window expired"
            self._audit("expired", record, reason=record["reason"])
        return record

    def _sign(self, record):
        if record["status"] != "approved":
            raise BrokerError("not_approved", "request is not approved")
        recomputed = payload_hash(record["final_payload"])
        if not hmac.compare_digest(recomputed, record["approved_hash"]):
            record["status"] = "error"
            record["reason"] = "payload changed after approval"
            self._audit("hash_mismatch", record, reason=record["reason"])
            raise BrokerError("hash_mismatch", record["reason"])
        self._audit("signing_attempt", record)
        try:
            signed = self.signer.sign(record["final_payload"], record["key_alias"], record["profile"])
        except BrokerError as exc:
            record["status"] = "error"
            record["reason"] = exc.message
            self._audit("signing_error", record, reason=exc.message)
            raise
        record["signed_assertion"] = signed
        record["assertion_hash"] = hashlib.sha256(signed.encode()).hexdigest()
        record["status"] = "signed"
        self._audit("signed", record, assertion_hash=record["assertion_hash"], approver=record.get("approver_kind"))
        return record

    def submit(self, request, requester_uid=None, ci_identity=None):
        with self.lock:
            try:
                return self._submit_locked(request, requester_uid, ci_identity)
            except BrokerError as exc:
                if exc.code != "audit_unavailable":
                    fields = request if isinstance(request, dict) else {}
                    self._audit(
                        "request_rejected",
                        None,
                        request_id=fields.get("request_id"),
                        profile=fields.get("profile"),
                        requester_uid=requester_uid,
                        code=exc.code,
                        reason=exc.message,
                    )
                raise

    def _submit_locked(self, request, requester_uid, ci_identity):
            required = {"request_id", "assertion_type", "profile", "payload", "payload_hash", "key_alias", "summary"}
            if not isinstance(request, dict) or not required.issubset(request):
                raise BrokerError("invalid_request", "request is missing required fields")
            request_id = request["request_id"]
            if not isinstance(request_id, str) or not request_id:
                raise BrokerError("invalid_request", "request_id must be non-empty")
            if request_id in self.requests:
                raise BrokerError("duplicate_request", "request_id has already been used")
            profile = self._profile(request["profile"])
            if ci_identity and profile["kind"] != "ci":
                raise BrokerError("ci_profile_denied", "CI identities cannot request a human profile")
            if request["key_alias"] != profile["key_alias"]:
                raise BrokerError("key_not_allowed", "key alias is not allowed for this profile")
            if not profile.get("key_fingerprint"):
                raise BrokerError("key_unavailable", "profile has no registered key")
            actual_hash = payload_hash(request["payload"])
            if not hmac.compare_digest(actual_hash, str(request["payload_hash"])):
                raise BrokerError("hash_mismatch", "payload hash does not match the payload")
            self._validate_payload(request["assertion_type"], request["payload"])
            if request["payload"].get("profile") != request["profile"]:
                raise BrokerError("invalid_payload", "payload profile does not match the request profile")
            rules = self._check_policy(profile, request["payload"], request)

            created = self.clock()
            final_payload = self._final_payload(profile, request["payload"], request["assertion_type"])
            record = {
                "request_id": request_id,
                "assertion_type": request["assertion_type"],
                "profile": request["profile"],
                "request_hash": actual_hash,
                "approved_hash": payload_hash(final_payload),
                "key_alias": profile["key_alias"],
                "key_fingerprint": profile["key_fingerprint"],
                "final_payload": final_payload,
                "status": "pending",
                "created_at": created.isoformat(),
                "expires_at": (created + timedelta(seconds=self.request_ttl)).isoformat(),
                "policy_rules": rules,
                "summary": summarize_payload(request["payload"], request["assertion_type"]),
                "requester_uid": requester_uid,
                "ci_identity": ci_identity,
                "approver_kind": None,
                "signed_assertion": None,
                "assertion_hash": None,
                "reason": None,
            }
            self.requests[request_id] = record
            self._audit("submitted", record)
            if profile["approval"] == "auto":
                if profile["kind"] != "ci":
                    raise BrokerError("policy_invalid", "automatic approval is only supported for CI profiles")
                if not ci_identity:
                    record["status"] = "denied"
                    record["reason"] = "CI identity is required"
                    self._audit("denied", record, reason=record["reason"])
                    raise BrokerError("ci_identity_required", record["reason"])
                self._approve(record, approver=ci_identity, source="ci")
                self._sign(record)
            return self._public_order(record)

    def _authorized_approver(self, approver):
        allowed = self.config["broker"]["approvers"]
        if isinstance(approver, int):
            if approver in allowed:
                return True
            try:
                approver = pwd.getpwuid(approver).pw_name
            except KeyError:
                return False
        return approver in allowed

    def _approve(self, record, approver, source):
        if source != "console" and source != "ci":
            record["status"] = "denied"
            record["reason"] = "approval must come from the broker console"
            self._audit("approval_denied", record, reason=record["reason"], approver=str(approver), source=source)
            raise BrokerError("approval_source_denied", record["reason"])
        if source == "console" and not self._authorized_approver(approver):
            record["status"] = "denied"
            record["reason"] = "approver is not authorized"
            self._audit("approval_denied", record, reason=record["reason"], approver=str(approver), source=source)
            raise BrokerError("approver_denied", record["reason"])
        record["status"] = "approved"
        record["approver_kind"] = "human" if source == "console" else "ci"
        record["approved_at"] = self.clock().isoformat()
        self._audit("approved", record, approver=str(approver), source=source)
        return record

    def approve(self, request_id, approved_hash, approver, source="console"):
        with self.lock:
            record = self.requests.get(request_id)
            if record is None:
                raise BrokerError("unknown_request", "request does not exist")
            self._expire_if_needed(record)
            if record["status"] != "pending":
                raise BrokerError("request_not_pending", f"request is {record['status']}")
            if not hmac.compare_digest(str(approved_hash), record["approved_hash"]):
                record["status"] = "denied"
                record["reason"] = "approved hash does not match"
                self._audit("approval_denied", record, reason=record["reason"], approver=str(approver), source=source)
                raise BrokerError("hash_mismatch", record["reason"])
            self._approve(record, approver, source)
            self._sign(record)
            return self._public_order(record)

    def status(self, request_id):
        with self.lock:
            record = self.requests.get(request_id)
            if record is None:
                raise BrokerError("unknown_request", "request does not exist")
            self._expire_if_needed(record)
            return self._public_order(record)

    def pending(self):
        with self.lock:
            result = []
            for record in self.requests.values():
                self._expire_if_needed(record)
                if record["status"] == "pending":
                    result.append(self._public_order(record))
            return {"ok": True, "requests": sorted(result, key=lambda item: item["created_at"])}

    def prefetch(self, snaps, requester_uid=None):
        with self.lock:
            config = self.config.get("store_prefetch")
            if not config:
                raise BrokerError("prefetch_disabled", "store prefetch is not configured")
            if not isinstance(snaps, list) or not snaps:
                raise BrokerError("invalid_request", "snaps must be a non-empty list")
            output_dir = Path(config["output_dir"])
            output_dir.mkdir(parents=True, exist_ok=True)
            files = []
            for item in snaps:
                if not isinstance(item, dict) or not item.get("name"):
                    raise BrokerError("invalid_request", "each prefetch entry needs a name")
                command = [
                    part.format(
                        name=item["name"],
                        channel=item.get("channel", ""),
                        architecture=item.get("architecture", ""),
                    )
                    for part in config["command"]
                ]
                result = subprocess.run(command, cwd=output_dir, capture_output=True, check=False)
                if result.returncode != 0:
                    raise BrokerError("prefetch_failed", f"prefetch failed for {item['name']}")
                candidates = [path for path in output_dir.glob(f"{item['name']}*") if path.is_file()]
                if not candidates:
                    raise BrokerError("prefetch_failed", f"prefetch produced no file for {item['name']}")
                for path in sorted(candidates):
                    files.append(
                        {
                            "name": item["name"],
                            "path": str(path),
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            "size": path.stat().st_size,
                        }
                    )
            self._audit("prefetched", snaps=[item.get("name") for item in snaps], requester_uid=requester_uid)
            return {"ok": True, "files": files}


class BrokerUnixServer(socketserver.ThreadingUnixStreamServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, socket_path, broker, approver_uids=None):
        self.socket_path = str(socket_path)
        self.broker = broker
        self.approver_uids = set(approver_uids or [])
        Path(self.socket_path).parent.mkdir(parents=True, exist_ok=True)
        if Path(self.socket_path).exists():
            Path(self.socket_path).unlink()
        super().__init__(self.socket_path, BrokerHandler, bind_and_activate=True)
        os.chmod(self.socket_path, 0o660)
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.shutdown()
        self.server_close()
        try:
            Path(self.socket_path).unlink()
        except FileNotFoundError:
            pass
        if self.thread:
            self.thread.join(timeout=5)

    def dispatch(self, message, uid):
        action = message.get("action")
        if action == "ping":
            return self.broker.ping()
        if action == "submit":
            return self.broker.submit(
                message.get("request", {}),
                requester_uid=uid,
                ci_identity=message.get("ci_identity"),
            )
        if action == "status":
            return self.broker.status(message.get("request_id"))
        if action == "profile":
            return self.broker.profile_info(message.get("profile"))
        if action == "pending":
            return self.broker.pending()
        if action == "approve":
            source = "console" if uid in self.approver_uids else "agent"
            return self.broker.approve(
                message.get("request_id"),
                message.get("payload_hash"),
                message.get("approver", uid),
                source=source,
            )
        if action == "prefetch":
            return self.broker.prefetch(message.get("snaps", []), requester_uid=uid)
        raise BrokerError("unknown_action", "unknown broker action")


class BrokerHandler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            peer = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            _, uid, _ = struct.unpack("3i", peer)
        except OSError:
            uid = os.getuid()
        try:
            line = self.rfile.readline(MAX_MESSAGE)
            if not line:
                return
            message = json.loads(line.decode())
            if not isinstance(message, dict):
                raise BrokerError("invalid_request", "message must be an object")
            response = self.server.dispatch(message, uid)
        except BrokerError as exc:
            response = {"ok": False, "error": exc.as_dict()}
        except (json.JSONDecodeError, UnicodeDecodeError):
            response = {"ok": False, "error": {"code": "invalid_request", "message": "message is not valid JSON"}}
        except Exception:
            response = {"ok": False, "error": {"code": "internal_error", "message": "broker internal error"}}
        try:
            self.wfile.write((json.dumps(response) + "\n").encode())
        except OSError:
            pass


def broker_request(socket_path, message, timeout=30):
    path = str(socket_path or os.environ.get("UC_SIGN_BROKER_SOCKET") or DEFAULT_SOCKET)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        client.connect(path)
        client.sendall((json.dumps(message) + "\n").encode())
        data = b""
        while b"\n" not in data:
            chunk = client.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError as exc:
        raise BrokerError("broker_unavailable", f"broker is not reachable: {exc}") from exc
    finally:
        client.close()
    if not data:
        raise BrokerError("broker_unavailable", "broker returned an empty response")
    try:
        response = json.loads(data.split(b"\n", 1)[0].decode())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BrokerError("broker_protocol", "broker returned an invalid response") from exc
    if not response.get("ok"):
        error = response.get("error", {})
        raise BrokerError(error.get("code", "broker_error"), error.get("message", "broker error"), error.get("details"))
    return response


def approver_uids(config):
    result = []
    for approver in config["broker"]["approvers"]:
        if isinstance(approver, int):
            result.append(approver)
        else:
            try:
                result.append(pwd.getpwnam(approver).pw_uid)
            except KeyError:
                continue
    return result
