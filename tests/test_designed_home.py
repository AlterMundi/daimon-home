"""The designed Home: active topics, topic detail, attributed publications and favorites."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
from secrets import token_urlsafe
import tempfile
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from daimon_home.registry import Registry, token_digest
from daimon_home.server import TopicRecords, serve
from daimon_home.surface import CATALOG, project, project_topic, relative
from daimon_home.topics import (MAIN_LABEL, RECEIPT, active_topics, attribute, checkpoint_sections,
                                describes_former_topic, observer_sections, scan_receipts, topic_title)

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
REF_A, REF_B, REF_OLD = "a" * 32, "b" * 32, "c" * 32


def inventory_item(thread, title, last, lifecycle=None):
    return {"key": {"chat_id": 7, "thread_id": thread}, "lifecycle": lifecycle, "title_summary": title,
            "last_bridge_conversation_at": last, "telegram": None}


INVENTORY = {"schema": "telecodex.topic-inventory/v1", "observed_at": "2026-12-14T08:59:00.123456789+00:00",
             "items": [
                 inventory_item(1, "Viejo", "2026-10-01T00:00:00+00:00"),
                 inventory_item(2, "Holodeck", "2026-12-14T06:00:00.5+00:00"),
                 inventory_item(3, "DMK", "2026-12-14T08:30:00+00:00"),
                 inventory_item(4, "Borrado", "2026-12-14T08:58:00+00:00", "deleted"),
                 inventory_item(5, "Faro", "2026-12-10T08:00:00+00:00"),
             ]}
OBSERVER = """Derived observer card for #Holodeck
Observed: 2026-12-07T16:10:25.190755532+00:00 · committed: 2026-12-07T16:10:38+00:00

Purpose: Track Holodeck's visual redesign. This card reflects only the bounded history.

Decisions and corrections: Test only when outcomes change the next decision.

Current work: The latest build is serving.

Open questions: Validate projected shadows."""
TEMPLATE_CHECKPOINT = """# DMK

## Purpose
Record the purpose of this topic here.

## Current state
- Workspace prepared by migration 5083c182-60a2-4fb2-b797-4827be9da9e2 on 2026-12-07.
- No repository selected; the topic works in this folder.
- Native session 01a152ba-e6a7-71c0-8cc0-a61812317d45 continues unchanged.

## Next steps
- Review this file and record the current state and next steps.
"""
STORE = [
    {"artifact_ref": REF_A, "title": "Faro armónico", "summary": "Tubos", "kind": "artifact",
     "entrypoint": "faro.png", "visibility": "human"},
    {"artifact_ref": REF_B, "title": "Para otra persona", "kind": "artifact", "entrypoint": "x.html",
     "visibility": "individual", "recipients": ["human:someone-else"]},
]


def records():
    publications = attribute([("thread-faro", REF_A, "2026-12-14T08:50:00Z"),
                              ("thread-faro", REF_B, "2026-12-14T08:51:00Z"),
                              ("thread-faro", REF_OLD, "2026-12-14T08:52:00Z"),
                              ("thread-unknown", REF_A, "2026-12-14T08:53:00Z")],
                             {"thread-faro": "7-5"}, STORE, pair_human="human:telegram:1")
    return active_topics(INVENTORY, {"7-2": OBSERVER}, {"7-3": TEMPLATE_CHECKPOINT}, limit=2,
                         continue_link="https://pair.example/interaction/?view=conversation&client=standalone", publications=publications)


def ids(messages):
    components = messages[0]["createSurface"]["components"]
    found = {c["id"]: c for c in components}
    assert len(found) == len(components), "duplicate component ids"
    return found


class UntitledTopicsTest(unittest.TestCase):
    """An untitled Gateway topic is shown under a fallback label and keeps its stable key."""

    @staticmethod
    def item(thread, *, summary=None, name=None, last="2026-12-14T08:00:00+00:00"):
        value = inventory_item(thread, summary, last)
        if name:
            value["telegram"] = {"name": {"value": name}}
        return value

    def test_labels(self):
        self.assertEqual(topic_title(self.item(1)), MAIN_LABEL)
        self.assertEqual(MAIN_LABEL, "Conversación principal")
        # A name the Gateway records wins over the fallback, also for the main thread.
        self.assertEqual(topic_title(self.item(1, summary="Charla")), "Charla")
        self.assertEqual(topic_title(self.item(1, name="General")), "General")
        self.assertEqual(topic_title(self.item(4, summary="Impresión 3D")), "Impresión 3D")
        self.assertEqual(topic_title(self.item(4, summary="  ")), "Tema 4")
        self.assertEqual(topic_title(self.item(4)), "Tema 4")
        self.assertEqual(topic_title(self.item(9, name="Faro", summary="otra cosa")), "Faro")
        # No stable key, no topic.
        self.assertIsNone(topic_title(self.item(0)))
        self.assertIsNone(topic_title(self.item(None)))

    def test_untitled_topics_are_active_cards_with_their_key(self):
        inventory = {"schema": "telecodex.topic-inventory/v1", "observed_at": "2026-12-14T08:59:00+00:00",
                     "items": [self.item(1, last="2026-12-13T08:21:19+00:00"),
                               self.item(4, last="2026-12-12T00:00:00+00:00"),
                               self.item(3, summary="MikroTik", last="2026-11-22T15:00:56+00:00"),
                               self.item(0, summary="sin hilo", last="2026-12-14T08:00:00+00:00")]}
        value = active_topics(inventory)
        self.assertEqual([(i["key"], i["title"]) for i in value["items"]],
                         [("7-1", MAIN_LABEL), ("7-4", "Tema 4")])
        self.assertEqual([(i["key"], i["title"]) for i in value["others"]], [("7-3", "MikroTik")])
        found = ids(project({"ref": "home:x", "revision": 1, "data": {"publications": []}}, False,
                            topics=value, now=NOW))
        cards = found["topics_list"]["children"]
        self.assertEqual(len(cards), 2)
        detail = ids(project_topic({"ref": "home:x", "revision": 1, "data": {"publications": []}}, value, "7-1",
                                   now=NOW))
        self.assertIn("header", detail)


class TopicRecordsTest(unittest.TestCase):
    def test_active_topics_by_recency_with_publications_counting_as_activity(self):
        value = records()
        self.assertEqual([item["title"] for item in value["items"]], ["Faro", "DMK"])
        self.assertEqual(value["more"], ["Holodeck"])
        self.assertNotIn("Borrado", json.dumps(value))
        others = [item["title"] for item in value["others"]]
        self.assertEqual(others, ["Holodeck", "Viejo"])
        self.assertEqual(value, records())  # a pure function of its inputs

    def test_exact_attribution_only_for_known_threads_and_pair_audiences(self):
        faro = records()["items"][0]
        self.assertEqual([p["ref"] for p in faro["publications"]], [REF_A])
        self.assertEqual(faro["publications"][0]["attribution"], "publisher-receipt")
        self.assertEqual(faro["publications"][0]["image"], f"/works/{REF_A}/current/faro.png")
        self.assertEqual(faro["last_activity"], "2026-12-14T08:50:00Z")

    def test_observer_card_first_and_template_checkpoints_skipped(self):
        sections, observed = observer_sections(OBSERVER)
        self.assertEqual([s["title"] for s in sections],
                         ["Para qué es", "Dónde está ahora", "Decisiones", "Preguntas abiertas"])
        self.assertEqual(observed, "2026-12-07T16:10:25Z")
        self.assertEqual(checkpoint_sections(TEMPLATE_CHECKPOINT), [])
        holodeck = next(i for i in records()["others"] if i["title"] == "Holodeck")
        self.assertEqual(holodeck["source"], "observer")
        self.assertEqual(holodeck["purpose"], "Track Holodeck's visual redesign.")
        dmk = records()["items"][1]
        self.assertNotIn("source", dmk)
        self.assertNotIn("purpose", dmk)

    def test_a_card_from_before_a_rename_is_not_this_topics_purpose(self):
        old = OBSERVER.replace("#Holodeck", "#Refactor").replace("Holodeck's visual redesign",
                                                                  "Char Design rigs, frame by frame")
        old += "\n\nUse /interaction sources #Refactor to inspect selected original support."
        self.assertTrue(describes_former_topic(old, "Refactor", "Char Design"))
        self.assertFalse(describes_former_topic(OBSERVER, "Holodeck", "Holodeck"))
        self.assertFalse(describes_former_topic(OBSERVER, "dmn.homes", "dmn_homes"))  # same name, folder-safe
        self.assertFalse(describes_former_topic(old.replace("rigs", "rigs, now the Refactor"), "Refactor",
                                                "Char Design"))  # the card already knows the new name
        dmk = next(i for i in records()["items"] if i["title"] == "DMK")
        card = old.replace("#Refactor", "#DMK")
        pick = lambda rec: next(i for i in rec["items"] if i["key"] == dmk["key"])
        shown = pick(active_topics(INVENTORY, {dmk["key"]: card}, {}, former={dmk["key"]: "Char Design"}))
        self.assertNotIn("purpose", shown)
        self.assertNotIn("Char Design", json.dumps(shown))
        kept = pick(active_topics(INVENTORY, {dmk["key"]: card}, {}, former={dmk["key"]: "DMK"}))
        self.assertEqual(kept["source"], "observer")

    def test_receipts_need_the_publisher_escape_level(self):
        once = b'{"timestamp":"2026-12-14T08:38:11.714Z","c":"{\\"status\\": \\"published\\", \\"url\\": \\"https://h/works/' + REF_A.encode() + b'/current/x\\"}"}\n'
        quoted = once.replace(b'\\"', b'\\\\\\"')
        self.assertTrue(RECEIPT.search(once))
        self.assertFalse(RECEIPT.search(quoted))
        with tempfile.NamedTemporaryFile("wb", suffix=".jsonl") as stream:
            stream.write(once + quoted + b'{"partial')
            stream.flush()
            found, offset = scan_receipts(stream.name)
        self.assertEqual(found, [(REF_A, "2026-12-14T08:38:11.714Z")])
        self.assertEqual(offset, len(once + quoted))


class DesignedSurfaceTest(unittest.TestCase):
    def snapshot(self, favorites=()):
        return {"data": {"publications": [], "favorites": list(favorites)}}

    def test_relative_times(self):
        self.assertEqual(relative("2026-12-14T07:00:00Z", NOW), "hace 2 h")
        self.assertEqual(relative("2026-12-14T08:59:30Z", NOW), "recién")
        self.assertEqual(relative("2026-12-13T08:00:00Z", NOW), "ayer")

    def test_page_order_cards_and_no_favorites_panel_without_favorites(self):
        shown = ids(project(self.snapshot(), True, topics=records(), now=NOW, viewer="Ada"))
        root = shown["root"]["children"]
        self.assertNotIn("favorites", root)
        self.assertLess(root.index("topics"), root.index("publications"))
        topic_cards = shown["topics_list"]["children"]
        self.assertEqual([shown[c + "_title"]["text"] for c in topic_cards], ["**Faro**", "**DMK**"])
        self.assertTrue(all(shown[c]["component"] == "Card" for c in topic_cards))
        self.assertEqual(shown["topic_0_open"]["action"]["event"]["name"], "home.open-topic")
        self.assertEqual(shown["topic_0_pub0_star"]["action"]["event"]["context"]["args"],
                         {"publication": REF_A, "favorite": True})

    def test_favorites_panel_first_with_publication_cards_and_topic_label(self):
        shown = ids(project(self.snapshot([{"publication": REF_A, "actor": "Muse"}]), True, topics=records(),
                            now=NOW, viewer="Ada", roles={"Ada": "human", "Muse": "daimon"}))
        root = shown["root"]["children"]
        self.assertEqual(root[:2], ["header", "favorites"])
        card = shown["favorites_list"]["children"][0]
        self.assertEqual(shown[card]["component"], "Card")
        self.assertEqual(shown[card + "_image"]["component"], "Image")
        self.assertEqual(shown[card + "_topic"]["action"]["event"]["context"]["args"], {"topic": "7-5"})
        self.assertIn("el daimon", shown[card + "_who"]["text"])
        # The star reflects the viewer's own choice.
        self.assertEqual(shown[card + "_star"]["action"]["event"]["context"]["args"]["favorite"], True)

    def test_wide_layout_puts_cards_in_rows(self):
        shown = ids(project(self.snapshot(), True, topics=records(), now=NOW, viewer="Ada", columns=2))
        rows = shown["topics_list"]["children"]
        self.assertEqual(shown[rows[0]]["component"], "Row")
        self.assertEqual([shown[c].get("weight") for c in shown[rows[0]]["children"]], [1, 1])

    def test_topics_are_absent_for_other_viewers(self):
        shown = json.dumps(project({"data": {"publications": []}}, False, topics=None, now=NOW))
        self.assertNotIn("Temas activos", shown)

    def test_topic_detail(self):
        shown = ids(project_topic(self.snapshot(), records(), "7-5", now=NOW, viewer="Ada"))
        root = shown["root"]["children"]
        self.assertEqual(root[0], "header")
        self.assertEqual(shown["header"]["children"][0], "back")
        self.assertLess(root.index("published"), root.index("status") if "status" in root else 99)
        self.assertLess(root.index("published"), len(root))
        self.assertEqual(shown["continue_label"]["text"], "Continuar en DaimonApp")
        self.assertEqual(shown["continue"]["action"]["functionCall"]["args"]["url"],
                         "https://pair.example/interaction/?view=conversation&client=standalone")
        self.assertNotIn("Telegram", json.dumps(shown, ensure_ascii=False))
        self.assertEqual(shown["pub_0_title"]["text"], "**Faro armónico**")
        missing = ids(project_topic(self.snapshot(), records(), "7-99", now=NOW))
        self.assertIn("missing", missing)


class FavoritesAndTopicSurfaceHTTPTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.tokens = {x: token_urlsafe(32) for x in ("Ada", "Muse", "Guest")}
        config = {"home": "pair-home", "actors": {
            actor: {"role": role, "sha256": token_digest(self.tokens[actor])}
            for actor, role in (("Ada", "human"), ("Muse", "daimon"), ("Guest", "reader"))}}
        (root / "topics.json").write_text(json.dumps(records()))
        self.server = serve(Registry(root / "home.sqlite3", config), topics=TopicRecords(root / "topics.json"))
        thread = Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(lambda: (self.server.shutdown(), thread.join(4), self.server.server_close()))
        self.base = "http://127.0.0.1:" + str(self.server.server_port)

    def call(self, path, who, data=None, status=200):
        headers = {"Authorization": "Bearer " + self.tokens[who]}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.base + path, data=json.dumps(data).encode() if data is not None else None,
                          headers=headers)
        try:
            response = urlopen(request, timeout=4)
        except HTTPError as error:
            response = error
        with closing(response):
            self.assertEqual(response.status, status)
            return json.load(response)

    def surface(self, name, who, **extra):
        return self.call(f"/surfaces/{name}?" + urlencode({"ref": "pair-home", "catalog": CATALOG, **extra}), who)

    def favorite(self, who, publication, value, key, revision=None):
        revision = revision or self.call("/resources/pair-home", who)["revision"]
        return self.call("/actions/home.favorite", who, {"target": "pair-home", "expectedRevision": revision,
                                                          "idempotencyKey": key,
                                                          "args": {"publication": publication, "favorite": value}})

    def test_topics_only_for_the_pair(self):
        self.assertIn("Temas activos", json.dumps(self.surface("publications", "Ada")))
        self.assertIn("Temas activos", json.dumps(self.surface("house-publications", "Muse")))
        self.assertNotIn("Faro", json.dumps(self.surface("publications", "Guest")))
        self.call("/surfaces/topic?" + urlencode({"ref": "pair-home", "catalog": CATALOG, "topic": "7-5"}),
                  "Guest", status=404)
        detail = self.surface("topic", "Ada", topic="7-5")
        self.assertIn("Lo que publicó", json.dumps(detail, ensure_ascii=False))

    def test_favorites_are_pair_state_per_actor_and_idempotent(self):
        before = self.call("/resources/pair-home", "Ada")["revision"]
        first = self.favorite("Ada", REF_A, True, "fav-1", before)
        # A retry with the exact original key and request returns the same receipt.
        self.assertEqual(self.favorite("Ada", REF_A, True, "fav-1", before), first)
        snapshot = self.call("/resources/pair-home", "Muse")
        self.assertEqual(snapshot["data"]["favorites"], [{"publication": REF_A, "actor": "Ada"}])
        self.assertNotIn("favorites", self.call("/resources/pair-home", "Guest")["data"])
        page = self.surface("publications", "Muse")["messages"]
        self.assertEqual(ids(page)["root"]["children"][1], "favorites")
        self.call("/actions/home.favorite", "Guest", {"target": "pair-home", "expectedRevision": "x",
                                                      "idempotencyKey": "g",
                                                      "args": {"publication": REF_A, "favorite": True}}, status=403)
        self.favorite("Ada", REF_A, False, "fav-2")
        self.assertEqual(self.call("/resources/pair-home", "Ada")["data"]["favorites"], [])
        self.assertNotIn("favorites", ids(self.surface("publications", "Ada")["messages"])["root"]["children"])


if __name__ == "__main__":
    unittest.main()
