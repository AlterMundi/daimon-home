"""Publication provenance: the topic a publication was published from, recorded and used exactly."""
from datetime import datetime, timezone
import json
from pathlib import Path
from secrets import token_urlsafe
import tempfile
import unittest

from daimon_home.registry import Failure, Registry, token_digest, topic_ref
from daimon_home.server import EDITION, PUBLISH
from daimon_home.surface import project_topic
from daimon_home.topics import active_topics, attribute, dac_provenance

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
REF_NEW, REF_OLD, REF_MOVED = "d" * 32, "e" * 32, "f" * 32
INVENTORY = {"schema": "telecodex.topic-inventory/v1", "observed_at": "2026-12-14T08:59:00Z", "items": [
    {"key": {"chat_id": 7, "thread_id": t}, "title_summary": title, "telegram": None,
     "last_bridge_conversation_at": "2026-12-13T08:00:00Z"} for t, title in ((5, "Faro"), (6, "Homes"))]}


def entry(ref, title, updated_at, topic=None, versions=()):
    value = {"artifact_ref": ref, "title": title, "kind": "artifact", "entrypoint": "index.html",
             "visibility": "human", "updated_at": updated_at, "versions": list(versions)}
    if topic is not None:
        value["topic"] = topic
    return value


class TopicRefTest(unittest.TestCase):
    def test_only_stable_chat_thread_keys(self):
        for good in ("160773344-340675", "-1001234-7"):
            self.assertEqual(topic_ref(good), good)
        for bad in ("dmn.homes", "t340675", "7-0", "7-", "-7", 7, None, "7-5 ", "1" * 21 + "-5"):
            self.assertIsNone(topic_ref(bad), bad)


class AttributionTest(unittest.TestCase):
    def test_exact_provenance_first_receipts_only_for_what_predates_it(self):
        store = [
            # Published from Homes with provenance; a receipt in Faro's transcript afterwards is ignored.
            entry(REF_NEW, "Prueba", "2026-12-14T08:00:00+00:00", "7-6"),
            # Older publication without provenance: the receipt still attributes it, marked inferred.
            entry(REF_OLD, "Antigua", "2026-12-01T08:00:00+00:00"),
            # First published in Faro before provenance existed, updated from Homes with it.
            entry(REF_MOVED, "Movida", "2026-12-14T07:00:00+00:00", "7-6",
                  versions=[{"artifact_ref": REF_MOVED, "updated_at": "2026-12-02T08:00:00+00:00"}]),
            # A label is not a topic key: no provenance, no attribution.
            entry("1" * 32, "Con etiqueta", "2026-12-14T07:30:00+00:00", "Homes"),
        ]
        receipts = [("faro", REF_NEW, "2026-12-14T08:00:03Z"), ("faro", REF_OLD, "2026-12-01T08:00:02Z"),
                    ("faro", REF_MOVED, "2026-12-02T08:00:02Z"), ("faro", REF_MOVED, "2026-12-14T07:00:02Z")]
        found = attribute(receipts, {"faro": "7-5"}, store)
        homes = {p["ref"]: p for p in found["7-6"]}
        faro = {p["ref"]: p for p in found["7-5"]}
        self.assertEqual(set(homes), {REF_NEW, REF_MOVED})
        self.assertEqual({p["provenance"] for p in homes.values()}, {"exact"})
        self.assertEqual(homes[REF_NEW]["published_at"], "2026-12-14T08:00:00Z")
        self.assertEqual(homes[REF_NEW]["attribution"], "publication-topic")
        self.assertEqual(set(faro), {REF_OLD, REF_MOVED})
        self.assertEqual(faro[REF_MOVED]["published_at"], "2026-12-02T08:00:02Z")
        self.assertEqual({p["provenance"] for p in faro.values()}, {"inferred"})
        self.assertEqual({p["attribution"] for p in faro.values()}, {"publisher-receipt"})

    def test_provenance_needs_no_transcript_and_makes_the_topic_active(self):
        found = attribute([], {}, [entry(REF_NEW, "Prueba", "2026-12-14T08:58:00+00:00", "7-6")])
        records = active_topics(INVENTORY, publications=found)
        self.assertEqual(records["items"][0]["key"], "7-6")
        self.assertEqual(records["items"][0]["publications"][0]["provenance"], "exact")
        shown = json.dumps(project_topic({"data": {"publications": []}}, records, "7-6", now=NOW),
                           ensure_ascii=False)
        self.assertIn("Publicadas desde este tema.", shown)
        self.assertNotIn("recibo", shown)


class DacProvenanceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "home.sqlite3"
        tokens = {x: token_urlsafe(16) for x in ("Ada", "Muse", "Guest")}
        self.registry = Registry(self.path, {"home": "pair-home", "actors": {
            a: {"role": r, "sha256": token_digest(tokens[a])}
            for a, r in (("Ada", "human"), ("Muse", "daimon"), ("Guest", "reader"))}})
        self.keys = iter(range(1000))

    def publish(self, args, actor=("Muse", "daimon")):
        revision = self.registry.read(actor, "pair-home")["revision"]
        return self.registry.apply(actor, "home.publish", {"target": "pair-home", "expectedRevision": revision,
                                                           "idempotencyKey": str(next(self.keys)), "args": args})

    def test_validated_recorded_per_edition_and_pair_only(self):
        note = {"title": "Prueba", "kind": "note", "content": "Hola", "readers": ["Guest"]}
        for bad in ("dmn.homes", "7-0", 7, ""):
            with self.assertRaises(Failure):
                self.publish({**note, "topic": bad})
        first = self.publish({**note, "topic": "7-6"})["result"]
        self.assertEqual(first["topic"], "7-6")
        ref = first["ref"]
        pair = self.registry.read(("Ada", "human"), "pair-home")["data"]["publications"]
        self.assertEqual(pair[0]["topic"], "7-6")
        self.assertEqual(self.registry.read(("Ada", "human"), ref)["data"]["topic"], "7-6")
        guest = self.registry.read(("Guest", "reader"), "pair-home")["data"]["publications"]
        self.assertEqual(len(guest), 1)
        self.assertNotIn("topic", guest[0])
        self.assertNotIn("topic", self.registry.read(("Guest", "reader"), ref)["data"])
        # A next edition records its own provenance (here none) and never inherits it.
        self.publish({"title": "Prueba 2", "kind": "note", "content": "Otra", "publication": ref})
        self.assertNotIn("topic", self.registry.read(("Ada", "human"), "pair-home")["data"]["publications"][0])
        # A store without provenance contributes nothing; this one names every edition that recorded it.
        (found,) = dac_provenance(self.path)
        self.assertEqual((found["ref"], found["title"], [t for t, _ in found["editions"]]), (ref, "Prueba 2", ["7-6"]))
        by_topic = attribute([], {}, [], dac=[found])
        self.assertEqual([(p["ref"], p["provenance"], p["kind"]) for p in by_topic["7-6"]], [(ref, "exact", "note")])

    def test_schemas_name_the_field(self):
        self.assertIn("topic", PUBLISH["properties"])
        self.assertIn("topic", EDITION["properties"])
        self.assertNotIn("topic", PUBLISH["required"])


if __name__ == "__main__":
    unittest.main()
