"""MyScholar adapter, repository side: what a change means, and how the release is built.

The server side is myscholar.sh. MyScholar's production document root is not a
Git checkout and has no staging server, so the release is one file archive built
from the commit, its database change is rehearsed in CI from those same bytes
(see myscholar_rehearsal.py), and production unpacks exactly those bytes.

Only the eight reviewed MyScholar SQL files can run. The file copied from
Shiksha is named here so it can never be mistaken for a MyScholar migration.
"""

import gzip
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

MIGRATIONS = "database/migrations/"
# Reviewed 17 December 2026 (database/MIGRATION_SAFETY.md at 5dbd014); sso_settings added 22 December 2026
# (additive: one new table and a disabled, secretless row). Run in this order, once each.
PINNED = {
    "2026_11_25_applicant_consent": "f89b42e63dd1707d08b5cb77513b54f3c72c0756965d2f926a74cd0ba8e32bdd",
    "2026_12_01_sso_used_tokens": "07f5823098aa0cd2f0853ba1f6272625f01a07fb1466b061e81ac04da6e28837",
    "2026_12_15_applicant_consent_record": "e7c569e43bf7fa4d5c38f3ef9c10b9480381f0a1cf43e254fac69eadb32f191d",
    "2026_12_15_applicant_fees_paid": "af94ddd2b3e4b788c4709b14d9647667d4ea7ba106240a795c47467cbf184b6b",
    "2026_12_15_applicant_hcl_staff_details": "282caf6140d1f70ca33f4ee40aff0506a4b639698e9446cad3e6dc5946ab0eeb",
    "2026_12_15_raise_query": "11ab84c35d17b14b821df77c54df72426b2ef3c382d9a556495065ef571593d8",
    "2026_12_15_widen_received_years": "cf320852d90b7a2a2594a3661f658a80a3ee39523f6476b8955abd4ea423a379",    "2026_12_22_sso_settings": "35149589e7ac75509654aa3cc9025e76cb0c7af96a883eb82cc5ffa9c52f6226",
}
# Copied from Shiksha: fails on MyScholar's schema. Never released, never run.
EXCLUDED = {"2026_10_27_application_form_2026_27": "916613b2580618906d7684497eefec6873cec0a15ebfc680b86e1262b15b9a8d"}
RISK = []  # every pinned migration only adds nullable columns or tables, or widens a column
SAFE_PATH = re.compile(r"[\w.@()+,= -]+(/[\w.@()+,= -]+)*")  # myscholar.sh accepts the same
NAME = re.compile(r"[0-9]{4}_[0-9]{2}_[0-9]{2}_[a-z0-9_]+")

# What the archive carries: the tracked application files that production serves.
DEPLOY_ROOTS = ("application/", "api/", "assets/", "system/")
DEPLOY_FILES = ("index.php", "download.php", "download_rules.php", "downloadaws.php", "CronTab.php",
                "license.txt", "NGO-Declaration-Form-1.docx")
# Production owns these; a release never writes to, or removes anything from, them.
PROTECTED = ("application/config/", "application/logs/", "application/cache/", "assets/uploads/",
             "mediaupload/", "html/", ".env")
PLACEHOLDER = "index.html"  # the repository keeps one in each protected folder; it is never shipped
# Kept on a code rollback: it accepts both MD5 and password_hash() values, the previous one only MD5.
RETAINED_ON_RESTORE = ("application/models/loginmodel.php",)
MANIFEST = ".release/manifest.json"
FORMAT = "myscholar-release v1"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def protected(path):
    return any(path == p or path.startswith(p if p.endswith("/") else p + "/") for p in PROTECTED)


def _deployable(path):
    if protected(path):
        return False
    return path in DEPLOY_FILES or path.startswith(DEPLOY_ROOTS)


def _migration_files(repo, ref):
    listing = _git(repo, "-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", ref, "--", MIGRATIONS)
    return [p for p in listing.decode().splitlines() if p.endswith(".sql")]


def data_changes(repo, old, new):
    """Return (added, edited): the pinned migrations the commit carries, and anything unreviewed.

    `old` is not consulted: production has no migration list in Git. What is already done is
    the host's own ledger, so the engine's `applied` answer decides what is pending.
    An unpinned file, or a pinned one whose bytes changed, blocks the release.
    """
    added, edited = [], []
    for path in _migration_files(repo, new):
        name = path[len(MIGRATIONS):-4]
        raw = _git(repo, "show", f"{new}:{path}")
        if name in EXCLUDED:
            if _digest(raw) != EXCLUDED[name]:
                edited.append(name)  # even the excluded file is pinned: a changed copy needs a review
            continue
        if name not in PINNED or _digest(raw) != PINNED[name] or not NAME.fullmatch(name):
            edited.append(name)
            continue
        added.append({"name": name, "sha256": PINNED[name], "risk": list(RISK), "runnable": True})
    present = {m["name"] for m in added}
    edited += [name for name in PINNED if name not in present and name not in edited]  # a pinned file went missing
    return sorted(added, key=lambda m: m["name"]), sorted(set(edited))


def dependencies_changed(repo, old, new):
    """The application has no Composer packages and the host installs none."""
    return False


def _blobs(repo, shas):
    """Contents of many objects through one git process."""
    proc = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], input=("\n".join(shas) + "\n").encode(),
                          capture_output=True, check=True)
    out, data, at = [], proc.stdout, 0
    for _ in shas:
        end = data.index(b"\n", at)
        header = data[at:end].split()
        if len(header) != 3 or header[1] != b"blob":
            raise RuntimeError("unexpected object in the release tree")
        size = int(header[2])
        out.append(data[end + 1:end + 1 + size])
        at = end + 1 + size + 1
    return out


def release_files(repo, sha):
    """(path, mode, bytes) of every file the archive ships, sorted."""
    chosen = []
    listing = _git(repo, "-c", "core.quotepath=false", "ls-tree", "-r", "-z", sha).decode()
    for entry in filter(None, listing.split("\0")):
        meta, path = entry.split("\t", 1)
        mode, kind, object_id = meta.split()
        if kind != "blob" or mode not in ("100644", "100755") or not _deployable(path):
            continue
        if path.rsplit("/", 1)[-1] == PLACEHOLDER and protected(path.rsplit("/", 1)[0] + "/"):
            continue
        if not SAFE_PATH.fullmatch(path) or any(part in ("", ".", "..") for part in path.split("/")):
            raise RuntimeError(f"path cannot be released: {path!r}")
        chosen.append((path, mode, object_id))
    chosen.sort()
    return [(p, m, raw) for (p, m, _), raw in zip(chosen, _blobs(repo, [o for _, _, o in chosen]))]


def build_artifact(repo, sha, directory):
    """One gzip tar of the release, byte-for-byte reproducible from the commit."""
    files = release_files(repo, sha)
    if not files:
        raise RuntimeError("nothing to release")
    migrations = {}
    for path in _migration_files(repo, sha):
        name = path[len(MIGRATIONS):-4]
        if name in PINNED:
            migrations[name] = _git(repo, "show", f"{sha}:{path}")
    manifest = {"format": FORMAT, "sha": sha,
                "files": {p: {"sha256": _digest(raw), "mode": "0755" if m == "100755" else "0644"}
                          for p, m, raw in files},
                "migrations": {n: _digest(raw) for n, raw in sorted(migrations.items())}}
    members = [(MANIFEST, json.dumps(manifest, sort_keys=True, indent=1).encode())]
    members += [(p, raw) for p, _, raw in files]
    members += [(f".release/migrations/{n}.sql", raw) for n, raw in sorted(migrations.items())]
    target = Path(directory) / "candidate.bundle"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, raw in members:
            info = tarfile.TarInfo(path)
            info.size, info.mtime, info.mode = len(raw), 0, 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(raw))
    with open(target, "wb") as out:
        with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0, compresslevel=9) as stream:
            stream.write(buffer.getvalue())
    return target, _digest(target.read_bytes())


def rehearse(repo, sha, base, bootstrap, artifact, digest, planned, directory):
    import myscholar_rehearsal
    return myscholar_rehearsal.rehearse(repo, sha, base, bootstrap, artifact, digest, planned, directory)
