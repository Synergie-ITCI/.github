# Organisation-wide compatibility audit (21 December 2026)

Read-only audit of every non-archived Synergie-ITCI repository pushed since 21 Nov 2026 (30 repositories, excluding `.github`), from the GitHub API (default-branch file tree, central `policy/` files). Migration detection is by file layout, not by running anything. The other 52 of 83 non-archived repositories (not pushed since 21 Nov) were not audited individually; they are untouched by this change.

| Repository | Framework selection | Workflows | Deploy/gate workflows | Migration system | Per-release central records | Impact of this change |
|---|---|---|---|---|---|---|
| programme-management-platform | pr-qa-v1-rc582 | 14 | yes | alembic | 51 baseline rows, 46 per-PR handlers, 17 migration records, 59 per-PR IAM files | Changed (FieldZilla executor only) |
| saksham | pr-qa-v1-rc552 | 3 | yes | sql/php-migrations | none found | None; unchanged until opt-in |
| myscholar | pr-qa-v1-rc572 | 2 | yes | sql/php-migrations | none found | None; unchanged until opt-in |
| mobilekids.synergieinsights.in | pr-qa-v1-rc405 | 1 | no | laravel | 1 baseline row | None; unchanged until opt-in |
| roadsense-production-dashboard | default | 6 | yes | none found | 11 baseline rows, 15 `roadsense-gate-d-vN` tags/rulesets | None; unchanged until opt-in |
| telemedicine-bridgestone | default | 2 | yes | laravel | none found | None; unchanged until opt-in |
| bridgestone.synergieinsights.in | default | 1 | no | laravel | none found | None; unchanged until opt-in |
| datamatics | pr-qa-v1-rc575 | 2 | yes | sql/php-migrations | 1 baseline row | None; unchanged until opt-in |
| fis.synergielms.com | pr-qa-v1-rc413 | 5 | yes | laravel | 1 baseline row | None; unchanged until opt-in |
| Vlsipl | pr-qa-v1-rc551 | 3 | yes | none found | 1 baseline row | None; unchanged until opt-in |
| Castrol | pr-qa-v1-rc420 | 4 | yes | sql/php-migrations | none found | None; unchanged until opt-in |
| scholarships | pr-qa-v1-rc568 | 5 | yes | sql/php-migrations | 50 `scholarships-prN-*.json` policy files, 3 baseline rows | None; unchanged until opt-in |
| scholarship-ops-intelligence | pr-qa-v1-rc564 | 2 | yes | none found | none found | None; unchanged until opt-in |
| LoginSSO | pr-qa-v1-rc554 | 3 | yes | laravel | none found | None; unchanged until opt-in |
| shiksha | default | 0 | no | none found | none found | None; unchanged until opt-in |
| jkcementypsscholarship | default | 3 | yes | sql/php-migrations | none found | None; unchanged until opt-in |
| muskaan | pr-qa-v1-rc549 | 2 | yes | sql/php-migrations | none found | None; unchanged until opt-in |
| ScholarshipProjects | default | 0 | no | none found | none found | None; unchanged until opt-in |
| pratidhi | default | 0 | no | none found | none found | None; unchanged until opt-in |
| TelemedicineNew | default | 0 | no | none found | none found | None; unchanged until opt-in |
| telepathy-operations-web | default | 3 | yes | none found | none found | None; unchanged until opt-in |
| telemedicine-backend | default | 6 | yes | laravel | none found | None; unchanged until opt-in |
| dhansamvaad-new.synergieinsights.in | default | 3 | yes | laravel | 1 baseline row | None; unchanged until opt-in |
| sankalp | default | 1 | no | none found | none found | None; unchanged until opt-in |
| datamatics.synergielms.com | default | 2 | yes | laravel | none found | None; unchanged until opt-in |
| jiobp.synergielms.com | default | 3 | yes | laravel | none found | None; unchanged until opt-in |
| projectdemo.synergielms.com | default | 3 | yes | none found | none found | None; unchanged until opt-in |
| synergie-hub | default | 2 | yes | laravel | none found | None; unchanged until opt-in |
| wearesynergie | default | 1 | no | sql/php-migrations | none found | None; unchanged until opt-in |
| synergielms.com | pr-qa-v1-rc439 | 3 | yes | laravel | 4 baseline rows | None; unchanged until opt-in |

## What the audit shows
1. **The pattern is organisation-wide, not FieldZilla-only.** Per-release central records exist for 9 repositories (74 `one_time_baseline_alignments` rows), RoadSense uses one immutable Gate D tag per release (15), and Scholarships carries 50 per-PR policy files. Only FieldZilla has per-PR *code* handlers (46) and a hardcoded revision list.
2. **The change in #1053 is a FieldZilla executor correction.** It removes the record requirement only inside `scripts/fieldzilla-production`. It is **not** an organisation-wide solution and does not alter any other repository's pins, workflows or records.
3. **What generalises** (as design, needs a separate decision per family, never forced): (a) ordinary QA evidence proves "no baseline alignment used", so no record is needed; (b) expected database state derives from the reviewed migration files rather than a constant; (c) the approval receipt, not a central record, is what binds a human decision to an exact manifest. Laravel/PHP repositories use different migration layouts and release executors (RoadSense and Scholarships have their own Gate D tooling), so each needs its own adapter, with its own tests, before any adoption.
4. **Shared QA evaluator** (`pr-qa-policy.json`, `pr-qa.yml`) is common to all repositories. It was not modified.

## Compatibility rules for this change
- No consumer pin, selection or central tag is changed by #1053.
- A repository is affected only if its release path imports `scripts/fieldzilla-production`; five central workflows do (all FieldZilla).

## Deployment families and the smallest adoption mechanism
| Family | Repositories | Release mechanism today | Per-release central record? | Change needed |
|---|---|---|---|---|
| Four-stage engine (`synergie-release.yml`, `release-applications.json`, Secure-Enclave approval, disclosed migration risk via `sql_risk`, backup, rollback) | saksham, muskaan, Castrol, Vlsipl, LoginSSO, myscholar, FieldZilla *staging* api/admin | generic, config-driven | no | **none**; already the target design |
| FieldZilla production hosting (`scripts/fieldzilla-production`) | programme-management-platform | legacy executor, per-PR handlers | yes | #1054 removes the record for ordinary and routine-migration releases; long term, move production onto the four-stage engine (not assessed here: ECS worker fence, snapshot and cutover support in `release_ecs` is unverified) |
| RoadSense Gate D | roadsense-production-dashboard | `roadsense-gate-d-vN` immutable tags, 11 baseline rows | per release | none now; option: reuse the same pattern (no new tag when only release evidence changes), separate decision |
| Scholarships first-cutover/Gate D | scholarships | 50 per-PR policy files | historical cutover records | none now; the cutover series is complete, new releases do not need new files unless a new class of change appears |
| Laravel/PHP LMS sites, telemedicine, others on `default` rc216 | ~15 | PR QA only, no production gate in this repository | no | none; not forced |
The shared QA evaluator and every consumer pin are untouched.
