"""Project the current visitor catalog through the existing Home authority."""
import json
import re

from .legacy_snapshot import bounded_read, verify_contents
from .registry import Failure, topic_ref

RESOURCE = re.compile(r"dm:resource:v1:([a-f0-9]{32})")
REF = re.compile(r"[a-f0-9]{32}")
VERSION = re.compile(r"[a-f0-9]{64}")
# A same-origin image work: the catalog's own /works/<ref>/current/<file> path.
IMAGE = re.compile(r"/works/[a-f0-9]{32}/current/[A-Za-z0-9._-]+\.(?:png|jpe?g|webp|gif|avif)", re.I)


class LegacyCatalog:
    def __init__(self, snapshot, home, authority):
        self.authority = authority
        self.home = home.removeprefix("home:")
        self.records = None
        self.follows_current = snapshot is None
        if self.follows_current:
            return
        ledger = bounded_read(snapshot, "legacy-state.json")
        index = json.loads(bounded_read(snapshot, "index.json"))
        verify_contents(snapshot, ledger, index)
        self.records = {}
        for entry in json.loads(ledger)["entries"]:
            ref, edition = entry["artifact_ref"], entry["version_ref"]
            if not REF.fullmatch(ref) or not VERSION.fullmatch(edition) or ref in self.records:
                raise ValueError("Invalid legacy current reference")
            self.records[ref] = {
                "ref": ref, "edition": edition, "title": entry["title"],
                "content": entry["summary"], "url": self.authority.origin + "/view/" + ref,
            }

    def visible(self, cookie):
        catalog = self.authority.catalog(cookie)
        if (not isinstance(catalog, dict) or catalog.get("access_contract") != "dm.resource-access/v1"
                or catalog.get("home_ref") not in (self.home, "home:" + self.home)
                or not isinstance(catalog.get("entries"), list)):
            raise Failure(503, "unavailable")
        result = []
        for item in catalog["entries"]:
            if not isinstance(item, dict) or not isinstance(item.get("resource_ref"), str):
                raise Failure(503, "unavailable")
            match = RESOURCE.fullmatch(item["resource_ref"])
            if not match:
                continue
            reference = match[1]
            if self.records is None:
                edition = item.get("version_ref")
                title, summary = item.get("title"), item.get("summary")
                if (not isinstance(edition, str) or not VERSION.fullmatch(edition)
                        or not isinstance(title, str) or not 1 <= len(title) <= 1024
                        or not isinstance(summary, str) or len(summary) > 8192):
                    raise Failure(503, "unavailable")
                entry = {"ref": reference, "edition": edition, "title": title,
                         "content": summary, "url": self.authority.origin + "/view/" + reference}
                # Presentation hints the catalog already carries; absent or unexpected values are omitted.
                if item.get("kind") in ("artifact", "link"):
                    entry["kind"] = item["kind"]
                if isinstance(item.get("updated_at"), str) and len(item["updated_at"]) <= 40:
                    entry["updated_at"] = item["updated_at"]
                # Provenance, when the catalog carries it: the topic it was published from.
                if topic_ref(item.get("topic")):
                    entry["topic"] = item["topic"]
                work = item.get("url")
                if isinstance(work, str) and IMAGE.fullmatch(work) and work.split("/")[2] == reference:
                    entry["image"] = work
                result.append(entry)
            else:
                record = self.records.get(reference)
                if record and record["edition"] == item.get("version_ref"):
                    result.append(record)
        return result
