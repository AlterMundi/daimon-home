from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from time import time

from daimon_home.legacy_catalog import LegacyCatalog
from daimon_home.server import serve
from daimon_home.shared_session import SharedSession
import test_dac


class SharedAuthorityTest(test_dac.HomeHTTPTest):
    def setUp(self):
        # Use the real DAC request handler and a loopback identity authority.
        super().setUp()
        self.origin = "https://home.example.test"
        sessions = {"owner": "Ada", "guest": "Guest", "other": "Neighbor", "visitor": "Unregistered"}
        self.visitor_can_read = True
        self.sessions = sessions

        class Authority(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(inner):
                name = sessions.get(inner.headers.get("Cookie", "").removeprefix("__Host-home="))
                status = 200 if inner.headers["Host"] == "home.example.test" and name else 401
                inner.send_response(status)
                inner.end_headers()
                if status == 200 and inner.path == "/catalog.json":
                    entries = []
                    if name == "Unregistered" and self.visitor_can_read:
                        entries.append({"resource_ref": "dm:resource:v1:" + "a" * 32,
                                        "version_ref": "b" * 64, "title": "Allowed catalog artifact",
                                        "summary": "One stable link"})
                    inner.wfile.write(json.dumps({"access_contract": "dm.resource-access/v1",
                                                  "home_ref": self.config["home"], "entries": entries}).encode())
                elif status == 200:
                    inner.wfile.write(json.dumps({
                        "contract": "dm.home-session/v1", "origin": self.origin, "expires": time() + 60,
                        "actor": {"kind": "human", "ref": name, "revision": "verified"},
                    }).encode())

        self.authority = ThreadingHTTPServer(("127.0.0.1", 0), Authority)
        thread = Thread(target=self.authority.serve_forever)
        thread.start()

        def stop_authority():
            self.authority.shutdown()
            thread.join()
            self.authority.server_close()

        self.addCleanup(stop_authority)
        browser = SharedSession(self.origin, f"http://127.0.0.1:{self.authority.server_port}/access/identity")
        self.browser_server = serve(self.registry, shared_session=browser,
                                    legacy_catalog=LegacyCatalog(None, self.config["home"], browser))
        browser_thread = Thread(target=self.browser_server.serve_forever)
        browser_thread.start()

        def stop_browser():
            self.browser_server.shutdown()
            browser_thread.join()
            self.browser_server.server_close()

        self.addCleanup(stop_browser)
        self.browser_base = f"http://127.0.0.1:{self.browser_server.server_port}"

    def test_browser_actor_and_revocation(self):
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        saved = self.command("Muse", "own-note", {"title": "Selected", "kind": "note",
                                                "content": "One Home", "readers": ["Guest"]})
        edition = "/resources/" + saved["result"]["edition"]

        def browser(path, session, forbidden=None, body=None, origin=None):
            request = Request(self.browser_base + path, headers={
                "Cookie": "__Host-home=" + session, **({"Origin": origin} if origin else {}),
                **({"Content-Type": "application/json"} if body is not None else {}),
            }, data=None if body is None else json.dumps(body).encode())
            try:
                with urlopen(request, timeout=4) as response:
                    return json.load(response)
            except HTTPError as error:
                with error:
                    self.assertEqual(error.code, forbidden)
                    return json.load(error)

        self.assertEqual(browser("/access/self", "owner")["actor"], "Ada")
        self.assertEqual(browser(edition, "guest")["data"]["author"], "Muse")
        browser(edition, "other", 403)
        browser(edition, "missing", 401)
        browser("/actions/home.publish", "owner", 403, {}, "https://wrong.example.test")
        browser("/actions/home.publish", "guest", 403, {}, self.origin)
        self.command("Ada", "revoke-reader", {"publication": saved["result"]["ref"], "readers": []},
                     action="home.set-readers")
        browser(edition, "guest", 403)
        self.sessions.pop("owner")
        browser("/access/self", "owner", 401)


    def test_verified_catalog_visitor_needs_no_local_account_or_dac_write_grant(self):
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        self.command("Muse", "pair-note", {"title": "Pair-only DAC note", "kind": "note",
                                           "content": "Only for the pair", "readers": []})
        headers = {"Cookie": "__Host-home=visitor"}

        def get(path):
            with urlopen(Request(self.browser_base + path, headers=headers), timeout=4) as response:
                return json.load(response)

        self.assertEqual(get("/access/self")["role"], "reader")
        surface = json.dumps(get(self.surface))
        self.assertIn("Allowed catalog artifact", surface)
        self.assertNotIn("Pair-only DAC note", surface)
        self.visitor_can_read = False
        self.assertNotIn("Allowed catalog artifact", json.dumps(get(self.surface)))
        action = Request(self.browser_base + "/actions/home.publish", data=b"{}",
                         headers={**headers, "Origin": self.origin, "Content-Type": "application/json"})
        with self.assertRaises(HTTPError) as denied:
            urlopen(action, timeout=4)
        with denied.exception as response:
            self.assertEqual(response.code, 403)
