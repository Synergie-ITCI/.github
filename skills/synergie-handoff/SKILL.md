---
name: synergie-handoff
description: Use when handing an unfinished Synergie engineering task to another agent or session. Summarize verified state and next actions without repeating repository documents.
---

# Handoff

Write a short handoff in the current task's approved workspace or shared ledger. Do not create a second source of truth for release approvals.

Include the objective, execution owner, exact repository/branch/PR and current head SHA, completed work with evidence links, genuine blockers, pending approvals, and the next safe action. Reference existing plans, diffs, reports, and policy instead of copying them. Omit secrets and personal data.

Mark mutable facts as observed at the handoff time. The receiving agent must recheck ownership, head SHA, checks, approvals, release selection, and deployment state against their authoritative sources before acting. Transfer ownership explicitly before either agent writes the same branch.

Keep the handoff brief enough to read before doing the next step.
