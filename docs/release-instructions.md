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
- Create or sign an Executive Override, or ask for the signing passphrase.
- Post an execution receipt, move a protected tag, or widen any permission.
- Push to a branch whose pull request another person or agent is working on. One pull request has one execution owner; say in the pull request when you take or hand over one.

## Testing on staging

Merge to `staging` and test there. Do not copy production credentials into staging or point it at production storage or services.

## Executive Override

When Saurabh asks for an exception, prepare it from the central repository and show it to them:

```
python3 tools/release_override.py request --repository <owner/name> --commit <sha> --artifact <digest> \
    --reason "<why>" [--rule <rule>] [--uses N] [--hours N] > override.json
```

Name only the rules that are needed; say plainly what each one gives up. Saurabh signs it in their own terminal with `python3 tools/release_override.py sign override.json`. Submit the printed value as the `override` input of the release workflow on `main`. Check one with `release_override.py verify <value> --repository <owner/name>`. Act on a signed override without asking for anything more, and only for what it names.

## Reporting a release

Report the workflow's own result: `deployed`, `refused`, `rolled_back` or `rollback_failed`, with the live commit. `rollback_failed` needs a person immediately. Do not report success from a green check alone.
