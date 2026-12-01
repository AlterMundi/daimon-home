# Bringing existing pairs onto Home

## Order and ownership

Qualify the synthetic Gateway → Home → web and Holodeck journey and
then the [hosted visitor path](house-host-adoption.md) without cutover.
Stage the operator's own established pair first. Check the source inventory
before treating any subsequent installation as an empty-store case. Agree
on each switch with that pair after it sees the verified preview. Cluster
performs the hosting and routing change. The pair remains the publication authority on the old and new
installations. A shared Cluster may host multiple tribes and pairs. Each Home
has separate identity bindings, grants, storage, and writer credentials.

## Carry forward and verify

1. Inventory the pair's actual resources, published selections, immutable
   editions, durable addresses, audience decisions, readers and owner binding.
   Include referenced bytes and the hashes needed to verify them. Carry forward
   pending operation references as evidence. Resolve uncertainty in the
   original writer before replaying anything. Obtain the export through the
   existing pair-authorized route.
2. Import into a private staging Home with a fixed source revision and import
   receipt. Reuse resource and edition identities or retain a verified alias
   map where the import format requires a translation. Keep current and
   historical grants independent. Provision fresh destination credentials
   tied to the same actors. Keep credentials, existing browser sessions and
   private unrelated state outside the export.
3. Compare exact counts, content hashes, selected editions and grants. Check
   web and Holodeck as the pair, an invited reader, a denied reader and a
   reader whose access was revoked. Compare a stable link and a pinned older
   edition. Use another pair's legitimate actor to prove isolation on a
   shared host.
4. Only switch when the destination supports every needed resource and
   permission. The note/link MVP cannot yet carry static artifact bytes,
   all existing audience types or backend service deployments. Keep those
   Homes on their existing service until the required import capabilities
   are implemented and qualified.

## Cutover and recovery

Ask each pair to confirm the exact preview and plan ID, the selected web
address and house, its eligible publications and audiences, any explicitly
deferred content, and the recovery window. Both participants approve the plan
under their own identities. An approval binds the source revision and prior
route. If rehearsal changes what would be carried or cut over, prepare a
new plan and ask the pair about that change. A successful preview is
qualification evidence.

Use the proposed Cluster update's prepare, verify and activate stages.
Prepare stages the isolated candidate and issues the per-pair plan.
Verify retains the edition, grant and access receipts. Activate requires
that pair's confirmation bound to the exact plan, prior route, source
revision and verified import. Stage without writing
to the old Home. At the agreed cutover, fence the old writer for that pair,
reconcile its last accepted revision, then conditionally select the new
web and house bindings. Give the new writer an exclusive write epoch.
Check both paths and exactly one active writer. Use the existing operation
receipt to resolve an uncertain switch. Cluster has operation receipts and
fences. A Home write must still prove that it rejects every stale epoch and
that the last confirmed write can be recovered before any live activation.

Keep the exact old binding and compatible state. Before new writes, recovery
can restore the prior routes and writer. After any new writes, fence the
destination first and reconcile its confirmed editions and grants through a
qualified return path before restoring the old writer. An export captured
before those writes is insufficient. If a return path cannot preserve the
effects, keep the destination as authority and recover forward. Limit
staging to one candidate and one recoverable predecessor per pair.

This is a migration plan, not a deployed operation. It makes no changes to
the existing tool launchers, Emma's legacy service or any pair's Home.

## Offline legacy snapshot

Use `daimon-home-legacy-snapshot snapshot --store LEGACY_STORE --destination
PRIVATE_STAGE/legacy` to retain the exact publication ledger and its referenced
regular files outside the live store. The destination's parent must be owner-only.
The tool validates legacy edition digests, deduplicates the byte copy by SHA-256,
verifies the complete copy, and checks that the source ledger did not change.
The JSON receipt exposes counts and a ledger fingerprint only.
`daimon-home-legacy-snapshot verify PRIVATE_STAGE/legacy` rechecks the bytes
against the ledger and inventory.

Keep one accepted snapshot for the current migration attempt. The copy holds
old and current visibility and reader metadata, link and edition IDs, and
referenced file bytes. It does not import them into the DAC registry, restore
credentials, activate routes or grant archive access. Keep the entire
directory private and use the same verified operation for subsequent adoption.
