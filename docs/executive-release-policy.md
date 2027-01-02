# Executive Release Policy

## Purpose

This policy defines the organisation-wide approval model for protected branches using the Synergie Enterprise PR QA Framework v1.0.

PR QA is mandatory technical evidence. GitHub Branch Protection and repository rulesets remain the merge authority.

## Authority

| Role | Current Holder |
| --- | --- |
| Executive Release Authority | `SaurabhVermaIN` |

The Executive Release Authority is the only reviewer whose approval may satisfy the protected-branch approval requirement for pull requests authored by other users.

Technical review may be performed by an independent Claude, Codex, ChatGPT or
Dot session. Its exact-head findings and session provenance are evidence for
the Executive Release Authority to assess; an AI review is not a GitHub
approving-review event and does not authorize a protected merge or production
deployment. The existing authenticated owner approval, required CI, branch
rules and production gates remain separate.

Pull requests authored by the verified GitHub identity `SaurabhVermaIN` are exempt from the independent human-review requirement. All automated quality, security, branch-promotion, environment, and production controls remain mandatory.

## Non-Negotiable Controls

- Every pull request must complete Enterprise PR QA.
- QA results must remain truthful and visible.
- No developer other than the verified GitHub identity `SaurabhVermaIN` may merge without the Executive Release Authority's existing authenticated approval.
- Non-authority reviewers may provide feedback, but their approval must not satisfy protected-branch approval.
- GitHub Branch Protection and repository rulesets remain authoritative.
- Administrator bypass must never be automatic or used as the normal implementation of this policy.

The Executive Release Authority may grant scoped exceptions to standard rules. See "Executive Override" in `company-branch-release-governance.md`. It is distinct from the PR QA engine's record-only emergency override.

## Standard Developer PR

For pull requests opened by any developer other than the Executive Release Authority:

1. Enterprise PR QA runs.
2. Findings are reported as PASS, WARNING, or FAIL.
3. The Executive Release Authority reviews the PR, QA and any independent AI technical-review evidence.
4. `SaurabhVermaIN`, or the active Executive Release Authority role, approves if the PR is acceptable.
5. GitHub permits merge only when all required checks and reviews are satisfied.

Developer self-approval is not valid, even if GitHub records a review event.

## Executive Release Authority PR

For pull requests opened by the verified GitHub identity `SaurabhVermaIN`:

1. Enterprise PR QA still runs.
2. Findings remain unchanged.
3. Required automated checks, security checks, production gates, environment protections, merge-conflict protection, and PR requirements remain mandatory.
4. Independent human review is not required.
5. GitHub permits merge only when all required automated governance checks and mergeability controls are satisfied.

This path is not a QA bypass and not an administrator bypass. It is a narrow review-policy exception keyed only to the GitHub login `SaurabhVermaIN`.

### Existing pull-request ruleset exception

Where an existing organisation ruleset still has a native approval count that
blocks an Executive Release Authority-authored PR, GitHub cannot record the
author's own approval. The Executive Release Authority may use an existing
`pull_request`-mode ruleset bypass assigned only to the controlled executive
team, after verifying active team membership, the exact PR head and base, the
successful required Enterprise PR QA check on that head, and the diff. Merge
through GitHub's PR merge API with the expected head SHA and retain the PR,
check-run, and merge records. Do not use an administrator override or bypass a
separate required-QA ruleset.

For `telemedicine-bridgestone` PR #84, ruleset `25248197` reported
`current_user_can_bypass: pull_requests_only` for active executive team member
`SaurabhVermaIN`. Ruleset `19620452` had no bypass actors and required
`pr-qa / Pull Request Quality Assurance`. That check passed on head
`6423fb993159d1b415d625b9d37bfa698bec9a43`, including the Review Policy
gate, before GitHub merged the PR as
`ff560f85d749e01e0b184d4847ea0cc5763a469e`. No ruleset or team membership
was changed. For other authors, the required Review Policy gate still fails
without an exact-head Executive Release Authority approval.

## Required GitHub Settings

Configure these settings at the organisation ruleset level where possible, and mirror them in repository rulesets for protected repositories that need explicit local controls.

| Setting | Required Value |
| --- | --- |
| Target branches | `main`, release branches, and any protected production branch |
| Require pull request before merging | enabled |
| Required approving reviews | enforced by required Enterprise PR QA review-policy gate |
| Required reviewer | `SaurabhVermaIN`, or an Executive Release Authority role/team containing only the current holder, for non-Saurabh-authored pull requests |
| Dismiss stale approvals | enabled |
| Require approval of most recent push | use only where it does not prevent the approved `SaurabhVermaIN` author exception; otherwise enforce latest review evidence through the required governance check |
| Require conversation resolution | enabled |
| Required status check | Enterprise PR QA |
| Restrict bypass actors | Executive Release Authority only |
| Administrator bypass | not part of the normal Saurabh author exception; emergency use only after QA completes and a reason is recorded |

Do not configure repository owners, developers, automation users, or general admin teams as bypass actors for this policy.

## Audit Requirements

Every emergency administrator bypass must preserve:

- actor
- repository
- branch
- commit SHA
- PR number
- timestamp
- reason
- PR QA report
- PR QA JSON evidence
- emergency override audit record
- GitHub merge or bypass event evidence

The audit reason must be specific enough for post-incident review. Generic reasons such as "urgent", "release", or "approval" are not sufficient.

## Prohibited Use

- Do not bypass QA.
- Do not hide or edit findings.
- Do not disable required checks to merge faster.
- Do not grant broad bypass permission to developer or administrator groups.
- Do not use administrator bypass for convenience, routine release pressure, or incomplete evidence.
