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

1. Inventory the pair's actual resources, current published selections,
   durable addresses, audience decisions, readers and owner binding.
   Include referenced bytes and the hashes needed to verify them. Carry forward
   pending operation references as evidence. Resolve uncertainty in the
   original writer before replaying anything. Obtain the export through the
   existing pair-authorized route.
2. Import into a private staging Home with a fixed source revision and import
   receipt. Reuse stable resource identities or retain a verified alias
   map where the import format requires a translation. Carry the current edition
   and its effective grant. Provision fresh destination credentials
   tied to the same actors. Keep credentials, existing browser sessions and
   private unrelated state outside the export.
3. Compare exact counts, content hashes, selected editions and grants. Check
   web and Holodeck as the pair, an invited reader, a denied reader and a
   reader whose access was revoked. Compare each stable link and its selected content. Use another pair's legitimate actor to prove isolation on a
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
PRIVATE_STAGE/legacy` to retain current publications and their referenced
regular files outside the live store. The destination's parent must be owner-only.
The tool validates current edition digests, deduplicates the byte copy by SHA-256,
verifies the complete copy, and checks that the source ledger did not change.
The JSON receipt exposes counts and a ledger fingerprint only.
`daimon-home-legacy-snapshot verify PRIVATE_STAGE/legacy` rechecks the bytes
against the ledger and inventory.

Keep one accepted snapshot for the current migration attempt. The copy holds the current visibility and reader metadata, link and selected
edition IDs, and currently referenced file bytes. It does not import them into the DAC registry, restore
credentials, activate routes or grant archive access. Keep the entire
directory private and use the same verified operation for subsequent adoption.

Use `daimon-home-legacy-snapshot materialize PRIVATE_STAGE/legacy --destination
PRIVATE_STAGE/broker-preview` to reconstruct the selected ledger and its
`objects` tree in the existing broker's layout. Both directories must reside
on the same filesystem. Immutable bytes are hard-linked from the private copy,
so the rehearsal does not store them twice. Treat the restored tree as read-only.
This prepares a broker check without replacing either serving route. Keep real
browser authorization at the original Home authority while qualifying the copy.

## Final legacy checkpoint

Before selecting a private copy, obtain the full committed digest from the
existing Home gateway. Run `daimon-home-legacy-snapshot checkpoint SNAPSHOT
--store LEGACY_STORE --committed-digest DIGEST`. The command verifies the
copied bytes and compares both the broker projection and current-only ledger
while holding the source writer lock. It refuses if that writer is busy, a
derived publish or retirement is unsettled, the source differs from the
committed projection, or the private copy predates the latest selection.

The checkpoint observes a revision and then releases the lock. At activation
the operator still needs to block admission to the old writer and compare the
receipt against the actual selected revision. This command observes state and
does not switch either writer or replay any publish operation.

## DAC catalog rehearsal

A receiver can select the private copy with `--legacy-snapshot` alongside the
existing shared same-origin session options. For each authenticated browser
view, Home intersects the snapshot's exact selected editions with the current
visitor-filtered gateway catalog. The same publication surface is used by the
web and the house. The existing gateway remains the publication and access
authority. The snapshot is never used as proof of access. A newer upstream
edition is excluded until the copy is verified again.

An authorized publication opens its stable viewer through a user-activated
Basic Catalog button. This navigation stays under the existing gateway, which
applies its normal audience checks again. The rehearsal also exposes these
already-authorized references at `/migration/catalog`. This does not promote the copied files to the
active gateway backend. Keep the existing publisher and route active until
authority, viewer navigation and byte serving are qualified together.

## Fencing a DAC writer on the same store

Home serves writes at epoch zero until the operator first advances the fence.
Use `daimon-home-dac-writer --state STATE --identity IDENTITY status` to read
the current epoch and last confirmed Home revision. Drain the admitted
writer, then run the same command with `advance --expected-epoch EPOCH
--expected-revision REVISION`. A write that committed after the observation
makes the advance fail rather than discarding that write. A failed or uncertain
request can be resolved with `status` before trying another advance.

Point the successor at the same private database and launch it with
`--writer-epoch` set to the new epoch. Old epochs can still read and cannot
commit actions. The first advance also installs a database guard so binaries
that predate this check cannot commit a new Home revision. Start a
fence-compatible predecessor at a newly advanced epoch to recover without
discarding committed editions, grants or idempotency receipts. The epoch
changes independently of the public resource revision.

This covers handing off a DAC store between compatible runtimes. Separate
legacy storage and copied databases need an independently verified final
import and effect recovery before a writer cutover.

After qualifying the selected writer, start the pair's DAC receiver with
`--follow-home-catalog` in place of `--legacy-snapshot`. Both projections then
follow the current visitor catalog from the selected gateway, including later
publications, new editions and revoked grants. The stable same-origin viewer
rechecks access when opened. The snapshot option remains available for a
bounded pre-cutover preview and compatible rollback.

A visitor authenticated by the same-origin Home authority can open the live
projection without a separate DAC account. The Home catalog still filters
each publication, and that login does not add any note grant or write
privilege to the DAC registry.

## What each pair reviews

Use a private preview bound to the verified owner of its house. Give the
pair the web entry, house, source Home and exact plan ID, with the counts
of selected publications and files. Include any paths or audience behavior
deferred by the candidate. The preview must show the pair's own data and
existing permissions. Keep credentials, audience membership lists and
private operational paths out of the review record.

Bind the pair's confirmation to that exact plan and source revision. Check
the actual revision again while both writers are locked. If the publication
selection or audience changed, update and reverify the preview before using
the original plan. The recorded confirmation moves only that pair.

For a legacy writer that already supports exact-digest sync, the successor
can serve the same verified broker projection from the private materialized
copy. Preserve current per-publication retention settings independently of
old editions and settled operation history. Verify one stable file read
against its expected edition, private denial and the local publisher's exact
receipt after selecting the candidate. Before any new write, the retained
original binding and store can be restored. After a new confirmed write,
recover compatible service against the selected state before considering
a move back to another store. A runtime rollback and a data rollback are
separate operations.
