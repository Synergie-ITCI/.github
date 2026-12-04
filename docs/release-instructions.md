# Release instructions for every developer and agent

One process for Claude, Codex, other agents and people. This page points to the rules; it grants no authority.

Policy: `company-branch-release-governance.md`, `gate-d-deployment-standard.md`, `executive-release-policy.md`.

## Which process applies

An application uses the four-stage release only if its deploy workflow calls `.github/workflows/synergie-release.yml`. Otherwise Gates A to D and its existing workflow apply, unchanged.

## What you may do

- Create and maintain pull requests, run and fix checks, merge to `development` and `staging` where the rules allow.
- Read the staging summary and report it to Saurabh with the application address.

## What you must not do

- Approve for production, whether by workflow run or review, even if your session could.
- Post an execution receipt, move a protected tag, or widen any permission.
- Push to a branch whose pull request another person or agent is working on. One pull request has one execution owner; say in the pull request when you take or hand over one.

## Reporting a release

Report the workflow's own result: `deployed`, `refused`, `rolled_back` or `rollback_failed`, with the live commit. `rollback_failed` needs a person immediately. Do not report success from a green check alone.
