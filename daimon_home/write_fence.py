"""Inspect or advance a pair's DAC writer generation using its private store."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from .registry import Failure, Registry, require

def status(path, home):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db, db:
        db.execute("BEGIN")
        ref, revision = db.execute("SELECT ref, revision FROM home WHERE id=1").fetchone()
        require(ref == home)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='write_fence'").fetchone():
            epoch, = db.execute("SELECT epoch FROM write_fence WHERE id=1").fetchone()
        else:
            epoch = 0
        return {"epoch": epoch, "revision": revision}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--identity", type=Path, required=True)
    command = parser.add_subparsers(dest="operation", required=True)
    command.add_parser("status")
    advance = command.add_parser("advance")
    advance.add_argument("--expected-epoch", type=int, required=True)
    advance.add_argument("--expected-revision", required=True)
    options = parser.parse_args()
    if options.state.is_symlink() or not options.state.is_file():
        parser.error("provide an existing private Home store")
    if options.state.stat().st_uid != os.geteuid() or options.state.stat().st_mode & 0o077:
        parser.error("provide an owner-only Home store")
    os.umask(0o077)
    try:
        identity = json.loads(options.identity.read_text())
        if options.operation == "status":
            result = status(options.state, identity["home"])
        else:
            registry = Registry(options.state, identity)
            result = registry.advance_writer(expected_epoch=options.expected_epoch,
                                             expected_revision=options.expected_revision)
    except Failure as error:
        parser.exit(1, json.dumps({"ok": False, "reason": error.reason}) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
