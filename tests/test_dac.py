"""HTTP qualification against a disposable synthetic pair."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from secrets import token_urlsafe
import tempfile
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from daimon_home.registry import Failure, Registry, token_digest
from daimon_home.server import serve
from daimon_home.surface import CATALOG
from daimon_home.write_fence import status as writer_status


class HomeHTTPTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.db = Path(self.folder.name) / "home.sqlite3"
        self.tokens = {x: token_urlsafe(32) for x in ("Ada", "Muse", "Guest", "Neighbor")}
        self.config = {"home": "pair-home", "actors": {
            actor: {"role": role, "sha256": token_digest(self.tokens[actor])}
            for actor, role in (("Ada", "human"), ("Muse", "daimon"), ("Guest", "reader"), ("Neighbor", "reader"))
        }}
        self.registry = Registry(self.db, self.config)
        self.server = serve(self.registry)
        self.thread = Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop)
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.home = "/resources/pair-home"
        self.surface = "/surfaces/publications?" + urlencode({"ref": "pair-home", "catalog": CATALOG})

    def stop(self):
        self.server.shutdown()
        self.thread.join(4)
        self.server.server_close()

    def request(self, path, who=None, data=None):
        headers = {"Authorization": "Bearer " + self.tokens[who]} if who else {}
        raw = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            raw = json.dumps(data).encode()
        return Request(self.base + path, data=raw, headers=headers)

    def call(self, path, who=None, data=None, status=200):
        try:
            response = urlopen(self.request(path, who, data), timeout=4)
        except HTTPError as error:
            response = error
        with closing(response):
            self.assertEqual(response.status, status)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            return json.load(response)

    def command(self, who, key, args, action="home.publish", status=200):
        revision = self.call(self.home, who)["revision"]
        return self.call("/actions/" + action, who, {
            "target": "pair-home", "expectedRevision": revision, "idempotencyKey": key, "args": args,
        }, status)

    def test_same_snapshot_and_durable_revisions(self):
        self.assertEqual(self.call("/daimon-app.json")["dac"], "0")
        self.call(self.home, status=401)
        self.call(self.surface.replace("basic", "unknown"), "Guest", status=406)
        initial = self.call(self.home, "Muse")
        command = {"target": "pair-home", "expectedRevision": initial["revision"], "idempotencyKey": "one",
                   "args": {"title": "First note", "kind": "note", "content": "A shared note", "readers": ["Guest"]}}
        action = "/actions/home.publish"
        with urlopen(self.request("/events?ref=pair-home", "Guest"), timeout=4) as stream:
            self.assertEqual(stream.readline(), b": connected\n")
            self.assertEqual(stream.readline(), b"\n")
            self.call(action, "Neighbor", command, status=403)
            saved = self.call(action, "Muse", command)
            self.assertEqual(stream.readline(), b"event: revision\n")
            event = json.loads(stream.readline().removeprefix(b"data: "))
        web_snapshot = self.call(self.surface, "Guest")
        house_snapshot = self.call(self.surface, "Guest")
        self.assertEqual(web_snapshot, house_snapshot)
        self.assertEqual(event["revision"], web_snapshot["revision"])
        self.assertIn("A shared note", json.dumps(web_snapshot))
        self.assertNotIn("A shared note", json.dumps(self.call(self.surface, "Neighbor")))
        self.assertEqual(self.call(action, "Muse", command), saved)
        self.call(action, "Muse", {**command, "args": {**command["args"], "title": "conflict"}}, status=409)
        self.assertEqual(self.call(action, "Ada", command, status=409)["reason"], "stale")
        original = saved["result"]
        revised = self.command("Ada", "two", {"publication": original["ref"], "title": "Official link",
                                              "kind": "link", "content": "https://example.test/guide"})
        path = "/resources/" + original["ref"]
        pinned = "/resources/" + original["edition"]
        self.assertEqual(self.call(path, "Guest")["revision"], revised["result"]["edition"])
        self.assertEqual(self.call(pinned, "Guest")["data"]["author"], "Muse")
        self.assertEqual(self.call(path, "Guest")["data"]["author"], "Ada")
        self.call(pinned, "Neighbor", status=403)
        self.assertNotIn("A shared note", json.dumps(self.call(self.surface, "Guest")))
        reopened = Registry(self.db, self.config)
        self.assertEqual(reopened.read(("Guest", "reader"), original["edition"])["data"]["title"], "First note")
        self.assertEqual(reopened.apply(("Muse", "daimon"), "home.publish", command), saved)
        self.command("Ada", "revoke", {"publication": original["ref"], "readers": []}, action="home.set-readers")
        for ref in (pinned, path):
            self.call(ref, "Guest", status=403)
        self.assertNotIn("Official link", json.dumps(self.call(self.surface, "Guest")))
        self.assertIn("Official link", json.dumps(self.call(self.surface, "Muse")))

    def test_writer_handoff_retains_confirmed_effects_and_fences_predecessors(self):
        action = "home.publish"
        ada, muse = ("Ada", "human"), ("Muse", "daimon")
        before = writer_status(self.db, self.config["home"])
        note = {"title": "Before handoff", "kind": "note", "content": "Confirmed note", "readers": ["Guest"]}
        first = self.command("Ada", "first", note)
        with self.assertRaises(Failure):
            self.registry.advance_writer(expected_epoch=0, expected_revision=before["revision"])
        handoff = self.registry.advance_writer(expected_epoch=0, expected_revision=first["revision"])
        self.assertEqual(handoff, {"epoch": 1, "revision": first["revision"]})
        self.assertEqual(self.command("Ada", "stale-writer", note, status=409)["reason"], "stale")

        with closing(sqlite3.connect(self.db)) as older:
            with self.assertRaises(sqlite3.OperationalError), older:
                older.execute("INSERT INTO publications VALUES('unconfirmed', 'missing', '[]')")
                older.execute("UPDATE home SET revision='unfenced'")
        successor = Registry(self.db, self.config, writer_epoch=1)
        command = {"target": self.config["home"], "expectedRevision": first["revision"],
                   "idempotencyKey": "second", "args": {**note, "title": "After handoff"}}
        admitted = successor.apply(muse, action, command)
        self.assertEqual(writer_status(self.db, self.config["home"])["revision"], admitted["revision"])
        self.assertEqual(self.call(self.home, "Ada")["revision"], admitted["revision"])
        recovery = self.registry.advance_writer(expected_epoch=1, expected_revision=admitted["revision"])
        self.assertEqual(recovery, {"epoch": 2, "revision": admitted["revision"]})
        restored = Registry(self.db, self.config, writer_epoch=2)
        self.assertEqual(restored.apply(muse, action, command), admitted)
        with self.assertRaises(Failure):
            successor.apply(muse, action, command)
        with restored.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM publications").fetchone()[0], 2)
        self.assertEqual(len(restored.read(ada, self.config["home"])["data"]["publications"]), 2)
        self.assertEqual(len(restored.read(("Guest", "reader"), self.config["home"])["data"]["publications"]), 2)

    def test_surface_filters_only_hide_what_home_allows(self):
        web, house = self.surface, self.surface.replace("/publications?", "/house-publications?")
        surfaces = [item["id"] for item in self.call("/daimon-app.json")["projections"]["surface"]]
        self.assertEqual(surfaces, ["publications", "house-publications", "topic"])
        shown = lambda path, who: json.dumps(self.call(path, who))
        note = {"title": "Surface note", "kind": "note", "content": "Filtered by surface", "readers": ["Guest"]}
        created = self.command("Muse", "filtered", {**note, "hiddenOn": ["holodeck"]})["result"]
        self.assertIn("Filtered by surface", shown(web, "Guest"))
        self.assertNotIn("Filtered by surface", shown(house, "Guest"))
        self.assertNotIn("Filtered by surface", shown(house, "Muse"))
        # A filter never widens Home's decision on any surface.
        for path in (web, house):
            self.assertNotIn("Filtered by surface", shown(path, "Neighbor"))
        before = self.call(self.home, "Guest")["revision"]
        neighbor = self.call(self.home, "Neighbor")["revision"]
        visibility = "home.set-visibility"
        self.command("Ada", "swap", {"publication": created["ref"], "hiddenOn": ["web"]}, action=visibility)
        self.assertNotEqual(self.call(self.home, "Guest")["revision"], before)
        self.assertEqual(self.call(self.home, "Neighbor")["revision"], neighbor)
        self.assertNotIn("Filtered by surface", shown(web, "Guest"))
        self.assertIn("Filtered by surface", shown(house, "Guest"))
        self.command("Ada", "both", {"publication": created["ref"], "hiddenOn": []}, action=visibility)
        for path in (web, house):
            self.assertIn("Filtered by surface", shown(path, "Guest"))
            self.assertNotIn("Filtered by surface", shown(path, "Neighbor"))
        self.command("Guest", "reader-filter", {"publication": created["ref"], "hiddenOn": ["web"]},
                     action=visibility, status=403)
        for wrong in (["house"], ["web", "web"], "web"):
            self.command("Ada", "wrong-" + str(wrong), {"publication": created["ref"], "hiddenOn": wrong},
                         action=visibility, status=400)
        self.command("Ada", "missing", {"publication": "missing", "hiddenOn": []}, action=visibility, status=400)
        self.command("Ada", "edition-filter", {"publication": created["ref"], "title": "Next", "kind": "note",
                                               "content": "Next", "hiddenOn": []}, status=400)
        self.command("Ada", "hide-again", {"publication": created["ref"], "hiddenOn": ["holodeck"]}, action=visibility)
        revised = self.command("Ada", "next", {"publication": created["ref"], "title": "Next edition", "kind": "note",
                                              "content": "Still filtered"})
        self.assertEqual(revised["result"]["ref"], created["ref"])
        self.assertIn("Still filtered", shown(web, "Guest"))
        self.assertNotIn("Still filtered", shown(house, "Guest"))
        self.command("Ada", "revoke-filtered", {"publication": created["ref"], "readers": []},
                     action="home.set-readers")
        for path in (web, house):
            self.assertNotIn("Still filtered", shown(path, "Guest"))
        self.assertIn("Still filtered", shown(web, "Ada"))

    def test_invalid_link_and_preserved_private_revision(self):
        initial = self.call(self.home, "Guest")
        self.command("Ada", "wrong", {"title": "Wrong", "kind": "link", "content": "javascript:alert(1)",
                                       "readers": []}, status=400)
        self.command("Muse", "private", {"title": "Pair only", "kind": "note", "content": "Private", "readers": []})
        self.assertEqual(self.call(self.home, "Guest"), initial)
        self.assertEqual(self.call("/schemas/publish")["type"], "object")


if __name__ == "__main__":
    unittest.main()
