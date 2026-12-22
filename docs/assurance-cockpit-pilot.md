# Read-only assurance cockpit pilot

This local generator joins existing organization governance and open-PR snapshots. It does not collect new data, merge, approve, deploy, or infer production health from a branch.

Run `python3 tools/assurance_cockpit.py --register register.json --open-prs open-prs.json --output-dir private-output`. The caller supplies private, current JSON snapshots. Optional `--checks checks.json` contains exact-head required-check evidence; the generator only reports `QA_REPORTED` from supplied snapshot evidence when every required context from the register is present, successful and fresh. No checks input or no registered required contexts yields `UNKNOWN`. `QA_REPORTED` means only that supplied QA evidence meets this pilot's local conditions, not that an approved release or production deployment exists.

Outputs are local `cockpit.json` and `cockpit.html`. Store privately: even metadata and PR titles may be sensitive. The HTML escapes untrusted content and links only to Synergie GitHub repository URLs. The initial version deliberately reports deployed SHA as `UNKNOWN` until an authoritative runtime receipt is integrated. The organization attestor is report-only and its default-branch observations do not establish production state.

Validation: `python3 -m unittest tests/test_assurance_cockpit.py`. Tests cover exact-head success, failure, missing/skipped/incomplete checks, stale evidence, wrong SHA and HTML injection. Rollback: remove these three report-only files; no workflow or persistent state changes.
