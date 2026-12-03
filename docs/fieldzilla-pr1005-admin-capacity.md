# PR 1005 Admin overlap capacity gate

This gate prepares the second ECS host for an Admin-only replacement. It does
not build an image, update an ECS service, drain a target, migrate a database,
or scale down. It runs only after a separate one-use owner approval naming the
exact capacity manifest, additional-host cost and approval expiry.

The protected reusable workflow is
`.github/workflows/fieldzilla-production-admin-capacity.yml`. It binds an
immutable central tag and exact main caller through OIDC, verifies the PR 1005
head/merge tree and exact-head QA, and checks that the owner's approval is
unused before assuming the dedicated capacity role. It then re-reads AWS state
on both sides of approval consumption. The sole mutation is
`UpdateAutoScalingGroup(fieldzilla-production-ecs, MinSize=2, DesiredCapacity=2)`.

The dedicated policy at `iam/fieldzilla-pr1005-admin-capacity-policy.json`
grants only that ASG write action on the exact group ARN and requires
`autoscaling:MinSize=2` in the request. It grants no ECS service updates, task
registration, Worker/API mutation, host termination, or scale-in action. AWS
does not expose a `DesiredCapacity` condition key for this action, so the
immutable workflow and guarded request must be reviewed together; IAM alone
cannot prove the desired value. The required minimum of 2 prevents this role
from reducing the group's capacity below two.

The role trust template is
`iam/fieldzilla-pr1005-admin-capacity-trust.template.json`. It is deliberately
not installable until `${IMMUTABLE_RELEASE_TAG}` is replaced with the exact
protected release tag after central QA and release. Trust binds the production
environment, repository IDs, main ref and capacity workflow tag. The workflow
also validates that tag's annotated object and exact central SHA before AWS
role assumption; neither a mutable branch nor a caller-supplied SHA alone is
accepted.

The manifest must bind PR 1005, reviewed head
`235d86ffcadd8a631fb78b99bb53972bea773d6e`, merge
`7a789447796d3c1e026d7535a0f7742f2f8e4f55`, exact ASG ARN, original
EC2 instance ID, and original Admin/API/Worker task ARNs, task definitions and
image digests. Preflight requires one healthy ASG/ECS host, ASG min/desired/max
1/1/2, one stable task per service on that host, and healthy Admin/API ALB
targets. Readback requires ASG min/desired/max 2/2/2, two distinct healthy ASG/ECS hosts,
and all three original task and target identities unchanged. Any mismatch
halts before the Admin deployment gate.

The new host must remain after the Admin rollout and rollback window. ECS
managed scaling is enabled at target capacity 100, and managed termination
protection is disabled. Raising desired capacity alone would allow the managed
policy to remove the second host before the Admin task is placed. Pinning
minimum capacity at 2 prevents that automatic scale-in. The ASG uses the
default termination policy; reducing minimum and desired capacity without a
separate placement plan could terminate the API/Worker host. A second host is
a recurring cost until deliberately removed through a separate approved plan.

Installation of the capacity role/policy and any workflow dispatch are
production infrastructure actions. This document and source PR do not
authorize either action.
