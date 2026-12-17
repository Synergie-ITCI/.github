# PR-QA rc569 wrong-source recovery

The first rc569 publication attempt selected `eddc191834ab6167aa966ab8a47925a6db08f204`
instead of the approved central scanner merge commit
`64f38b46239f8c5f2bb0efce0478c6630fd2184a`. It created the source ref
`pr-qa-release-source/pr-qa-v1-rc569` and successful provenance run
[`50063280117`](https://github.com/Synergie-ITCI/.github/actions/runs/50063280117)
for the wrong commit. No rc569 tag was published. The normal publisher correctly
refuses to reuse a source branch that points at a different commit.

This reviewed, one-time recovery retains the wrong source ref and run for audit.
It requires the original ref and run to remain exact, an absent local and remote
rc569 tag, rc568 as the active predecessor, the existing protected tag ruleset,
the approved actor, a clean checkout at current protected `main`, and the approved
commit on main's first-parent history. It creates a separate source ref pinned to
`64f38b4`, dispatches exactly one new provenance run for the approved commit,
verifies that run and the release source, then creates the ordinary annotated,
protected rc569 tag. It does not delete or rewrite the wrong ref or run.

`--check-only` performs no dispatch or tag publication. If the corrected ref
already exists, recovery resumes only from one completed, successful exact
provenance run; it never repeats an uncertain dispatch. A failed tag push is not
retried. The published tag is verified with the normal release validator.

Run the official publisher from a clean current central `main` checkout with
`--release pr-qa-v1-rc569 --commit 64f38b46239f8c5f2bb0efce0478c6630fd2184a
--ruleset-id 25061784 --recover-unpublished-rc569-wrong-source`, first with
`--check-only`. Protected-main review, Architecture Governance, and full central
PR-QA must pass on the recovery PR before executing the recovery.
