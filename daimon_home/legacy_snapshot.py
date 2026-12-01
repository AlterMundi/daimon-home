"""Copy a legacy publication ledger and its exact bytes to private staging."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from itertools import islice
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import TemporaryDirectory

from .registry import encoded

CHUNK = 1024 * 1024
MAX_LEDGER = 16 * CHUNK
MAX_FILES = 20000
MAX_BYTES = 5 * 1024 * CHUNK
HEX = re.compile(r"[0-9a-f]{64}")


def components(value):
    if not isinstance(value, str) or any(x in value for x in ("\\", "\0")):
        raise ValueError("Invalid legacy file path")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or str(path) != value:
        raise ValueError("Invalid legacy file path")
    return path.parts


@contextmanager
def open_file(root, parts):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(leaf, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Legacy input is not a regular file")
            yield stream
    finally:
        os.close(fd)


def bounded_read(root, name):
    with open_file(root, (name,)) as stream:
        data = stream.read(MAX_LEDGER + 1)
    if len(data) > MAX_LEDGER:
        raise ValueError("Legacy ledger exceeds its bound")
    return data


def file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def selections(ledger):
    if ledger["schema"] != 1 or not isinstance(ledger["entries"], list):
        raise ValueError("Unsupported legacy ledger")
    for entry in ledger["entries"]:
        if entry["kind"] == "link":
            continue
        if entry["kind"] != "artifact":
            raise ValueError("Unsupported legacy publication kind")
        directory = components(entry["object"])
        if len(directory) != 1:
            raise ValueError("Invalid legacy object ID")
        yield entry, directory


def copy_objects(source, stage, ledger):
    blobs = stage / "blobs"
    blobs.mkdir()
    rows = {}
    fingerprints = {}
    committed_bytes = 0
    for version, directory in selections(ledger):
        digests = []
        for filename in version["files"]:
            parts = (*directory, *components(filename))
            key = "/".join(parts)
            if key not in rows:
                if len(rows) >= MAX_FILES:
                    raise ValueError("Legacy file count exceeds its bound")
                with open_file(source, parts) as stream:
                    identity = file_identity(os.fstat(stream.fileno()))
                    if identity not in fingerprints:
                        size = identity[2]
                        if committed_bytes + size > MAX_BYTES:
                            raise ValueError("Legacy data exceeds its bound")
                        digest = hashlib.sha256()
                        temp = stage / "incoming"
                        with temp.open("xb") as output:
                            remaining = size
                            while remaining:
                                block = stream.read(min(remaining, CHUNK))
                                if not block:
                                    raise ValueError("Legacy object shrank during copy")
                                remaining -= len(block)
                                digest.update(block)
                                output.write(block)
                            if stream.read(1) or identity != file_identity(os.fstat(stream.fileno())):
                                raise ValueError("Legacy object changed during copy")
                            output.flush()
                            os.fsync(output.fileno())
                        value = digest.hexdigest()
                        destination = blobs / value
                        if destination.exists():
                            temp.unlink()
                        else:
                            temp.rename(destination)
                            committed_bytes += size
                        fingerprints[identity] = {"sha256": value, "bytes": size}
                    rows[key] = fingerprints[identity]
            digests.append([filename, rows[key]["sha256"]])
        revision = hashlib.sha256(json.dumps(digests, separators=(",", ":")).encode()).hexdigest()
        if revision != version.get("revision"):
            raise ValueError("A legacy edition does not match its recorded digest")
    return rows, committed_bytes


def verify(snapshot):
    ledger = bounded_read(snapshot, "legacy-state.json")
    index = json.loads(bounded_read(snapshot, "index.json"))
    return verify_contents(snapshot, ledger, index)


def verify_contents(snapshot, ledger, index):
    if (index["schema"] != "dm.home-legacy-snapshot/v1"
            or index["ledger_sha256"] != hashlib.sha256(ledger).hexdigest()):
        raise ValueError("Legacy ledger identity differs")
    rows = index["objects"]
    legacy = json.loads(ledger)
    if any("versions" in entry for entry in legacy["entries"]):
        raise ValueError("Snapshot must keep only currently selected editions")
    used = set()
    for version, directory in selections(legacy):
        digests = []
        for filename in version["files"]:
            path = "/".join((*directory, *components(filename)))
            used.add(path)
            digests.append([filename, rows[path]["sha256"]])
        if hashlib.sha256(json.dumps(digests, separators=(",", ":")).encode()).hexdigest() != version["revision"]:
            raise ValueError("Snapshot edition does not match its recorded digest")
    if used != set(rows) or len(rows) > MAX_FILES:
        raise ValueError("Snapshot objects differ from the legacy ledger")
    sizes = {}
    for row in rows.values():
        digest, size = row["sha256"], row["bytes"]
        if not HEX.fullmatch(digest) or not isinstance(size, int) or size < 0:
            raise ValueError("Invalid snapshot blob record")
        if digest in sizes and sizes[digest] != size:
            raise ValueError("Inconsistent snapshot blob size")
        sizes[digest] = size
    if sum(sizes.values()) != index["bytes"] or index["bytes"] > MAX_BYTES:
        raise ValueError("Snapshot byte count differs")
    if {path.name for path in (snapshot / "blobs").iterdir()} != sizes.keys():
        raise ValueError("Snapshot blob inventory differs")
    for digest, size in sizes.items():
        with open_file(snapshot, ("blobs", digest)) as stream:
            if os.fstat(stream.fileno()).st_size != size or hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Snapshot blob differs")
    return {"ledger_sha256": index["ledger_sha256"], "legacy_entries": len(legacy["entries"]),
            "object_paths": len(rows), "blobs": len(sizes), "bytes": index["bytes"]}


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_metadata(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


@contextmanager
def private_target(source, destination):
    parent = destination.parent
    info = parent.stat()
    if parent.resolve() != parent or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Use an absolute, private destination parent")
    if destination.is_relative_to(source.resolve()):
        raise ValueError("Use a destination outside the source store")
    with (parent / ".legacy-snapshot.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.lexists(destination):
            raise ValueError("Snapshot destination already exists")
        with TemporaryDirectory(dir=parent, prefix=".legacy-copy-") as temporary:
            stage = Path(temporary) / "snapshot"
            stage.mkdir(mode=0o700)
            yield stage
            sync_directory(stage)
            stage.rename(destination)
            sync_directory(parent)


def selected_ledger(state):
    return {**state, "entries": [
        {k: v for k, v in entry.items() if k != "versions"} for entry in state["entries"]
    ]}


def require_settled(store, collection, phase):
    directory = store / collection
    if not os.path.lexists(directory):
        return
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid legacy operation journal")
    entries = list(islice(directory.iterdir(), 4097))
    if len(entries) > 4096:
        raise ValueError("Legacy operation journal exceeds its bound")
    for entry in entries:
        record = json.loads(bounded_read(directory, entry.name))
        if record.get("phase") != phase:
            raise ValueError("Legacy operation pending; reconcile it on the original writer")


def checkpoint(store, staged, *, committed_digest):
    """Compare a verified copy to the last committed original under its writer lock."""
    if not HEX.fullmatch(committed_digest):
        raise ValueError("Use the exact confirmed authority digest")
    ledger = bounded_read(staged, "legacy-state.json")
    index = json.loads(bounded_read(staged, "index.json"))
    receipt = verify_contents(staged, ledger, index)
    with open_file(store, ("writer.lock",)) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Legacy writer is busy; retry after its operation settles") from error
        require_settled(store, "derived-history", "settled")
        require_settled(store, "retirements", "retired")
        original = bounded_read(store, "state.json")
        live = json.loads(original)
        projection = json.dumps({"schema": live["schema"], "entries": live["entries"]},
                                sort_keys=True, separators=(",", ":"), allow_nan=False)
        if hashlib.sha256(projection.encode()).hexdigest() != committed_digest:
            raise ValueError("Legacy writer state differs from the confirmed authority")
        if encoded(selected_ledger(live)).encode() != ledger:
            raise ValueError("Current selection changed since the private copy")
        if bounded_read(store, "state.json") != original:
            raise ValueError("Legacy writer state changed during checkpoint")
    return {**receipt, "authority_digest": committed_digest,
            "source_ledger_sha256": hashlib.sha256(original).hexdigest()}


def snapshot(store, destination):
    with private_target(store, destination) as stage:
        original = bounded_read(store, "state.json")
        ledger = encoded(selected_ledger(json.loads(original))).encode()
        rows, size = copy_objects(store / "objects", stage, json.loads(ledger))
        write_metadata(stage / "legacy-state.json", ledger)
        index = {"schema": "dm.home-legacy-snapshot/v1", "ledger_sha256": hashlib.sha256(ledger).hexdigest(),
                 "objects": rows, "bytes": size}
        write_metadata(stage / "index.json", encoded(index).encode())
        receipt = verify(stage)
        if bounded_read(store, "state.json") != original:
            raise ValueError("Live legacy ledger changed during snapshot")
        sync_directory(stage / "blobs")
    return receipt


def materialize(source, destination):
    """Restore the verified selection in the broker's original private layout."""
    with private_target(source, destination) as stage:
        index = json.loads(bounded_read(source, "index.json"))
        ledger = bounded_read(source, "legacy-state.json")
        receipt = verify_contents(source, ledger, index)
        objects = stage / "objects"
        objects.mkdir(mode=0o700)
        for name, row in index["objects"].items():
            target = objects.joinpath(*components(name))
            source_file = source / "blobs" / row["sha256"]
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.link(source_file, target, follow_symlinks=False)
        for root, _, _ in os.walk(objects, topdown=False):
            sync_directory(root)
        write_metadata(stage / "state.json", ledger)
    return receipt


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    copy = commands.add_parser("snapshot")
    copy.add_argument("--store", type=Path, required=True)
    copy.add_argument("--destination", type=Path, required=True)
    restore = commands.add_parser("materialize")
    restore.add_argument("snapshot", type=Path)
    restore.add_argument("--destination", type=Path, required=True)
    check = commands.add_parser("verify")
    check.add_argument("snapshot", type=Path)
    final = commands.add_parser("checkpoint")
    final.add_argument("snapshot", type=Path)
    final.add_argument("--store", required=True, type=Path)
    final.add_argument("--committed-digest", required=True)
    args = parser.parse_args()
    if args.action == "snapshot":
        receipt = snapshot(args.store, args.destination)
    elif args.action == "materialize":
        receipt = materialize(args.snapshot, args.destination)
    elif args.action == "checkpoint":
        receipt = checkpoint(args.store, args.snapshot, committed_digest=args.committed_digest)
    else:
        receipt = verify(args.snapshot)
    print(encoded(receipt))


if __name__ == "__main__":
    main()
