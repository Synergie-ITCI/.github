# LoginSSO onboarding to the four-stage release

**Status: not active.** The adapter, caller, role templates and registry entry exist. No AWS piece, server file, GitHub environment or caller has been installed, and nothing here grants authority. **The staging host is not decided.** How a release runs: [`four-stage-release-pilot.md`](four-stage-release-pilot.md).

## What differs from other applications

- **One image, built once.** The staging job's runner builds it from the committed files only, labels it with the commit, saves it with the compose file and migration list into one archive, and stores it by SHA-256. Staging and production load those bytes; neither host builds or changes its checkout. So a change to `composer` or `package` files is releasable: the installed packages are inside the artifact.
- The build refuses tracked settings files, settings files inside the image, base images not pinned by digest, and a `docker-compose.yml` other than the reviewed one. Changing the compose file needs a central change to `COMPOSE_SHA256`.
- `live` is the commit label of the running image, not the checkout.
- **Database changes are measured from production** (`disclose_from_live`), because `main` can already contain the candidate. The base is the commit of the last successful production record, or `bootstrap_live_sha` when there is none. Production refuses when the live commit differs from that base, unless the owner signed the existing `unrecorded-live` waiver.
- **Three June 2026 migrations are recorded without running**, because their schema already exists. They are pinned by name and file SHA-256 in `loginsso.py` and `loginsso.sh`, and are recorded only if their column or table exists.
- Every other migration is disclosed as possibly irreversible, so the signed approval accepts that. Each disclosed migration runs on its own, and an undisclosed pending one stops the release.
- **Configuration is not changed by a release.** It is a separate, separately approved step. `preflight` refuses to continue until the settings file has mode 600 and the required values; it names a key, never a value.
- A restore to a release that predates account deactivation first turns deactivated accounts into blocked ones. It skips this when the column does not exist, and repeating it is harmless.

## Staging host requirements

A dedicated x86_64 host that holds only LoginSSO staging (cost and new node need the owner's approval). The release roles get no EC2 permissions; an operator starts and stops it. It needs Docker with Compose, the MySQL 5.7 client and `mysqldump`, `flock`, and at least 10 GB free. It holds no production secret or production row: its own `APP_KEY` and sign-in redirect (`http://localhost:<port>/auth/microsoft/callback`), dummy project secrets, a schema-only copy of the database **including the rows of `migrations`**, and synthetic users. The application is reached only through an SSM port forward.

The host keeps its own `docker-compose.host.yml` beside `.env.production`; production ignores such a file.

```yaml
services:
  app:
    image: loginsso-app:latest
    ports:
      - "127.0.0.1:8001:80"
    env_file:
      - .env.production
    environment:
      DB_HOST: db
      DB_PORT: 3306
      RUN_MIGRATIONS: "false"
    volumes:
      - app_storage:/var/www/html/storage
    restart: unless-stopped
  db:
    image: mysql:5.7
    ports:
      - "127.0.0.1:3306:3306"
    env_file:
      - .env.database
    volumes:
      - db_data:/var/lib/mysql
    restart: unless-stopped

volumes:
  app_storage:
  db_data:
```

## AWS pieces

Each is created only after the owner approves its exact text.

| Piece | Source |
|---|---|
| One role per environment | `iam/synergie-release-loginsso-*.template.json` |
| One fixed SSM document per environment, `Synergie-Release-Loginsso-Staging` and `-Production` | the command below |
| Artifact and backup prefix `applications/loginsso` | the existing private, versioned backup bucket |
| Lifecycle rule and bucket policy statement for that prefix | as in the pilot page |
| GitHub environments `loginsso-staging` (branch `staging`) and `loginsso-production` (branch `main`) | repository settings |

```
python3 tools/release_aws.py --adapter loginsso --environment <staging|production> --owner ubuntu \
  --app-dir /home/ubuntu/LoginSSO --log-dir /home/ubuntu/LoginSSO/storage/logs \
  --health-url http://127.0.0.1:8001/login --work-dir /var/lib/synergie-release/loginsso
```

`<CENTRAL_COMMIT>` is the central release LoginSSO's PR-QA selects; the caller pins the same commit. `TARGET_SETTINGS` names the region, bucket, prefix, node and document, as for Saksham.

## One-time preparation of each host

1. Create the work directory, owned by the user who runs Docker.
2. The running image was built on the host and has no commit label. **Before copying it anywhere, check that it holds no secret.** Its build copied the whole checkout directory, so list the files it has that the commit does not track (`docker diff` cannot show this; compare `docker run --rm --entrypoint find <image> /var/www/html -path '*/vendor' -prune -o -type f -print` with `git ls-files`). The ignore rules of that build excluded settings files only at the top level.
3. Save it off the host (`docker save <image id> | gzip`), upload it with the operator's own access to `applications/loginsso/releases/<commit>/unlabelled-image.tar.gz`, and write one line to `<work directory>/unlabelled-image`: the image ID, the commit, and the SHA-256 of the saved copy. Without that line `live` fails and nothing is released.
4. On staging, load that copy, tag it `loginsso-app:latest`, start it, and record **staging's** image ID the same way. This is what the staging rollback rehearsal restores.
5. On production, apply the approved configuration change as its own step, recreate the container on the current image, and verify it.

## Before the first production approval

- A rehearsal on the real staging host through OIDC and SSM, including a forced health failure and restore. It must show that the previous release still refuses the accounts turned into blocked ones.
- A real Microsoft administrator step-up and the application's own post-release checks on staging. A healthy sign-in page does not prove either.
- **Restore proof**, outside the pipeline: an operator restores the uploaded dump into a scratch database on the production database server, compares tables and row counts, and drops it. No production row goes to staging.
- The approval window shows commit subjects and migration names only. The request to the owner must itself state the rollback consequences in the application's runbook (section 7), including those of an automatic rollback, the project-by-project readiness of receiving applications, and that the three June migrations are recorded, not run.

## Release notes

- Promote through a `staging -> main` pull request at the candidate commit, so the required checks exist on that exact commit.
- Rollback restores the previous image, compose file and settings copy saved by the release. Migrations are never reversed and the database is never restored automatically.
- The server checkout no longer shows what is running, and nothing must be built on the host.
- Old images are not pruned automatically. Keep the three newest `loginsso-app:rollback-*` tags; remove older rollback tags and old `loginsso-release:*` tags by exact name, never by a global prune.
- A commit that is already running is not installed again from a new build. To redeploy staging, push a new commit; do not re-run the job.
