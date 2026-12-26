# Repository context template (AGENTS.md / CLAUDE.md)

Purpose: give Codex and Claude the few repository facts they cannot infer, without copying central policy.
Central rules always win; this file is a template and grants no approval.

## Files
- `AGENTS.md`: at most 60 lines. Codex reads it automatically; Claude loads it through `CLAUDE.md`.
- `CLAUDE.md`: exactly `@AGENTS.md`.

## Managed standard block
Every `AGENTS.md` carries `examples/agents-standard-block.md` unchanged. It makes hosted sessions fetch the current standard from this public repository, or stop consequential work if they cannot. Change the block here, then run the coverage report to find stale copies.

Coverage and drift (read-only, by hand): `python3 scripts/check_agent_context.py --org Synergie-ITCI`.

## AGENTS.md skeleton (fill from verified facts only)
1. One paragraph: scope, link to `docs/engineering-operating-standard.md` in `Synergie-ITCI/.github`, and the sentence "This file grants no approval."
2. Stack and the commands that actually run here, with a measured baseline (tests passing, known failures, what is skipped and why).
3. Data and security traps specific to this repository (production engine versus test engine, files never committed, shared-host limits).
4. Branch and release flow, which gates are owner-only, any separately restricted component (its paths and owner) whose hold a promotion must not inherit without that owner's approval of the exact SHA or tree, and anything that deploys on push.
5. Ownership and where the runbook lives.
Do not state unmeasured numbers, restate central policy, or add instructions that widen permissions.

## Staleness check
`python3 scripts/check_agent_context.py REPO_DIR` fails when `CLAUDE.md` does not import `AGENTS.md`, the central standard reference or the no-approval statement is missing, the file exceeds 60 lines, or a backticked repository path no longer exists. It is local and read-only; run it in an existing check or by hand. It cannot detect wrong prose, so the first version of a file still needs review.

## Rollout
Pilot first, then one PR per repository, proportionate to risk: production-critical and actively changed repositories first. A documentation-only PR touching only these files and `docs/**` into `development` or `staging` may use delegated authority D-1 when its conditions hold; repositories whose staging push deploys are excluded until their deploy workflow skips documentation-only pushes.
