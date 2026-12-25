# Synergie engineering operating standard

This Git-versioned common standard applies when an agent's active instruction loader explicitly imports this file, when a repository's `AGENTS.md` carries the managed block in `examples/agents-standard-block.md` and its `CLAUDE.md` imports it (the revision fetched from `main`; both files must be current), or when the task cites this exact repository revision. A file in the central `.github` repository does not automatically become an instruction in every local, cloud or consumer repository session. Repository-specific and stronger security, release and production rules take precedence. Verify the effective loaded instructions and revision before claiming coverage.

## Work from the outcome

- Preserve correctness, security, governance, production safety, data integrity and required QA. Verify mutable execution state from the authority that runs or enforces it.
- Search existing code, policy, tests, workflows and incidents before building. Reuse and consolidate before expanding. Choose the smallest maintainable solution and leave unrelated systems alone.
- Discover context before changing anything: read the repository's `AGENTS.md`/`CLAUDE.md` and runbook, check open PRs and branches for the same files, and measure the current test baseline so existing failures are not mistaken for regressions.
- Bound every agent run: one task, one branch or worktree, explicit turn, time and spend limits, bounded logs, one remediation cycle by default. Stop and report instead of looping, and never read, print or commit secrets.
- Size the specification to the risk. Routine changes need a clear purpose and test evidence in the PR; high-risk changes (data, security, money, production) state acceptance criteria with evidence for each before merge. A filled-in template is not proof: objectively checkable requirements belong in automated checks, semantic correctness in review and real tests.
- Keep routine work streamlined. Apply targeted independent challenge and regression evidence to material risk; use stronger security, recovery and human release gates for high-risk work. AI findings do not grant merge or deployment authority.
- Treat actual incidents and recurring defects as candidates for reproducible tests in existing suites. Do not create permanent broad controls for an isolated anecdote. Where reproducible, show the regression test failing on the defective code and passing after the fix.
- Fail visibly. Do not suppress errors, weaken or delete a test to obtain a pass, or report a result that was not produced. Match validation to where the risk lives: an in-memory SQLite suite does not prove behaviour on the production database engine or schema (MobileKids #24: an enum/NOT NULL defect passed 46 tests and was found only against the production schema). Mocked authorization or persistence does not replace one real check of the affected boundary on a high-risk change, and when a security boundary changes, keep application, database and infrastructure authorization consistent (FieldZilla #913: the API permission changed, the PostgreSQL audit trigger did not, and mocked unit tests passed).
- Use one task branch and PR, repair on that branch, and reuse valid exact-head evidence. Do not duplicate checks, reviews, approval gates, release PRs, framework publications or consumer repins without a demonstrated gap.
- Act autonomously within authorised boundaries. Escalate only real business, security, cost, irreversible or protected-action decisions. Consolidate those decisions; never bypass enforced gates.
- Prefer subscription-included AI review when a separate reviewer adds value. Verify author and reviewer provenance from authenticated evidence. Do not count self-review, stale-head review or editable PR text as independence. Cap retries and usage; paid API fallback requires an explicit spending limit and technical cap.
- Keep reviewers away from production credentials, untrusted code execution, write authority and deployment controls. Fail visibly if a reviewer or evidence source is unavailable.
- Report verified outcomes, current blockers and material costs using existing GitHub, CI, incident and release evidence. Do not infer production health from merge status or supplied snapshots. Prefer the existing report-only cockpit over another dashboard or database.

## Implementation boundary

Use central PR-QA, existing repository profiles, native test suites, onboarding and governed release paths. Before adding any control, identify the failure it addresses, existing equivalent coverage, a simpler extension, incremental runner/AI/human overhead and how effectiveness will be shown. Reject a control whose benefit does not justify that overhead. Application-specific overlays belong only where a real invariant needs them.

This standard is deliberately brief. It does not replace the central governance policy, `AGENTS.md`, `CLAUDE.md`, application instructions, executive release authority or protected GitHub rules. Installation and loading are separate tasks: each environment must document its supported import path and prove that the exact current revision was loaded. Do not mass-copy this file into consumer repositories.

## Verified loading paths

Claude: `@` import of a local mirror from the user-level `~/.claude/CLAUDE.md`. Codex: no import support, so `~/.codex/AGENTS.md` instructs an explicit read of the same mirror. On 24 Dec 2026 a fresh session of each returned this file's first rule and, for Codex, the mirrored commit; the evidence is in the local assurance execution register, not in this repository. Consumer repositories adopt it through the managed `AGENTS.md` block imported by `CLAUDE.md`; a hosted environment is verified only when a fresh session there has been observed to report the exact revision it loaded and to hold consequential work when the standard cannot be retrieved.

The mirror records the exact reviewed revision (commit and blob). Drift from central `main` is reported by comparing blobs, never applied automatically: moving a mirror to a newer revision is an explicit local update after that revision is merged through normal governance.
