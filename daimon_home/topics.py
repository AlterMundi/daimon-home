"""Project a pair's active Gateway topics into private Home records.

The records are a pure function of three read-only inputs:

- the Gateway topic inventory (`daimon-gateway --control CONFIG topics list DAYS`,
  schema `telecodex.topic-inventory/v1`), which carries each topic's last
  bridge-attributed conversation time;
- the Gateway's retained observer card for each selected topic
  (`observer summary #Topic`, `model_call: false`), when one exists;
- the topic's continuity checkpoint (`CONTINUITY.md`) in its workspace, used only
  for sections that hold real content rather than the migration template;
- what each topic published. A publication that records the topic it was
  published from (`topic`, the stable `<chat>-<thread>` key, in the Home
  publisher's store entry or a DAC edition's provenance) is attributed to that
  topic exactly (`"provenance": "exact"`). Older publications without it fall back
  to the Home publisher's own `"status": "published"` receipt recorded in a native
  transcript, joined to the topic through the Gateway's record of that native
  thread (`"provenance": "inferred"`); never a title match.

No model turn runs. The same inputs always produce the same records. The output
holds topic titles and summaries, which are private to the pair: write it with
owner-only permissions and serve it only to the pair's own actors.

    daimon-home-topics refresh --output PATH --topics-root DIR --control CMD [--continue-link URL]
        [--home-store STATE --pair-human REF] [--home-dac DB] [--gateway-db DB --transcripts DIR... --cache PATH]
    daimon-home-topics plan INVENTORY.json [--topics-root DIR]
"""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import unicodedata
import shlex
import sqlite3
import subprocess
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .registry import topic_ref

SCHEMA = "dm.home-active-topics/v1"
INVENTORY = "telecodex.topic-inventory/v1"
DAYS = 14
LIMIT = 12
TEXT_LIMIT = 1200
CLOSED = {"closed", "deleted"}
# Observer card headings, in reading order, with the Home's own labels.
OBSERVER = (("Purpose", "Para qué es"), ("Current work", "Dónde está ahora"),
            ("Decisions and corrections", "Decisiones"), ("Open questions", "Preguntas abiertas"))
CHECKPOINT = (("Purpose", "Para qué es"), ("Current state", "Dónde está ahora"),
              ("Decisions", "Decisiones"), ("Next steps", "Próximos pasos"))
# Lines the workspace migration wrote into every checkpoint. A section made only
# of these says nothing about the topic and is skipped.
TEMPLATE = [re.compile(p, re.I) for p in (
    r"^record the purpose of this (topic|conversation) here\.?$",
    r"^review this file and record the current state and next steps\.?$",
    r"^workspace prepared by migration [0-9a-f-]+ on \d{4}-\d{2}-\d{2}\.?$",
    r"^no repository selected; the topic works in this folder\.?$",
    r"^no native session yet\.?$",
    r"^native session [0-9a-f-]+ continues unchanged\.?$",
    r"^\d{4}-\d{2}-\d{2}: this topic moved into its own workspace \(source: owner migration [0-9a-f-]+\)\.?$",
)]


def parse_time(value):
    """An RFC 3339 instant with up to nanoseconds, or None when absent or unreadable."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)", value)
    if not match:
        return None
    base, fraction, zone = match.groups()
    try:
        moment = datetime.fromisoformat(base + "." + (fraction or "0")[:6].ljust(6, "0")
                                        + ("+00:00" if zone == "Z" else zone))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc)


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def clip(text, limit=TEXT_LIMIT):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0]
    return cut + "…"


def first_sentence(text, limit=180):
    text = " ".join(text.split())
    match = re.match(r"(.+?[.!?])(\s|$)", text)
    return clip(match.group(1) if match else text, limit)


def markdown_sections(text):
    sections, current = {}, None
    for line in text.splitlines():
        heading = re.fullmatch(r"##\s+(.+?)\s*", line)
        if heading:
            current = heading.group(1)
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    return sections


def real_lines(lines):
    kept = []
    for line in lines:
        value = re.sub(r"^\s*[-*]\s+", "", line).strip()
        if value and not any(pattern.match(value) for pattern in TEMPLATE):
            kept.append(value)
    return kept


def checkpoint_sections(text):
    """Checkpoint sections with real content, in the Home's order. Template-only sections are dropped."""
    found = markdown_sections(text or "")
    result = []
    for heading, label in CHECKPOINT:
        lines = real_lines(found.get(heading, []))
        if lines:
            result.append({"title": label, "text": clip("\n".join(lines))})
    return result


def observer_sections(text):
    """Sections of a retained observer card (`observer summary`). The header lines are provenance."""
    if not isinstance(text, str):
        return [], None
    observed = re.search(r"^Observed: (\S+)", text, re.M)
    headings = "|".join(re.escape(h) for h, _ in OBSERVER)
    parts = re.split(rf"^({headings}):\s*", text, flags=re.M)
    found = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    sections = [{"title": label, "text": clip(found[heading])}
                for heading, label in OBSERVER if found.get(heading, "").strip()]
    moment = parse_time(observed.group(1)) if observed else None
    return sections, (iso(moment) if moment else None)


def topic_key(item):
    key = item.get("key") or {}
    chat, thread = key.get("chat_id"), key.get("thread_id")
    if type(chat) is not int or type(thread) is not int or thread <= 0:
        return None
    return f"{chat}-{thread}"


# The pair's main conversation: the general thread every Gateway body opens first.
MAIN_THREAD = 1
MAIN_LABEL = "Conversación principal"


def gateway_title(item):
    """The name the Gateway records for a topic: its Telegram name, else its display name, else None."""
    name = ((item.get("telegram") or {}).get("name") or {}).get("value")
    if isinstance(name, str) and name.strip():
        return clip(name, 120)
    summary = item.get("title_summary")
    return clip(summary, 120) if isinstance(summary, str) and summary.strip() else None


def topic_title(item):
    """A topic's label. An untitled topic is still shown: the main conversation as such, any other by its thread.

    The label is for people only; the topic is identified by its stable key."""
    title = gateway_title(item)
    if title:
        return title
    thread = (item.get("key") or {}).get("thread_id")
    if type(thread) is not int or thread <= 0:
        return None
    return MAIN_LABEL if thread == MAIN_THREAD else f"Tema {thread}"


def catalog(inventory, *, publications=None):
    """Every open topic of an inventory: (last activity or None, key, title), most recent first.

    Activity is the later of the last conversation and the topic's latest attributed publication."""
    if not isinstance(inventory, dict) or inventory.get("schema") != INVENTORY:
        raise ValueError("unexpected topic inventory")
    observed = parse_time(inventory.get("observed_at"))
    if observed is None or not isinstance(inventory.get("items"), list):
        raise ValueError("unexpected topic inventory")
    publications = publications or {}
    rows, seen = [], set()
    for item in inventory["items"]:
        if not isinstance(item, dict) or item.get("lifecycle") in CLOSED:
            continue
        key, title = topic_key(item), topic_title(item)
        if not key or not title or key in seen:
            continue
        seen.add(key)
        moments = [parse_time(item.get("last_bridge_conversation_at"))]
        moments += [parse_time(p.get("published_at")) for p in publications.get(key, [])[:1]]
        moments = [m for m in moments if m and m <= observed + timedelta(minutes=5)]
        rows.append((max(moments, default=None), key, title))
    rows.sort(key=lambda row: (-(row[0].timestamp() if row[0] else 0), row[1]))
    return observed, rows


def select(inventory, *, days=DAYS, limit=LIMIT, publications=None):
    """The active topics (activity inside the window), most recent first, split at the limit."""
    observed, rows = catalog(inventory, publications=publications)
    since = observed - timedelta(days=days)
    active = [row for row in rows if row[0] and row[0] >= since]
    if limit is None:
        return observed, active, []
    return observed, active[:limit], active[limit:]


IMAGE = re.compile(r"\.(png|jpe?g|webp|gif|avif)$", re.I)
PUBLICATIONS_PER_TOPIC = 6
# Audiences the pair's own Home viewer always includes. `individual` also counts
# when the pair's human is a recipient; a tribe or another person's grant does not.
PAIR_AUDIENCES = {"public", "vpn", "human"}


def visible_to_pair(entry, pair_human):
    if entry.get("visibility") in PAIR_AUDIENCES:
        return True
    return (entry.get("visibility") == "individual" and pair_human is not None
            and pair_human in (entry.get("recipients") or []))


def edition_topics(entry):
    """(topic key, instant) for each retained edition of a store entry that records its topic."""
    editions = [entry, *(v for v in entry.get("versions") or [] if isinstance(v, dict))]
    return [(topic_ref(e["topic"]), parse_time(e.get("updated_at"))) for e in editions if topic_ref(e.get("topic"))]


def store_item(ref, entry):
    item = {"ref": ref, "title": clip(str(entry.get("title") or entry.get("id") or ref), 120),
            "kind": entry.get("kind"), "viewer": "/view/" + ref}
    if entry.get("summary"):
        item["summary"] = clip(str(entry["summary"]), 240)
    point = entry.get("entrypoint")
    if entry.get("kind") == "artifact" and isinstance(point, str) and IMAGE.search(point) and "/" not in point:
        item["image"] = f"/works/{ref}/current/{point}"
    return item


def dac_item(publication):
    item = {"ref": publication["ref"], "title": clip(str(publication["title"]), 120), "kind": publication["kind"]}
    if publication["kind"] == "link":
        item["url"] = publication["content"]
    else:
        item["summary"] = clip(str(publication["content"]), 240)
    return item


def attribute(receipts, threads, entries, *, pair_human=None, limit=PUBLICATIONS_PER_TOPIC, dac=()):
    """Publications per topic, from the topic each publication records it was published from.

    entries: the Home store's current entries. An edition's `topic` (and the
    instant it was published) attributes the publication to that topic exactly.
    dac: the pair's DAC publications with their editions' recorded topics (dac_provenance).
    receipts: (native thread, artifact ref, receipt instant) found in transcripts, and
    threads: native thread -> topic key as recorded by the Gateway. A receipt only
    attributes what predates recorded provenance: a publication none of whose
    retained editions records a topic, or a receipt older than its first that does.
    Retired or unknown refs are dropped, as are publications whose audience does
    not include the pair. Each item says which source attributed it.
    """
    current = {entry["artifact_ref"]: entry for entry in entries
               if isinstance(entry, dict) and isinstance(entry.get("artifact_ref"), str)
               and visible_to_pair(entry, pair_human)}
    found, items, recorded_since = {}, {}, {}

    def note(key, ref, moment, source):
        moment_was, source_was = found.get((key, ref), (None, None))
        found[key, ref] = (max(m for m in (moment, moment_was) if m),
                           "exact" if "exact" in (source, source_was) else source)

    for ref, entry in current.items():
        items[ref] = store_item(ref, entry)
        marked = edition_topics(entry)
        if marked:
            recorded_since[ref] = min((m for _, m in marked if m), default=None)
        for key, moment in marked:
            if key and moment:
                note(key, ref, moment, "exact")
    for publication in dac:
        ref = publication["ref"]
        items[ref] = dac_item(publication)
        for key, at in publication["editions"]:
            moment = parse_time(at)
            if topic_ref(key) and moment:
                note(key, ref, moment, "exact")
    for thread, ref, at in receipts:
        key, moment = threads.get(thread), parse_time(at)
        if not key or ref not in current or not moment:
            continue
        if ref in recorded_since and (recorded_since[ref] is None or moment >= recorded_since[ref]):
            continue  # this publication records where it was published from
        note(key, ref, moment, "inferred")
    by_topic = {}
    for (key, ref), (moment, source) in found.items():
        item = dict(items[ref], published_at=iso(moment), provenance=source,
                    attribution="publication-topic" if source == "exact" else "publisher-receipt")
        by_topic.setdefault(key, []).append(item)
    for listed in by_topic.values():
        listed.sort(key=lambda item: (item["published_at"], item["ref"]), reverse=True)
        del listed[limit:]
    return by_topic


def normal_name(name):
    return "".join(ch for ch in unicodedata.normalize("NFKC", name).casefold() if ch.isalnum())


def describes_former_topic(card, title, former):
    """Whether an observer card describes the topic under a name it no longer has.

    A topic's workspace folder keeps the name the topic had when the workspace was
    made. When the topic was renamed since (and possibly repurposed), a retained card
    whose interpretation names that former name and never the current one predates
    the rename: it describes the earlier conversation, not this one."""
    if not isinstance(card, str) or not former or normal_name(former) == normal_name(title):
        return False
    body = card.split("\n\n", 1)[-1]
    body = re.sub(r"^Use /interaction .*$", "", body, flags=re.M)  # the Gateway's own hint names the current label
    folded = normal_name(body)
    return normal_name(former) in folded and normal_name(title) not in folded


def topic_record(row, observers, checkpoints, publications, former=None):
    last, key, title = row
    card = observers.get(key)
    if describes_former_topic(card, title, (former or {}).get(key)):
        card = None
    sections, card_at = observer_sections(card)
    source = "observer" if sections else None
    if not sections:
        sections = checkpoint_sections(checkpoints.get(key))
        source = "checkpoint" if sections else None
    purpose = next((s["text"] for s in sections if s["title"] == "Para qué es"), None)
    item = {"key": key, "title": title, "sections": sections}
    if last:
        item["last_activity"] = iso(last)
    if purpose:
        item["purpose"] = first_sentence(purpose)
    if source:
        item["source"] = source
    if card_at:
        item["source_observed_at"] = card_at
    if publications.get(key):
        item["publications"] = publications[key]
    return item


def active_topics(inventory, observers=None, checkpoints=None, *, days=DAYS, limit=LIMIT, continue_link=None,
                  publications=None, former=None):
    """Records for the Home's topic sections. A pure function of its arguments.

    `items` are the active topics shown as cards. A topic's latest publication
    counts as activity, so a topic that just published ranks with the most recent. `others` are every other open topic with the same
    fields, so a favorite stays complete when it is no longer active. `former` maps a
    topic key to the name its workspace folder records (see describes_former_topic).
    """
    observers, checkpoints, publications = observers or {}, checkpoints or {}, publications or {}
    observed, rows = catalog(inventory, publications=publications)
    since = observed - timedelta(days=days)
    active = [row for row in rows if row[0] and row[0] >= since]
    keep = active[:limit]
    kept = {row[1] for row in keep}
    records = {"schema": SCHEMA, "observed_at": iso(observed), "window_days": days,
               "items": [topic_record(row, observers, checkpoints, publications, former) for row in keep],
               "more": [title for _, key, title in active if key not in kept],
               "others": [topic_record(row, observers, checkpoints, publications, former)
                          for row in rows if row[1] not in kept]}
    if continue_link:
        records["continue_link"] = continue_link
    return records


def content_digest(records):
    """What a viewer sees, without the observation instant."""
    visible = {k: v for k, v in records.items() if k != "observed_at"}
    return sha256(json.dumps(visible, sort_keys=True).encode()).hexdigest()


# ---- I/O: the read-only Gateway sources and the private records file ----

def control(command, *args, timeout=30):
    completed = subprocess.run([*shlex.split(command), *args], capture_output=True, timeout=timeout, check=False)
    if completed.returncode != 0:
        raise RuntimeError("gateway control failed: " + " ".join(args[:2]))
    value = json.loads(completed.stdout)
    if value.get("ok") is not True:
        raise RuntimeError("gateway control refused: " + " ".join(args[:2]))
    return value["result"]


def workspace(root, key):
    suffix = "--" + key
    try:
        names = sorted(name for name in os.listdir(root) if name.endswith(suffix))
    except OSError:
        return None
    return Path(root, names[0]) if len(names) == 1 else None


def read_bounded(path, limit=65536):
    try:
        with open(path, "rb") as stream:
            return stream.read(limit).decode("utf-8", "replace")
    except OSError:
        return None


def former_names(root, keys):
    """The name each topic's workspace folder records (`<name>--<chat>-<thread>`)."""
    names = {}
    for key in keys:
        folder = workspace(root, key) if root else None
        if folder:
            names[key] = folder.name[:-len("--" + key)]
    return names


def checkpoint_texts(root, keys):
    texts = {}
    for key in keys:
        folder = workspace(root, key) if root else None
        text = read_bounded(folder / "CONTINUITY.md") if folder else None
        if text:
            texts[key] = text
    return texts


def write_private(path, value):
    path = Path(path)
    with NamedTemporaryFile("w", dir=path.parent, prefix=".topics-", delete=False, encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=1)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(stream.name, 0o600)
    os.replace(stream.name, path)


def gateway_threads(database):
    """Native thread -> topic key, read-only from the Gateway's own turn records."""
    db = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=5)
    try:
        rows = db.execute("SELECT DISTINCT t.native_thread_id, s.chat_id, s.thread_id FROM turns t "
                          "JOIN sessions s ON s.id = t.session_id WHERE t.native_thread_id IS NOT NULL").fetchall()
    finally:
        db.close()
    threads, seen = {}, {}
    for thread, chat, topic in rows:
        if type(chat) is int and type(topic) is int and topic > 0:
            seen.setdefault(thread, set()).add(f"{chat}-{topic}")
    # A native thread recorded under two topics has no single origin: leave it out.
    return {thread: keys.pop() for thread, keys in seen.items() if len(keys) == 1} | threads


THREAD = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")
# The publisher's receipt as a tool result stores it in a transcript line: JSON
# escaped exactly once. Deeper escaping is a quotation of some other receipt.
RECEIPT = re.compile(rb'(?<!\\)\\"status\\": \\"published\\"')
RECEIPT_REF = re.compile(rb"(?:/works/|/view/|%2Fview%2F)([0-9a-f]{32})")
STAMP = re.compile(rb'"timestamp":\s*"([^"]{20,40})"')


def transcript_files(roots, threads):
    found = {}
    for root in roots:
        for folder, _, names in os.walk(root):
            for name in names:
                match = THREAD.search(name)
                if match and match.group(1) in threads:
                    found[os.path.join(folder, name)] = match.group(1)
    return found


def scan_receipts(path, offset=0):
    """(ref, instant) receipts from an append-only JSONL transcript after offset; and the new offset."""
    receipts = []
    with open(path, "rb") as stream:
        stream.seek(offset)
        for line in stream:
            if not line.endswith(b"\n"):
                break  # a line still being written is read on the next refresh
            offset += len(line)
            if b"published" not in line:
                continue
            stamp = STAMP.search(line)
            for receipt in RECEIPT.finditer(line):
                ref = RECEIPT_REF.search(line, receipt.end(), receipt.end() + 600)
                if ref and stamp:
                    receipts.append((ref.group(1).decode(), stamp.group(1).decode()))
    return receipts, offset


def receipts_from(roots, threads, cache_path):
    """Incrementally collect publisher receipts per native thread. The cache holds offsets and findings."""
    cache = {}
    if cache_path and Path(cache_path).exists():
        try:
            cache = json.loads(Path(cache_path).read_text())
        except ValueError:
            cache = {}
    files = transcript_files(roots, threads)
    result, fresh = [], {}
    for path, thread in sorted(files.items()):
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        known = cache.get(path) or {}
        offset, found = known.get("offset", 0), known.get("receipts", [])
        if size < offset:
            offset, found = 0, []  # replaced, not appended
        if size > offset:
            try:
                more, offset = scan_receipts(path, offset)
            except OSError:
                continue
            found = found + [list(item) for item in more]
        fresh[path] = {"offset": offset, "receipts": found}
        result += [(thread, ref, at) for ref, at in found]
    if cache_path:
        write_private(cache_path, fresh)
    return result


def dac_provenance(database):
    """The pair's current DAC publications with the topic each of their editions recorded.

    Read-only. A store from before provenance has no table and contributes nothing."""
    db = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=5)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='provenance'").fetchone():
            return []
        rows = db.execute("SELECT p.ref, e.body, v.topic, v.recorded_at FROM provenance v "
                          "JOIN editions x ON x.ref=v.edition JOIN publications p ON p.ref=x.publication "
                          "JOIN editions e ON e.ref=p.selected ORDER BY p.rowid, v.recorded_at").fetchall()
    finally:
        db.close()
    publications = {}
    for ref, body, topic, at in rows:
        current = json.loads(body)
        publication = publications.setdefault(ref, {"ref": ref, "title": current["title"], "kind": current["kind"],
                                                    "content": current["content"], "editions": []})
        publication["editions"].append((topic, at))
    return list(publications.values())


def store_entries(path):
    value = json.loads(Path(path).read_text())
    if not isinstance(value, dict) or not isinstance(value.get("entries"), list):
        raise ValueError("unexpected Home store")
    return value["entries"]


def check_link(value):
    if value is None:
        return None
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise argparse.ArgumentTypeError("the continue link must be an https URL")
    return value


def main():
    parser = argparse.ArgumentParser(prog="daimon-home-topics", description=(__doc__ or "").split("\n")[0])
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("refresh", "plan"):
        command = commands.add_parser(name)
        command.add_argument("--topics-root", type=Path)
        command.add_argument("--days", type=int, default=DAYS)
        command.add_argument("--limit", type=int, default=LIMIT)
        command.add_argument("--continue-link", type=check_link,
                             help="where the pair continues a conversation (the DaimonApp conversation view)")
        command.add_argument("--gateway-db", type=Path, help="the Gateway database, opened read-only")
        command.add_argument("--transcripts", type=Path, action="append", default=[],
                             help="a directory of native transcripts (Codex sessions, Claude projects)")
        command.add_argument("--home-store", type=Path, help="the pair's Home publisher state.json")
        command.add_argument("--home-dac", type=Path, help="the pair's DAC Home store (home.sqlite3), opened read-only")
        command.add_argument("--pair-human", help="the pair human's recipient reference")
        command.add_argument("--cache", type=Path, help="private incremental transcript scan cache")
    refresh = commands.choices["refresh"]
    refresh.add_argument("--control", required=True,
                         help="the owner's Gateway control command, e.g. 'dm-gateway-control - -'")
    refresh.add_argument("--output", type=Path, required=True)
    commands.choices["plan"].add_argument("inventory", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    publications = {}
    if args.home_store or args.home_dac:
        threads, receipts = {}, []
        if args.gateway_db and args.transcripts and args.home_store:
            threads = gateway_threads(args.gateway_db)
            receipts = receipts_from(args.transcripts, threads, args.cache)
        publications = attribute(receipts, threads, store_entries(args.home_store) if args.home_store else [],
                                 pair_human=args.pair_human,
                                 dac=dac_provenance(args.home_dac) if args.home_dac else ())
    if args.action == "plan":
        inventory = json.loads(args.inventory.read_text())
        inventory = inventory.get("result", inventory)
    else:
        inventory = control(args.control, "topics", "list", str(args.days))
    _, rows = catalog(inventory, publications=publications)
    # Only a Gateway-recorded name selects an observer card; a fallback label could name another topic.
    named = {topic_key(item) for item in inventory.get("items", []) if isinstance(item, dict) and gateway_title(item)}
    observers = {}
    for _, key, title in rows if args.action == "refresh" else []:
        if key not in named:
            continue
        try:
            observers[key] = control(args.control, "observer", "summary", "#" + title, timeout=20).get("text")
        except (RuntimeError, ValueError, subprocess.TimeoutExpired):
            continue  # no retained card, or an ambiguous selector: fall back to the checkpoint
    records = active_topics(inventory, observers, checkpoint_texts(args.topics_root, [k for _, k, _ in rows]),
                            days=args.days, limit=args.limit, continue_link=args.continue_link, publications=publications,
                            former=former_names(args.topics_root, [k for _, k, _ in rows]))
    if args.action == "plan":
        print(json.dumps(records, ensure_ascii=False, indent=1))
        return
    previous = None
    if args.output.exists():
        try:
            previous = content_digest(json.loads(args.output.read_text()))
        except ValueError:
            previous = None
    changed = previous != content_digest(records)
    write_private(args.output, records)
    attributed = [p for item in records["items"] + records["others"] for p in item.get("publications") or []]
    print(json.dumps({"items": len(records["items"]), "more": len(records["more"]), "changed": changed,
                      "topics_with_publications": sum(1 for item in records["items"] if item.get("publications")),
                      "attributed": {source: sum(1 for p in attributed if p["provenance"] == source)
                                     for source in ("exact", "inferred")}}))


if __name__ == "__main__":
    main()
