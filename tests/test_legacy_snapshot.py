import fcntl
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from daimon_home.legacy_snapshot import checkpoint, materialize, snapshot, verify
from daimon_home.registry import encoded


class LegacySnapshotTest(unittest.TestCase):
    def test_keeps_grants_and_checks_edition_bytes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "source"
            objects = legacy / "objects" / "v1"
            objects.mkdir(parents=True)
            payload = b"one archived file"
            (objects / "note.txt").write_bytes(payload)
            version = {
                "kind": "artifact", "object": "v1", "files": ["note.txt"],
                "revision": hashlib.sha256(json.dumps(
                    [["note.txt", hashlib.sha256(payload).hexdigest()]], separators=(",", ":")
                ).encode()).hexdigest(),
                "visibility": "individual", "recipients": ["reader"],
            }
            ledger = {"schema": 1, "entries": [{**version, "visibility": "human", "versions": [version]}]}
            raw = json.dumps(ledger).encode()
            (legacy / "state.json").write_bytes(raw)
            destination = root / "preview"
            actual = snapshot(legacy, destination)
            self.assertEqual(actual, verify(destination))
            self.assertEqual(actual["bytes"], len(payload))
            imported = json.loads((destination / "legacy-state.json").read_bytes())
            self.assertNotIn("versions", imported["entries"][0])
            self.assertEqual(imported["entries"][0]["visibility"], "human")
            restored = root / "restored"
            self.assertEqual(materialize(destination, restored), actual)
            self.assertEqual((restored / "objects/v1/note.txt").read_bytes(), payload)
            self.assertEqual((restored / "state.json").read_bytes(),
                             (destination / "legacy-state.json").read_bytes())
            with self.assertRaisesRegex(ValueError, "already exists"):
                snapshot(legacy, destination)
            (destination / "blobs" / hashlib.sha256(payload).hexdigest()).write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "blob differs"):
                verify(destination)

    def test_rejects_a_symlink_and_leaves_no_destination(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "source"
            objects = legacy / "objects" / "v1"
            objects.mkdir(parents=True)
            outside = root / "outside"
            outside.write_text("external")
            (objects / "file").symlink_to(outside)
            (legacy / "state.json").write_text(json.dumps({"schema": 1, "entries": [
                {"kind": "artifact", "object": "v1", "files": ["file"]},
            ]}))
            with self.assertRaises(OSError):
                snapshot(legacy, root / "preview")
            self.assertFalse((root / "preview").exists())


    def test_final_checkpoint_reconciles_confirmed_current_state_under_writer_lock(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "source"
            legacy.mkdir()
            writer, state = legacy / "writer.lock", legacy / "state.json"
            writer.touch()
            original = {"schema": 1, "entries": [{
                "kind": "link", "url": "https://example.test/one", "versions": [],
            }]}
            state.write_text(encoded(original))
            staged = root / "copy"
            snapshot(legacy, staged)
            digest = hashlib.sha256(encoded(original).encode()).hexdigest()
            self.assertEqual(checkpoint(legacy, staged, committed_digest=digest)["legacy_entries"], 1)
            with writer.open("rb") as locked:
                fcntl.flock(locked, fcntl.LOCK_EX)
                with self.assertRaisesRegex(ValueError, "writer is busy"):
                    checkpoint(legacy, staged, committed_digest=digest)
            (legacy / "derived-history").mkdir()
            journal = legacy / "derived-history" / "one.json"
            journal.write_text('{"phase":"prepared"}')
            with self.assertRaisesRegex(ValueError, "operation pending"):
                checkpoint(legacy, staged, committed_digest=digest)
            journal.write_text('{"phase":"settled"}')
            original["entries"][0]["url"] = "https://example.test/two"
            state.write_text(encoded(original))
            with self.assertRaisesRegex(ValueError, "differs from the confirmed authority"):
                checkpoint(legacy, staged, committed_digest=digest)
            new_digest = hashlib.sha256(encoded(original).encode()).hexdigest()
            with self.assertRaisesRegex(ValueError, "Current selection changed"):
                checkpoint(legacy, staged, committed_digest=new_digest)
