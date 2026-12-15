# RoadSense MoRTH 2025 exact candidate build proposal

This change prepares the governed image builder for the data-owner-approved
MoRTH 2025 candidate. It does not activate a new immutable central release,
change AWS IAM, approve Gate C or Gate D, or deploy production.

| Artifact | Exact identity |
| --- | --- |
| Candidate SQLite SHA-256 | `8e9e74fa6c8a1008056c94234e519fb9c24b979eb13d8475080b0d67bc1f2fc6` |
| Candidate S3 version | `IS5o9Ioe.bEcL2je1imaiuswUlw9h2.E` |
| Historical SQLite SHA-256 | `5f26e3081b65b095389eeaeeb1871e27c001928138a71e1363a976a402731512` |
| Historical S3 version | `llxUjX.WIAcZoPCnuCoBuZ3OsAJnXiwk` |
| Publication policy SHA-256 | `b864c6166a4bbc0abf751ee0e126194712f7609b246370a603ae40cf33d95a56` |
| Publication manifest SHA-256 | `86bead1e530031d45a686e4a6771a9af229e9507dd5ca9dbc055a96b66daf047` |

The builder first runs the unchanged full historical suite against the exact
historical fixture. It then downloads and hashes the approved 2025 candidate,
runs candidate publication and integrity tests, and builds the image containing
that candidate. Both S3 reads remain version scoped. The existing 231 historical
publication decisions and all 11 quarantine rules remain enforced.

Activation requires a separately reviewed immutable central tag and a matching
OIDC trust update for `SynergieRoadSenseArtifactBuildRole`. The current trust is
intentionally still pinned to `roadsense-gate-d-v10`: the proposed next tag does
not exist yet. The tracked IAM policy change also requires a separately
authorized exact AWS policy update. The RoadSense caller must pin the approved
new tag only after that activation is verified.

The current Gate D workflow, host script, SSM document, and deployment trust
still pin the historical database/policy. They require a separate exact release
review and cannot be used to deploy the MoRTH 2025 candidate as currently
configured. The running service and baseline remain unchanged.

## Exact staging promotion size review

The same central proposal binds RoadSense PR #216 to protected `development`
head `103f4112a219c4c01883ee74da3107836f29a78d` and protected `staging`
base `522baf9b2cd01786140a7e9a7ec97dacdea791a1`. Central PR-QA measured
66,801 effective additions across 193 files and found no other blocking gate.
Authorization `9c143282-5105-46f3-940f-4edd6e59a2da` expires at
`2026-12-16T08:32:01Z`; it relaxes only `diff_size`. The default 5,000
addition threshold and every other review, publication, and release control
remain unchanged. A changed PR head or base requires a fresh review.
# Governed Gate D command proposal

RoadSense PR #218 updates the application copy of the fixed remote release
command for the approved MoRTH 2025 candidate. The central copy is
`iam/roadsense-production-remote-v6.sh` (SHA-256
`8243d2a2308b43d61a256269b5a4de92430c0e790d1d9662198da96dbe6c23b1`).
`iam/roadsense-production-command-v3-version4.json` binds those exact bytes
to SSM document `RoadSense-GateD-Production-Command-v3` version 4. The
controlled workflow pins both the script hash and document version. The
existing v3 document version 3 and its script remain unchanged for rollback.

The proposed command retains identity and parliamentary mounts, quota checks,
authentication and edge checks, live-image rollback binding, and rollback on
failure. It additionally requires the approved candidate database and S3
version, policy hash, 45,222 historical observations, and 29,163 direct plus
87 derived 2025 published observations. Central merge alone does not create
the SSM document version or activate an immutable workflow tag or OIDC trust.
Those are separate reviewed release steps before Gate D.

