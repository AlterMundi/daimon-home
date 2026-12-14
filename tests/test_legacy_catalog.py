import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from daimon_home.legacy_catalog import LegacyCatalog
from daimon_home.legacy_snapshot import snapshot
from daimon_home.registry import Failure
from daimon_home.surface import project


class ExistingAuthority:
    origin = "https://example.test"
    home = "a" * 32
    ref = "b" * 32
    edition = "c" * 64

    def __init__(self):
        self.permitted = {"invited"}
        self.version = self.edition
        self.title = "Current title"

    def catalog(self, cookie):
        entry = {"resource_ref": "dm:resource:v1:" + self.ref, "version_ref": self.version,
                 "title": self.title, "summary": "", "url": "https://ignored.example/"}
        return {"access_contract": "dm.resource-access/v1", "home_ref": self.home,
                "entries": [entry] if cookie in self.permitted else []}


class LegacyCatalogTest(unittest.TestCase):
    def test_uses_current_authority_and_exact_selected_version(self):
        gateway = ExistingAuthority()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            objects = source / "objects"
            objects.mkdir(parents=True)
            entry = {
                "kind": "link", "artifact_ref": gateway.ref, "version_ref": gateway.edition,
                "title": "Selected title", "summary": "Selected summary", "url": "https://example.test/file",
                "visibility": "individual", "recipients": ["selected"],
            }
            (source / "state.json").write_text(json.dumps({"schema": 1, "entries": [entry]}))
            private = root / "snapshot"
            snapshot(source, private)
            catalog = LegacyCatalog(private, "home:" + gateway.home, gateway)
            allowed = catalog.visible("invited")
            self.assertEqual(allowed[0]["url"], "https://example.test/view/" + gateway.ref)
            self.assertEqual(catalog.visible("unrelated"), [])
            shown = project({"data": {"publications": []}}, False, legacy=allowed)
            components = shown[0]["createSurface"]["components"]
            button = next(item for item in components if item["id"] == "legacy_" + gateway.ref + "_open")
            self.assertEqual(button["action"]["functionCall"], {
                "@call": "openUrl", "args": {"url": "https://example.test/view/" + gateway.ref},
            })
            self.assertIn("Selected title", json.dumps(shown))
            gateway.version = "d" * 64
            self.assertEqual(catalog.visible("invited"), [])
            gateway.version = gateway.edition
            gateway.permitted.clear()
            self.assertEqual(catalog.visible("invited"), [])
            gateway.home = "f" * 32
            with self.assertRaises(Failure):
                catalog.visible("invited")


    def test_live_catalog_follows_new_editions_and_current_visitor_grants(self):
        gateway = ExistingAuthority()
        catalog = LegacyCatalog(None, "home:" + gateway.home, gateway)
        first, = catalog.visible("invited")
        self.assertEqual(first["edition"], gateway.edition)
        self.assertEqual(first["url"], gateway.origin + "/view/" + gateway.ref)
        gateway.version = "d" * 64
        gateway.title = "New edition"
        changed, = catalog.visible("invited")
        self.assertEqual(changed["title"], "New edition")
        self.assertEqual(changed["edition"], gateway.version)
        self.assertEqual(changed["url"], first["url"])
        self.assertEqual(catalog.visible("unrelated"), [])
        gateway.permitted.clear()
        self.assertEqual(catalog.visible("invited"), [])
        gateway.permitted.add("invited")
        gateway.title = []
        with self.assertRaises(Failure):
            catalog.visible("invited")
