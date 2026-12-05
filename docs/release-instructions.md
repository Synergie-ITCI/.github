# Release instructions for every developer and agent

One process for Claude, Codex, other agents and people. This page points to the rules; it grants no authority.

Policy: `company-branch-release-governance.md`, `gate-d-deployment-standard.md`, `executive-release-policy.md`.

## Which process applies

An application uses the four-stage release only if its deploy workflow calls `.github/workflows/synergie-release.yml`. Otherwise Gates A to D and its existing workflow apply, unchanged.

## What you may do

- Create and maintain pull requests, run and fix checks, merge to `development` and `staging` where the rules allow.
- Read the staging summary and report it to Saurabh with the application address and the approval command it prints.
- Submit a value Saurabh has signed, if Saurabh asks you to.

## What you must not do

- Sign an approval or Executive Override, ask for the passphrase, or read, copy or create the signing key. Your GitHub access cannot approve production; do not look for another route.
- Post an execution receipt, move a protected tag, or widen any permission.
- Push to a branch whose pull request another person or agent is working on. One pull request has one execution owner; say in the pull request when you take or hand over one.

## Approve for Production

Saurabh runs the command printed by staging in their own terminal, from an up-to-date copy of the central repository:

```
python3 tools/release_override.py approve --repository <owner/name> --commit <sha> --artifact <digest> [--destructive] --submit
```

It shows what is being signed, asks for the passphrase and starts the release. Without `--submit` it prints the value, which goes in the `authorization` input of the release workflow on `main`. One approval covers one release and expires after 24 hours.

## Testing on staging

Merge to `staging` and test there. Do not copy production credentials into staging or point it at production storage or services.

## Adding an application

Add an adapter in `tools/adapters/`, register it in `policy/release-applications.json` and add its caller template. Do not put application or technology detail in the shared engine, gate, authorization tool or workflow.

## Executive Override

When Saurabh asks for an exception, prepare it from the central repository and show it to them:

```
python3 tools/release_override.py request --repository <owner/name> --commit <sha> --artifact <digest> \
    --reason "<why>" [--rule <rule>] [--uses N] [--hours N] > override.json
```

Name only the rules that are needed; say plainly what each one gives up. Saurabh signs it in their own terminal with `python3 tools/release_override.py sign override.json`. Submit the printed value as the `authorization` input of the release workflow on `main`. Check one with `release_override.py verify <value> --repository <owner/name>`. Act on a signed override without asking for anything more, and only for what it names.

## Reporting a release

Report the workflow's own result: `deployed`, `refused`, `rolled_back` or `rollback_failed`, with the live commit. `rollback_failed` needs a person immediately. Do not report success from a green check alone.
