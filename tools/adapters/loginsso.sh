# LoginSSO host operations for the Synergie release. Delivered inside a fixed SSM
# document and run as the checkout owner, who must be able to use Docker. The CI
# database rehearsal runs this same file against a throwaway database.
# Requires: APP_DIR WORK_DIR HEALTH_URL LOG_DIR DEPLOY_ENV. Secrets stay on the host.
# The host never builds: it loads the image built once in CI and rehearsed there.
# Anything the image or the database prints is untrusted: it is parsed, never evaluated.
set -euo pipefail
umask 077
cmd="$1"; shift

APP=loginsso-app-1
IMAGE=loginsso-app
ENV_FILE="$APP_DIR/.env.production"
MIGRATIONS=database/migrations
IN_IMAGE=/var/www/html
# Schema that already exists without a migrations row. Recorded, never run: name,
# SHA-256 of the reviewed file, and the object that must already exist.
RECORD_ONLY="2026_06_11_000001_add_blocked_at_to_users_table 43dfd682d3e57148bb9e9806b888f6056beea541f3a40666858690c9d010b975 users.blocked_at
2026_06_17_000001_create_project_user_table a24245fa4d51c6f26c54dad17daa9c848a9aa670de79d659b8da08359ea455ce project_user
2026_06_17_000002_create_project_assignment_audits_table fc64cc8ec946be63273863d2bd55401587838fbff4d163458807110ad295d837 project_assignment_audits"
# The first release whose code refuses deactivated accounts.
DEACTIVATION_AWARE=2026_12_11_000001_add_admin_centre_fields_to_users_table
# SHA-256 of the required administrator lists, so no address is published here.
EMERGENCY_ADMINS_SHA256=8ec4812c11377f5ef676fc480775ac94d23b7c40955406abb41258aa4a639887
SUPER_ADMINS_SHA256=3527ab75e8d0369d4641ce54bceb1734c9c554497377d3aeca167d9577061b34

fail() { echo "$*" >&2; exit 1; }
DEFAULTS="" TMP=""
cleanup() { [ -z "$DEFAULTS" ] || rm -f "$DEFAULTS"; [ -z "$TMP" ] || rm -rf "$TMP"; }
trap cleanup EXIT
mkdir -p "$WORK_DIR"
cd "$APP_DIR"
# Only the private option file configures the database client: --defaults-file skips
# ~/.my.cnf, and this names a login file that does not exist.
export MYSQL_TEST_LOGIN_FILE="$WORK_DIR/no-login-file"

env_value() {  # the last assignment of a key, without surrounding quotes
  local v
  v="$(grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2-)" || return 0
  v="${v%$'\r'}"; v="${v#[\"\']}"; v="${v%[\"\']}"
  printf '%s' "$v"
}
option_text() {  # escaped for a quoted value in a client option file
  local v="${1//\\/\\\\}"
  printf '%s' "${v//\"/\\\"}"
}
connect() {  # database credentials reach the client only through a private file
  local user password port
  user="$(env_value DB_USERNAME)"; password="$(env_value DB_PASSWORD)"; port="$(env_value DB_PORT)"
  DB="$(env_value DB_DATABASE)"
  [[ "$DB" =~ ^[A-Za-z0-9_]+$ ]] || fail "DB_DATABASE is missing or unsupported"
  [[ "${port:=3306}" =~ ^[0-9]+$ ]] || fail "DB_PORT is not a number"
  user="$(option_text "$user")"; password="$(option_text "$password")"
  DEFAULTS="$(mktemp "$WORK_DIR/client.XXXXXX")"
  printf '[client]\nhost=127.0.0.1\nport=%s\nuser="%s"\npassword="%s"\n' "$port" "$user" "$password" > "$DEFAULTS"
}
# utf8mb4 wherever rows pass: the client's own default turns 4-byte characters into "?".
sql() { mysql --defaults-file="$DEFAULTS" --default-character-set=utf8mb4 --batch --skip-column-names "$DB" -e "$1"; }
schema_has() {  # <table> or <table.column>
  local table="${1%%.*}" column="" count
  [ "$table" = "$1" ] || column="${1#*.}"
  count="$(sql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = '$table'${column:+ AND column_name = '$column'}")"
  [ "$count" -gt 0 ]
}
# What the schema snapshot and this database are compared by: structure and the
# names of recorded migrations. No other row and no counter.
read -r -d '' SCHEMA_SQL <<'SQL' || true
SELECT 'D', default_character_set_name, default_collation_name FROM information_schema.schemata WHERE schema_name = DATABASE();
SELECT 'T', table_name, table_type, IFNULL(engine, '~'), IFNULL(table_collation, '~') FROM information_schema.tables WHERE table_schema = DATABASE();
SELECT 'C', table_name, column_name, ordinal_position, column_type, is_nullable, IFNULL(column_default, '~'), IFNULL(extra, ''), IFNULL(collation_name, '~') FROM information_schema.columns WHERE table_schema = DATABASE();
SELECT 'I', table_name, index_name, seq_in_index, column_name, non_unique, IFNULL(sub_part, '~'), index_type FROM information_schema.statistics WHERE table_schema = DATABASE();
SELECT 'F', k.table_name, k.constraint_name, k.column_name, k.referenced_table_name, k.referenced_column_name, r.update_rule, r.delete_rule FROM information_schema.key_column_usage k JOIN information_schema.referential_constraints r ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name AND r.table_name = k.table_name WHERE k.table_schema = DATABASE();
SELECT 'G', event_object_table, trigger_name, action_timing, event_manipulation, SHA2(action_statement, 256) FROM information_schema.triggers WHERE trigger_schema = DATABASE();
SELECT 'R', routine_type, routine_name, IFNULL(SHA2(routine_definition, 256), '~') FROM information_schema.routines WHERE routine_schema = DATABASE();
SELECT 'M', migration FROM migrations;
SQL
schema_listing() { sql "$SCHEMA_SQL" | LC_ALL=C sort; }
fingerprint() {
  local listing
  listing="$(schema_listing)" || return 1
  printf '%s\n' "$listing" | digest_of
}
match_schema() {  # <file holding the fingerprint the release was rehearsed from>
  local want="" found
  [ -f "$1" ] || fail "the release has no schema fingerprint"
  read -r want < "$1" || true
  [[ "$want" =~ ^[0-9a-f]{64}$ ]] || fail "the release has no schema fingerprint"
  found="$(fingerprint)" || fail "the database schema could not be read"
  [ "$found" = "$want" ] \
    || fail "the database schema differs from the snapshot this release was rehearsed on; export a new snapshot"
}
columns() { sql "SELECT CONCAT(table_name, '.', column_name) FROM information_schema.columns WHERE table_schema = DATABASE()" | LC_ALL=C sort; }
image_sh() {  # <image> <script>: read the image's files without network or settings
  docker run --rm --network none --entrypoint sh "$1" -c "$2"
}
running_image() { docker inspect -f '{{.Image}}' "$APP"; }
is_running() { [ "$(docker inspect -f '{{.State.Running}}' "$APP" 2>/dev/null)" = true ]; }
live_sha() {  # the commit the running image was built from
  local image label recorded="" commit="" copy=""
  image="$(running_image)" || { echo "the application container is not present" >&2; return 1; }
  label="$(docker image inspect -f '{{index .Config.Labels "org.synergie.commit"}}' "$image")" || return 1
  if [[ "$label" =~ ^[0-9a-f]{40}$ ]]; then echo "$label"; return 0; fi
  # An image built on the host before this pipeline carries no label. The operator
  # records it once: image ID, commit, SHA-256 of the copy saved off the host.
  if [ -f "$WORK_DIR/unlabelled-image" ]; then
    read -r recorded commit copy < "$WORK_DIR/unlabelled-image" || true
    if [ "$recorded" = "$image" ] && [[ "$commit" =~ ^[0-9a-f]{40}$ ]] && [[ "$copy" =~ ^[0-9a-f]{64}$ ]]; then
      echo "$commit"; return 0
    fi
  fi
  echo "the running image has no commit label and is not recorded" >&2
  return 1
}
compose() {  # <file> <arguments>: the same project name keeps the container and volume
  local file="$1"; shift
  docker compose --project-name loginsso --project-directory "$APP_DIR" -f "$file" "$@"
}
lock() {
  exec 9> "$WORK_DIR/$DEPLOY_ENV.lock"
  flock -w 900 9 || fail "another install is still running"
}
free_kb() { df -Pk "$1" | awk 'NR==2 {print $4}'; }
digest_of() { sha256sum | cut -d' ' -f1; }
fetch_url() { curl -fsS --retry 3 --retry-delay 3 --retry-connrefused "$@"; }
log_size() { docker exec "$APP" sh -c 'wc -c < storage/logs/laravel.log 2>/dev/null || echo 0' 2>/dev/null | tr -d ' ' || true; }

required_settings() {  # configuration is changed by its own approved step; only verify it
  local key
  [ -f "$ENV_FILE" ] || fail "settings file is missing"
  [ "$(ls -l "$ENV_FILE" | cut -c1-10)" = "-rw-------" ] || fail "settings file must have mode 600"
  for key in APP_KEY APP_NAME DB_DATABASE DB_USERNAME DB_PASSWORD; do
    [ -n "$(env_value "$key")" ] || fail "setting missing: $key"
  done
  [ "$(env_value APP_DEBUG)" = false ] || fail "setting APP_DEBUG must be false"
  for key in ADMIN_MFA_MODE ADMIN_MFA_ALLOW_REAUTH; do
    [ -z "$(env_value "$key")" ] || fail "setting must not be set: $key"
  done
  [ "$(env_value APP_ENV)" = production ] || fail "setting APP_ENV must be production"
  [ "$(printf '%s' "$(env_value SSO_EMERGENCY_ADMINS)" | digest_of)" = "$EMERGENCY_ADMINS_SHA256" ] \
    || fail "setting SSO_EMERGENCY_ADMINS is not the approved value"
  [ "$(printf '%s' "$(env_value SSO_SUPER_ADMINS)" | digest_of)" = "$SUPER_ADMINS_SHA256" ] \
    || fail "setting SSO_SUPER_ADMINS is not the approved value"
  case "$(env_value SSO_INVITE_DOMAINS)" in ""|synergie.in) ;; *) fail "setting SSO_INVITE_DOMAINS is not the approved value" ;; esac
}

record_or_run() {  # <image> <compose> <attempt> <migrations>: exactly the disclosed ones
  local image="$1" file="$2" attempt="$3" listing recorded hash name pin wanted object marker
  shift 3
  listing="$(image_sh "$image" "cd $IN_IMAGE/$MIGRATIONS && sha256sum *.php")"
  recorded="$(sql "SELECT migration FROM migrations")"
  # Nothing may be pending that was not disclosed with the release.
  while read -r hash name; do
    name="${name%.php}"
    [ -z "$name" ] || grep -qxF "$name" <<< "$recorded" || [[ " $* " == *" $name "* ]] \
      || fail "pending migration is not part of this release: $name"
  done <<< "$listing"
  for name in "$@"; do
    if grep -qxF "$name" <<< "$recorded"; then continue; fi
    hash="$(awk -v file="$name.php" '$2 == file {print $1}' <<< "$listing")"
    [ -n "$hash" ] || fail "migration is not in the release image: $name"
    pin="$(grep "^$name " <<< "$RECORD_ONLY" || true)"
    if [ -n "$pin" ]; then
      read -r _ wanted object <<< "$pin"
      [ "$hash" = "$wanted" ] || fail "record-only migration differs from the reviewed file: $name"
      schema_has "$object" || fail "cannot record $name: $object does not exist"
      sql "INSERT INTO migrations (migration, batch) SELECT '$name', COALESCE(MAX(batch), 0) + 1 FROM migrations"
      echo "recorded without running: $name"
      continue
    fi
    # A migration that started and did not finish is never run again by this release.
    marker="$WORK_DIR/attempted/$DEPLOY_ENV.$attempt.$name"
    [ ! -e "$marker" ] || fail "migration $name already ran partway in this release"
    : > "$marker"
    compose "$file" run --rm --no-deps -T --entrypoint php app artisan migrate --force \
      "--path=$MIGRATIONS/$name.php" >&2 < /dev/null
    grep -qxF "$name" <<< "$(sql "SELECT migration FROM migrations")" || fail "migration did not record itself: $name"
    echo "ran: $name"
  done
}

case "$cmd" in
  live) live_sha ;;
  listing) connect; schema_listing ;;  # not an action of the fixed document
  fingerprint) connect; fingerprint ;;  # not an action of the fixed document
  preflight)
    [ "$(docker info -f '{{.Architecture}}')" = x86_64 ] || fail "host is not x86_64 like the build runner"
    docker compose version > /dev/null
    required_settings
    [ "$(free_kb "$WORK_DIR")" -ge 10485760 ] || fail "less than 10 GB of disk is free"
    root="$(docker info -f '{{.DockerRootDir}}')"  # where the release image is loaded
    [ "$(free_kb "$root")" -ge 10485760 ] || fail "less than 10 GB of disk is free in the Docker data directory"
    live_sha > /dev/null
    connect
    sql "SELECT 1" > /dev/null || fail "database unreachable" ;;
  fetch)  # <sha> <url> <sha256>: the one artifact built at staging
    TMP="$(mktemp -d "$WORK_DIR/fetch.XXXXXX")"
    fetch_url --max-time 600 -o "$TMP/release.tar" "$2"
    [ "$(sha256sum "$TMP/release.tar" | cut -d' ' -f1)" = "$3" ] || fail "artifact digest mismatch"
    tar -xf "$TMP/release.tar" -C "$TMP" image.tar.gz docker-compose.yml release.json schema-fingerprint
    # Before anything on the host changes, and before the approval is used.
    connect
    match_schema "$TMP/schema-fingerprint"
    docker load -q -i "$TMP/image.tar.gz" >&2
    label="$(docker image inspect -f '{{index .Config.Labels "org.synergie.commit"}}' "loginsso-release:$1")"
    [ "$label" = "$1" ] || fail "loaded image was not built from this commit"
    mkdir -p "$WORK_DIR/releases/$1"
    cp "$TMP/docker-compose.yml" "$TMP/release.json" "$TMP/schema-fingerprint" "$WORK_DIR/releases/$1/"
    docker image inspect -f '{{.Id}}' "loginsso-release:$1" > "$WORK_DIR/releases/$1/image-id" ;;
  applied) connect; sql "SELECT migration FROM migrations" ;;
  backup)  # <upload url>: dump, check, copy off the host, keep nothing here
    connect
    TMP="$(mktemp -d "$WORK_DIR/backup.XXXXXX")"
    out="$TMP/db.sql.gz"
    bytes="$(sql "SELECT COALESCE(SUM(data_length + index_length), 0) FROM information_schema.tables WHERE table_schema = DATABASE()")"
    [[ "$bytes" =~ ^[0-9]{1,15}$ ]] || fail "database size could not be read"
    [ "$(( $(free_kb "$WORK_DIR") * 1024 ))" -gt "$((bytes / 2))" ] || fail "not enough free disk for a backup"
    tables="$(sql "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'")"
    stats=()  # an 8.0 client cannot dump a 5.7 server without this
    help="$(mysqldump --help 2>/dev/null || true)"
    [[ "$help" != *column-statistics* ]] || stats=(--column-statistics=0)
    mysqldump --defaults-file="$DEFAULTS" --default-character-set=utf8mb4 ${stats[@]+"${stats[@]}"} --single-transaction --quick --routines \
      --triggers --no-tablespaces "$DB" | gzip -c > "$out"
    gzip -t "$out"
    gzip -dc "$out" | tail -n 1 | grep -q 'Dump completed' || fail "backup is incomplete"
    dumped="$(gzip -dc "$out" | sed -n 's/^CREATE TABLE `\([^`]*\)`.*/\1/p')"
    while IFS= read -r table; do
      [ -z "$table" ] || grep -qxF "$table" <<< "$dumped" || fail "backup is missing table $table"
    done <<< "$tables"
    fetch_url --max-time 900 -o /dev/null -T "$out" "$1"
    echo "$(sha256sum "$out" | cut -d' ' -f1) $(wc -c < "$out" | tr -d ' ')" ;;
  install)  # <sha> <attempt> <allowed|-> [migrations]: safe to send twice
    sha="$1"; attempt="$2"; loss="$3"; shift 3
    mkdir -p "$WORK_DIR/attempted"
    lock
    [ -f "$WORK_DIR/releases/$sha/image-id" ] || fail "the release was not fetched"
    image="$(cat "$WORK_DIR/releases/$sha/image-id")"
    file="$WORK_DIR/releases/$sha/docker-compose.yml"
    # A second build of the running commit would leave no rollback to tell apart. This is
    # checked on every send: re-running a failed job repeats the attempt name.
    previous="$(running_image 2>/dev/null || true)"
    if [ -n "$previous" ] && [ "$previous" != "$image" ] && [ "$(live_sha)" = "$sha" ]; then
      fail "this commit already runs from a different build"
    fi
    connect
    if [ ! -e "$WORK_DIR/attempted/$DEPLOY_ENV.$attempt" ]; then
      # Again under the lock: nothing may have changed the schema since the fetch.
      match_schema "$WORK_DIR/releases/$sha/schema-fingerprint"
      # Keep what is running, findable by its commit, before anything changes.
      old="$(live_sha)"
      previous="$(running_image)"
      if [ "$previous" != "$image" ]; then
        current="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$APP")"
        [ -f "$current" ] || fail "the running compose file was not found"
        back="$WORK_DIR/rollback/$old"
        mkdir -p "$back"
        rm -f "$back/image-id"  # written last: an incomplete save is never restored
        cat "$current" > "$back/compose.new"; mv "$back/compose.new" "$back/compose.yml"
        cp "$ENV_FILE" "$back/env.production"
        docker tag "$previous" "$IMAGE:rollback-${old:0:12}"
        echo "$previous" > "$back/image-id"
      fi
      log_size > "$WORK_DIR/$DEPLOY_ENV.logstate"
      : > "$WORK_DIR/attempted/$DEPLOY_ENV.$attempt"
    fi
    docker tag "$image" "$IMAGE:latest"
    before="$(columns)"
    record_or_run "$image" "$file" "$attempt" "$@"
    lost="$(LC_ALL=C comm -23 <(printf '%s\n' "$before") <(columns))"
    if [ -n "$lost" ]; then
      printf 'removed by migration:\n%s\n' "$(head -n 40 <<< "$lost")"
      [ "$loss" = allowed ] || fail "a migration not disclosed as destructive removed schema"
    fi
    compose "$file" up -d --no-build app >&2 ;;
  healthy)
    deadline=$((SECONDS + 90))
    until curl -fsS -o /dev/null --max-time 10 "$HEALTH_URL"; do
      [ "$SECONDS" -lt "$deadline" ] || fail "the sign-in page did not answer within 90 seconds"
      sleep 3
    done
    is_running || fail "the application container is not running"
    logs="$(docker logs "$APP" 2>&1)"
    ! grep -qE 'PHP (Fatal|Parse) error' <<< "$logs" || fail "fatal errors in the container log"
    size=""
    [ ! -f "$WORK_DIR/$DEPLOY_ENV.logstate" ] || size="$(cat "$WORK_DIR/$DEPLOY_ENV.logstate")"
    if [[ "$size" =~ ^[0-9]+$ ]]; then
      added="$(docker exec "$APP" sh -c "tail -c +$((size + 1)) storage/logs/laravel.log 2>/dev/null || true")"
      ! grep -qE 'PHP (Fatal|Parse) error|\] [a-z]+\.(CRITICAL|EMERGENCY):' <<< "$added" \
        || fail "new fatal errors in the application log"
    fi ;;
  restore)  # <sha>: the release saved by install; safe to repeat
    sha="$1"
    lock
    back="$WORK_DIR/rollback/$sha"
    if [ "$(live_sha 2>/dev/null || true)" = "$sha" ] && is_running; then
      # The container was never replaced; only the tag may have moved.
      docker tag "$(running_image)" "$IMAGE:latest"
    else
      [ -f "$back/image-id" ] || fail "no saved release for $sha"
      image="$(cat "$back/image-id")"
      # Older code ignores deactivation, so deactivated accounts become blocked first.
      if ! image_sh "$image" "test -f $IN_IMAGE/$MIGRATIONS/$DEACTIVATION_AWARE.php"; then
        connect
        if schema_has users.deactivated_at; then
          sql "UPDATE users SET blocked_at = COALESCE(blocked_at, deactivated_at) WHERE deactivated_at IS NOT NULL"
        fi
      fi
      cp "$back/env.production" "$ENV_FILE"
      chmod 600 "$ENV_FILE"
      docker tag "$image" "$IMAGE:latest"
      compose "$back/compose.yml" up -d --no-build app >&2
    fi
    # Judge the restored release by what it logs from now on.
    log_size > "$WORK_DIR/$DEPLOY_ENV.logstate" ;;
  *) echo "unknown command" >&2; exit 2 ;;
esac
