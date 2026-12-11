---
name: synergie-correct-recurring-mistakes
description: Use after the same Synergie engineering mistake or user correction recurs. Find its cause and make the supported path easier to follow.
---

# Correct Recurring Mistakes

Confirm the mistake class from at least two concrete occurrences, such as review comments, reverts, failed checks, or user corrections. Identify the shortest supported path and why agents took the wrong one.

Within the authorized task scope, prefer an existing architecture boundary, type, command, or test that prevents recurrence. Add the smallest enforceable correction and prove it catches a real past failure without breaking the supported path. Use prose only for judgment that code cannot enforce.

Do not add a CI gate, policy layer, dependency, or cross-repository change just to encode a lesson. Follow branch ownership, existing governance, and required QA. If the needed correction lies outside scope, report a specific follow-up rather than changing it silently.
