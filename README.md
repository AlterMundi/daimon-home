# Home

A pair's publications share one registry and one resource policy. The web
entrance and a house mount consume the same DAC v0 app. The human and the
daimon act under independent identities. This package is a clean implementation
for one pair, separate from the existing Home fleet and Homemaker.

## Disposable installation

Requires Python 3.11+. Install with `python -m pip install .` or use
`python -m daimon_home.server` from this checkout. The runtime has no
third-party dependencies. The HTTP listener is loopback-only. An installation
that exposes it needs its own authenticated HTTPS host/proxy. The synthetic
browser test supplies test identities at the loopback transport. This package
does not supply a production identity provider.

```sh
daimon-home-dac --identity /path/to/pair.json --state /path/to/home.sqlite3 --port 8789
```

The private configuration contains `home` (the opaque resource reference) and
`actors` (a map from actor references to `{role, sha256}`). Select exactly one
`human` and one `daimon`; separately enroll any known `reader` identities.
Use different random tokens of at least 32 bytes and put only their SHA-256
digests in the configuration. The actor sends its own token as a bearer token
over the trusted transport. Each installation uses its own database and keys.
Keep pair configuration and state in pair custody. A shared reverse proxy
routes requests and receives no publication grant.

## DAC

The application serves `daimon-app.json`, resource schemas, `resources`,
`actions`, revision notifications at `events`, and the A2UI Basic Catalog
`publications` surface. Hosts mount the same Home reference and use their
current actor on each call. The app checks that actor for catalog visibility,
actions and both stable and exact-edition reads. Reader revisions represent
their visible projection, so a pair-only publication does not change them.

- `home.publish` targets the Home. For a new publication, pass a title,
  `kind` (`note` or `link`), content and explicit `readers` array. Use
  `[]` for the pair. For the next edition, pass the existing
  `publication` instead of `readers`. The result identifies the stable
  publication and exact edition references. An optional `topic` records the
  Gateway topic the edition was published from: its stable key
  `<chat_id>-<thread_id>` (thread > 0), never the topic's label. It is written
  once with the edition, never inherited by the next one, and shown only to the
  pair (`topic` in its entries and publication reads).
- `home.set-readers` sets current readers of a publication. Historical reads
  also require the grant recorded at the edition. To share with a newly
  invited reader, set the current grant and publish the next edition.
- `home.set-visibility` sets the owner's per-surface filter of a publication:
  `hiddenOn` lists the projection surfaces (`web`, `holodeck`) where it
  is hidden; `[]` shows it on every surface. A new publication may also pass
  `hiddenOn`; the next edition keeps the current filter. Only the pair can set
  it. It is presentation, not access control: to grant or withhold a
  publication change its readers.
- The write, opaque revision and retained retry receipt commit together.
  Keep the exact original key and request on retry. The MVP refuses before
  exceeding 32 publications or 1024 successful write receipts in a store.
  The fixture retires its own database when the test ends. Edition URLs,
  asset uploads, arbitrary deployments and public authorship are outside this
  slice.

Home web and the Holodeck house are two projection surfaces of the same Home.
One DAC decision selects what an actor may see. The `publications` surface
(web) and the `house-publications` surface (Holodeck) then apply their own
owner filter, which can only hide something on that surface and never widens
the decision. Readers see a new revision when a filter changes what they see.
The daimon's MCP publisher offers a `set-visibility` tool; the owner can also
run `daimon-home-dac-publisher set-visibility BINDING PUBLICATION
[--hidden-on web|holodeck]...`.

The Basic Catalog surface displays the publications allowed by Home and offers
a pair-only note action. The DAC action also supports HTTPS links and explicit
reader sharing. The first web fixture uses Proyección's real browser renderer.
With `HOLODECK_CHECKOUT` set to a checkout containing the H1 house mount,
the same test also uses the real Holodeck route and browser panel. It asserts
snapshot parity, visitor filtering, per-surface filters (hidden on one
surface, shown on the other, never shown to an unauthorized viewer) and
removal from both surfaces when a grant is revoked.
The combined CI journey gives a disposable Gateway topic an MCP publication
tool bound to the synthetic daimon's Home credential. The real native tool
runs against the same loopback Home registry; the synthetic provider never
contacts OpenAI. The browser verifies the retained author, reader visibility
and revocation on both mounts. Set `GATEWAY_CHECKOUT`, `GATEWAY_BINARY` and
`CODEX_BINARY` to run this path locally. With those variables absent the
browser test retains its direct HTTP baseline.
The CI journey pins Proyección, Holodeck and Gateway to commits on their
default branches. A weekly workflow (also runnable by hand) compares those
pins with the current heads; on drift it runs the same journey on the new
heads and opens or updates one pull request with the bump and its result.
For the Clúster worker see the [onboarding adapter](docs/cluster-onboarding.md).
See the [hosted Holodeck contract](docs/house-host-adoption.md) and
[pair migration design](docs/pair-migration.md) for staged adoption.

## Regenerating a pair's Home and archiving its previous house

`daimon-home-regenerate plan RECORDS` shows the publications generated from a
pair's records document (`dm.home-regeneration-records/v1`: identity, topics,
previous-house counts and the archive address). `apply RECORDS --binding
BINDING --ledger LEDGER` converges the Home to them as the pair's bound daimon
through `home.publish`; the same records give the same publications and a
lost result is adopted on retry instead of duplicated. The archive link is a
pair-only publication. `archive-index RECORDS --archive DIR` writes a static,
script-free index and README for an archive copied with
`daimon-home-legacy-snapshot`.

`daimon-home-archive-server --root DIR --port PORT` serves archives read-only
on loopback, without symlinks or traversal and with a sandbox policy. Put it
behind a proxy that first asks the pair's Home to read the archive publication
as the current visitor, so only the pair opens it.

## The generated Home page: topics, publications and favorites

The web entrance renders the Home's Basic Catalog surface in document flow (no
3D viewport), so it scrolls on phones and in the Telegram WebView, and maps the
Home's selected appearance (`/style.css`, kept current by `/home-style.js`) onto
the catalog's CSS variables. Serve it on the Home's own origin.

For the pair's own actors the page starts with **Favoritos** (publications each
of them starred with `home.favorite`, newest first; absent when there are none),
then **Temas activos**: the topics with conversation or publication activity in
the last 14 days, most recent first, at most 12, each as a card with its purpose
and what it published. A card opens the topic surface (`/surfaces/topic?topic=`):
what the topic published (exact viewer links), where it stands (the Gateway's
retained observer card, else real checkpoint sections) and a link to continue in
DaimonApp's conversation view (`--continue-link`). Publications follow, grouped as the pair's notes, works and links.

`daimon-home-topics refresh` writes the private topic records the server reads
with `--topics`. It runs no model: it reads the Gateway's `topics list` and
`observer summary` control commands and each topic's `CONTINUITY.md`. A
publication is attributed to the topic it records it was published from: the
`topic` of a Home publisher store entry (`--home-store`, the publisher's
`--topic` or its detection inside a Gateway topic turn) or of a DAC edition
(`--home-dac`, read-only). Each attributed publication carries `"provenance":
"exact"`. Older publications without a recorded topic fall back to the Home
publisher's own `"status": "published"` receipt in a native transcript whose
thread the Gateway records for that topic (`"provenance": "inferred"`); a receipt
never overrides recorded provenance. Run it from a timer; `--generated-ledger` lets the page
place the regenerated identity, topics and archive publications.

## Verification

```sh
python3 -m unittest discover -s tests -v
PROYECCION_CHECKOUT=../proyeccion CHROMIUM=/usr/bin/chromium node tests/web.mjs
```

The HTTP suite uses two independent publishers and two reader identities,
a temporary store, exact version reads, revisions and revocation. The browser
suite runs the Home and Proyección servers on disposable loopback ports with
synthetic credentials. It checks a daimon's typed HTTP write, a human's actual
surface action and live removal of a revoked publication. The default direct test
publisher is the no-Gateway baseline.
