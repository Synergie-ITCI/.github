"""LoginSSO adapter, repository side: what a change means, and how the release is built.

The server side is loginsso.sh. There is no staging server: the image is built
once in CI, its database change is rehearsed there from those same bytes (see
loginsso_rehearsal.py), and production loads them. The host never builds.
"""

import gzip
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

MIGRATIONS = "database/migrations/"
VERSION = re.compile(r"[0-9]{4}_[0-9]{2}_[0-9]{2}_[0-9]{6}_[a-z0-9_]+")
# Schema that exists in production without a migrations row. Recorded, never run.
# Pinned: the file as the first live release has it, and as reviewed for release.
# loginsso.sh holds the same names and reviewed digests.
RECORD_ONLY = {
    "2026_06_11_000001_add_blocked_at_to_users_table": (
        "bf231912abb9ce95368bafab5205f41fe15135d7a90255bd05fb02c25dca9f3d",
        "43dfd682d3e57148bb9e9806b888f6056beea541f3a40666858690c9d010b975",
    ),
    "2026_06_17_000001_create_project_user_table": (
        "fe59a563fe943ed291cb15b3191b2373c23849449dca9e4ce905fe07631a63e6",
        "a24245fa4d51c6f26c54dad17daa9c848a9aa670de79d659b8da08359ea455ce",
    ),
    "2026_06_17_000002_create_project_assignment_audits_table": (
        "15cfc0ec06b375764a1230123e0b8731d750a23d56887d0120cc224c9c0f4494",
        "fc64cc8ec946be63273863d2bd55401587838fbff4d163458807110ad295d837",
    ),
}
RISK = "Laravel migration: not classified automatically; treat as possibly irreversible"
# The reviewed compose file. Production runs it, and staging may replace it with a
# host-owned one, so a change to it needs a central review.
COMPOSE_SHA256 = "06c7edcba1574adfcea16df1b226b9a51e93101f10644869f7d9165b999de302"
PINNED = re.compile(r"\S+@sha256:[0-9a-f]{64}")
PLATFORM = "linux/amd64"
# The production schema, committed in the private application repository: structure
# and the rows of `migrations` only. Nothing is released without it.
SNAPSHOT = "database/release/schema-snapshot.sql"
SNAPSHOT_FORMAT = "-- loginsso-schema-snapshot v1"
SNAPSHOT_HEADER = {
    "fingerprint": r"[0-9a-f]{64}",
    "exported_at": r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z",
    "server_version": r"5\.7\.42([-+].*)?",
    "database_charset": r"[a-z0-9]+",
    "database_collation": r"[a-z0-9_]+",
    "sql_mode": r"[A-Z0-9_,]*",
    "explicit_defaults_for_timestamp": r"[01]",
}
# The rehearsal's synthetic rows, old-code write and application probe name the schema,
# so they live in the private application repository. Pinned here: they decide what a
# rehearsal proves, so changing one needs a central review.
REHEARSAL = "database/release/rehearsal/"
REHEARSAL_FILES = {
    "seed.sql": "83f22e189fd13c874e4163f5c360d6dbeefc3412986a2ab73ec3206413c444cb",
    "old-write.sql": "cf5731d0774b2e834d206ddacc89325efdb2abad09d03f0cdea53c41ed73dabe",
    "probe.php": "4901cde2847bfcbb49f368ba3df024a69454bfccd2d61d8f458d8c6c07656984",
}
ROWS = re.compile(r"\s*(INSERT|REPLACE|UPDATE|DELETE|LOAD)\b", re.IGNORECASE)
MIGRATION_ROWS = re.compile(r"INSERT INTO `migrations` (\([^)]*\) )?VALUES ")


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def _digest(repo, ref, path):
    return hashlib.sha256(_git(repo, "show", f"{ref}:{path}")).hexdigest()


def data_changes(repo, old, new):
    """Return (added, edited) migrations from old to new, each with digest and disclosed risk."""
    added, edited = [], []
    lines = _git(repo, "diff", "--name-status", "--no-renames", old, new, "--", MIGRATIONS)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not path.endswith(".php"):
            continue
        name = path[len(MIGRATIONS):-4]
        pinned = RECORD_ONLY.get(name)
        if status == "A":
            digest = _digest(repo, new, path)
            runnable = digest == pinned[1] if pinned else bool(VERSION.fullmatch(name))
        elif (status == "M" and pinned
              and (_digest(repo, old, path), _digest(repo, new, path)) == pinned):
            digest, runnable = pinned[1], True  # the reviewed skip-if-present edit
        else:
            edited.append(name)
            continue
        added.append({"name": name, "sha256": digest, "risk": [] if pinned and runnable else [RISK],
                      "runnable": runnable})
    return added, edited


def dependencies_changed(repo, old, new):
    """Installed packages are inside the built image, so they are part of the tested artifact."""
    return False


def unpinned_images(dockerfile):
    """Base images not fixed by digest; earlier build stages are not images."""
    stages, unpinned = set(), []
    for line in dockerfile.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].upper() == "FROM":
            images = [w for w in words[1:] if not w.startswith("--")]
            sources = images[:1]
            if len(images) == 3 and images[1].upper() == "AS":
                stages.add(images[2])
        else:
            sources = [w.split("=", 1)[1] for w in words[1:] if w.startswith("--from=")]
        unpinned += [s for s in sources if s not in stages and not s.isdigit() and not PINNED.fullmatch(s)]
    return unpinned


def _is_settings_file(path):
    name = path.rsplit("/", 1)[-1]
    return (name == ".env" or name.startswith(".env.")) and name != ".env.example"


def _docker(*args):
    """Build output belongs in the run log; only a requested answer is returned."""
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


TOKEN = re.compile(r"""(?P<string>'(?:\\.|''|[^'\\])*'|"(?:\\.|""|[^"\\])*")
                       |(?P<name>`(?:``|[^`])*`)
                       |(?P<line>\#[^\n]*|--(?=\s|$)[^\n]*)
                       |(?P<run>/\*!\d*|\*/)
                       |(?P<block>/\*.*?\*/)""", re.S | re.X)


def statements(text):
    """Split a dump the way the client does: (statement, its string literals) pairs.

    Literals become '?'. Contents of /*! */ are code. A comment outside a statement
    is returned as a statement of its own, so that it cannot carry anything unseen.
    """
    found, buffer, literals, delimiter, position = [], [], [], ";", 0

    def finish():
        statement = " ".join("".join(buffer).split())
        if statement:
            found.append((statement, list(literals)))
        buffer.clear()
        literals.clear()

    while position < len(text):
        empty = not "".join(buffer).strip()
        if empty and (position == 0 or text[position - 1] == "\n"):
            command = re.compile(r"DELIMITER[ \t]+(\S+)[^\n]*").match(text, position)
            if command:
                delimiter, position = command.group(1), command.end()
                continue
        if text.startswith(delimiter, position):
            finish()
            position += len(delimiter)
            continue
        token = TOKEN.match(text, position)
        if not token:
            if text[position] in "'\"`" or text.startswith("/*", position):
                raise RuntimeError("the schema snapshot has an unterminated string or comment")
            buffer.append(text[position])
            position += 1
            continue
        if token.group("string") is not None:
            literals.append(token.group("string")[1:-1])
            buffer.append("?")
        elif token.group("name") is not None:
            buffer.append(token.group("name"))
        elif token.group("run") is not None:
            buffer.append(" ")
        elif empty:
            found.append(("COMMENT", []))
        else:
            buffer.append(" ")
        position = token.end()
    finish()
    return found


ROW = r"\( ?(?:\?|NULL|-?\d+)(?: ?, ?(?:\?|NULL|-?\d+))* ?\)"
STRUCTURE = re.compile(
    r"(?:CREATE TABLE (?!.*\bSELECT\b)"
    r"|CREATE(?: ALGORITHM ?= ?\w+)?(?: SQL SECURITY (?:DEFINER|INVOKER))? (?:VIEW|TRIGGER|PROCEDURE|FUNCTION)\b"
    r"|DROP (?:TABLE|VIEW|TRIGGER|PROCEDURE|FUNCTION)\b"
    r"|ALTER TABLE `\w+` (?:DISABLE|ENABLE) KEYS$"
    r"|(?:UN)?LOCK TABLES\b"
    r"|SET ).*", re.IGNORECASE)
MIGRATION_INSERT = re.compile(
    r"INSERT INTO `migrations`(?: \([`\w, ]*\))? VALUES " + ROW + r"(?: ?, ?" + ROW + r")*")


def require_structure(body):
    """Every statement is structure, a session setting, or the rows of `migrations`."""
    for statement, literals in statements(body):
        if MIGRATION_INSERT.fullmatch(statement):
            continue
        setting = statement[:4].upper() == "SET "
        if (not STRUCTURE.fullmatch(statement)
                or (setting and not all(re.fullmatch(r"[\w,+:.-]*", value) for value in literals))):
            raise RuntimeError("the schema snapshot holds data besides migration rows or a statement "
                               "that is not structure: " + statement.split(" ")[0][:20])


def parse_snapshot(text):
    """Return the header of a schema snapshot; refuse anything but structure and migration rows."""
    lines = text.splitlines()
    if not lines or lines[0] != SNAPSHOT_FORMAT:
        raise RuntimeError("the schema snapshot is not in the expected format")
    header, start = {}, 1
    for line in lines[1:]:
        found = re.fullmatch(r"-- ([a-z_]+): ?(.*)", line)
        if not found or found[1] not in SNAPSHOT_HEADER:
            break
        header[found[1]] = found[2]
        start += 1
    for key, pattern in SNAPSHOT_HEADER.items():
        if not re.fullmatch(pattern, header.get(key, "\n")):
            raise RuntimeError(f"the schema snapshot header is missing or unsupported: {key}")
    for number, line in enumerate(lines, 1):
        if ROWS.match(line) and not MIGRATION_ROWS.match(line):
            raise RuntimeError(f"the schema snapshot holds data besides migration rows (line {number})")
        if "DEFINER=" in line or re.match(r"\s*(CREATE DATABASE|USE )", line, re.IGNORECASE):
            raise RuntimeError(f"the schema snapshot was not sanitised (line {number})")
    require_structure("\n".join(lines[start:]) + "\n")
    return header


def read_snapshot(repo, sha):
    """The snapshot as committed at sha: (bytes, header). Fails closed while it is absent."""
    if not _git(repo, "ls-tree", "--name-only", sha, "--", SNAPSHOT).strip():
        raise RuntimeError(f"the production schema snapshot is absent ({SNAPSHOT}); nothing is released without it")
    raw = _git(repo, "show", f"{sha}:{SNAPSHOT}")
    return raw, parse_snapshot(raw.decode())


def read_rehearsal_files(repo, sha):
    """The rehearsal's inputs as committed at sha; fails closed if absent or not as reviewed."""
    files = {}
    for name, pin in REHEARSAL_FILES.items():
        path = REHEARSAL + name
        if not _git(repo, "ls-tree", "--name-only", sha, "--", path).strip():
            raise RuntimeError(f"the rehearsal input is absent ({path}); nothing is released without it")
        raw = _git(repo, "show", f"{sha}:{path}")
        if hashlib.sha256(raw).hexdigest() != pin:
            raise RuntimeError(f"{path} differs from the reviewed file; it needs a central review")
        files[name] = raw.decode()
    return files


def build_image(repo, sha, directory):
    """Build the image from exactly the committed files of sha; return its local name."""
    directory = Path(directory)
    loose = unpinned_images(_git(repo, "show", f"{sha}:Dockerfile").decode())
    if loose:
        raise RuntimeError("base images must be pinned by digest: " + ", ".join(loose))
    context = directory / f"context-{sha}"  # only committed files, never the runner's working copy
    context.mkdir()
    source = directory / f"source-{sha}.tar"
    _git(repo, "archive", "--format=tar", "-o", str(source.resolve()), sha)
    subprocess.run(["tar", "-xf", str(source), "-C", str(context)], check=True)
    shutil.rmtree(context / Path(SNAPSHOT).parent, ignore_errors=True)  # not needed at runtime
    image = f"loginsso-release:{sha}"
    print(_docker("build", "--platform", PLATFORM, "--pull", "--label", f"org.synergie.commit={sha}",
                  "-t", image, str(context)))
    found = _docker("run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c",
                    "find /var/www/html -path /var/www/html/vendor -prune -o "
                    "\\( -name .env -o -name '.env.*' \\) ! -name .env.example -print").split()
    if found:
        raise RuntimeError("the image contains settings files: " + ", ".join(found))
    return image


def build_artifact(repo, sha, directory):
    """One archive: the image built from exactly this commit, its compose file and migration list."""
    directory = Path(directory)
    tracked = _git(repo, "ls-tree", "-r", "--name-only", sha).decode().splitlines()
    secrets = [path for path in tracked if _is_settings_file(path)]
    if secrets:
        raise RuntimeError("the commit tracks settings files: " + ", ".join(secrets))
    compose = _git(repo, "show", f"{sha}:docker-compose.yml")
    if hashlib.sha256(compose).hexdigest() != COMPOSE_SHA256:
        raise RuntimeError("docker-compose.yml differs from the reviewed file; it needs a central review")
    snapshot, header = read_snapshot(repo, sha)
    image = build_image(repo, sha, directory)

    saved, packed = directory / "image.tar", directory / "image.tar.gz"
    _docker("save", "-o", str(saved), image)
    with open(saved, "rb") as plain, gzip.open(packed, "wb", compresslevel=6) as out:
        shutil.copyfileobj(plain, out, 1 << 20)
    saved.unlink()
    manifest = {"application": "loginsso", "sha": sha, "platform": PLATFORM,
                "schema_fingerprint": header["fingerprint"],
                "snapshot_sha256": hashlib.sha256(snapshot).hexdigest(), "migrations": [
        {"name": path[len(MIGRATIONS):-4], "sha256": _digest(repo, sha, path)}
        for path in tracked if path.startswith(MIGRATIONS) and path.endswith(".php")]}
    (directory / "release.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    (directory / "docker-compose.yml").write_bytes(compose)
    (directory / "schema-fingerprint").write_text(header["fingerprint"] + "\n")

    bundle = directory / "release.tar"
    with tarfile.open(bundle, "w") as archive:
        for name in ("release.json", "docker-compose.yml", "schema-fingerprint", "image.tar.gz"):
            archive.add(directory / name, arcname=name)
    digest = hashlib.sha256()
    with open(bundle, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return bundle, digest.hexdigest()


def rehearse(repo, sha, base, bootstrap, artifact, digest, migrations, directory):
    """Rehearse the database change in CI from the built bytes; see loginsso_rehearsal.py."""
    import loginsso_rehearsal
    return loginsso_rehearsal.from_repository(repo, sha, base, bootstrap, artifact, digest, migrations, directory)
