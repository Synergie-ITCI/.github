# RoadSense Gate D: bounded Caddy health wait

## Observed failure

On 13 December 2026, production release run 49086137637 rolled back after the
container rename. Caddy logged `503 no upstreams available` at 08:17:29 UTC.
Its RoadSense upstream uses a 30-second active health interval. The pinned host
script checked the public route immediately after the rename. The previous
container, database checksum and anonymous access controls were verified
healthy after rollback.

## Change

The host script now polls for at most 45 seconds after the container switch.
It accepts success only when the public index returns a 302 redirect to
`/next/account/login/`, the anonymous analytics API returns 401, and neither
response advertises Basic Auth. If these checks do not all pass by the deadline,
the existing exit trap restores the previous container.

The versioned SSM document embeds the exact script bytes and hash. The
production workflow calls document `RoadSense-GateD-Production-Command-v3`
version 2 and checks the same script hash before acquiring production
credentials. The deployment role trust replaces the exact v10 workflow tag
with v11; its IAM permissions and SSM target are unchanged. Version 1 remains
available as a rollback reference.

## Activation order

1. Pass central full regression and review the exact central PR.
2. Merge centrally, then publish immutable `roadsense-gate-d-v11` under the
   protected-tag ruleset. Obtain separate authorization before changing that
   ruleset; register the exact tag object and commit in central main policy.
3. Install and verify SSM document version 2 and replace the exact v10 OIDC
   trust with v11. The IAM policy and target remain unchanged.
4. Promote the RoadSense caller and script through development and staging.
5. Obtain exact Gate C, build the new main-bound image, then obtain exact Gate D.
6. Verify the public customer route, dashboard data, production health and
   rollback image after deployment.
