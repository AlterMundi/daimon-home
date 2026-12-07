import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError

from daimon_home.archive_server import handler
from daimon_home.regeneration import archive_index, bounded, publications

RECORDS = {
    "schema": "dm.home-regeneration-records/v1", "home": "home:" + "a" * 32, "origin": "https://pair.example",
    "date": "2026-12-07", "being": {"ref": "dm:being:v1:x", "name": "Daimon"},
    "human": {"ref": "human:local:y", "name": "Persona"},
    "topics": {"readable": True, "items": [{"title": "Tema <b>", "workspace": True}]},
    "legacy": {"entries": 1, "artifacts": 1, "links": 0, "files": 1}, "house": {"summary": "sin casa"},
    "archive": {"url": "https://pair.example/archivo/", "revision": "20261207"},
}


class Regeneration(unittest.TestCase):
    def test_same_records_same_publications(self):
        self.assertEqual(publications(RECORDS), publications(json.loads(json.dumps(RECORDS))))
        slots = [slot for slot, _ in publications(RECORDS)]
        self.assertEqual(slots, ["identity", "topics", "archive"])
        archive = dict(publications(RECORDS))["archive"]
        self.assertEqual((archive["kind"], archive["content"]), ("link", RECORDS["archive"]["url"]))

    def test_bounded_notes(self):
        text = bounded(["x" * 100] * 100)
        self.assertLessEqual(len(text), 4096)
        self.assertIn("más en el archivo", text)

    def test_archive_index_escapes_records(self):
        with tempfile.TemporaryDirectory() as root:
            snap = Path(root, "casa-web", "snapshot")
            snap.mkdir(parents=True)
            (snap / "legacy-state.json").write_text(json.dumps({"schema": 1, "entries": [
                {"kind": "artifact", "title": "<script>x</script>", "object": "o1", "files": ["a.html"],
                 "artifact_ref": "b" * 32, "visibility": "human", "updated_at": "2026-12-01T00:00:00Z"}]}))
            archive_index(RECORDS, root)
            page = Path(root, "index.html").read_text()
            self.assertNotIn("<script>", page)
            self.assertIn("solo la pareja", page)
            self.assertIn("https://pair.example/view/" + "b" * 32, page)


class ArchiveServer(unittest.TestCase):
    def test_read_only_tree(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "p", "d").mkdir(parents=True)
            Path(root, "p", "index.html").write_text("hola")
            Path(root, "secret").write_text("no")
            os.symlink(Path(root, "secret"), Path(root, "p", "link"))
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler(fd))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urlopen(base + "/p/") as response:
                    self.assertEqual(response.read(), b"hola")
                    self.assertIn("sandbox", response.headers["Content-Security-Policy"])
                for path in ("/p/link", "/p/%2e%2e/secret", "/p/missing"):
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(base + path)
                    self.assertEqual(caught.exception.code, 404)
            finally:
                server.shutdown()
                server.server_close()
                os.close(fd)


if __name__ == "__main__":
    unittest.main()
