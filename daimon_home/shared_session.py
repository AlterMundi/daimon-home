"""Resolve a same-origin browser session through the existing local Home authority."""
import http.client
import json
from time import time
from urllib.parse import urlsplit

from .registry import Failure


class SharedSession:
    def __init__(self, origin, endpoint):
        public = urlsplit(origin)
        local = urlsplit(endpoint)
        if (public.scheme != "https" or not public.hostname or public.username is not None
                or public.path or public.query or public.fragment
                or origin != f"https://{public.netloc}"
                or local.scheme != "http" or local.hostname != "127.0.0.1"
                or local.port is None or local.username is not None
                or local.path != "/access/identity" or local.query or local.fragment):
            raise ValueError("Select an HTTPS Home origin and the local Home identity endpoint")
        self.origin = origin
        self.host = public.netloc
        self.port = local.port

    def _get(self, path, cookie, limit):
        if not cookie or len(cookie) > 8192:
            raise Failure(401, "forbidden")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            connection.request("GET", path, headers={"Host": self.host, "Cookie": cookie})
            with connection.getresponse() as response:
                if response.status in (401, 403, 404):
                    raise Failure(401, "forbidden")
                if response.status != 200:
                    raise Failure(503, "unavailable")
                raw = response.read(limit + 1)
            if len(raw) > limit:
                raise Failure(503, "unavailable")
            return json.loads(raw)
        except (OSError, ValueError, http.client.HTTPException):
            raise Failure(503, "unavailable") from None
        finally:
            connection.close()

    def catalog(self, cookie):
        return self._get("/catalog.json", cookie, 1024 * 1024)

    def actor(self, cookie):
        try:
            session = self._get("/access/identity", cookie, 8192)
            actor = session["actor"]
            if (session["contract"] != "dm.home-session/v1" or session["origin"] != self.origin
                    or not time() < session["expires"] < float("inf") or actor["kind"] != "human"
                    or not isinstance(actor["revision"], str) or not actor["revision"]
                    or not isinstance(actor["ref"], str) or not actor["ref"]):
                raise Failure(401, "forbidden")
            return actor["ref"]
        except (KeyError, TypeError):
            raise Failure(503, "unavailable") from None
