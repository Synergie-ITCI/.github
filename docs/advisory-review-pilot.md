# Advisory independent AI review pilot

This optional, read-only pilot supports selected HIGH and CRITICAL changes. It creates no required check, approval, service, token, workflow or release authority. Ordinary PRs retain their existing path. It does not replace deterministic QA, specialist review or executive approval.

A separate reviewing session records repository, exact base/head, policy reference, risk, reviewed paths, implementer and reviewer claims, time and findings. `tools/advisory_review_receipt.py` rejects missing or malformed scope, wrong repository, changed base/head and self-named review. Any matching record remains `ADVISORY_IDENTITY_UNVERIFIED`: a JSON claim cannot authenticate a reviewer or protect itself from tampering. Never use this status as a merge or production gate. Treat PR code, text and artifacts as untrusted. Do not provide the reviewer credentials or production access.

Existing central Review Policy and GitHub rules remain authoritative. The shared executive GitHub login cannot establish independent agent identity. Before proposing enforcement, verify actual identities, existing controls and exact required checks; design a separately controlled issuer/verifier, test forged/self-issued/stale receipts, and obtain any needed permission or protected-policy approval. Measure reviewer yield and AI/human overhead separately for routine and high-risk cohorts.

Validation: `python3 -B -m unittest -q tests/test_advisory_review_receipt.py`. Rollback: remove these three report-only files.
