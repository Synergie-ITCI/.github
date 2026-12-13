# RoadSense Gate D v12: durable parliamentary refresh state

## Scope

The RoadSense parliamentary refresh worker stores its checkpoint database,
candidate queue, source archives, job status, and publication snapshots beneath
`/var/lib/roadsense/parliamentary`. The current production container has no
mount at that path, so the refresh control remains unavailable.

The v12 host script creates the directory only if absent, requires a real
directory owned by UID/GID `10001:10001` with mode `0700`, binds that same path
into the candidate container, sets `ROADSENSE_PARLIAMENTARY_ROOT` and the reviewed snapshot path, and verifies
that the application recognizes an explicit writable mount. It does not copy
production credentials into that directory or alter the identity and semantic
mounts. Existing containers and public Caddy routing are unchanged until the
normal governed container switch.

The new fixed SSM document embeds the exact 15,977-byte host script from
RoadSense PR #197, SHA-256
`a531bdf241b5d5b1bcc5940431f04ed35c5f919a4c875bceda29c042c2b6fdc2`.
The central workflow requires this hash and SSM document version 3. Its
deployment trust changes only the workflow tag ref from v11 to v12; the SSM
target and IAM action/resource policy remain unchanged. Document version 2,
v11 tag and previous production image remain available for rollback.

## Activation order

1. Review and merge the exact central PR after full central regression.
2. Separately authorize the protected `roadsense-gate-d-v12` tag, ruleset
   inclusion, SSM document version 3 installation, and exact OIDC trust ref
   replacement. Register the immutable tag and ruleset evidence centrally.
3. Promote the matching RoadSense caller/script through development and staging.
4. Pass exact-head QA, authenticated UAT, and Gate C for the production source.
5. Build and verify the immutable main-bound image. Obtain separate exact Gate D
   approval before deploying it.
6. Verify running mount, checkpoint and archive persistence, authenticated
   refresh, dashboard totals, public routing, and rollback image after deploy.

The user request authorizes preparation of this scoped change. It does not
activate v12, approve Gate C or Gate D, or permit production mutation.
