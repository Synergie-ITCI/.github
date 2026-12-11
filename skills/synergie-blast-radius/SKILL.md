---
name: synergie-blast-radius
description: Use for a risky Synergie change or review when the diff may affect callers, data, authorization, deployment, or another runtime surface. Prove the critical safety assumption.
---

# Blast Radius

Read the scoped diff and its intended behavior. Trace affected callers, persisted data, wire contracts, permissions, background work, and deployment references only where the change can reach them.

State the one or two facts that make the change safe. Verify each with the cheapest meaningful test, repro, or runtime evidence against the actual version. If it cannot be verified, mark it **UNCONFIRMED** and name the missing check. Distinguish confirmed risks from cleared paths; give each risk a concrete failure mechanism and evidence.

Use existing tests and governed PR-QA. Do not create a new gate, broaden scope for speculative refactoring, or treat analysis as proof. Report what was checked, what remains at risk, and the next required validation.
