# Scholarships rc558 selector merge: exact lineage disposition

Central PR #994 merged as `576006689a8185fbd1a7050a2eaa60ed5f4fffb9` from head
`5f5340cce584745b73926e2b0d794c2833549b97`. It changed only
`policy/framework-releases.json`, selecting the previously published Scholarships
`pr-qa-v1-rc558` at `cf45a7e11d61241d5d50d34af3faa68fbd04b618`.

Its exact-head PR-QA check `152883263889` passed. Architecture Governance check
`152883110250` failed on a single stale assertion in `tests/test_release_pin.py`:
the test expected `rc543` while the selector now contained `rc558`. The full
run was `49639744023`; 1,927 tests ran, with one failure and three skips.

Central PR #995 corrected that assertion without changing the selector and
merged as `4b2d4301c4d72459204cab153a6451690512fd41`. Its exact-head
Architecture Governance check `153118732288` and PR-QA check `153119396732`
passed. The current release preflight still rejects PR #994's historical failed
check, preventing publication of the corrected framework.

The disposition in `scripts/release-preflight` applies only to PR #994's exact
merge/head/check identity, one-file change, old and corrected test blobs, and a
candidate containing PR #995's correction later on first-parent history. Every
other merge retains the existing exact-head check requirement. This is an
explicit historical exception for owner review, not a general acceptance of
failed Architecture Governance checks. It does not publish a tag, alter IAM,
or authorize production deployment.
