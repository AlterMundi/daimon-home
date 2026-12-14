"""One pair's confirmed publication state and authorization."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4


class Failure(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def token_digest(value):
    return sha256(value.encode()).hexdigest()


# A Gateway topic reference: chat id and positive thread id.
TOPIC = re.compile(r"-?[0-9]{1,20}-[0-9]{1,20}")


def topic_ref(value):
    """A stable Gateway topic key (`<chat>-<thread>`, thread > 0), or None.

    Publications record the topic they were published from by this key, never by
    the topic's label: labels are renamed, the key is not."""
    if not isinstance(value, str) or not TOPIC.fullmatch(value):
        return None
    return value if int(value.rsplit("-", 1)[1]) > 0 else None
# A publication a favorite can name: a Home publication or a Home catalog work.
PUBLICATION = re.compile(r"[0-9a-f]{32}")

# Projection surfaces a publication can be hidden on (see surface.SURFACES).
PROJECTIONS = frozenset({"web", "holodeck"})


def require(condition):
    if not condition:
        raise Failure(400, "invalid")


class Registry:
    def __init__(self, path, identity, *, writer_epoch=0):
        self.path = path
        require(type(writer_epoch) is int and 0 <= writer_epoch < 2**63)
        self.writer_epoch = writer_epoch
        require(isinstance(identity, dict) and set(identity) == {"home", "actors"})
        self.home = identity["home"]
        actors = identity["actors"]
        require(isinstance(self.home, str) and 0 < len(self.home) <= 100 and "/" not in self.home)
        require(isinstance(actors, dict) and 2 <= len(actors) <= 64)
        self.actors = {}
        for actor, details in actors.items():
            require(isinstance(actor, str) and 0 < len(actor) <= 120)
            require(isinstance(details, dict) and set(details) == {"role", "sha256"})
            digest = details["sha256"]
            require(isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest))
            require(digest not in self.actors and details["role"] in {"human", "daimon", "reader"})
            self.actors[digest] = (actor, details["role"])
        require(sorted(role for _, role in self.actors.values() if role != "reader") == ["daimon", "human"])
        self.readers = {actor for actor, role in self.actors.values() if role == "reader"}
        with self.connection(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS home (id INTEGER PRIMARY KEY CHECK (id=1), ref TEXT, revision TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS publications (ref TEXT PRIMARY KEY, selected TEXT, grants TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS editions (ref TEXT PRIMARY KEY, publication TEXT, author TEXT, body TEXT, grants TEXT)")
            # Owner-selected surface filters. A separate table keeps earlier
            # writers' publication rows valid; absence means visible everywhere.
            db.execute("CREATE TABLE IF NOT EXISTS surface_filters (publication TEXT PRIMARY KEY, hidden_on TEXT NOT NULL)")
            # Pair-owned favorites: each of the pair's actors marks publications
            # (a Home publication or a Home catalog work, by reference) it wants first.
            db.execute("CREATE TABLE IF NOT EXISTS favorites (actor TEXT NOT NULL, publication TEXT NOT NULL, "
                       "revision TEXT NOT NULL, PRIMARY KEY(actor, publication))")
            # Provenance: the Gateway topic an edition was published from. Written
            # once with its edition and never updated; a separate table keeps
            # earlier writers' edition rows valid and ignores it on rollback.
            db.execute("CREATE TABLE IF NOT EXISTS provenance (edition TEXT PRIMARY KEY, topic TEXT NOT NULL, "
                       "recorded_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS receipts (actor TEXT, action TEXT, key TEXT, body TEXT, result TEXT, PRIMARY KEY(actor, action, key))")
            db.execute("INSERT OR IGNORE INTO home VALUES(1, ?, ?)", (self.home, uuid4().hex))
            require(db.execute("SELECT ref FROM home").fetchone()[0] == self.home)
            db.execute("CREATE TABLE IF NOT EXISTS write_fence (id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO write_fence VALUES(1, 0)")

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.create_function("home_writer_epoch", 0, lambda: self.writer_epoch)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @staticmethod
    def writer_state(db):
        state = db.execute("SELECT epoch, revision FROM write_fence CROSS JOIN home").fetchone()
        return dict(state)

    def advance_writer(self, *, expected_epoch, expected_revision):
        require(type(expected_epoch) is int and 0 <= expected_epoch < 2**63 - 1
                and isinstance(expected_revision, str) and 0 < len(expected_revision) <= 128)
        with self.connection(write=True) as db:
            state = self.writer_state(db)
            if state != {"epoch": expected_epoch, "revision": expected_revision}:
                raise Failure(409, "stale")
            # Every supported DAC write commits its revision in the same
            # transaction. Roll that transaction back for a stale or older
            # executable, even if it never calls the explicit epoch check.
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS home_revision_fence
                BEFORE UPDATE OF revision ON home
                WHEN home_writer_epoch() != (SELECT epoch FROM write_fence)
                BEGIN SELECT RAISE(ABORT, 'stale_home_writer'); END
            """)
            db.execute("UPDATE write_fence SET epoch = epoch + 1")
            return self.writer_state(db)

    def actor(self, header):
        if not header or not header.startswith("Bearer ") or len(header) > 512:
            raise Failure(401, "forbidden")
        actor = self.actors.get(token_digest(header[7:]))
        if not actor:
            raise Failure(401, "forbidden")
        return actor

    def browser_actor(self, ref, *, verified_visitor=False):
        actor = next((candidate for candidate in self.actors.values() if candidate[0] == ref), None)
        if actor and actor[1] != "daimon":
            return actor
        if actor is None and verified_visitor:
            return ref, "reader"
        raise Failure(403, "forbidden")

    def allowed(self, actor, grants=None, write=False):
        name, role = actor
        if role != "reader":
            return
        if write or (grants is not None and name not in grants):
            raise Failure(403, "forbidden")

    def entries(self, db, actor):
        rows = db.execute(
            "SELECT p.ref, p.selected, p.grants, e.grants AS edition_grants, e.body, e.author, f.hidden_on, "
            "v.topic FROM publications p JOIN editions e ON p.selected=e.ref "
            "LEFT JOIN surface_filters f ON f.publication=p.ref "
            "LEFT JOIN provenance v ON v.edition=e.ref ORDER BY p.rowid"
        )
        result = []
        for row in rows:
            grants = json.loads(row["grants"])
            try:
                self.allowed(actor, grants)
                self.allowed(actor, json.loads(row["edition_grants"]))
            except Failure:
                continue
            # The surface filter is applied only after Home's access decision above.
            entry = dict(ref=row["ref"], edition=row["selected"], author=row["author"],
                         hiddenOn=json.loads(row["hidden_on"] or "[]"), **json.loads(row["body"]))
            if row["topic"] and actor[1] != "reader":
                # Where the pair published from is the pair's own context, not a reader's.
                entry["topic"] = row["topic"]
            result.append(entry)
        return result

    def snapshot(self, db, actor):
        entries = self.entries(db, actor)
        # A reader cannot observe a revision caused solely by hidden content.
        revision = (db.execute("SELECT revision FROM home").fetchone()[0]
                    if actor[1] != "reader" else token_digest(encoded(entries)))
        data = {"publications": entries}
        if actor[1] != "reader":
            # Favorites are the pair's own state and never part of a reader's projection.
            # Newest-marked first.
            data["favorites"] = [{"publication": row[0], "actor": row[1]} for row in db.execute(
                "SELECT publication, actor FROM favorites ORDER BY rowid DESC")]
        return {"ref": self.home, "type": "home", "revision": revision, "data": data}

    def read(self, actor, ref):
        with self.connection() as db:
            if ref == self.home:
                return self.snapshot(db, actor)
            row = db.execute(
                "SELECT e.*, p.grants AS current_grants, v.topic FROM editions e JOIN publications p "
                "ON e.publication=p.ref LEFT JOIN provenance v ON v.edition=e.ref "
                "WHERE e.ref=? OR (p.ref=? AND e.ref=p.selected)", (ref, ref)
            ).fetchone()
            if not row:
                raise Failure(403 if actor[1] == "reader" else 404, "forbidden" if actor[1] == "reader" else "invalid")
            self.allowed(actor, json.loads(row["current_grants"]))
            self.allowed(actor, json.loads(row["grants"]))
            data = dict(**json.loads(row["body"]), author=row["author"])
            if row["topic"] and actor[1] != "reader":
                data["topic"] = row["topic"]
            return {"ref": ref, "type": "publication", "revision": row["ref"], "data": data}

    def grant_list(self, value):
        require(isinstance(value, list) and len(value) <= 32 and all(isinstance(x, str) for x in value))
        require(len(set(value)) == len(value) and set(value) <= self.readers)
        return sorted(value)

    @staticmethod
    def surface_filter(value):
        require(isinstance(value, list) and all(isinstance(x, str) for x in value))
        require(len(set(value)) == len(value) and set(value) <= PROJECTIONS)
        return sorted(value)

    @staticmethod
    def set_filter(db, publication, hidden_on):
        if hidden_on:
            db.execute("INSERT INTO surface_filters VALUES(?, ?) ON CONFLICT(publication) "
                       "DO UPDATE SET hidden_on=excluded.hidden_on", (publication, encoded(hidden_on)))
        else:
            db.execute("DELETE FROM surface_filters WHERE publication=?", (publication,))

    def apply(self, actor, action, command):
        self.allowed(actor, write=True)
        require(isinstance(command, dict) and set(command) == {"target", "expectedRevision", "idempotencyKey", "args"})
        key, expected, args = (command[k] for k in ("idempotencyKey", "expectedRevision", "args"))
        require(command["target"] == self.home and isinstance(key, str) and 0 < len(key) <= 128
                and isinstance(expected, str) and len(expected) <= 128 and isinstance(args, dict))
        body = token_digest(encoded(command))
        with self.connection(write=True) as db:
            state = self.writer_state(db)
            if state["epoch"] != self.writer_epoch:
                raise Failure(409, "stale")
            previous = db.execute("SELECT body, result FROM receipts WHERE actor=? AND action=? AND key=?",
                                  (actor[0], action, key)).fetchone()
            if previous:
                if previous["body"] != body:
                    raise Failure(409, "invalid")
                return json.loads(previous["result"])
            if expected != state["revision"]:
                raise Failure(409, "stale")
            if db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] >= 1024:
                raise Failure(409, "capacity")
            if action == "home.publish":
                result = self.publish(db, actor, args)
            elif action == "home.set-visibility":
                require(set(args) == {"publication", "hiddenOn"} and isinstance(args["publication"], str))
                hidden_on = self.surface_filter(args["hiddenOn"])
                require(db.execute("SELECT 1 FROM publications WHERE ref=?", (args["publication"],)).fetchone())
                self.set_filter(db, args["publication"], hidden_on)
                result = {"ref": args["publication"], "hiddenOn": hidden_on}
            elif action == "home.favorite":
                require(set(args) == {"publication", "favorite"} and isinstance(args["favorite"], bool))
                publication = args["publication"]
                require(isinstance(publication, str) and PUBLICATION.fullmatch(publication) is not None)
                if args["favorite"]:
                    count = db.execute("SELECT COUNT(*) FROM favorites WHERE actor=?", (actor[0],)).fetchone()[0]
                    if count >= 64:
                        raise Failure(409, "capacity")
                    db.execute("INSERT INTO favorites VALUES(?, ?, ?) ON CONFLICT(actor, publication) DO NOTHING",
                               (actor[0], publication, state["revision"]))
                else:
                    db.execute("DELETE FROM favorites WHERE actor=? AND publication=?", (actor[0], publication))
                result = {"publication": publication, "favorite": args["favorite"]}
            else:
                require(action == "home.set-readers" and set(args) == {"publication", "readers"})
                require(isinstance(args["publication"], str))
                grants = self.grant_list(args["readers"])
                row = db.execute("UPDATE publications SET grants=? WHERE ref=?",
                                 (encoded(grants), args["publication"]))
                require(row.rowcount == 1)
                result = {"ref": args["publication"]}
            revision = uuid4().hex
            response = {"ok": True, "revision": revision, "result": result}
            db.execute("UPDATE home SET revision=?", (revision,))
            db.execute("INSERT INTO receipts VALUES(?, ?, ?, ?, ?)", (actor[0], action, key, body, encoded(response)))
            return response

    def publish(self, db, actor, args):
        fields = {"title", "kind", "content"}
        require(fields <= set(args) <= fields | {"publication", "readers", "hiddenOn", "topic"})
        # Optional provenance: the stable key of the Gateway topic this edition
        # was published from. Each edition records its own; none is inherited.
        topic = args.get("topic")
        require("topic" not in args or topic_ref(topic) is not None)
        content, kind, title = (args[k] for k in ("content", "kind", "title"))
        require(isinstance(title, str) and 0 < len(title.strip()) <= 120 and len(title) <= 120)
        require(isinstance(content, str) and 0 < len(content.strip()) <= 4096 and len(content) <= 4096)
        require(kind in ("note", "link"))
        if kind == "link":
            try:
                parsed = urlsplit(content)
                require(parsed.scheme == "https" and parsed.hostname and parsed.username is None
                        and parsed.password is None and not any(ord(c) < 33 or c == "\\" for c in content))
                parsed.port
            except ValueError as error:
                raise Failure(400, "invalid") from error
        ref, edition = args.get("publication"), uuid4().hex
        if "publication" in args:
            # The next edition keeps the publication's readers and surface filter.
            require(isinstance(ref, str) and "readers" not in args and "hiddenOn" not in args)
            previous = db.execute("SELECT grants FROM publications WHERE ref=?", (ref,)).fetchone()
            require(previous is not None)
            grants = previous["grants"]
            db.execute("UPDATE publications SET selected=? WHERE ref=?", (edition, ref))
        else:
            require("readers" in args)
            hidden_on = self.surface_filter(args.get("hiddenOn", []))
            if db.execute("SELECT COUNT(*) FROM publications").fetchone()[0] >= 32:
                raise Failure(409, "capacity")
            ref, grants = uuid4().hex, encoded(self.grant_list(args["readers"]))
            db.execute("INSERT INTO publications VALUES(?, ?, ?)", (ref, edition, grants))
            self.set_filter(db, ref, hidden_on)
        db.execute("INSERT INTO editions VALUES(?, ?, ?, ?, ?)",
                   (edition, ref, actor[0], encoded({k: args[k] for k in fields}), grants))
        if topic is not None:
            db.execute("INSERT INTO provenance VALUES(?, ?, ?)",
                       (edition, topic, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            return {"ref": ref, "edition": edition, "topic": topic}
        return {"ref": ref, "edition": edition}
