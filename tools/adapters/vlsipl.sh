# VLS IPL host operations for the Synergie release. Delivered inside a fixed SSM
# document and run as the checkout owner.
# Requires: APP_DIR WORK_DIR HEALTH_URL LOG_DIR DEPLOY_ENV. Secrets stay on the host.
# APP_RUNNER, if set, runs the application's PHP as an unprivileged sandboxed user.
# Anything that code prints is untrusted: it is parsed, never evaluated.
set -euo pipefail
umask 077
cmd="$1"; shift
cd "$APP_DIR"

app_php() {  # PHP as the application sees it
  if [ -n "${APP_RUNNER:-}" ]; then sudo -n "$APP_RUNNER" "$@"; else php "$@"; fi
}
db_php() {  # run PHP with the application's own database settings, read from its CodeIgniter config
  # The marker proves PHP got through.
  local out
  out="$(app_php -r 'mysqli_report(MYSQLI_REPORT_OFF);
    define("BASEPATH", "x"); define("ENVIRONMENT", "production");
    include getcwd()."/application/config/database.php";
    $c = $db[isset($active_group) ? $active_group : "default"];
    $db = mysqli_init();
    if (!@$db->real_connect($c["hostname"], $c["username"], $c["password"], $c["database"],
        (int)(isset($c["port"]) ? $c["port"] : 3306))) { fwrite(STDERR, "database unreachable\n"); exit(1); }
    '"$1"' echo "\n--db-ok--";')" || return 1
  [ "${out##*$'\n'}" = "--db-ok--" ] || { echo "database check did not run to completion" >&2; return 1; }
  printf '%s\n' "$out" | sed '$d' | sed '/^$/d'
}
# Upload folders on the host can be symlinks to shared storage while the
# repository tracks placeholder files inside them. "git reset --hard" would
# replace such a link with a real folder, so files are moved a changed path at a
# time and nothing at or beneath a link is ever written.
beneath_link() {
  local p="$1"
  while [ "$p" != "${p%/*}" ]; do
    p="${p%/*}"
    if [ -L "$p" ]; then return 0; fi
  done
  return 1
}
dirty() {  # tracked files that differ from HEAD, other than those hidden behind a link
  local changed p
  git update-index -q --refresh >/dev/null || true
  changed="$(git -c core.quotepath=false diff --name-only --no-renames HEAD)" || return 1
  while IFS= read -r p; do
    [ -z "$p" ] || beneath_link "$p" || printf '%s\n' "$p"
  done <<< "$changed"
}
move() {  # <sha>: update only the paths that differ; local changes in them make git refuse
  local from changed p
  from="$(git rev-parse HEAD)"
  [ "$from" != "$1" ] || return 0
  changed="$(git -c core.quotepath=false diff --name-only --no-renames "$from" "$1")"
  while IFS= read -r p; do
    [ -n "$p" ] || continue
    if beneath_link "$p" || { [ -L "$p" ] && ! git cat-file -e "$from:$p" 2>/dev/null; }; then
      echo "release changes a path the host keeps in shared storage: $p" >&2; exit 1
    fi
  done <<< "$changed"
  git update-index -q --refresh >/dev/null || true
  (umask 002; git read-tree -m -u "$from" "$1")  # new files stay readable by the web server
  git reset -q --soft "$1"
}
required_schema() {  # what the application needs; this release never changes the schema
  db_php 'foreach ([["State","StateCode"], ["Applicant","NumberOfSiblings"], ["Applicant","HouseholdType"],
        ["ApplicantQuery","Id"], ["ApplicantQueryComment","Id"]] as $p) {
      $r = $db->query("SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = \x27{$p[0]}\x27 AND column_name = \x27{$p[1]}\x27");
      if (!$r || (int)$r->fetch_row()[0] !== 1) { fwrite(STDERR, "database is missing {$p[0]}.{$p[1]}\n"); exit(1); } }'
}
required_settings() {  # the settings file the site itself names; only key names are ever read out
  local file key
  file="$(sed -n 's/^[[:space:]]*SetEnv[[:space:]]\{1,\}VLSIPL_ENV_FILE[[:space:]]\{1,\}"\{0,1\}\([^"[:space:]]*\).*/\1/p' .htaccess | head -n 1)"
  [ -n "$file" ] && [ -r "$file" ] || { echo "the site names no readable settings file" >&2; exit 1; }
  for key in CRON_SECRET SMS_GATEWAY_USER_ID SMS_GATEWAY_PASSWORD SMS_GATEWAY_SENDER_ID \
             ZOOM_ACCOUNT_ID ZOOM_CLIENT_ID ZOOM_CLIENT_SECRET IDFY_ACCOUNT_ID IDFY_API_KEY; do
    grep -q "^$key=." "$file" || { echo "setting missing: $key" >&2; exit 1; }
  done
}
status_of() { curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${HEALTH_URL%/}/$1"; }
fetch_url() { curl -fsS --retry 3 --retry-delay 3 --retry-connrefused "$@"; }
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
    changed="$(dirty)" || exit 1
    [ -z "$changed" ] || { printf 'tracked files were modified on the host:\n%s\n' "$(head -n 20 <<< "$changed")" >&2; exit 1; }
    required_schema
    required_settings
    ;;
  fetch)  # <sha> <bundle url> <bundle sha256>: the one artifact built at staging
    mkdir -p "$WORK_DIR"
    bundle="$WORK_DIR/$3.bundle"
    fetch_url --max-time 600 -o "$bundle" "$2"
    [ "$(sha256sum "$bundle" | cut -d' ' -f1)" = "$3" ] || { rm -f "$bundle"; echo "artifact digest mismatch" >&2; exit 1; }
    git bundle verify -q "$bundle" >/dev/null
    git fetch -q --no-tags "$bundle" refs/release/candidate
    rm -f "$bundle"
    git cat-file -e "$1^{commit}" ;;
  applied) : ;;  # no migration ledger: database changes are not released by this pipeline
  backup)  # <upload url>: dump, check, copy off the host, keep nothing here
    mkdir -p "$WORK_DIR"
    out="$(mktemp "$WORK_DIR/db.XXXXXX")"
    trap 'rm -f "$out"' EXIT
    settings="$(db_php 'foreach (["hostname"=>"H","port"=>"P","username"=>"U","password"=>"W","database"=>"D"] as $k=>$v)
      echo $v, " ", base64_encode((string)(isset($c[$k]) ? $c[$k] : "")), "\n";')"
    H= P= U= W= D=
    while read -r name value; do
      case "$name" in H|P|U|W|D) printf -v "$name" '%s' "$(printf '%s' "$value" | base64 -d)" ;; esac
    done <<< "$settings"
    # Fail closed unless there is room for the dump and every table is in it.
    bytes="$(db_php '$r = $db->query("SELECT COALESCE(SUM(data_length + index_length), 0) FROM information_schema.tables WHERE table_schema = DATABASE()");
      if (!$r) exit(1); echo $r->fetch_row()[0], "\n";')"
    [[ "$bytes" =~ ^[0-9]{1,15}$ ]] || { echo "database size could not be read" >&2; exit 1; }
    free_kb="$(df -Pk "$WORK_DIR" | awk 'NR==2 {print $4}')"
    [ "$((free_kb * 1024))" -gt "$((bytes / 2))" ] || { echo "not enough free disk for a backup" >&2; exit 1; }
    tables="$(db_php '$r = $db->query("SHOW FULL TABLES WHERE Table_type = \"BASE TABLE\""); if (!$r) exit(1);
      while ($row = $r->fetch_row()) echo $row[0], "\n";')"
    MYSQL_PWD="$W" mysqldump --host="${H:-localhost}" --port="${P:-3306}" --user="$U" \
      --single-transaction --quick --routines --triggers --no-tablespaces "$D" | gzip -c > "$out"
    gzip -t "$out"
    gzip -dc "$out" | tail -n 1 | grep -q 'Dump completed' || { echo "backup is incomplete" >&2; exit 1; }
    dumped="$(gzip -dc "$out" | sed -n 's/^CREATE TABLE `\([^`]*\)`.*/\1/p')"
    while IFS= read -r table; do
      [ -z "$table" ] || grep -qxF "$table" <<< "$dumped" || { echo "backup is missing table $table" >&2; exit 1; }
    done <<< "$tables"
    fetch_url --max-time 900 -o /dev/null -T "$out" "$1"
    echo "$(sha256sum "$out" | cut -d' ' -f1) $(wc -c < "$out" | tr -d ' ')" ;;
  install)  # <sha> <attempt> <allowed|-> [migrations]: safe to send twice
    sha="$1"; attempt="$2"; shift 3
    [ "$#" -eq 0 ] || { echo "database changes are not released by this pipeline" >&2; exit 1; }
    mkdir -p "$WORK_DIR/attempted"
    exec 9> "$WORK_DIR/$DEPLOY_ENV.lock"
    flock -w 900 9 || { echo "another install is still running" >&2; exit 1; }
    if [ ! -e "$WORK_DIR/attempted/$DEPLOY_ENV.$attempt" ]; then
      log_state > "$WORK_DIR/$DEPLOY_ENV.logstate"
      : > "$WORK_DIR/attempted/$DEPLOY_ENV.$attempt"
    fi
    move "$sha" ;;
  healthy)
    # PHP rechecks changed files every 2 seconds; judge the new code, not the cached copy.
    sleep 5
    body="$(fetch_url --max-time 20 "$HEALTH_URL")"
    [ -n "$body" ] || { echo "empty home page" >&2; exit 1; }
    if printf '%s' "$body" | grep -qE 'Fatal error|A PHP Error was encountered|A Database Error Occurred|Parse error'; then
      echo "error text on home page" >&2; exit 1
    fi
    db_php 'if (!$db->query("SELECT 1")) exit(1);'
    # 403, not 500: the scheduled jobs are guarded and their secret loads. No job runs.
    code="$(status_of api/AssignApplicantToEmployee)"
    [ "$code" = 403 ] || { echo "scheduled-job guard answered $code" >&2; exit 1; }
    code="$(status_of 'download.php?filename=index.php')"
    [ "$code" = 403 ] || { echo "download guard answered $code" >&2; exit 1; }
    for path in .git/HEAD composer.json docs/release.md; do
      code="$(status_of "$path")"
      [ "$code" != 200 ] || { echo "repository file is served: $path" >&2; exit 1; }
    done
    if [ -f "$WORK_DIR/$DEPLOY_ENV.logstate" ]; then
      while read -r file size; do
        [ -f "$file" ] || continue
        if tail -c "+$((size + 1))" "$file" | grep -qE 'PHP (Fatal|Parse) error'; then
          echo "new fatal errors in $file" >&2; exit 1
        fi
      done < "$WORK_DIR/$DEPLOY_ENV.logstate"
    fi ;;
  restore)
    move "$1"
    # Repair anything a failed install left half written.
    changed="$(dirty)" || exit 1
    while IFS= read -r p; do
      [ -n "$p" ] || continue
      if git cat-file -e "HEAD:$p" 2>/dev/null; then (umask 002; git checkout -q HEAD -- "$p")
      else git rm -q -f --cached -- "$p"; rm -f -- "$p"; fi
    done <<< "$changed"
    # Judge the restored release by what it logs, not by the failed one's errors.
    mkdir -p "$WORK_DIR"
    log_state > "$WORK_DIR/$DEPLOY_ENV.logstate" ;;
  *) echo "unknown command" >&2; exit 2 ;;
esac
