"""Serve read-only pair archives on a loopback port.

    daimon-home-archive-server --root DIRECTORY --port PORT

The reverse proxy authorizes each request first (for example against the pair-only
archive publication in the pair's Home) and maps the pair's route onto
/<pair>/... below the root. This server only reads: GET and HEAD, no symlinks, no
parent traversal, and every response is sandboxed so archived HTML cannot run
scripts or read the Home origin.
"""
import argparse
import html
import mimetypes
import os
import stat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit

HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("Cache-Control", "private, no-store"),
    ("Content-Security-Policy", "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; "
                                "style-src 'self' 'unsafe-inline'; font-src 'self'"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Robots-Tag", "noindex, nofollow"),
)


def resolve(root_fd, parts):
    """Open each component relative to the root without following symlinks."""
    fd = os.dup(root_fd)
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except OSError:
        os.close(fd)
        return None


def handler(root_fd):
    class Archive(BaseHTTPRequestHandler):
        server_version = "home-archive"
        sys_version = ""

        def log_message(self, *_):
            pass

        def reply(self, code, body=b"", kind="text/plain; charset=utf-8", extra=()):
            self.send_response(code)
            for name, value in HEADERS + tuple(extra):
                self.send_header(name, value)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body) if isinstance(body, bytes) else body))
            self.end_headers()
            return self.command != "HEAD"

        def do_GET(self):
            raw = urlsplit(self.path).path
            path = PurePosixPath(unquote(raw))
            parts = [p for p in path.parts if p != "/"]
            if (not parts or any(p in (".", "..") or p.startswith(".") or "\0" in p for p in parts)):
                if self.reply(404, b"not found"):
                    self.wfile.write(b"not found")
                return
            fd = resolve(root_fd, parts)
            if fd is None:
                if self.reply(404, b"not found"):
                    self.wfile.write(b"not found")
                return
            try:
                info = os.fstat(fd)
                if stat.S_ISDIR(info.st_mode):
                    if not raw.endswith("/"):
                        self.reply(301, b"", extra=(("Location", quote(parts[-1]) + "/"),))
                        return
                    index = resolve(fd, ["index.html"])
                    if index is not None:
                        os.close(fd)
                        fd, info = index, os.fstat(index)
                        parts = [*parts, "index.html"]
                    else:
                        names = sorted(n for n in os.listdir(fd) if not n.startswith("."))
                        items = "".join(f'<li><a href="{html.escape(quote(n))}{"/" if stat.S_ISDIR(os.stat(n, dir_fd=fd, follow_symlinks=False).st_mode) else ""}">'
                                        f"{html.escape(n)}</a></li>" for n in names)
                        body = (f'<!doctype html><meta charset="utf-8"><title>{html.escape(parts[-1])}</title>'
                                f'<p><a href="../">..</a></p><ul>{items}</ul>').encode()
                        if self.reply(200, body, "text/html; charset=utf-8"):
                            self.wfile.write(body)
                        return
                if not stat.S_ISREG(info.st_mode):
                    if self.reply(404, b"not found"):
                        self.wfile.write(b"not found")
                    return
                kind = mimetypes.guess_type(parts[-1])[0] or "application/octet-stream"
                if kind.startswith("text/") or kind in ("application/json", "image/svg+xml", "application/javascript"):
                    kind += "; charset=utf-8"
                if self.reply(200, info.st_size, kind):
                    with os.fdopen(os.dup(fd), "rb") as stream:
                        while chunk := stream.read(1 << 16):
                            self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return
            finally:
                os.close(fd)

        do_HEAD = do_GET

    return Archive


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    root_fd = os.open(args.root, os.O_RDONLY | os.O_DIRECTORY)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler(root_fd)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
