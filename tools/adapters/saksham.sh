# Saksham host operations for the Synergie release. Delivered inside a fixed SSM
# document and run as the checkout owner.
# Requires: APP_DIR WORK_DIR HEALTH_URL LOG_DIR DEPLOY_ENV. Secrets stay on the host.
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
  fetch)  # <sha> <bundle url> <bundle sha256>: the one artifact built at staging
    mkdir -p "$WORK_DIR"
    bundle="$WORK_DIR/$3.bundle"
    curl -fsS --max-time 600 -o "$bundle" "$2"
    [ "$(sha256sum "$bundle" | cut -d' ' -f1)" = "$3" ] || { rm -f "$bundle"; echo "artifact digest mismatch" >&2; exit 1; }
    git bundle verify -q "$bundle" >/dev/null
    git fetch -q --no-tags "$bundle" refs/release/candidate
    rm -f "$bundle"
    git cat-file -e "$1^{commit}" ;;
  applied)
    db_php '$r = $db->query("SELECT version FROM schema_migrations"); if (!$r) exit(1);
      while ($row = $r->fetch_row()) echo $row[0], "\n";' ;;
  backup)  # <upload url>: dump, check, copy off the host, keep nothing here
    mkdir -p "$WORK_DIR"
    out="$(mktemp "$WORK_DIR/db.XXXXXX")"
    trap 'rm -f "$out"' EXIT
    settings="$(db_php 'foreach (["DB_HOST"=>"H","DB_PORT"=>"P","DB_USERNAME"=>"U","DB_PASSWORD"=>"W","DB_DATABASE"=>"D"] as $k=>$v)
      echo $v, "=", escapeshellarg((string)getenv($k)), "\n";')"
    eval "$settings"
    MYSQL_PWD="$W" mysqldump --host="${H:-localhost}" --port="${P:-3306}" --user="$U" \
      --single-transaction --quick --routines --triggers --no-tablespaces "$D" | gzip -c > "$out"
    gzip -t "$out"
    gzip -dc "$out" | tail -n 1 | grep -q 'Dump completed' || { echo "backup is incomplete" >&2; exit 1; }
    curl -fsS --max-time 900 -o /dev/null -T "$out" "$1"
    echo "$(sha256sum "$out" | cut -d' ' -f1) $(wc -c < "$out" | tr -d ' ')" ;;
  install)
    sha="$1"; shift
    mkdir -p "$WORK_DIR"
    log_state > "$WORK_DIR/$DEPLOY_ENV.logstate"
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
    if [ -f "$WORK_DIR/$DEPLOY_ENV.logstate" ]; then
      while read -r file size; do
        [ -f "$file" ] || continue
        if tail -c "+$((size + 1))" "$file" | grep -qE 'PHP (Fatal|Parse) error'; then
          echo "new fatal errors in $file" >&2; exit 1
        fi
      done < "$WORK_DIR/$DEPLOY_ENV.logstate"
    fi ;;
  restore)
    git reset -q --hard "$1"
    # Judge the restored release by what it logs, not by the failed one's errors.
    mkdir -p "$WORK_DIR"
    log_state > "$WORK_DIR/$DEPLOY_ENV.logstate" ;;
  *) echo "unknown command" >&2; exit 2 ;;
esac
