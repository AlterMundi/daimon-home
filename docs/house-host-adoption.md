# Connecting a hosted Home to its Holodeck house

A pair owns its Home, publications, editions and audiences. Its web address
and Holodeck house mount the same Home resource. Home applies the pair's
publication policy on both paths. Holodeck applies the house's entry policy
before mounting. The hosting operator provides routes and storage.

## Observed boundary

- Home #3 qualifies publication through Gateway and the same A2UI snapshot,
  visitor filtering and revocation in web and house with a synthetic pair.
  Home #5 qualifies local pair provisioning and independent actor credentials.
- Holodeck #43 exposes `resolveHouseHome({owner, actor, signal})` as a server
  dependency. The handler uses the verified owner of the current house and
  the authenticated visitor. It expects `{owner, homeRef, resource, surface,
  request}`, requires a registered `home:<32 lowercase hex>` reference,
  and negotiates Basic or Spatial HUD from the DAC v0 manifest. The server
  factory uses this dependency in tests. The production launcher does not wire
  it. The existing Home runtime resolves its configured bearer credentials;
  it has no integration for a visitor session verified at another origin.

## Production contract to implement

1. **Select the installation.** Extend the existing Home/Cluster installation
   registry. Given the verified house owner, select one enabled binding to
   the registered `homeRef`, Home DAC receiver, resource reference and
   publication surface. `homeRef` is the installation reference and
   `resource` is the DAC app's opaque reference. Treat them separately.
   Trusted operator configuration supplies the receiver address. Refuse
   missing, duplicate, stale or owner-mismatched bindings. Neither scene
   metadata nor browser input selects a destination.
2. **Authenticate the visitor at the existing shared access boundary.**
   Use the current Holodeck service admission and session revalidation,
   then have that shared authority authorize the visitor for the selected
   Home receiver. Extend that authority with an internal transport if needed.
   A cross-origin Home browser cookie or the pair's publisher token is
   insufficient. The receiver must verify the current actor and revision,
   the exact installation, the exact DAC target and the authorized request.
   The browser receives no receiver credential. No client-supplied actor
   header can select an identity. Until the authority can verify native
   visitors on this path, keep those mounts unavailable and qualify the
   authenticated browser path independently. Native publishing via Gateway
   already uses its own bound credential.
3. **Bind the DAC transport.** The adapter returns a `request` function
   closed over the verified visitor and registered receiver. Route only the
   manifest and that installation's DAC resources, surface, revision stream
   and declared actions. Carry the expected revision and idempotency key to
   the Home writer. The receiver authorizes reads, actions, receipt replay and
   events with Home's current policy. Preserve Holodeck's bounded timeouts
   and end its streams on departure. Disable the mount on an invalid session,
   missing binding or failed authorization. Keep the legacy route available.
4. **Qualify on a real host without switching a pair.** Stage the exact
   artifacts in a separate receiver with a synthetic pair. Wire production
   startup to that receiver explicitly. Observe the same publication and
   revision via authenticated web and the house, with no per-item mount
   configuration. Use an entitled guest and a guest who can enter the same
   house but cannot see the publication. Revoke the reader with both views
   open and verify event/read behavior, including reconnect. Try a different
   Home owner, stale actor/session, and a guest write. Verify that the pair's
   Gateway author remains correct and that raw caller-supplied destinations
   or actor claims cannot redirect a request. Test missing binding/receiver
   while the ordinary routes still serve. Record exact versions, authenticated
   readback and denial cases before considering adoption.

Reuse the existing shared access authority and keep its legacy login bound
to its own origin. A purpose-limited signed transport used elsewhere in a
Holodeck room is evidence that a service can preserve actor attribution. Its
key and application scope remain dedicated to that receiver. The choice of
transport must account for how the shared authority enforces expiry and
revocation during a stream. Maintain the legacy Home and Holodeck release
until these receiving checks pass.

## Adoption sequence

The first candidate is the operator's own established pair, using a private
mirror for rehearsal. After it has accepted an exact plan and the cutover
path is qualified, stage the new or low-content cases, then established
independent publishers and family pairs individually. The owning project
record selects pair names, real service inventories and the actual order.
New companions use the separate combined admission qualification before
being included here. See [pair migration](pair-migration.md) for the
inventory, confirmation and rollback associated with each change.

## Same-origin receiver for the first pair

The private DAC listener can reuse the existing paired Home browser session
when both entrances share their HTTPS origin. Start it with
`--shared-origin HTTPS_ORIGIN --shared-identity http://127.0.0.1:PORT/access/identity`.
The authority is selected at startup. Each browser request is revalidated by
that authority. The receiver derives the role from the pair's registry and,
in live catalog mode, treats other verified humans as read-only visitors.
It does not accept an HTTP actor header or give a visitor any DAC note grant.
POST requires the selected browser Origin. Native callers keep their own
bearer credentials.

Configure one `houseHomeDac` installation in Holodeck, with `owner`,
`homeRef`, `resource`, `surface: "house-publications"` and `base` (a private
`http://127.0.0.1:PORT/` listener). Use the existing registered owner
and Home references. Compare web and house from the same HTTPS session.
The browser session must be valid on this origin. Native visitors still need
a separate receiver qualification.

A house hosted on another origin (one Holodeck showing several pairs' houses)
forwards its own origin's session and names that origin in the
`X-Home-Projection-Origin` header. The receiver accepts it only when started
with `--projection-origin HTTPS_ORIGIN` for that origin (repeatable). The same
shared authority then revalidates the session for the named origin on every
request, so the one permission check is unchanged: the registry decides the
role, verified visitors stay readers and POST requires that origin. An origin
not selected at startup is refused. The previous Home catalog is projected
only on the Home's own origin.

Build the web renderer from the selected Proyección source with
`python web/build.py PROYECCION OUTPUT` after installing the pinned Node
dependencies there. Pass `--web-dir OUTPUT` to the Home receiver. Publish
the receiver through an existing same-origin route with a trailing slash
and strip that prefix on the upstream HTTP request. The HTML and script
use the same session, Home reference and DAC actions as the house.

## One check, two surfaces

The web entrance mounts the `publications` surface and the house mounts
`house-publications`. Both project the same Home after the same DAC
decision. Each applies only its own owner filter (`hiddenOn` `web` or
`holodeck`), which can hide an available publication on that surface and
never shows anything Home withholds. Holodeck derives entry to the selected
house from Home's decision; its room guest lists and house audience can only
narrow it. Revoking a reader removes the publication from both surfaces.

## Real visitor acceptance

Use a disposable note whose first edition already names the intended reader.
Each participant signs in with their own existing Home session. Choose two
visitors who can both enter the same house independently of the note's
audience, so a refusal at the house entrance cannot count as proof of
publication filtering. In both web and house, the granted reader sees the
same exact edition and the other visitor sees the surface without the note.
The pair revokes the note grant while the granted visitor retains both
views open. Verify removal in both places and repeat the read after reconnect.

Record the serving versions, edition, allowed and denied observations and
the confirmed revocation revision. Never retain browser sessions or tokens
in the receipt. A synthetic session can check the transport but cannot
qualify the experience of an independently signed-in visitor.
