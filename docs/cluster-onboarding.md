# Home DAC in the companion onboarding job

Clúster selects the pair and verifies its signed identity before invoking Home.
Run this adapter as the receiving pair's service user, from the pinned Home
release, in the same onboarding job as Conversation, Matrix and DMK. The
adapter trusts Clúster's verified inputs and cannot enroll a new identity.

```sh
daimon-home-dac-onboarding prepare --spec SPEC.json --state STATE --credentials-fd 3
daimon-home-dac-onboarding verify  --spec SPEC.json --state STATE --credentials-fd 3
```

## Inputs

Pass a private JSON file owned by the service user with these fields:

| Field | Meaning |
| --- | --- |
| `schema` | `dm.home-dac-onboarding/v1` |
| `operation_id` | The enclosing Clúster operation ID |
| `plan_sha256`, `identity_sha256`, `release_sha256` | Lowercase SHA-256 digests of the original plan, verified identity manifest and pinned Home release |
| `being_ref`, `body_ref`, `incarnation_ref`, `human_ref` | Exact verified pair and receiving body references |
| `home_ref`, `gateway_ref` | The pair's Home and its selected Gateway binding |
| `home_url` | The selected runtime's exact `http://127.0.0.1:PORT` origin |

The state directory is an absolute private path under the pair's own staging
directory. Pass a freshly opened descriptor containing a JSON object with
`human` and `daimon` bearer credentials for that transport. Use two independent
random credentials such as the results of distinct `token_urlsafe(32)` calls.
Each process reads and closes its inherited descriptor. The worker owns
credential issuance and custody. Keep credentials out of arguments, traces,
receipts and published configuration.

## Worker steps and evidence

1. Call `prepare`. It prepares a private SQLite store, identity configuration
   and a daimon-only publisher binding. It returns the exact plan fields,
   `state: "prepared"`, `identity_path`, `database_path`, and the local
   `gateway_mcp` launch description. If the result is lost, repeat with the
   same spec, credentials and directory. An identity, plan, credential or
   listener change conflicts with the recorded selection. A directory with an
   unmanaged Home is refused.
2. Start the pinned `daimon-home-dac --identity IDENTITY --state DATABASE
   --port PORT` under the pair's service user through the job's normal
   activation. Register the `home` MCP server in the verified Gateway
   binding using the absolute path to the pinned
   `daimon-home-dac-publisher` executable and the returned private binding
   path. The publisher offers `read` and `publish` under the prepared
   daimon identity. Use the observed revision and keep the exact
   idempotency key and payload upon retry. The existing DAC writer records
   the author and edition.
3. Call `verify` against the same exact spec and directory. It compares the
   served DAC manifest, checks the live identity and catalog for each pair
   member, and observes denial for anonymous and unbound credentials. It
   performs no publication or grant changes. Successful output has schema
   `dm.home-dac-onboarding-receipt/v1` and state `verified`. Exit 2 with a
   `refused` result leaves the operation eligible for diagnosis and resume.
4. The worker records Home verification alongside its own Gateway,
   Conversation, Matrix and DMK receipts. Verify the loaded Gateway tool
   catalog and a publication's exact author and edition in the disposable
   job. The Home adapter's receipt alone does not verify those components.

This initial binding is for the two pair members. Reader admission and live
migration are separate from provisioning this disposable Home. The disposable
worker retains sanitized receipts and retires only its own VM and staged data
when the job terminates. See [pair migration](pair-migration.md) for activation,
verification and rollback boundaries for an existing registry.
