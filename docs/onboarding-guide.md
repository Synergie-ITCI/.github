# Repository Onboarding Guide

## Scope

Use this guide to onboard one Synergie repository to the central PR QA framework.

For a read-only, advisory execution-efficiency assessment before changing CI/CD, run
`python /path/to/.github/scripts/assess-cicd-execution --repo /path/to/repository --json-out /tmp/cicd-assessment.json`.
The command prints Markdown, records exact file/line evidence, and does not change
the repository or any required check. `NOT VERIFIED` means further evidence is needed.

Do not change application code, deployment workflows, CODEOWNERS, Branch Protection, repository permissions, or infrastructure as part of onboarding.

## Authoritative Tool

Fresh onboarding is driven by the central CLI:

```bash
python tools/onboard_repo.py audit OWNER/REPO --json
python tools/onboard_repo.py onboard OWNER/REPO --apply
```

Do not manually recreate the onboarding logic, branch selection, preflight checks, or bootstrap PR creation.

## Bootstrap Files

The deterministic fresh-bootstrap scope is limited to:

```text
.github/workflows/pr-qa.yml
.github/pull_request_template.md
AGENTS.md
CLAUDE.md
```

Use:

- `examples/caller-workflow.yml` as `.github/workflows/pr-qa.yml`
- `examples/pull_request_template.md` as `.github/pull_request_template.md`
- `examples/agents-standard-block.md` as the managed block in `AGENTS.md`; existing `AGENTS.md`/`CLAUDE.md` text is kept

Do not introduce `.github/pr-qa.yml` for fresh onboarding. Central immutable defaults are authoritative unless a trusted base already contains a legacy repo-local configuration.

## Fresh-Onboarding PR-QA Decision Table

The onboarding CLI must prove the PR-QA caller state before interpreting missing check history or ruleset gaps.

| Caller state | Ruleset PR-QA state | CLI result |
| --- | --- | --- |
| Caller workflow proven absent | Exact `pr-qa / Pull Request Quality Assurance` required | PASS |
| Caller workflow proven absent | No PR-QA-like context required | WARNING; bootstrap may proceed, then ruleset alignment remains required |
| Caller workflow proven absent | Different PR-QA-like context required | BLOCKED |
| Exact generic caller exists | Exact `pr-qa / Pull Request Quality Assurance` required | PASS |
| Exact generic caller exists | Required context missing | BLOCKED |
| Exact generic caller exists | Wrong PR-QA-like context required | BLOCKED |
| Custom caller exists | Any ruleset state | BLOCKED; `CUSTOM_CALLER_REQUIRES_REVIEW` |
| Caller/ref state ambiguous or unreadable | Any ruleset state | BLOCKED; fail closed |

## Onboarding Steps

1. Run `tools/onboard_repo.py audit OWNER/REPO --json`.
2. Proceed only when the CLI reports no genuine onboarding blocker.
3. Run `tools/onboard_repo.py onboard OWNER/REPO --apply`.
4. Let the CLI select the audited bootstrap base and create or reuse the onboarding PR.
5. Review the `PR QUALITY REPORT`.
6. Fix only onboarding-file mistakes in the onboarding PR.
7. Leave existing application quality findings for separate application PRs.

## Configuration Rules

Legacy trusted-base repo-local configuration may be audited and preserved. Fresh onboarding must not introduce repo-local PR-QA policy/configuration files or threshold tuning.

Allowed repository-specific changes outside fresh onboarding:

- enable or disable a gate with justification
- tune size and risk thresholds
- declare protected paths
- configure known script names for adapters
- disable Docker image builds where the runner cannot build safely

Not allowed:

- copying central engine code into the repository
- adding business logic to the caller workflow
- changing deployments
- changing Branch Protection
- changing CODEOWNERS
- adding secrets for PR QA without administrator approval

## PR Consolidation

The central policy default is one logical repository-scoped objective, one task branch, and one pull request per repository.

Keep implementation, tests, fixtures, documentation, workflow references, review fixes, and PR-QA corrections in the existing open PR until that objective is complete. Before creating another sequential PR, record why the current PR cannot be reused, the exact technical or governance reason, whether separation is unavoidable, and the expected remaining PR count.

Do not combine unrelated work or force a higher-risk change into an oversized PR merely to reduce PR count. Separate PRs remain appropriate for separate repositories, required immutable post-merge metadata, materially risk-reducing independently deployable stages, higher-risk defects needing different scrutiny or rollback, urgent security/hotfix isolation, governance-required separation, or explicit user authorization.

## Release-Governance Transition

The initial PR QA onboarding and the later release/deployment governance setup are separate activities.

### Step 1 — Base PR QA onboarding

The starter caller must use:

`Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main`

The starter caller is intentionally unfiltered so PR QA covers all pull-request boundaries, including `staging` and `main`, until another approved workflow explicitly takes responsibility for those boundaries.

### Step 2 — Repository rules and release wrappers

After PR QA onboarding is proven:

1. Configure repository rulesets / Branch Protection to require the exact status contexts actually emitted by that repository.
2. If repository-specific quality-gate or production-gate wrapper workflows are introduced and those wrappers invoke PR QA for `staging` and/or `main`, scope the repo-local generic `.github/workflows/pr-qa.yml` caller to exclude the same boundaries.
3. Never run both the unfiltered generic caller and a wrapper-provided PR QA job for the same pull request.
4. Exactly one PR QA execution path must own each pull-request boundary.

This means:

- before wrappers exist: the generic PR QA caller covers all boundaries;
- after wrappers own `staging` / `main`: the generic caller excludes those boundaries.

### Step 3 — Gate D for deployable applications

An existing manually dispatched UAT workflow may be reviewed under the bounded
`MANUAL_UAT_DEPLOYMENT` Deployment Risk contract when it runs only from `main`,
binds to `staging`, uses a UAT-only runner and loopback destination, verifies the
exact checked-out commit, and preserves a database backup and code rollback.
This result is a warning requiring human review, not permission to deploy.
Before approving the consumer PR, verify the live GitHub `staging` environment
restricts deployments to `main`; the workflow file alone cannot prove that
environment setting. A Compose filename containing `production` is accepted
only when the workflow binds it to the fixed staging environment file and has
no production destination or credential.

For deployable applications, configure Gate D separately using `docs/gate-d-deployment-standard.md`.

Do not combine IAM, production deployment, CODEOWNERS, or infrastructure changes into the initial PR QA onboarding pull request.

## Expected First Run

Legacy repositories may initially show warnings for:

- no formatter configured
- no linter configured
- no automated test suite configured
- missing Gitleaks/actionlint/hadolint/tfsec runner tooling
- missing documentation for configuration or API changes

Warnings are visible audit evidence. They do not block merges unless the repository config or future policy makes them blocking.

## Blocking Failures

Blocking failures usually include:

- secret findings
- build failures
- configured test failures
- invalid commit/branch hygiene
- changed generated artifacts
- oversized or binary files
- destructive migrations
- protected resource changes without CODEOWNERS coverage
- incomplete mandatory PR evidence
