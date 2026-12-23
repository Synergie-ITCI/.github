# MyScholar host operations for the Synergie release. Delivered inside a fixed SSM
# document and run as the document root's owner.
# Requires: APP_DIR WORK_DIR HEALTH_URL LOG_DIR DEPLOY_ENV. Secrets stay on the host.
# The document root is not a Git checkout. A release is one verified archive that adds or
# replaces tracked files and never deletes anything; the files it replaces are saved first.
# Only the seven reviewed migrations below can run, and each is recorded in a host ledger.
# Anything read from the host or the archive is parsed, never evaluated.
set -euo pipefail
umask 002
cmd="$1"; shift
cd "$APP_DIR"
LEDGER="$WORK_DIR/migrations.ledger"
LIVE="$WORK_DIR/live.sha"
# Name and SHA-256 of each migration, in the order they run. myscholar.py pins the same list.
MIGRATIONS="2026_11_25_applicant_consent f89b42e63dd1707d08b5cb77513b54f3c72c0756965d2f926a74cd0ba8e32bdd
2026_12_01_sso_used_tokens 07f5823098aa0cd2f0853ba1f6272625f01a07fb1466b061e81ac04da6e28837
2026_12_15_applicant_consent_record e7c569e43bf7fa4d5c38f3ef9c10b9480381f0a1cf43e254fac69eadb32f191d
2026_12_15_applicant_fees_paid af94ddd2b3e4b788c4709b14d9647667d4ea7ba106240a795c47467cbf184b6b
2026_12_15_applicant_hcl_staff_details 282caf6140d1f70ca33f4ee40aff0506a4b639698e9446cad3e6dc5946ab0eeb
2026_12_15_raise_query 11ab84c35d17b14b821df77c54df72426b2ef3c382d9a556495065ef571593d8
2026_12_15_widen_received_years cf320852d90b7a2a2594a3661f658a80a3ee39523f6476b8955abd4ea423a379
2026_12_22_sso_settings 35149589e7ac75509654aa3cc9025e76cb0c7af96a883eb82cc5ffa9c52f6226"
# The settings this release's code reads. Names only; a value is never printed.
REQUIRED_SETTINGS="APP_ENV DB_HOST DB_USERNAME DB_PASSWORD DB_DATABASE SSO_ENABLED MYSCHOLAR_SMS_USER MYSCHOLAR_SMS_PASSWORD MYSCHOLAR_SMS_API_KEY MYSCHOLAR_DOCUMENT_ACCOUNT_ID MYSCHOLAR_DOCUMENT_API_KEY MYSCHOLAR_DEFAULT_PASSWORD MYSCHOLAR_APPLICANT_PASSWORD_PREFIX"
RETAINED_ON_RESTORE="application/models/loginmodel.php"
REHEARSAL="${MS_REHEARSAL:-}"   # set only by the CI rehearsal; the SSM document never sets it

fetch_url() { curl -fsS --retry 3 --retry-delay 3 --retry-connrefused "$@"; }
fail() { echo "$*" >&2; exit 1; }

# ---------- database ----------
DBH= DBP_= DBU= DBW= DBN=
db_settings() {
  [ -z "$DBN" ] || return 0
  if [ -n "$REHEARSAL" ]; then
    DBH="$MS_DB_HOST"; DBP_="${MS_DB_PORT:-3306}"; DBU="$MS_DB_USER"; DBW="$MS_DB_PASSWORD"; DBN="$MS_DB_NAME"; return 0
  fi
  local out
  out="$(php -r 'define("BASEPATH", "x"); include "application/config/database.php"; $c = $db["default"];
    foreach (["H" => "hostname", "U" => "username", "W" => "password", "N" => "database"] as $k => $v)
      echo $k, " ", base64_encode((string)$c[$v]), "\n"; echo "--ok--\n";')" || fail "database settings could not be read"
  [ "${out##*$'\n'}" = "--ok--" ] || fail "database settings could not be read"
  local name value
  while read -r name value; do
    case "$name" in
      H) DBH="$(printf '%s' "$value" | base64 -d)" ;; U) DBU="$(printf '%s' "$value" | base64 -d)" ;;
      W) DBW="$(printf '%s' "$value" | base64 -d)" ;; N) DBN="$(printf '%s' "$value" | base64 -d)" ;;
    esac
  done <<< "$out"
  DBP_=3306
  [ -n "$DBN" ] && [ -n "$DBU" ] || fail "database settings are incomplete"
}
sql() {  # run SQL on the application database; -N: no header
  db_settings
  MYSQL_PWD="$DBW" mysql -N --batch -h "${DBH:-localhost}" -P "$DBP_" -u "$DBU" "$DBN" "$@"
}
scalar() { sql -e "$1" | head -n 1; }
col_type() {  # <table> <column>: the column type, or nothing
  scalar "SELECT COLUMN_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '$1' AND COLUMN_NAME = '$2'"
}
has_table() { [ "$(scalar "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '$1'")" = 1 ]; }
# The state a migration leaves, by name: "post" when all its targets exist, "pre" when none do.
# "pre" for the widening means the column is still the old size. Anything else is a half-done state.
state_of() {
  local n=0 total=0 t c
  case "$1" in
    2026_11_25_applicant_consent) set -- col Applicant ConsentGivenBy ;;
    2026_12_01_sso_used_tokens) set -- table sso_used_tokens ;;
    2026_12_15_applicant_consent_record) set -- table ApplicantConsent ;;
    2026_12_15_applicant_fees_paid) set -- col Applicant FeesPaidCurrentYear ;;
    2026_12_15_applicant_hcl_staff_details) set -- col Applicant StaffId col Applicant StaffAddress col Applicant StaffState col Applicant StaffCampus ;;
    2026_12_15_raise_query) set -- table RaiseQuery ;;
    2026_12_22_sso_settings) set -- table sso_settings ;;
    2026_12_15_widen_received_years)
      t="$(col_type Applicant IfYesReceivedHCLMyScholar)"
      case "$t" in "varchar(120)") echo post ;; "varchar(50)") echo pre ;; *) echo odd ;; esac; return 0 ;;
    *) echo odd; return 0 ;;
  esac
  while [ "$#" -gt 0 ]; do
    total=$((total + 1))
    if [ "$1" = table ]; then has_table "$2" && n=$((n + 1)); shift 2
    else c="$(col_type "$2" "$3")"; [ -z "$c" ] || n=$((n + 1)); shift 3; fi
  done
  if [ "$n" = "$total" ]; then echo post; elif [ "$n" = 0 ]; then echo pre; else echo odd; fi
}
ledger_has() { [ -f "$LEDGER" ] && grep -q "^$1 " "$LEDGER"; }
migration_hash() { awk -v n="$1" '$1 == n { print $2 }' <<< "$MIGRATIONS"; }

# ---------- the archive ----------
PYTHON() { python3 -I - "$@"; }
verify_and_stage() {  # <sha> <bundle> <stage dir>: the manifest, every file digest and every path are checked
  PYTHON "$1" "$2" "$3" <<'PY'
import gzip, hashlib, io, json, os, re, shutil, sys, tarfile
sha, bundle, stage = sys.argv[1:4]
PROTECTED = ("application/config/", "application/logs/", "application/cache/", "assets/uploads/", "mediaupload/", "html/", ".env")
ROOTS = ("application/", "api/", "assets/", "system/")
FILES = {"index.php", "download.php", "download_rules.php", "downloadaws.php", "CronTab.php", "license.txt", "NGO-Declaration-Form-1.docx"}
PATH = re.compile(r"[\w.@()+,= -]+(/[\w.@()+,= -]+)*")
def bad(msg): sys.exit("artifact refused: " + msg)
def protected(p): return any(p == q or p.startswith(q if q.endswith("/") else q + "/") for q in PROTECTED)
def safe(p):
    if not PATH.fullmatch(p) or any(part in ("", ".", "..") for part in p.split("/")): bad("unsafe path")
members = {}
with tarfile.open(bundle, "r:gz") as tar:
    count = 0
    for m in tar:
        count += 1
        if count > 20000 or m.size > 200 * 1024 * 1024: bad("too many or too large entries")
        if not m.isfile(): bad("only plain files are allowed")
        if m.name.startswith(".release/"): safe(m.name[len(".release/"):])
        else: safe(m.name)
        if m.name in members: bad("duplicate entry")
        members[m.name] = tar.extractfile(m).read()
if ".release/manifest.json" not in members: bad("no manifest")
manifest = json.loads(members[".release/manifest.json"])
if manifest.get("format") != "myscholar-release v1" or manifest.get("sha") != sha: bad("manifest does not name this commit")
files = manifest["files"]
expected = set(files) | {".release/manifest.json"} | {".release/migrations/%s.sql" % n for n in manifest["migrations"]}
if set(members) != expected: bad("archive contents differ from the manifest")
total = 0
for path, info in files.items():
    if protected(path) or not (path in FILES or path.startswith(ROOTS)): bad("path outside the release area: " + path)
    if hashlib.sha256(members[path]).hexdigest() != info["sha256"] or info["mode"] not in ("0644", "0755"): bad("digest mismatch: " + path)
    total += len(members[path])
for name, digest in manifest["migrations"].items():
    if hashlib.sha256(members[".release/migrations/%s.sql" % name]).hexdigest() != digest: bad("migration digest mismatch")
shutil.rmtree(stage, ignore_errors=True)
os.makedirs(stage, mode=0o700)
for name, data in members.items():
    target = os.path.join(stage, name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as out: out.write(data)
print("staged %d files, %d bytes" % (len(files), total))
PY
}
overlay() {  # <stage dir> <rollback dir> <previous sha>: save what changes, then write the new files
  PYTHON "$1" "$2" "$3" "$APP_DIR" <<'PY'
import hashlib, json, os, shutil, sys
stage, rb, previous, app = sys.argv[1:5]
manifest = json.load(open(os.path.join(stage, ".release/manifest.json")))
os.makedirs(os.path.join(rb, "files"), exist_ok=True)
def digest(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    return h.hexdigest()
def beneath_link(path):
    cur = app
    for part in path.split("/")[:-1]:
        cur = os.path.join(cur, part)
        if os.path.islink(cur): return True
    return os.path.islink(os.path.join(app, path))
changes, state = [], {"previous": previous, "phase": "saving", "paths": {}}
for path, info in sorted(manifest["files"].items()):
    live = os.path.join(app, path)
    if beneath_link(path): sys.exit("release changes a path the host keeps behind a link: " + path)
    if os.path.isdir(live): sys.exit("a directory stands where a file is released: " + path)
    if os.path.exists(live):
        if digest(live) == info["sha256"]: continue
        saved = os.path.join(rb, "files", path)
        os.makedirs(os.path.dirname(saved), exist_ok=True)
        shutil.copy2(live, saved)
        state["paths"][path] = "replaced"
    else:
        state["paths"][path] = "added"
    changes.append(path)
json.dump(state, open(os.path.join(rb, "state.json.tmp"), "w")); os.replace(os.path.join(rb, "state.json.tmp"), os.path.join(rb, "state.json"))
state["phase"] = "writing"
json.dump(state, open(os.path.join(rb, "state.json.tmp"), "w")); os.replace(os.path.join(rb, "state.json.tmp"), os.path.join(rb, "state.json"))
for path in changes:
    live = os.path.join(app, path)
    parent = os.path.dirname(live)
    if not os.path.isdir(parent):
        os.makedirs(parent, mode=0o2775)
    tmp = live + ".release-new"
    shutil.copyfile(os.path.join(stage, path), tmp)
    os.chmod(tmp, int(manifest["files"][path]["mode"], 8) | 0o664)
    os.replace(tmp, live)
state["phase"] = "done"
json.dump(state, open(os.path.join(rb, "state.json.tmp"), "w")); os.replace(os.path.join(rb, "state.json.tmp"), os.path.join(rb, "state.json"))
print("replaced %d, added %d" % (sum(v == "replaced" for v in state["paths"].values()), sum(v == "added" for v in state["paths"].values())))
PY
}
put_back() {  # <rollback dir>: undo an overlay, keeping the files named RETAINED_ON_RESTORE
  PYTHON "$1" "$APP_DIR" "$RETAINED_ON_RESTORE" <<'PY'
import json, os, shutil, sys
rb, app, retained = sys.argv[1], sys.argv[2], sys.argv[3].split()
state = json.load(open(os.path.join(rb, "state.json")))
restored = removed = kept = 0
for path, kind in sorted(state["paths"].items()):
    live = os.path.join(app, path)
    if path in retained:
        kept += 1; continue
    if kind == "replaced":
        saved = os.path.join(rb, "files", path)
        if os.path.exists(saved):
            tmp = live + ".release-old"; shutil.copy2(saved, tmp); os.replace(tmp, live); restored += 1
    elif os.path.exists(live):
        os.remove(live); removed += 1
    tmp = live + ".release-new"
    if os.path.exists(tmp): os.remove(tmp)
print("restored %d, removed %d, kept %d" % (restored, removed, kept))
PY
}

# ---------- settings ----------
setting_names_ok() {  # the .env exists, is private, and has every required name set; values stay unseen
  local f="$APP_DIR/.env" mode name missing=""
  [ -f "$f" ] && [ ! -L "$f" ] || fail "settings file .env is missing"
  mode="$(stat -c %a "$f")"
  [ "$(( 8#$mode & 8#007 ))" = 0 ] || fail "settings file .env is readable by everyone (mode $mode)"
  for name in $REQUIRED_SETTINGS; do
    grep -qE "^[[:space:]]*$name[[:space:]]*=[[:space:]]*[^[:space:]\"'#]" "$f" || missing="$missing $name"
  done
  [ -z "$missing" ] || fail "settings missing or empty:$missing"
  grep -qE '^[[:space:]]*APP_ENV[[:space:]]*=[[:space:]]*"?production"?[[:space:]]*$' "$f" || fail "APP_ENV is not production"
}
log_state() { for f in "$LOG_DIR"/*.log "$LOG_DIR"/log-*.php; do [ -f "$f" ] && printf '%s %s\n' "$f" "$(wc -c < "$f" | tr -d ' ')"; done; return 0; }

case "$cmd" in
  live)
    [ -f "$LIVE" ] || fail "no recorded live commit: the one-time preparation has not been run"
    sha="$(head -n 1 "$LIVE")"; [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || fail "recorded live commit is not valid"
    echo "$sha" ;;
  preflight)
    [ -d "$WORK_DIR" ] && [ -w "$WORK_DIR" ] || fail "work directory is not writable by this user"
    [ -f "$LIVE" ] || fail "no recorded live commit: the one-time preparation has not been run"
    [ -d "$APP_DIR/application" ] && [ -w "$APP_DIR" ] && [ -w "$APP_DIR/application" ] || fail "document root is not writable by this user"
    [ ! -e "$APP_DIR/.git" ] || fail "document root unexpectedly holds a Git checkout"
    free_kb="$(df -Pk "$WORK_DIR" | awk 'NR==2 {print $4}')"; [ "$free_kb" -gt 1048576 ] || fail "less than 1 GiB free in the work directory"
    free_app="$(df -Pk "$APP_DIR" | awk 'NR==2 {print $4}')"; [ "$free_app" -gt 524288 ] || fail "less than 512 MiB free under the document root"
    [ -f "$APP_DIR/application/config/database.php" ] || [ -n "$REHEARSAL" ] || fail "production database settings file is missing"
    [ "$(scalar 'SELECT 1')" = 1 ] || fail "database unreachable"
    [ -n "$REHEARSAL" ] || [ "$(scalar 'SELECT VERSION()' | cut -c1-6)" = "5.7.42" ] || fail "database is not MySQL 5.7.42"
    # What the host's ledger says must match the schema: no half-done or hand-made change.
    while read -r name digest; do
      [ -n "$name" ] || continue
      state="$(state_of "$name")"
      if ledger_has "$name"; then
        [ "$state" = post ] || fail "migration $name is recorded but the schema does not show it"
        [ "$(awk -v n="$name" '$1 == n { print $2 }' "$LEDGER")" = "$digest" ] || fail "migration $name was recorded with other bytes"
      else
        [ "$state" = pre ] || fail "migration $name is not recorded and the schema is not in its before state ($state)"
      fi
    done <<< "$MIGRATIONS"
    if [ -z "$REHEARSAL" ]; then
      setting_names_ok
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${HEALTH_URL%/}/.env" || true)"
      case "$code" in 403|404) ;; *) fail "the settings file is served over the web (HTTP $code)" ;; esac
    fi ;;
  fetch)  # <sha> <url> <sha256 of the archive>
    mkdir -p "$WORK_DIR"
    bundle="$WORK_DIR/$3.bundle"
    fetch_url --max-time 600 -o "$bundle" "$2"
    [ "$(sha256sum "$bundle" | cut -d' ' -f1)" = "$3" ] || { rm -f "$bundle"; fail "artifact digest mismatch"; }
    verify_and_stage "$1" "$bundle" "$WORK_DIR/stage/$1" ;;
  applied) [ -f "$LEDGER" ] && awk '{print $1}' "$LEDGER" || true ;;
  backup)  # <upload url>: dump, check, copy off the host, keep nothing here
    mkdir -p "$WORK_DIR"
    out="$(mktemp "$WORK_DIR/db.XXXXXX")"
    trap 'rm -f "$out"' EXIT
    db_settings
    bytes="$(scalar 'SELECT COALESCE(SUM(data_length + index_length), 0) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()')"
    [[ "$bytes" =~ ^[0-9]{1,15}$ ]] || fail "database size could not be read"
    free_kb="$(df -Pk "$WORK_DIR" | awk 'NR==2 {print $4}')"
    [ "$((free_kb * 1024))" -gt "$((bytes / 2 + 104857600))" ] || fail "not enough free disk for a backup"
    tables="$(sql -e "SHOW FULL TABLES WHERE Table_type = 'BASE TABLE'" | cut -f1)"
    stats=""; mysqldump --help 2>/dev/null | grep -q -- '--column-statistics' && stats="--column-statistics=0"
    MYSQL_PWD="$DBW" mysqldump $stats --host="${DBH:-localhost}" --port="$DBP_" --user="$DBU" \
      --single-transaction --quick --routines --triggers --no-tablespaces --default-character-set=utf8mb4 "$DBN" | gzip -c > "$out"
    gzip -t "$out"
    gzip -dc "$out" | tail -n 1 | grep -q 'Dump completed' || fail "backup is incomplete"
    dumped="$(gzip -dc "$out" | sed -n 's/^CREATE TABLE `\([^`]*\)`.*/\1/p')"
    while IFS= read -r table; do
      [ -z "$table" ] || grep -qxF "$table" <<< "$dumped" || fail "backup is missing table $table"
    done <<< "$tables"
    fetch_url --max-time 900 -o /dev/null -T "$out" "$1"
    echo "$(sha256sum "$out" | cut -d' ' -f1) $(wc -c < "$out" | tr -d ' ')" ;;
  install)  # <sha> <attempt> <allowed|-> [migrations]: safe to send twice
    sha="$1"; attempt="$2"; shift 3
    mkdir -p "$WORK_DIR/attempted" "$WORK_DIR/rollback"
    exec 9> "$WORK_DIR/$DEPLOY_ENV.lock"
    flock -w 900 9 || fail "another install is still running"
    [ -d "$WORK_DIR/stage/$sha" ] || fail "the approved artifact is not staged"
    rb="$WORK_DIR/rollback/$attempt"
    if [ -e "$WORK_DIR/attempted/$DEPLOY_ENV.$attempt" ]; then fail "this attempt already ran"; fi
    log_state > "$WORK_DIR/$DEPLOY_ENV.logstate"
    : > "$WORK_DIR/attempted/$DEPLOY_ENV.$attempt"
    # Migrations, in order, each once. A name that is not one of the eight stops everything.
    for name in "$@"; do
      want="$(migration_hash "$name")"; [ -n "$want" ] || fail "unknown migration $name"
      file="$WORK_DIR/stage/$sha/.release/migrations/$name.sql"
      [ -f "$file" ] && [ "$(sha256sum "$file" | cut -d' ' -f1)" = "$want" ] || fail "migration $name does not match its review"
    done
    for name in "$@"; do
      if ledger_has "$name"; then continue; fi
      [ "$(state_of "$name")" = pre ] || fail "migration $name: schema is not in its before state"
      db_settings
      MYSQL_PWD="$DBW" mysql --batch -h "${DBH:-localhost}" -P "$DBP_" -u "$DBU" --default-character-set=utf8mb4 "$DBN" < "$WORK_DIR/stage/$sha/.release/migrations/$name.sql"
      [ "$(state_of "$name")" = post ] || fail "migration $name ran but the schema does not show it"
      printf '%s %s %s\n' "$name" "$(migration_hash "$name")" "$(date -u +%FT%TZ)" >> "$LEDGER"
    done
    previous="$(head -n 1 "$LIVE")"
    if [ "$previous" != "$sha" ]; then  # a commit that already runs is not laid down again
      overlay "$WORK_DIR/stage/$sha" "$rb" "$previous"
      printf '%s\n' "$sha" > "$LIVE.tmp" && mv "$LIVE.tmp" "$LIVE"
    fi ;;
  healthy)
    body="$(fetch_url --max-time 20 "$HEALTH_URL")"
    [ -n "$body" ] || fail "empty home page"
    if printf '%s' "$body" | grep -qE 'Fatal error|A PHP Error was encountered|A Database Error Occurred|Parse error'; then
      fail "error text on home page"
    fi
    [ "$(scalar 'SELECT 1')" = 1 ] || fail "database unreachable"
    if [ -z "$REHEARSAL" ]; then
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${HEALTH_URL%/}/.env" || true)"
      case "$code" in 403|404) ;; *) fail "the settings file is served over the web (HTTP $code)" ;; esac
    fi
    if [ -f "$WORK_DIR/$DEPLOY_ENV.logstate" ]; then
      while read -r file size; do
        [ -f "$file" ] || continue
        if tail -c "+$((size + 1))" "$file" | grep -qE 'PHP (Fatal|Parse) error'; then
          fail "new fatal errors in $file"
        fi
      done < "$WORK_DIR/$DEPLOY_ENV.logstate"
    fi ;;
  restore)  # <sha>: the commit that ran before; code only, the schema stays
    sha="$1"
    exec 9> "$WORK_DIR/$DEPLOY_ENV.lock"
    flock -w 900 9 || fail "another install is still running"
    current="$(head -n 1 "$LIVE")"
    # The newest saved attempt that ran from the commit being restored. An install that stopped
    # part way has saved what it had changed so far, so it is found the same way.
    for attempt in $(ls -1t "$WORK_DIR/rollback" 2>/dev/null || true); do
      rb="$WORK_DIR/rollback/$attempt"
      [ -f "$rb/state.json" ] || continue
      prev="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["previous"])' "$rb/state.json")"
      [ "$prev" = "$sha" ] || continue
      put_back "$rb"
      mv "$rb/state.json" "$rb/state.restored.json"
      break
    done
    [ "$current" = "$sha" ] || { printf '%s\n' "$sha" > "$LIVE.tmp" && mv "$LIVE.tmp" "$LIVE"; }
    mkdir -p "$WORK_DIR"
    log_state > "$WORK_DIR/$DEPLOY_ENV.logstate" ;;
  *) echo "unknown command" >&2; exit 2 ;;
esac
