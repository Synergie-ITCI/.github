# Saksham host operations for the four-stage release. Sent over SSH to `bash -s`.
# Requires: APP_DIR BACKUP_DIR HEALTH_URL LOG_DIR DEPLOY_ENV. Secrets stay on the host.
set -euo pipefail
umask 077
cmd="$1"; shift
cd "$APP_DIR"

db_php() {  # run PHP with the application's own database settings
  # env.php exits silently unless BASEPATH is defined; the marker proves PHP got through.
  local out
  out="$(php -r 'define("BASEPATH", getcwd()."/system/"); mysqli_report(MYSQLI_REPORT_OFF);
    require getcwd()."/application/env.php"; saksham_load_env(getcwd()."/.env");
    $db = mysqli_init();
    if (!@$db->real_connect(getenv("DB_HOST") ?: "localhost", getenv("DB_USERNAME"), getenv("DB_PASSWORD"),
        getenv("DB_DATABASE"), (int)(getenv("DB_PORT") ?: 3306))) { fwrite(STDERR, "database unreachable\n"); exit(1); }
    '"$1"' echo "\n--db-ok--";')" || return 1
  [ "${out##*$'\n'}" = "--db-ok--" ] || { echo "database check did not run to completion" >&2; return 1; }
  printf '%s\n' "$out" | sed '$d' | sed '/^$/d'
}
log_state() { for f in "$LOG_DIR"/*error*.log; do [ -f "$f" ] && printf '%s %s\n' "$f" "$(wc -c < "$f" | tr -d ' ')"; done; return 0; }

case "$cmd" in
  live) git rev-parse HEAD ;;
  preflight)
    # Git replaces files by rename and keeps objects read-only, so what must be
    # writable is every directory, plus the reflogs it appends to.
    dirs="$(find .git -type d)" && logs="$(find .git -type f -path '.git/logs/*')" \
      || { echo ".git could not be inspected" >&2; exit 1; }
    while IFS= read -r path; do
      [ -z "$path" ] || [ -w "$path" ] || { echo "not writable by this user: $path" >&2; exit 1; }
    done <<< "$dirs
$logs"
    [ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "tracked files were modified on the host" >&2; exit 1; }
    ;;
  fetch)
    git -c "http.https://github.com/.extraheader=AUTHORIZATION: basic ${AUTH_HEADER:-}" fetch --no-tags -q origin "$1"
    git cat-file -e "$1^{commit}" ;;
  applied)
    db_php '$r = $db->query("SELECT version FROM schema_migrations"); if (!$r) exit(1);
      while ($row = $r->fetch_row()) echo $row[0], "\n";' ;;
  backup)
    mkdir -p "$BACKUP_DIR"
    out="$BACKUP_DIR/$DEPLOY_ENV-$(date -u +%Y%m%dT%H%M%SZ)-$1.sql.gz"
    settings="$(db_php 'foreach (["DB_HOST"=>"H","DB_PORT"=>"P","DB_USERNAME"=>"U","DB_PASSWORD"=>"W","DB_DATABASE"=>"D"] as $k=>$v)
      echo $v, "=", escapeshellarg((string)getenv($k)), "\n";')"
    eval "$settings"
    MYSQL_PWD="$W" mysqldump --host="${H:-localhost}" --port="${P:-3306}" --user="$U" \
      --single-transaction --quick --routines --triggers "$D" | gzip -c > "$out"
    gzip -t "$out"
    gzip -dc "$out" | tail -n 1 | grep -q 'Dump completed' || { echo "backup is incomplete" >&2; exit 1; }
    echo "$out" ;;
  install)
    sha="$1"; shift
    mkdir -p "$BACKUP_DIR"
    log_state > "$BACKUP_DIR/$DEPLOY_ENV.logstate"
    git reset -q --hard "$sha"
    for version in "$@"; do
      DEPLOY_ENV="$DEPLOY_ENV" TARGET_REF="$sha" php scripts/run_migrations.php "$version"
    done ;;
  healthy)
    body="$(curl -fsS --max-time 20 "$HEALTH_URL")"
    [ -n "$body" ] || { echo "empty home page" >&2; exit 1; }
    if printf '%s' "$body" | grep -qE 'Fatal error|A PHP Error was encountered|A Database Error Occurred|Parse error'; then
      echo "error text on home page" >&2; exit 1
    fi
    db_php 'if (!$db->query("SELECT 1")) exit(1);'
    if [ -f "$BACKUP_DIR/$DEPLOY_ENV.logstate" ]; then
      while read -r file size; do
        [ -f "$file" ] || continue
        if tail -c "+$((size + 1))" "$file" | grep -qE 'PHP (Fatal|Parse) error'; then
          echo "new fatal errors in $file" >&2; exit 1
        fi
      done < "$BACKUP_DIR/$DEPLOY_ENV.logstate"
    fi ;;
  restore) git reset -q --hard "$1" ;;
  *) echo "unknown command" >&2; exit 2 ;;
esac
