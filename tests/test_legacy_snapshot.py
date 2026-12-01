import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from daimon_home.legacy_snapshot import materialize, snapshot, verify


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
