"""Prepare and verify a pair-owned Home inside an existing onboarding job."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
import stat
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .registry import Registry, encoded, token_digest
from .server import MANIFEST
from .surface import CATALOG, SURFACE

LIMIT = 32 * 1024
HASH = re.compile(r"[0-9a-f]{64}")
FIELDS = {"schema", "operation_id", "plan_sha256", "identity_sha256", "release_sha256",
          "being_ref", "body_ref", "incarnation_ref", "human_ref", "home_ref",
          "gateway_ref", "home_url"}


class Refusal(Exception):
    pass


def check(condition, reason):
    if not condition:
        raise Refusal(reason)


def read_private(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
              "private_file_required")
        raw = file.read(LIMIT + 1)
    check(len(raw) <= LIMIT, "input_capacity")
    return json.loads(raw)


def private_write(root, name, document):
    path = root / name
    if os.path.lexists(path):
        check(read_private(path) == document, "prepared_binding_conflict")
        return
    with NamedTemporaryFile(dir=root, prefix=".home-stage-") as candidate:
        candidate.write(encoded(document).encode())
        candidate.flush()
        os.fsync(candidate.fileno())
        os.link(candidate.name, path)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def loopback(url):
    check(isinstance(url, str) and url.isascii(), "loopback_home_required")
    parsed = urlsplit(url)
    check(parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port
          and not any((parsed.path, parsed.query, parsed.fragment, parsed.username, parsed.password))
          and url == f"http://127.0.0.1:{parsed.port}", "loopback_home_required")
    return parsed


def pair_spec(value):
    check(isinstance(value, dict) and set(value) == FIELDS
          and value["schema"] == "dm.home-dac-onboarding/v1", "invalid_plan")
    for key in FIELDS - {"schema", "home_url"}:
        item = value[key]
        check(isinstance(item, str) and 1 <= len(item) <= 120
              and all(33 <= ord(c) <= 126 for c in item), "invalid_plan")
        if key.endswith("_sha256"):
            check(HASH.fullmatch(item), "invalid_plan")
    check(value["being_ref"] != value["human_ref"] and len(value["home_ref"]) <= 100
          and "/" not in value["home_ref"], "pair_identity_conflict")
    loopback(value["home_url"])
    return value


def credentials(value):
    check(isinstance(value, dict) and set(value) == {"human", "daimon"}, "invalid_credentials")
    for token in value.values():
        check(isinstance(token, str) and 32 <= len(token) <= 256
              and re.fullmatch(r"[A-Za-z0-9_-]+", token), "invalid_credentials")
    check(value["human"] != value["daimon"], "credential_reuse")
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def http(base, path, token=None, payload=None, expected=200):
    loopback(base)
    request = Request(base + path,
                      data=None if payload is None else encoded(payload).encode(),
                      headers=({"Authorization": "Bearer " + token} if token else {}))
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        response = opener.open(request, timeout=5)
    except HTTPError as error:
        response = error
    except (URLError, TimeoutError) as error:
        raise Refusal("home_unreachable") from error
    with response:
        check(response.status == expected, "home_http_status_mismatch")
        raw = response.read(1024 * 1024 + 1)
        check(len(raw) <= 1024 * 1024, "home_response_capacity")
        return json.loads(raw)


def run(action, spec, secret, root):
    spec, secret = pair_spec(spec), credentials(secret)
    check(root.is_absolute() and root.resolve() == root, "private_state_directory_required")
    if action == "prepare":
        root.mkdir(mode=0o700, exist_ok=True)
    info = root.stat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
          "private_state_directory_required")
    plan = root / "onboarding.json"
    identity = root / "identity.json"
    gateway = root / "gateway.json"
    state = root / "home.sqlite3"
    actor = {"human": spec["human_ref"], "daimon": spec["being_ref"]}
    selection = {"home": spec["home_ref"], "actors": {
        actor[role]: {"role": role, "sha256": token_digest(token)} for role, token in secret.items()}}
    frozen = {"spec": spec, "identity": selection}
    gateway_binding = {"schema": "dm.home-dac-publisher/v1", "base": spec["home_url"],
                       "home": spec["home_ref"], "actor": spec["being_ref"], "token": secret["daimon"]}
    with os.fdopen(os.open(root / "onboarding.lock", (os.O_CREAT if action == "prepare" else 0) | os.O_RDWR | os.O_NOFOLLOW, 0o600), "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if action == "prepare":
            check(plan.exists() or not any(os.path.lexists(p) for p in (state, identity, gateway)),
                  "existing_home_without_onboarding_plan")
            private_write(root, "onboarding.json", frozen)
            private_write(root, "identity.json", selection)
            private_write(root, "gateway.json", gateway_binding)
            if os.path.lexists(state):
                info = state.lstat()
                check(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                      and not info.st_mode & 0o077 and info.st_nlink == 1, "prepared_store_conflict")
            else:
                fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            Registry(state, selection)
        else:
            check(read_private(plan) == frozen and read_private(identity) == selection
                  and read_private(gateway) == gateway_binding, "prepared_binding_conflict")
    result = {"schema": "dm.home-dac-onboarding-receipt/v1", **{k: v for k, v in spec.items() if k != "schema"},
              "state": "prepared", "identity_path": str(identity), "database_path": str(state),
              "gateway_mcp": {"name": "home", "command": "daimon-home-dac-publisher", "args": [str(gateway)]}}
    if action == "verify":
        base = spec["home_url"]
        check(http(base, "/daimon-app.json") == MANIFEST, "home_manifest_mismatch")
        ref = quote(spec["home_ref"], safe="")
        surface = "/surfaces/" + SURFACE + "?" + urlencode({"ref": spec["home_ref"], "catalog": CATALOG})
        for role in actor:
            who = http(base, "/access/self", secret[role])
            check(who == {"home": spec["home_ref"], "actor": actor[role], "role": role}, "home_actor_mismatch")
            resource = http(base, "/resources/" + ref, secret[role])
            check(resource["ref"] == spec["home_ref"] and resource["type"] == "home"
                  and bool(resource["revision"]), "home_resource_mismatch")
            snapshot = http(base, surface, secret[role])
            check(snapshot["ref"] == spec["home_ref"] and bool(snapshot["revision"])
                  and bool(snapshot["messages"]), "home_surface_mismatch")
        for token in (None, token_urlsafe(32)):
            http(base, "/resources/" + ref, token, expected=401)
        result["state"] = "verified"
        result["observed"] = ["dac_manifest", "human", "daimon", "anonymous_denied", "unbound_credential_denied"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "verify"))
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--credentials-fd", type=int, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        check(args.credentials_fd >= 3, "invalid_credentials_fd")
        with os.fdopen(args.credentials_fd, "rb") as stream:
            raw = stream.read(LIMIT + 1)
        check(len(raw) <= LIMIT, "input_capacity")
        print(encoded(run(args.action, read_private(args.spec), json.loads(raw), args.state)))
    except Refusal as error:
        print(encoded({"state": "refused", "reason": str(error)}))
        raise SystemExit(2) from None
    except (OSError, ValueError, KeyError, TypeError):
        print(encoded({"state": "refused", "reason": "invalid_or_unavailable_input"}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
