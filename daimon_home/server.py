"""Serve Home's DAC v0 boundary from a single configured installation."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic, sleep
from urllib.parse import parse_qs, unquote, urlsplit

from .legacy_catalog import LegacyCatalog
from .registry import Failure, Registry, require
from .surface import CATALOG, SURFACES, TOPIC_SURFACE, project, project_topic
from .registry import PUBLICATION, TOPIC
from .shared_session import SharedSession

# A trusted host on another dmn origin (Holodeck) names the origin whose browser
# session it forwards. Only origins selected at startup are accepted, and the same
# shared authority revalidates the session for that origin on every request.
PROJECTION_HEADER = "X-Home-Projection-Origin"

SCHEMA = "https://json-schema.org/draft/2020-12/schema"
TEXT = {"type": "string"}
READERS = {"type": "array", "items": TEXT, "maxItems": 32, "uniqueItems": True}
# Owner filters per projection surface. They only hide what Home already allows.
HIDDEN_ON = {"type": "array", "items": {"enum": sorted(set(SURFACES.values()))}, "uniqueItems": True}
NOTE = {
    "title": {"type": "string", "minLength": 1, "maxLength": 120, "pattern": r"\S"},
    "kind": {"enum": ["note", "link"]},
    "content": {"type": "string", "minLength": 1, "maxLength": 4096, "pattern": r"\S"},
}


def object_schema(properties, required):
    return {"$schema": SCHEMA, "type": "object", "properties": properties,
            "required": list(required), "additionalProperties": False}


# Provenance: the stable key (`<chat>-<thread>`) of the Gateway topic an edition was published from.
TOPIC_REF = {"type": "string", "pattern": "^-?[0-9]{1,20}-(?=[0-9]*[1-9])[0-9]{1,20}$"}
PUBLISH = object_schema({**NOTE, "publication": TEXT, "readers": READERS, "hiddenOn": HIDDEN_ON, "topic": TOPIC_REF},
                        NOTE)
PUBLISH["oneOf"] = [{"required": ["publication"], "not": {"required": ["hiddenOn"]}}, {"required": ["readers"]}]
PUBLISH["if"] = {"properties": {"kind": {"const": "link"}}}
PUBLISH["then"] = {"properties": {"content": {"pattern": "^https://"}}}
EDITION = object_schema({**NOTE, "ref": TEXT, "edition": TEXT, "author": TEXT, "hiddenOn": HIDDEN_ON, "topic": TOPIC_REF},
                        (*NOTE, "ref", "edition", "author", "hiddenOn"))
SCHEMAS = {
    # favorites: the pair's favorite topics, present only in the pair's own snapshot.
    "/schemas/home": object_schema({"publications": {"type": "array", "items": EDITION},
                                    "favorites": {"type": "array", "items": object_schema(
                                        {"publication": TEXT, "actor": TEXT}, ("publication", "actor"))}},
                                   ("publications",)),
    "/schemas/publication": object_schema({**NOTE, "author": TEXT, "topic": TOPIC_REF}, (*NOTE, "author")),
    "/schemas/publish": PUBLISH,
    "/schemas/readers": object_schema({"publication": TEXT, "readers": READERS}, ("publication", "readers")),
    "/schemas/visibility": object_schema({"publication": TEXT, "hiddenOn": HIDDEN_ON}, ("publication", "hiddenOn")),
    "/schemas/favorite": object_schema({"publication": {"type": "string", "pattern": "^" + PUBLICATION.pattern + "$"},
                                        "favorite": {"type": "boolean"}}, ("publication", "favorite")),
}
ACTIONS = {"home.publish": "publish", "home.set-readers": "readers", "home.set-visibility": "visibility",
           "home.favorite": "favorite"}
MANIFEST = {
    "dac": "0", "id": "home", "version": "0.1.0",
    "resources": [{"type": ref, "schema": "schemas/" + ref} for ref in ("home", "publication")],
    "actions": [{"name": name, "input": "schemas/" + schema, "requires": "write"}
                for name, schema in ACTIONS.items()],
    "projections": {"surface": [{"id": surface, "catalogs": [CATALOG]} for surface in (*SURFACES, TOPIC_SURFACE)],
                    "place": [], "text": True},
}


class TopicRecords:
    """The pair's private topic records written by `daimon-home-topics refresh`."""

    def __init__(self, path):
        self.path = Path(path)
        self.cached = (None, "unavailable")

    def read(self):
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            if stamp == self.cached[0]:
                return self.cached[1]
            if stat.st_size > 4 * 1024 * 1024:
                raise ValueError("oversized topic records")
            value = json.loads(self.path.read_bytes())
            if not isinstance(value, dict) or value.get("schema") != "dm.home-active-topics/v1":
                raise ValueError("unexpected topic records")
        except (OSError, ValueError):
            return "unavailable"
        self.cached = (stamp, value)
        return value


def read_generated(path):
    """slot -> publication ref from the regeneration ledger, or {} when absent."""
    try:
        ledger = json.loads(Path(path).read_text())
        return {slot: value["publication"] for slot, value in ledger.items()
                if isinstance(value, dict) and isinstance(value.get("publication"), str)}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def serve(registry, address=("127.0.0.1", 0), *, shared_session=None, web=None, legacy_catalog=None,
          projections=None, topics=None, generated=None):
    streams = BoundedSemaphore(12)
    roles = {name: role for name, role in registry.actors.values()}
    projections = dict(projections or {})

    class HomeHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(8)

        def send(self, code, value):
            data = json.dumps(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_web(self, path):
            kind, data = web[path]
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            # The Home's selected appearance is a same-origin stylesheet with its font
            # assets; publication thumbnails are same-origin works.
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                             "style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self'; "
                             "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def session(self):
            """The browser authority for this request and whether it is a projection origin."""
            requested = self.headers.get(PROJECTION_HEADER)
            if requested is None or requested == shared_session.origin:
                return shared_session, False
            if requested in projections:
                return projections[requested], True
            raise Failure(403, "forbidden")

        def actor(self):
            authorization = self.headers.get("Authorization")
            if authorization is not None or shared_session is None:
                return registry.actor(authorization)
            session, _ = self.session()
            if self.command == "POST" and self.headers.get("Origin") != session.origin:
                raise Failure(403, "forbidden")
            ref = session.actor(self.headers.get("Cookie"))
            return registry.browser_actor(
                ref, verified_visitor=bool(legacy_catalog and legacy_catalog.follows_current)
            )

        def legacy(self):
            if not legacy_catalog or self.headers.get("Authorization") is not None:
                return []
            if self.session()[1]:
                # The previous Home catalog belongs to this Home's own origin.
                return []
            return legacy_catalog.visible(self.headers.get("Cookie"))

        def topics_for(self, actor):
            """The pair's topic records for the pair's own actors; None for anyone else."""
            if topics is None or actor[1] not in ("human", "daimon"):
                return None
            return topics.read()

        def events(self, actor, ref):
            since = registry.read(actor, ref)["revision"]
            observe_legacy = bool(legacy_catalog and ref == registry.home
                                  and self.headers.get("Authorization") is None)
            prior_legacy = self.legacy() if observe_legacy else []
            prior_topics = self.topics_for(actor)
            if not streams.acquire(blocking=False):
                raise Failure(503, "capacity")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "private, no-store")
                self.end_headers()
                self.wfile.write(b": connected\n\n")
                deadline = monotonic() + 30
                next_auth = monotonic() + 2
                while monotonic() < deadline:
                    sleep(.25)
                    try:
                        legacy_changed = False
                        if shared_session and self.headers.get("Authorization") is None and monotonic() >= next_auth:
                            if self.actor() != actor:
                                return
                            if observe_legacy:
                                visible = self.legacy()
                                legacy_changed = visible != prior_legacy
                                prior_legacy = visible
                            next_auth = monotonic() + 2
                        revision = registry.read(actor, ref)["revision"]
                        current_topics = self.topics_for(actor)
                        topics_changed = current_topics is not prior_topics
                        prior_topics = current_topics
                    except Failure:
                        return
                    if revision != since or legacy_changed or topics_changed:
                        if shared_session and self.headers.get("Authorization") is None:
                            try:
                                if self.actor() != actor:
                                    return
                            except Failure:
                                return
                            next_auth = monotonic() + 2
                        data = json.dumps({"ref": ref, "revision": revision}).encode()
                        self.wfile.write(b"event: revision\ndata: " + data + b"\n\n")
                        since = revision
            finally:
                streams.release()

        def dispatch(self):
            try:
                try:
                    target = urlsplit(self.path)
                except ValueError as error:
                    raise Failure(400, "invalid") from error
                path = target.path
                query = parse_qs(target.query, keep_blank_values=True, max_num_fields=6)
                if self.command == "GET" and path in ("/daimon-app.json", *SCHEMAS):
                    return self.send(200, MANIFEST if path == "/daimon-app.json" else SCHEMAS[path])
                actor = self.actor()
                if self.command == "GET" and web and path in web:
                    return self.send_web(path)
                if self.command == "GET" and path == "/access/self":
                    return self.send(200, {"home": registry.home, "actor": actor[0], "role": actor[1]})
                if self.command == "GET":
                    if path == "/migration/catalog" and legacy_catalog:
                        return self.send(200, {"entries": self.legacy()})
                    if path.startswith("/resources/"):
                        return self.send(200, registry.read(actor, unquote(path[len("/resources/"):])))
                    ref = query.get("ref", [""])[0]
                    if path == "/events":
                        return self.events(actor, ref)
                    surface = path[len("/surfaces/"):] if path.startswith("/surfaces/") else None
                    origin = shared_session.origin if shared_session else ""
                    # The client's layout choice; anything else is one column.
                    columns = {"2": 2, "3": 3}.get(query.get("columns", ["1"])[0], 1)
                    if surface == TOPIC_SURFACE:
                        snapshot = registry.read(actor, ref)
                        records = self.topics_for(actor)
                        key = query.get("topic", [""])[0]
                        if snapshot["type"] != "home" or records is None:
                            raise Failure(404, "invalid")
                        if query.get("catalog") != [CATALOG] or not TOPIC.fullmatch(key):
                            raise Failure(406 if query.get("catalog") != [CATALOG] else 400, "invalid")
                        return self.send(200, {"ref": ref, "revision": snapshot["revision"],
                                               "messages": project_topic(snapshot, records, key, origin=origin,
                                                                         viewer=actor[0], columns=columns)})
                    if surface in SURFACES:
                        snapshot = registry.read(actor, ref)
                        if snapshot["type"] != "home":
                            raise Failure(404, "invalid")
                        if query.get("catalog") != [CATALOG]:
                            raise Failure(406, "invalid")
                        return self.send(200, {"ref": ref, "revision": snapshot["revision"],
                                               "messages": project(snapshot, actor[1] != "reader", legacy=self.legacy(),
                                                                   projection=SURFACES[surface],
                                                                   topics=self.topics_for(actor),
                                                                   generated=generated() if generated else None,
                                                                   origin=origin, viewer=actor[0],
                                                                   roles=roles, columns=columns)})
                if self.command == "POST" and path.startswith("/actions/"):
                    name = unquote(path[len("/actions/"):])
                    if name not in ACTIONS:
                        raise Failure(404, "invalid")
                    registry.allowed(actor, write=True)
                    require(self.headers.get_content_type() == "application/json")
                    size = int(self.headers.get("Content-Length", "0"))
                    require(0 < size <= 16384)
                    value = json.loads(self.rfile.read(size), parse_constant=lambda _: None)
                    return self.send(200, registry.apply(actor, name, value))
                raise Failure(404, "invalid")
            except Failure as error:
                self.send(error.status, {"ok": False, "reason": error.reason})
            except (ValueError, RecursionError):
                self.send(400, {"ok": False, "reason": "invalid"})
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return

        do_GET = do_POST = dispatch

    return ThreadingHTTPServer(address, HomeHandler)


def load_web(directory):
    files = {}
    for route, name, kind in (("/", "index.html", "text/html; charset=utf-8"),
                              ("/mount.js", "mount.js", "text/javascript; charset=utf-8")):
        with (directory / name).open("rb") as stream:
            data = stream.read(4 * 1024 * 1024 + 1)
        if not data or len(data) > 4 * 1024 * 1024:
            raise ValueError("Invalid Home web bundle size")
        files[route] = (kind, data)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--identity", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--writer-epoch", type=int, default=0)
    parser.add_argument("--web-dir", type=Path)
    publications = parser.add_mutually_exclusive_group()
    publications.add_argument("--legacy-snapshot", type=Path)
    publications.add_argument("--follow-home-catalog", action="store_true")
    parser.add_argument("--shared-origin")
    parser.add_argument("--shared-identity")
    parser.add_argument("--topics", type=Path,
                        help="the pair's private topic records (daimon-home-topics refresh --output)")
    parser.add_argument("--generated-ledger", type=Path,
                        help="the regeneration ledger naming the generated publications")
    parser.add_argument("--projection-origin", action="append", default=[],
                        help="another HTTPS origin whose browser session a trusted host may forward")
    args = parser.parse_args()
    if bool(args.shared_origin) != bool(args.shared_identity):
        parser.error("provide both shared session arguments")
    shared_session = SharedSession(args.shared_origin, args.shared_identity) if args.shared_origin else None
    if args.projection_origin and not shared_session:
        parser.error("a projection origin needs the existing shared browser authority")
    if len(set(args.projection_origin)) != len(args.projection_origin) or args.shared_origin in args.projection_origin:
        parser.error("select each projection origin once, apart from the Home origin")
    projections = {origin: SharedSession(origin, args.shared_identity) for origin in args.projection_origin}
    project_catalog = args.legacy_snapshot is not None or args.follow_home_catalog
    if project_catalog and not shared_session:
        parser.error("the Home catalog needs the existing shared browser authority")
    os.umask(0o077)
    registry = Registry(args.state, json.loads(args.identity.read_text()), writer_epoch=args.writer_epoch)
    web = load_web(args.web_dir) if args.web_dir else None
    legacy = LegacyCatalog(args.legacy_snapshot, registry.home, shared_session) if project_catalog else None
    with serve(registry, ("127.0.0.1", args.port), shared_session=shared_session, web=web,
               legacy_catalog=legacy, projections=projections,
               topics=TopicRecords(args.topics) if args.topics else None,
               generated=(lambda: read_generated(args.generated_ledger)) if args.generated_ledger else None) as http:
        http.serve_forever()


if __name__ == "__main__":
    main()
