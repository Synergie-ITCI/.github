# VLS IPL onboarding to the four-stage release

**Status: not active.** The adapter, caller, role templates and registry entry exist. No AWS piece, GitHub environment or caller has been installed. How a release runs: [`four-stage-release-pilot.md`](four-stage-release-pilot.md).

## What differs from other applications

- No staging server (owner's decision, 8 December 2026). The registry says `staging_server: false`: a push to `staging` runs the tests, then builds and stores the release without contacting any server. A database change is refused, because it cannot be rehearsed. The approval window says the version has not run anywhere. Production keeps the signed approval, required checks, backup, health check and rollback.
- PHP 7.0 on a shared host. The application tests run on 7.0.
- Database changes are not released by the pipeline: there is no migration ledger.
- Settings live outside the document root, named by `SetEnv VLSIPL_ENV_FILE` in the untracked `.htaccess`.
- Health also requires the scheduled-job guard and download guard to answer 403 and repository files not to be served, and waits 5 seconds for PHP's code cache.
- The repository is only part of the document root. Framework files, configuration, uploads and vendor assets stay untracked on the host.

## First cutover (done)

Done on 8 December 2026, supervised and outside the pipeline, under the owner's executive override: the document root is now a Git checkout of application `main` at `e8c6a52`, the four additive scripts are applied, the session key is unique to this application, and the adapter's `preflight` and `healthy` passed. Shared outside-service credentials were not rotated, by the owner's decision.

## Rehearsed on 8 December 2026

On the production host in a network namespace with no outbound route, with a private MySQL 5.7, a private Apache and synthetic data, at application commit `c24526a`: cutover, `preflight`, `healthy`, 47 of 47 application journeys, fetch, tampered artifact refused, backup, install, database change refused, a broken release detected by `healthy`, restore. The first run showed `healthy` passing on a broken release because of the PHP code cache; the 5-second wait fixed it.

Not rehearsed: OIDC, the SSM documents, S3, and real outside services.

Steps 1, 2 and 7 were added after the rehearsal. At application commit `1de947f` the isolated journeys pass 52 of 52, including the sign-in protections.

## Still required before activation

- The production role, SSM document, artifact prefix, GitHub environments and repository variables.
- `development` and `staging` brought to the released content.
- The caller installed, central release selection, organisation ruleset pin and a reinstalled approval app.
