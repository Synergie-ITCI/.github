# Database compatibility testing standard

Problem: fast test suites often run on SQLite or a different engine than production, so engine-specific defects (enum and NOT NULL handling, strict mode, collations, timestamp defaults) pass CI and fail in production (MobileKids #24 was found only against the production schema). This standard is engine-agnostic: it never mandates one engine or version; it says how to match the real one.

## 1. Establish the target (once per application, read-only)
Record in the repository's `AGENTS.md` or runbook, from the production host's system variables and `information_schema` (no rows, no credentials): engine and exact version, global `sql_mode`, server and schema character sets and collations, isolation level, `explicit_defaults_for_timestamp` (MySQL family), foreign keys, triggers/views/routines, and notable engine-specific features in use. Production access for this needs the owner's explicit approval per application.

## 2. Build the test environment from the target
- Service container or local container of the exact engine and version, started with the recorded `sql_mode`, charset and collation options. Not the nearest popular image.
- Schema from a version-controlled, sanitised, structure-only fixture (for example `mysqldump --no-data --skip-triggers --skip-comments`, definers and `AUTO_INCREMENT=` values removed), with provenance and a stated limit list. Fresh-install migrations are used instead only when they demonstrably rebuild the production schema.
- Synthetic fixtures only. Never connect CI to production, never commit rows or secrets.
- Things the fixture excludes (triggers, routines, views, grants) are listed as limits; do not claim full parity.

## 3. Keep it proportionate
- Keep the fast unit suite on its current engine. Add a small compatibility suite that exercises real database paths (models, queries, migrations, constraints, transactions) against section 2.
- Run it for database-affecting changes, classified by changed paths (`database/**`, models, repositories, raw queries, migrations, schema fixtures, the compatibility suite itself). Classification must fail safe: when unsure, run it. A required check must always report a result; do not path-filter the whole workflow. Gate inside the job so skipped work still reports success.
- Declare the database paths as an `application_risk_contracts` entry in `policy/pr-qa-policy.json` so a change to them fails PR-QA unless the evidence file exists and the focused tests pass.
- Prove value on one past defect: the regression test must fail on the defective code and pass on the fix.
- Record incremental CI minutes per run in the execution register; do not claim savings without them.

## 4. Baseline versus regression
Run the suite on the base branch first and record known failures in the repository's `AGENTS.md`. Only failures new relative to that baseline count as regressions.

## 5. Adoption
One pilot repository proves the pattern; other repositories adopt it only when they have database-affecting changes and a verified target. Applications on a different engine (for example PostgreSQL) use the same sections with their own target. Repository-specific schema fixtures belong to the repository's owner.
