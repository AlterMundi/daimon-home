#!/usr/bin/env python3
"""Read-only design check of a pair's generated Home as Caddy serves it.

    python3 -I tools/check_home_design.py [--target casa|casa-nueva] [--base URL] [--topics PATH]

The script fetches the selected Home upstream with the pair's existing owner-daimon
bearer (GET only; nothing is written to the live store) and asserts:

  1. the HTML shell links the Home's selected appearance (a same-origin /style.css
     stylesheet plus /home-style.js) and its CSP permits same-origin stylesheets;
  2. the layout scrolls: no fixed-height, overflow-hidden root (html/body/main);
  3. the Home surface is made of cards (Card, and Image where a publication has one);
  4. active topics are shown as cards ordered by real recent activity, inside the
     records' window, matching the private topic records;
  5. topic publications: active-topic cards preview what each topic published, and a
     topic's detail view renders "Lo que publicó" with exact viewer links, the
     observer/checkpoint status and a "Continuar en DaimonApp" link to the DaimonApp
     conversation view (no Telegram fallback);
  6. topic data stays with the pair: the topic surface refuses a request without the
     pair's credential, and the public route sends a signed-out browser to sign-in;
  7. favorites: against a disposable copy of the store (never the live one), the
     Favoritos panel is absent with no favorites and first, with publication cards
     and their topic label, once a favorite exists;
  8. the style authority itself answers (/style.json, /style.css on 127.0.0.1:8820).

Exit 0 = all pass, 1 = any fail.
"""
import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

PAIR = Path.home() / ".local/state/daimon-home-dac-review/pair"
ACCESS = "http://127.0.0.1:8820"
HOST = "compaii.dmn.homes"
CATALOG = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"
TARGETS = {"casa": "http://127.0.0.1:19175", "casa-nueva": "http://127.0.0.1:19178"}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (" :: " + detail if detail else ""))


def get(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def components(body):
    messages = json.loads(body)["messages"]
    return {c["id"]: c for c in messages[0]["createSurface"]["components"]}


def texts(found, ids):
    return [found[i]["text"] for i in ids if i in found and found[i]["component"] == "Text"]


def heading(found, text):
    return any(c["component"] == "Text" and c.get("text", "").lstrip("# ") == text for c in found.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--target", choices=TARGETS, default="casa-nueva")
    parser.add_argument("--base", help="override the loopback upstream")
    parser.add_argument("--topics", type=Path, default=PAIR / "active-topics.json")
    args = parser.parse_args()
    binding = json.loads((PAIR / "regeneration-binding.json").read_text())
    base = args.base or TARGETS[args.target]
    auth = {"Authorization": "Bearer " + binding["token"]}
    print(f"target /{args.target}/ upstream {base}")

    # 1. Shell, appearance and CSP.
    status, headers, body = get(base + "/", auth)
    html = body.decode("utf-8", "replace")
    check("shell 200", status == 200, f"status={status} bytes={len(body)}")
    links = re.findall(r"<link[^>]+rel=[\"']?stylesheet[^>]*>", html)
    scripts = re.findall(r"<script[^>]+src=[\"']([^\"']+)", html)
    check("shell links the Home stylesheet", any("/style.css" in l or "home.css" in l for l in links),
          f"stylesheet links={links or 'none'}")
    check("shell loads /home-style.js", any("home-style.js" in s for s in scripts), f"scripts={scripts}")
    csp = headers.get("Content-Security-Policy", "")
    style_src = re.search(r"style-src([^;]*)", csp)
    check("CSP allows same-origin stylesheets", bool(style_src and "'self'" in style_src.group(1)),
          f"style-src={style_src.group(1).strip() if style_src else 'absent'}")

    # 2. Scrollable layout: no root pinned to the viewport height with hidden overflow.
    css = " ".join(re.findall(r"<style>(.*?)</style>", html, re.S))
    pinned = []
    for selector, rules in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        roots = {s.strip() for s in selector.split(",")} & {"html", "body", "main"}
        if roots and re.search(r"(^|;)\s*height:\s*100(%|vh|dvh)", rules):
            pinned.append(selector.strip())
        if roots and re.search(r"overflow(-y)?:\s*hidden", rules):
            pinned.append(selector.strip() + " overflow:hidden")
    mount = get(base + "/mount.js", auth)[2]
    threed = b"CSS3DRenderer" in mount or b"PerspectiveCamera" in mount
    check("layout scrolls (no fixed-height root, no 3D viewport)", not pinned and not threed,
          f"pinned={pinned or 'none'} 3d_viewport={threed}")

    # 3. Cards.
    status, _, body = get(base + "/access/self", auth)
    home = json.loads(body)["home"] if status == 200 else binding["home"]
    query = {"ref": home, "catalog": CATALOG}
    status, _, body = get(f"{base}/surfaces/publications?{urlencode(query)}", auth)
    check("Home surface readable", status == 200, f"status={status}")
    page = components(body) if status == 200 else {}
    kinds = {}
    for c in page.values():
        kinds[c["component"]] = kinds.get(c["component"], 0) + 1
    check("Home surface is made of cards", kinds.get("Card", 0) >= 3, f"components={kinds}")

    # 4. Active topics by recency.
    records = None
    try:
        records = json.loads(args.topics.read_text())
    except (OSError, ValueError) as error:
        print(f"note: topic records unreadable ({error})")
    cards = page.get("topics_list", {}).get("children", [])
    shown = [re.sub(r"\\(.)", r"\1", t.strip("#* ")) for t in texts(page, [c + "_title" for c in cards])]
    check("active topics shown as cards", bool(cards) and all(page[c]["component"] == "Card" for c in cards),
          f"cards={len(cards)} first={shown[:4]}")
    if records:
        items = records["items"]
        stamps = [i.get("last_activity", "") for i in items]
        expected = [i["title"] for i in items]
        check("active topics ordered by recency", stamps == sorted(stamps, reverse=True) and shown == expected,
              f"shown={shown[:5]} newest={stamps[:2]}")
        window = records.get("window_days")
        from datetime import datetime, timedelta
        observed = datetime.fromisoformat(records["observed_at"].replace("Z", "+00:00"))
        inside = all(datetime.fromisoformat(s.replace("Z", "+00:00")) >= observed - timedelta(days=window)
                     for s in stamps)
        check("active topics inside the records window", inside and len(items) <= 12,
              f"window={window}d items={len(items)} observed={records['observed_at']}")
    else:
        check("active topics ordered by recency", False, "no topic records")

    # 5. Topic publications and detail.
    previews = [c for c in cards if c + "_pub0" in page]
    check("topic cards preview their publications", bool(previews),
          f"cards_with_publications={len(previews)}/{len(cards)}")
    tappable = [c for c in cards if page.get(c + "_open", {}).get("child") == c + "_head"]
    check("compact topic cards: the title row opens the topic (no separate button)",
          bool(cards) and len(tappable) == len(cards), f"tappable={len(tappable)}/{len(cards)}")
    status, _, body = get(f"{base}/surfaces/publications?{urlencode({**query, 'columns': '3'})}", auth)
    wide = components(body) if status == 200 else {}
    rows = wide.get("topics_list", {}).get("children", [])
    check("wide screens get a 3-column topic grid", bool(rows) and wide.get(rows[0], {}).get("component") == "Row"
          and len(wide[rows[0]]["children"]) == 3, f"rows={len(rows)}")
    key, item = None, {}
    if records and records["items"]:
        # Prefer a topic that both published and has a status summary.
        ranked = sorted(records["items"], key=lambda i: (not i.get("publications"), not i.get("sections")))
        key = ranked[0]["key"]
        item = ranked[0]
    detail = {}
    if key:
        status, _, body = get(f"{base}/surfaces/topic?{urlencode({**query, 'topic': key})}", auth)
        detail = components(body) if status == 200 else {}
        check("topic detail renders", status == 200 and "back" in detail and "header" in detail,
              f"topic={key} status={status}")
    else:
        check("topic detail renders", False, "no active topic")
    link = detail.get("continue", {}).get("action", {}).get("functionCall", {}).get("args", {}).get("url", "")
    label = detail.get("continue_label", {}).get("text", "")
    daimonapp = re.fullmatch(r"https://[^/]+/interaction/\?view=conversation(&client=standalone)?", link or "")
    check("detail has 'Continuar en DaimonApp' with the DaimonApp conversation link",
          label == "Continuar en DaimonApp" and bool(daimonapp), f"label={label!r} url={link or 'none'}")
    telegram = [c.get("text", "") for c in detail.values() if "Telegram" in str(c.get("text", ""))]
    check("detail has no Telegram fallback", not telegram, f"mentions={telegram[:1]}")
    if daimonapp:
        public = link.replace("https://compaii.dmn.homes", "") if link.startswith("https://compaii.dmn.homes/") else None
        code = get("https://compaii.dmn.homes" + public)[0] if public else None
        check("DaimonApp conversation view answers", code == 200, f"status={code}")
    root = detail.get("root", {}).get("children", [])
    published = detail.get("published_list", {}).get("children", [])
    viewers = [detail.get(c + "_open", {}).get("action", {}).get("functionCall", {}).get("args", {}).get("url", "")
               for c in published]
    near_top = heading(detail, "Lo que publicó") and "published" in root and (
        "status" not in root or root.index("published") < root.index("status"))
    check("detail shows 'Lo que publicó' above the status summary", near_top,
          f"cards={len(published)} order={root}")
    check("detail publication links are exact viewers", bool(viewers) and all(re.search(r"/view/[0-9a-f]{32}$", v)
                                                                               for v in viewers),
          f"links={len(viewers)}")
    expected = bool(key and item.get("sections"))
    check("detail shows where the topic stands (observer card or real checkpoint)", ("status" in detail) == expected,
          f"has_summary={expected} source=" + (detail.get("status_source", {}).get("text", "")[:70] or "none"))

    # 6. Pair-only topic data.
    status, _, _ = get(f"{base}/surfaces/topic?{urlencode({**query, 'topic': key or '0-1'})}")
    check("topic surface refuses requests without the pair's credential", status in (401, 403), f"status={status}")
    public = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}",
                             f"https://{HOST}/{args.target}/"], capture_output=True, text=True, timeout=20).stdout
    check("public route sends a signed-out browser to sign-in", public.startswith("302") and "sso" in public,
          public)

    # 7. Favorites, against a disposable copy of the store.
    favorites_check(binding, home, args, page)

    # 8. Style authority.
    h = {"Host": HOST, "X-Daimon-Vpn": "0"}
    s1, _, b1 = get(ACCESS + "/style.json?surface=home", h)
    check("access /style.json resolves an appearance", s1 == 200 and bool(json.loads(b1).get("appearance")),
          f"status={s1}")
    s2, _, b2 = get(ACCESS + "/style.css?surface=home", h)
    check("access /style.css serves appearance CSS", s2 == 200 and b":root{" in b2, f"status={s2} bytes={len(b2)}")

    print("RESULT:", "PASS" if all(results) else "FAIL", f"({sum(results)}/{len(results)})")
    return 0 if all(results) else 1


def favorites_check(binding, home, args, page):
    live = page.get("root", {}).get("children", [])
    print(f"note: live page root = {live}")
    if args.target != "casa-nueva":
        check("favorites panel (disposable store)", False, "the selected Home has no favorites action")
        return
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from daimon_home.registry import Registry
        from daimon_home.server import TopicRecords, read_generated, serve
    except ImportError as error:
        check("favorites panel (disposable store)", False, f"import failed: {error}")
        return
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "home.sqlite3"
        with sqlite3.connect(f"file:{PAIR / 'home.sqlite3'}?mode=ro", uri=True) as source, \
                sqlite3.connect(copy) as target:
            source.backup(target)
        copy.chmod(0o600)
        server = serve(Registry(copy, json.loads((PAIR / "identity.json").read_text())),
                       topics=TopicRecords(args.topics),
                       generated=lambda: read_generated(PAIR / "regeneration-ledger.json"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        auth = {"Authorization": "Bearer " + binding["token"]}
        query = urlencode({"ref": home, "catalog": CATALOG})
        try:
            snapshot = json.loads(get(f"{base}/resources/{home}", auth)[2])
            for favorite in list(snapshot["data"].get("favorites", [])):
                if favorite["actor"] == binding["actor"]:
                    act(base, auth, home, favorite["publication"], False)
            others = [f for f in json.loads(get(f"{base}/resources/{home}", auth)[2])["data"].get("favorites", [])]
            root = components(get(f"{base}/surfaces/publications?{query}", auth)[2])["root"]["children"]
            if not others:
                check("favorites panel absent with zero favorites", "favorites" not in root, f"root={root}")
            records = json.loads(args.topics.read_text())
            pick = next((p for i in records["items"] for p in i.get("publications", [])), None)
            if pick is None:
                check("favorites panel first with one favorite", False, "no attributed publication to mark")
                return
            act(base, auth, home, pick["ref"], True)
            found = components(get(f"{base}/surfaces/publications?{query}", auth)[2])
            root = found["root"]["children"]
            first = found.get("favorites_list", {}).get("children", [None])[0]
            check("favorites panel first with one favorite", root[:2] == ["header", "favorites"], f"root={root[:3]}")
            check("favorite cards are publications with their topic label",
                  first is not None and found[first]["component"] == "Card"
                  and found.get(first + "_topic", {}).get("action", {}).get("event", {}).get("name") == "home.open-topic"
                  and pick["title"] in found.get(first + "_title", {}).get("text", "").replace("\\", ""),
                  f"card={first} title={pick['title'][:40]!r}")
        finally:
            server.shutdown()
            server.server_close()


def act(base, auth, home, publication, value):
    import uuid
    revision = json.loads(get(f"{base}/resources/{home}", auth)[2])["revision"]
    request = urllib.request.Request(f"{base}/actions/home.favorite", method="POST", headers={
        **auth, "Content-Type": "application/json"}, data=json.dumps({
            "target": home, "expectedRevision": revision, "idempotencyKey": uuid.uuid4().hex,
            "args": {"publication": publication, "favorite": value}}).encode())
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


if __name__ == "__main__":
    sys.exit(main())
