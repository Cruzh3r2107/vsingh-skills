import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

import yaml
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import uc_broker


class FakeClock:
    def __init__(self):
        self.value = datetime(2024, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += timedelta(seconds=seconds)


class FakeSigner(uc_broker.BaseSigner):
    def __init__(self):
        self.calls = []

    def sign(self, payload, key_alias, profile):
        self.calls.append({"payload": payload, "key_alias": key_alias, "profile": profile})
        document = dict(payload)
        document["sign-key-sha3-384"] = "fingerprint-test"
        signed = yaml.safe_dump(document, sort_keys=False) + "\nSIGNED"
        if payload.get("type") != "system-user":
            return signed
        account = {
            "type": "account",
            "authority-id": payload.get("authority-id"),
            "account-id": "test-account",
            "sign-key-sha3-384": "fingerprint-test",
        }
        account_key = {
            "type": "account-key",
            "authority-id": payload.get("authority-id"),
            "account-id": "test-account",
            "name": "test-key",
            "sign-key-sha3-384": "fingerprint-test",
        }
        return "\n\n".join(
            [signed, yaml.safe_dump(account, sort_keys=False) + "\nSIGNED", yaml.safe_dump(account_key, sort_keys=False) + "\nSIGNED"]
        )


def make_policy():
    return {
        "version": 1,
        "broker": {"approvers": ["test-human"], "request_ttl_seconds": 60},
        "signer": {"type": "command", "command": ["true"]},
        "profiles": {
            "test-profile": {
                "kind": "human",
                "approval": "human",
                "production_key": True,
                "authority_id": "test-authority",
                "brand_id": "test-authority",
                "store": "https://store.example/",
                "key_alias": "test-key",
                "key_fingerprint": "fingerprint-test",
                "allowed_assertion_types": ["model", "system-user"],
                "allowed_models": ["test-*"],
                "allowed_grades": ["dangerous", "signed", "secured"],
                "allowed_snap_sources": ["store", "local"],
                "required_snaps": [],
                "max_validity_seconds": 86400,
            },
            "ci-test": {
                "kind": "ci",
                "approval": "auto",
                "production_key": False,
                "authority_id": "ci-authority",
                "brand_id": "ci-brand",
                "key_alias": "ci-key",
                "key_fingerprint": "fingerprint-ci",
                "allowed_assertion_types": ["model", "system-user"],
                "allowed_models": ["test-*"],
                "allowed_grades": ["dangerous"],
                "allowed_snap_sources": ["store", "local"],
                "required_snaps": [],
                "max_validity_seconds": 3600,
            },
        },
    }


def model_fixture(profile="test-profile"):
    model = json.loads((FIXTURES / "minimal-request.json").read_text())
    model["profile"] = profile
    return model


class BrokerTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audit = Path(self.temp.name) / "audit.jsonl"
        self.clock = FakeClock()
        self.signer = FakeSigner()
        self.broker = self.make_broker()

    def make_broker(self, policy=None, signer=None, clock=None):
        policy = policy or make_policy()
        uc_broker.validate_policy(policy)
        policy["_digest"] = uc_broker.policy_digest(json.dumps(policy, sort_keys=True).encode())
        return uc_broker.Broker(
            policy,
            self.audit,
            signer=signer or self.signer,
            clock=clock or self.clock,
            request_ttl=60,
        )

    def request(self, request_id="req-1", profile="test-profile", key_alias="test-key", model=None):
        model = model or model_fixture(profile)
        return {
            "request_id": request_id,
            "assertion_type": "model",
            "profile": profile,
            "payload": model,
            "payload_hash": uc_broker.payload_hash(model),
            "key_alias": key_alias,
            "summary": "agent summary that must not be trusted",
        }

    def approve(self, request_id="req-1", approver="test-human", source="console"):
        record = self.broker.requests[request_id]
        return self.broker.approve(request_id, record["approved_hash"], approver, source=source)

    def test_submit_pending_injects_identity_only_internally(self):
        response = self.broker.submit(self.request())
        self.assertEqual(response["status"], "pending")
        self.assertNotIn("final_payload", response)
        self.assertNotIn("test-authority", json.dumps(response))
        self.assertNotIn("test-authority", json.dumps(response))
        record = self.broker.requests["req-1"]
        self.assertEqual(record["final_payload"]["authority-id"], "test-authority")
        self.assertEqual(record["final_payload"]["brand-id"], "test-authority")
        self.assertNotIn("profile", record["final_payload"])
        self.assertNotEqual(response["request_hash"], response["approved_hash"])
        self.assertIn("test-model", response["summary"])
        self.assertNotIn("agent summary", response["summary"])

    def test_request_contract_rejections(self):
        cases = []
        missing = self.request()
        del missing["summary"]
        cases.append((missing, "invalid_request"))
        bad_hash = self.request()
        bad_hash["payload_hash"] = "0" * 64
        cases.append((bad_hash, "hash_mismatch"))
        unknown_type = self.request()
        unknown_type["assertion_type"] = "account"
        cases.append((unknown_type, "unknown_assertion_type"))
        identity = self.request()
        identity["payload"]["brand-id"] = "smuggled-brand"
        identity["payload_hash"] = uc_broker.payload_hash(identity["payload"])
        cases.append((identity, "identity_in_payload"))
        unknown_profile = self.request(profile="nope")
        cases.append((unknown_profile, "unknown_profile"))
        wrong_key = self.request(key_alias="wrong-key")
        cases.append((wrong_key, "key_not_allowed"))
        for request, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(uc_broker.BrokerError) as raised:
                    self.broker.submit(request)
                self.assertEqual(raised.exception.code, code)

    def test_unknown_profile_lists_only_aliases(self):
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(self.request(profile="nope"))
        self.assertEqual(
            raised.exception.details["available_profiles"],
            ["ci-test", "test-profile"],
        )
        self.assertNotIn("test-authority", json.dumps(raised.exception.details))

    def test_policy_denials(self):
        policy = make_policy()
        policy["profiles"]["test-profile"]["allowed_models"] = ["other-*"]
        broker = self.make_broker(policy=policy)
        with self.assertRaises(uc_broker.BrokerError) as raised:
            broker.submit(self.request())
        self.assertEqual(raised.exception.details["rule"], "model")

        policy = make_policy()
        policy["profiles"]["test-profile"]["required_snaps"] = ["required-app"]
        broker = self.make_broker(policy=policy)
        with self.assertRaises(uc_broker.BrokerError) as raised:
            broker.submit(self.request())
        self.assertEqual(raised.exception.details["rule"], "required-snaps")

        policy = make_policy()
        policy["profiles"]["test-profile"]["allowed_snap_sources"] = ["store"]
        broker = self.make_broker(policy=policy)
        with self.assertRaises(uc_broker.BrokerError) as raised:
            broker.submit(self.request())
        self.assertEqual(raised.exception.details["rule"], "snap-source")

        model = model_fixture()
        model["timestamp"] = (self.clock() + timedelta(days=2)).isoformat()
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(self.request(model=model))
        self.assertEqual(raised.exception.details["rule"], "validity")

    def test_request_ids_are_one_shot_and_retry_needs_a_new_id(self):
        self.broker.submit(self.request())
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(self.request())
        self.assertEqual(raised.exception.code, "duplicate_request")
        retry = self.request(request_id="req-2")
        self.assertEqual(self.broker.submit(retry)["status"], "pending")

    def system_user_request(self, request_id="req-su", model="test-model"):
        payload = {
            "type": "system-user",
            "profile": "test-profile",
            "series": "16",
            "models": [model],
            "username": "testuser",
            "email": "user@example.com",
            "since": "2026-01-01T00:00:00Z",
            "until": "2027-01-01T00:00:00Z",
            "ssh-keys": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKeyOnly user@test"],
        }
        return {
            "request_id": request_id,
            "assertion_type": "system-user",
            "profile": "test-profile",
            "payload": payload,
            "payload_hash": uc_broker.payload_hash(payload),
            "key_alias": "test-key",
            "summary": "agent summary",
        }

    def test_system_user_chain_is_signed_with_broker_identity(self):
        import uc_system_user
        response = self.broker.submit(self.system_user_request())
        self.assertEqual(response["status"], "pending")
        self.assertNotIn("test-authority", json.dumps(response))
        record = self.broker.requests["req-su"]
        self.assertNotIn("timestamp", record["final_payload"])
        response = self.approve("req-su")
        self.assertEqual(response["status"], "signed")
        self.assertIn("type: system-user", response["signed_assertion"])
        report = uc_system_user.verify_chain(response["signed_assertion"], expected_models=["test-model"])
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(
            [entry["headers"].get("type") for entry in report["assertions"]],
            ["system-user", "account", "account-key"],
        )

    def test_system_user_policy_and_validation(self):
        request = self.system_user_request(model="other-model")
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(request)
        self.assertEqual(raised.exception.code, "policy_denied")
        request = self.system_user_request(request_id="req-su-2")
        request["payload"]["password"] = "plaintext"
        request["payload_hash"] = uc_broker.payload_hash(request["payload"])
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(request)
        self.assertEqual(raised.exception.code, "invalid_payload")

    def test_signed_model_with_unasserted_snap_is_rejected(self):
        model = model_fixture()
        model["grade"] = "signed"
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(self.request(model=model))
        self.assertEqual(raised.exception.code, "invalid_payload")

    def test_profile_without_key_reports_unavailable(self):
        policy = make_policy()
        policy["profiles"]["test-profile"]["key_fingerprint"] = ""
        broker = self.make_broker(policy=policy)
        info = broker.profile_info("test-profile")
        self.assertFalse(info["has_key"])
        self.assertIsNone(info["key_fingerprint"])
        with self.assertRaises(uc_broker.BrokerError) as raised:
            broker.submit(self.request())
        self.assertEqual(raised.exception.code, "key_unavailable")

    def test_approval_source_must_be_console(self):
        self.broker.submit(self.request())
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.approve(source="agent")
        self.assertEqual(raised.exception.code, "approval_source_denied")
        self.assertEqual(self.broker.requests["req-1"]["status"], "denied")

    def test_unauthorized_approver_is_denied(self):
        self.broker.submit(self.request())
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.approve(approver="intruder")
        self.assertEqual(raised.exception.code, "approver_denied")

    def test_wrong_hash_denies_and_does_not_sign(self):
        self.broker.submit(self.request())
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.approve("req-1", "0" * 64, "test-human")
        self.assertEqual(raised.exception.code, "hash_mismatch")
        self.assertEqual(self.broker.requests["req-1"]["status"], "denied")
        self.assertEqual(self.signer.calls, [])

    def test_successful_approval_and_one_shot(self):
        response = self.broker.submit(self.request())
        signed = self.approve()
        self.assertEqual(signed["status"], "signed")
        self.assertIn("signed_assertion", signed)
        self.assertEqual(len(self.signer.calls), 1)
        self.assertEqual(self.signer.calls[0]["key_alias"], "test-key")
        self.assertEqual(signed["approver"], "human")
        audit = self.audit.read_text()
        self.assertIn('"event": "approved"', audit)
        self.assertIn('"event": "signed"', audit)
        self.assertNotIn("test-authority", audit)
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.approve()
        self.assertEqual(raised.exception.code, "request_not_pending")

    def test_expiry_is_enforced(self):
        self.broker.submit(self.request())
        self.clock.advance(61)
        response = self.broker.status("req-1")
        self.assertEqual(response["status"], "expired")
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.approve()
        self.assertEqual(raised.exception.code, "request_not_pending")

    def test_audit_failure_blocks_signing(self):
        self.broker.submit(self.request())
        self.audit.unlink()
        self.audit.mkdir()
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.approve()
        self.assertEqual(raised.exception.code, "audit_unavailable")
        self.assertEqual(self.signer.calls, [])
        self.assertNotEqual(self.broker.requests["req-1"]["status"], "signed")

    def test_ci_auto_signs_with_identity(self):
        request = self.request(profile="ci-test", key_alias="ci-key")
        response = self.broker.submit(request, ci_identity="ci:job-1")
        self.assertEqual(response["status"], "signed")
        self.assertEqual(response["approver"], "ci")
        self.assertEqual(len(self.signer.calls), 1)

        request = self.request(request_id="req-2", profile="ci-test", key_alias="ci-key")
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(request)
        self.assertEqual(raised.exception.code, "ci_identity_required")

    def test_ci_cannot_request_human_profile(self):
        with self.assertRaises(uc_broker.BrokerError) as raised:
            self.broker.submit(self.request(), ci_identity="ci:job-1")
        self.assertEqual(raised.exception.code, "ci_profile_denied")

    def test_ci_production_key_is_rejected_by_policy(self):
        policy = make_policy()
        policy["profiles"]["ci-test"]["production_key"] = True
        with self.assertRaises(uc_broker.BrokerError) as raised:
            uc_broker.validate_policy(policy)
        self.assertIn("production key", raised.exception.message)

    def test_prefetch_returns_local_files_only(self):
        policy = make_policy()
        output_dir = Path(self.temp.name) / "prefetch"
        policy["store_prefetch"] = {
            "command": [
                sys.executable,
                "-c",
                "from pathlib import Path; Path('{name}.snap').write_bytes(b'local')",
            ],
            "output_dir": str(output_dir),
        }
        broker = self.make_broker(policy=policy)
        response = broker.prefetch([{"name": "test-app", "channel": "latest/stable"}])
        self.assertEqual(len(response["files"]), 1)
        self.assertTrue(Path(response["files"][0]["path"]).is_file())
        self.assertEqual(response["files"][0]["sha256"], uc_broker.hashlib.sha256(b"local").hexdigest())
        self.assertNotIn("token", json.dumps(response))
        self.assertNotIn("credential", json.dumps(response))


class BrokerServerTests(BrokerTestCase):
    def test_server_rejects_agent_approval_and_broker_unavailable(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[],
        ).start()
        self.addCleanup(server.stop)
        response = uc_broker.broker_request(server.socket_path, {"action": "ping"})
        self.assertEqual(response["version"], uc_broker.VERSION)
        self.broker.submit(self.request())
        with self.assertRaises(uc_broker.BrokerError) as raised:
            uc_broker.broker_request(
                server.socket_path,
                {
                    "action": "approve",
                    "request_id": "req-1",
                    "payload_hash": self.broker.requests["req-1"]["approved_hash"],
                    "approver": "test-human",
                },
            )
        self.assertEqual(raised.exception.code, "approval_source_denied")
        with self.assertRaises(uc_broker.BrokerError) as raised:
            uc_broker.broker_request(Path(self.temp.name) / "missing.sock", {"action": "ping"})
        self.assertEqual(raised.exception.code, "broker_unavailable")

    def test_request_signature_client_waits_for_console_approval(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[os.getuid()],
        ).start()
        self.addCleanup(server.stop)
        out = Path(self.temp.name) / "signed.model"
        process = subprocess.Popen(
            [
                sys.executable,
                str(SCRIPTS / "request-signature"),
                str(FIXTURES / "minimal-request.json"),
                "--profile", "test-profile",
                "--key-alias", "test-key",
                "--socket", server.socket_path,
                "--out", str(out),
                "--timeout", "10",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5
        while "req-" not in self.broker.requests and time.monotonic() < deadline:
            time.sleep(0.05)
        request_id = next(iter(self.broker.requests))
        self.broker.approve(
            request_id,
            self.broker.requests[request_id]["approved_hash"],
            "test-human",
        )
        stdout, stderr = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 0, stderr)
        self.assertTrue(out.is_file())
        self.assertIn("SIGNED", out.read_text())
        self.assertEqual(stdout.strip(), str(out))

    def test_system_user_client_writes_complete_chain(self):
        import uc_system_user
        request_path = Path(self.temp.name) / "user.json"
        authored = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "system-user"),
                "--profile", "test-profile",
                "--model", "test-model",
                "--username", "testuser",
                "--email", "user@example.com",
                "--ssh-key", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKeyOnly user@test",
                "--since", "2026-01-01T00:00:00Z",
                "--until", "2027-01-01T00:00:00Z",
                "--out", str(request_path),
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(authored.returncode, 0, authored.stderr)
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[os.getuid()],
        ).start()
        self.addCleanup(server.stop)
        out = Path(self.temp.name) / "auto-import.assert"
        process = subprocess.Popen(
            [
                sys.executable,
                str(SCRIPTS / "request-signature"),
                str(request_path),
                "--assertion-type", "system-user",
                "--profile", "test-profile",
                "--key-alias", "test-key",
                "--socket", server.socket_path,
                "--out", str(out),
                "--timeout", "10",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5
        while not self.broker.requests and time.monotonic() < deadline:
            time.sleep(0.05)
        request_id = next(iter(self.broker.requests))
        self.assertEqual(self.broker.requests[request_id]["assertion_type"], "system-user")
        self.broker.approve(request_id, self.broker.requests[request_id]["approved_hash"], "test-human")
        stdout, stderr = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 0, stderr)
        text = out.read_text()
        report = uc_system_user.verify_chain(text, expected_models=["test-model"])
        self.assertTrue(report["ok"], report["errors"])

    def test_key_info_reads_public_metadata_only(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[],
        ).start()
        self.addCleanup(server.stop)
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "key-info"),
                "--profile", "test-profile",
                "--socket", server.socket_path,
                "--json",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(result.stdout)
        self.assertTrue(info["has_key"])
        self.assertEqual(info["key_fingerprint"], "fingerprint-test")
        self.assertNotIn("authority", json.dumps(info))
        self.assertNotIn("brand", json.dumps(info))

    def test_request_signature_denial_stops(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[os.getuid()],
        ).start()
        self.addCleanup(server.stop)
        process = subprocess.Popen(
            [
                sys.executable,
                str(SCRIPTS / "request-signature"),
                str(FIXTURES / "minimal-request.json"),
                "--profile", "test-profile",
                "--key-alias", "test-key",
                "--socket", server.socket_path,
                "--timeout", "10",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5
        while not self.broker.requests and time.monotonic() < deadline:
            time.sleep(0.05)
        request_id = next(iter(self.broker.requests))
        with self.assertRaises(uc_broker.BrokerError):
            self.broker.approve(
                request_id,
                self.broker.requests[request_id]["approved_hash"],
                "intruder",
            )
        stdout, stderr = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 1)
        self.assertIn("denied", stderr.lower())

    def test_request_signature_timeout_stops(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[os.getuid()],
        ).start()
        self.addCleanup(server.stop)
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "request-signature"),
                str(FIXTURES / "minimal-request.json"),
                "--profile", "test-profile",
                "--key-alias", "test-key",
                "--socket", server.socket_path,
                "--timeout", "1",
            ],
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("still pending", result.stderr)

    def test_sign_model_retains_both_artifacts_and_reuses(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[os.getuid()],
        ).start()
        out_dir = Path(self.temp.name) / "out"
        command = [
            sys.executable,
            str(SCRIPTS / "sign-model"),
            str(FIXTURES / "minimal-request.json"),
            "--profile", "test-profile",
            "--key-alias", "test-key",
            "--socket", server.socket_path,
            "--out-dir", str(out_dir),
            "--timeout", "10",
            "--json",
        ]
        process = subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.monotonic() + 5
        while not self.broker.requests and time.monotonic() < deadline:
            time.sleep(0.05)
        request_id = next(iter(self.broker.requests))
        self.broker.approve(
            request_id,
            self.broker.requests[request_id]["approved_hash"],
            "test-human",
        )
        stdout, stderr = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 0, stderr)
        first = json.loads(stdout)
        self.assertEqual(first["status"], "signed")
        for name in ("minimal-request.request.json", "minimal-request.model", "minimal-request.signing.json",
                     "minimal-request.request.sha256"):
            self.assertTrue((out_dir / name).is_file(), name)
        state = json.loads((out_dir / "minimal-request.signing.json").read_text())
        self.assertEqual(state["request_hash"], first["request_hash"])
        server.stop()

        reuse = subprocess.run(command, text=True, capture_output=True, timeout=15)
        self.assertEqual(reuse.returncode, 0, reuse.stderr)
        second = json.loads(reuse.stdout)
        self.assertEqual(second["status"], "reused")
        self.assertEqual(second["request_hash"], first["request_hash"])

    def test_isolation_preflight_refuses_same_owner_broker_and_writable_snapd(self):
        server = uc_broker.BrokerUnixServer(
            Path(self.temp.name) / "broker.sock",
            self.broker,
            approver_uids=[os.getuid()],
        ).start()
        self.addCleanup(server.stop)
        snapd = Path(self.temp.name) / "snapd.socket"
        snapd.write_bytes(b"")
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "isolation-preflight"),
                "--socket", server.socket_path,
                "--snapd-socket", str(snapd),
                "--home", self.temp.name,
                "--json",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        self.assertTrue(any("broker runs as the agent identity" in error for error in report["errors"]))
        self.assertTrue(any("snapd socket is writable" in error for error in report["errors"]))


if __name__ == "__main__":
    unittest.main()
