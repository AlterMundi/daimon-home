"""The Cluster-facing commands against a disposable pair and real DAC listener."""

from contextlib import contextmanager
import json
from pathlib import Path
from secrets import token_urlsafe
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
import unittest

from daimon_home.onboarding import http
from daimon_home.registry import Registry
from daimon_home.server import serve


class OnboardingTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.state = self.root / "state"
        self.spec_file = self.root / "spec.json"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.spec = {
            "schema": "dm.home-dac-onboarding/v1",
            "operation_id": "synthetic-1",
            "plan_sha256": "a" * 64,
            "identity_sha256": "b" * 64,
            "release_sha256": "c" * 64,
            "being_ref": "being:muse",
            "body_ref": "body:muse",
            "incarnation_ref": "incarnation:muse",
            "human_ref": "human:ada",
            "home_ref": "muse-home",
            "gateway_ref": "gateway:muse",
            "home_url": self.base,
        }
        self.secret = {role: token_urlsafe(32) for role in ("human", "daimon")}

    def stage(self, action, *, status=0, spec=None, secret=None):
        self.spec_file.touch(mode=0o600)
        self.spec_file.write_text(json.dumps(self.spec if spec is None else spec))
        with TemporaryFile() as stream:
            stream.write(json.dumps(self.secret if secret is None else secret).encode())
            stream.seek(0)
            fd = stream.fileno()
            process = subprocess.run(
                [sys.executable, "-m", "daimon_home.onboarding", action, "--spec", str(self.spec_file),
                 "--state", str(self.state), "--credentials-fd", str(fd)],
                pass_fds=(fd,), capture_output=True, text=True, timeout=20,
            )
        self.assertEqual(process.returncode, status, process.stderr + process.stdout)
        for token in self.secret.values():
            self.assertNotIn(token, process.stdout + process.stderr)
        return json.loads(process.stdout)

    @contextmanager
    def listener(self):
        identity = json.loads((self.state / "identity.json").read_text())
        with serve(Registry(self.state / "home.sqlite3", identity), ("127.0.0.1", self.port)) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                yield
            finally:
                server.shutdown()
                worker.join()

    def mcp(self, binding, method, params=None):
        packet = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        process = subprocess.run([sys.executable, "-m", "daimon_home.publisher", binding],
                                 input=json.dumps(packet) + "\n", capture_output=True, text=True,
                                 timeout=12, check=True)
        for token in self.secret.values():
            self.assertNotIn(token, process.stdout + process.stderr)
        return json.loads(process.stdout)["result"]

    def test_prepare_retry_verify_and_publish(self):
        ready = self.stage("prepare")
        self.assertEqual(ready["state"], "prepared")
        self.assertEqual(ready, self.stage("prepare"))
        binding = ready["gateway_mcp"]["args"][0]
        Path(binding).unlink()
        self.assertEqual(ready, self.stage("prepare"))
        wrong_plan = {**self.spec, "gateway_ref": "gateway:other"}
        self.assertEqual(self.stage("prepare", status=2, spec=wrong_plan)["reason"], "prepared_binding_conflict")
        changed_credential = {**self.secret, "daimon": token_urlsafe(32)}
        self.assertEqual(self.stage("prepare", status=2, secret=changed_credential)["reason"],
                         "prepared_binding_conflict")
        self.assertEqual(self.stage("verify", status=2)["reason"], "home_unreachable")
        with self.listener():
            verified = self.stage("verify")
            self.assertEqual(verified["state"], "verified")
            self.assertEqual(verified["identity_sha256"], self.spec["identity_sha256"])
            self.assertIn("unbound_credential_denied", verified["observed"])
            self.assertEqual([tool["name"] for tool in self.mcp(binding, "tools/list")["tools"]], ["read", "publish", "set-visibility"])
            current = self.mcp(binding, "tools/call", {"name": "read"})
            revision = json.loads(current["content"][0]["text"])["revision"]
            command = {"name": "publish", "arguments": {
                "expectedRevision": revision, "idempotencyKey": "stable-first-note",
                "args": {"kind": "note", "title": "Own note", "content": "One store", "readers": []},
            }}
            result = self.mcp(binding, "tools/call", command)
            self.assertEqual(result, self.mcp(binding, "tools/call", command))
            edition = json.loads(result["content"][0]["text"])["result"]["edition"]
            saved = http(self.base, "/resources/" + edition, self.secret["human"])
            self.assertEqual(saved["data"]["author"], self.spec["being_ref"])
            publication = json.loads(result["content"][0]["text"])["result"]["ref"]
            current = json.loads(self.mcp(binding, "tools/call", {"name": "read"})["content"][0]["text"])
            hide = {"name": "set-visibility", "arguments": {
                "expectedRevision": current["revision"], "idempotencyKey": "hide-in-house",
                "args": {"publication": publication, "hiddenOn": ["holodeck"]},
            }}
            hidden = json.loads(self.mcp(binding, "tools/call", hide)["content"][0]["text"])
            self.assertEqual(hidden["result"], {"ref": publication, "hiddenOn": ["holodeck"]})
            current = json.loads(self.mcp(binding, "tools/call", {"name": "read"})["content"][0]["text"])
            self.assertEqual([entry["hiddenOn"] for entry in current["data"]["publications"]], [["holodeck"]])
            self.assertEqual(ready, self.stage("prepare"))
            self.assertEqual(verified, self.stage("verify"))

    def test_rejects_invalid_origin_without_stage(self):
        remote = {**self.spec, "home_url": "https://home.example"}
        self.assertEqual(self.stage("prepare", status=2, spec=remote)["reason"], "loopback_home_required")
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
