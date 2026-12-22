"""Release isolation rehearsed on a real git repository (GitHub's REST answers computed from git).

Two feature branches are developed in parallel and bundled on a staging branch. Each is released
independently as a direct candidate PR to main (the governed candidate route), the second after
the first merged and was brought up to date. Real git supplies commit sets, file lists and file
contents; only GitHub-specific facts (PR numbers, checks) come from a registry. No network, no AWS.
"""

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_scope import verify_candidate_scope  # noqa: E402
from release_identity import derive_release, verify_release_identity  # noqa: E402

REPO = "repos/Synergie-ITCI/programme-management-platform/"
V = "apps/api/alembic/versions/"
CREATE = ('TABLE = "{t}"\n\ndef upgrade():\n    op.create_table(TABLE, sa.Column("id", sa.Integer()))\n'
          '    op.execute(f"ALTER TABLE {{TABLE}} ENABLE ROW LEVEL SECURITY")\n\ndef downgrade():\n    op.drop_table(TABLE)\n')


def mig(rev, down, table):
    return f'import sqlalchemy as sa\nfrom alembic import op\nrevision = "{rev}"\ndown_revision = {down!r}\n' + CREATE.format(t=table)


class Git:
    def __init__(self, path):
        self.path = path

    def __call__(self, *args, check=True):
        r = subprocess.run(["git", "-C", str(self.path), "-c", "user.email=t@t", "-c", "user.name=t",
                            "-c", "commit.gpgsign=false", *args], capture_output=True, text=True)
        if check and r.returncode:
            raise RuntimeError(r.stderr)
        return r.stdout.strip()

    def write(self, name, text):
        p = Path(self.path) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def commit(self, message, **files):
        for name, text in files.items():
            self.write(name.replace("__", "/").replace("_dot_", "."), text)
        self("add", "-A")
        self("commit", "-q", "-m", message)
        return self("rev-parse", "HEAD")


class GitHub:
    """GitHub REST answers derived from real git, plus a registry of PRs and checks."""

    def __init__(self, git):
        self.git, self.prs, self.checks_ok = git, {}, True

    def add_pr(self, number, head_branch, base_sha, merged=False):
        head = self.git("rev-parse", head_branch)
        self.prs[number] = dict(head=head, base=base_sha, merged=merged,
                                commits=self.git("rev-list", "--reverse", f"{base_sha}..{head}").split())
        return head

    def __call__(self, path):
        path = path.removeprefix(REPO)
        p, _, q = path.partition("?")
        parts = p.split("/")
        g = self.git
        if parts[0] == "pulls":
            n = int(parts[1])
            pr = self.prs[n]
            if len(parts) == 2:
                return {"head": {"sha": pr["head"], "repo": {"full_name": "Synergie-ITCI/programme-management-platform"}},
                        "base": {"ref": "main"}, "merged_at": "t" if pr["merged"] else None,
                        "merge_commit_sha": pr["commits"][-1] if pr["commits"] else None}
            if parts[2] == "commits":
                return [{"sha": c} for c in pr["commits"]]
            if parts[2] == "files":
                rows = [line.split("\t") for line in g("diff", "--name-status", f"{pr['base']}...{pr['head']}").splitlines()]
                return [{"filename": r[-1], "status": {"A": "added", "M": "modified", "D": "removed"}.get(r[0][0], "renamed")}
                        for r in rows]
        if parts[0] == "compare":
            base, head = parts[1].split("...")
            shas = g("rev-list", "--reverse", f"{base}..{head}").split()
            page = int(q.split("&page=")[1]) if "&page=" in q else 1
            return {"status": "ahead", "behind_by": 0, "total_commits": len(shas),
                    "commits": [{"sha": s} for s in shas[(page - 1) * 100:page * 100]],
                    "files": [{"filename": f} for f in g("diff", "--name-only", f"{base}...{head}").split()]}
        if parts[0] == "commits" and parts[2] == "pulls":
            return [{"number": n, "merged_at": "t"} for n, pr in self.prs.items() if pr["merged"] and parts[1] in pr["commits"]]
        if parts[0] == "commits" and parts[2] == "check-runs":
            return {"check_runs": [{"name": name, "status": "completed", "completed_at": "t", "id": 1,
                                    "conclusion": "success" if self.checks_ok else "failure", "app": {"slug": "github-actions"}}
                                   for name in ("pr-qa / Pull Request Quality Assurance", "Architecture Governance")]}
        if parts[0] == "contents":
            ref = q.split("ref=")[1]
            tree = "/".join(parts[1:])
            if g("cat-file", "-t", f"{ref}:{tree}", check=False) == "tree":
                return [{"name": n.rsplit("/", 1)[-1], "type": "file", "sha": g("rev-parse", f"{ref}:{n}")}
                        for n in g("ls-tree", "--name-only", f"{ref}:{tree}").split()
                        for n in [tree + "/" + n]]
            return {"type": "file", "encoding": "base64",
                    "content": base64.b64encode(subprocess.run(["git", "-C", str(g.path), "show", f"{ref}:{tree}"], capture_output=True).stdout).decode()}
        if parts[0] == "git" and parts[1] == "blobs":
            data = subprocess.run(["git", "-C", str(g.path), "cat-file", "blob", parts[2]], capture_output=True).stdout
            return {"encoding": "base64", "content": base64.b64encode(data).decode()}
        raise AssertionError(path)


def manifest(number, head, base, before, after, sql="release:" + "0" * 64):
    return {"scope": "production", "operation": "rollout", "promotion_pr": number, "base_sha": base,
            "application": {"source_sha": head}, "review_authorizations": {"baseline": None, "sql": sql},
            "database": {"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                         "before": before, "after": after}}


class IsolationOnRealGit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.git = g = Git(self.tmp.name)
        g("init", "-q", "-b", "main")
        self.base = g.commit("base", **{"apps__api__alembic__versions__20260101_0001_a_dot_py": mig("20260101_0001", None, "t_a"),
                                        "apps__web__shared_dot_ts": "shared\n"})
        # two features developed in parallel from the same base
        g("checkout", "-q", "-b", "feat-a")
        g.commit("feature A", **{"apps__web__a_dot_ts": "A\n"})
        g("checkout", "-q", "main")
        g("checkout", "-q", "-b", "feat-b")
        g.commit("feature B", **{"apps__web__b_dot_ts": "B\n",
                                 "apps__api__alembic__versions__20260102_0002_b_dot_py": mig("20260102_0002", "20260101_0001", "t_b")})
        # staging bundles both (the integration branch with unrelated work on it)
        g("checkout", "-q", "main")
        g("checkout", "-q", "-b", "staging")
        g("merge", "-q", "--no-ff", "-m", "merge A", "feat-a")
        g("merge", "-q", "--no-ff", "-m", "merge B", "feat-b")
        g("checkout", "-q", "main")
        self.gh = GitHub(g)
        self.main_head = self.base

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_candidate_ships_alone_the_second_after_the_first_merged(self):
        gh, g = self.gh, self.git
        # candidate A: a direct PR to main, no migration (ordinary release)
        head_a = gh.add_pr(1, "feat-a", self.base)
        self.assertNotIn("b.ts", " ".join(gh("compare/%s...%s" % (self.base, head_a))["files"][0].values()))
        m_a = manifest(1, head_a, self.base, ["20260101_0001"], ["20260101_0001"])
        scope_a = verify_candidate_scope(m_a, api=gh)
        self.assertEqual(scope_a["files"], ["apps/web/a.ts"])
        self.assertEqual(scope_a["members"], [])
        ident_a = derive_release(m_a, api=gh, ordinary=True)["identity"]
        verify_release_identity(dict(m_a, review_authorizations={"baseline": None, "sql": ident_a}), api=gh, ordinary=True)
        # A merges to main
        g("checkout", "-q", "main")
        g("merge", "-q", "--no-ff", "-m", "merge PR 1", "feat-a")
        gh.prs[1]["merged"] = True
        new_main = g("rev-parse", "main")
        # B is brought up to date with main (merge main into the branch is not used on features: rebase)
        g("checkout", "-q", "feat-b")
        g("rebase", "-q", "main")
        g("checkout", "-q", "main")
        head_b = gh.add_pr(2, "feat-b", new_main)
        m_b = manifest(2, head_b, new_main, ["20260101_0001"], ["20260102_0002"])
        derived_b = derive_release(m_b, api=gh, binding={"migration_count": 1})
        self.assertEqual([c["revision"] for c in derived_b["chain"]], ["20260102_0002"])
        self.assertEqual(derived_b["chain"][0]["risk"], "routine")
        self.assertEqual(derived_b["scope"]["files"], ["apps/api/alembic/versions/20260102_0002_b.py", "apps/web/b.ts"])
        self.assertNotIn("apps/web/a.ts", derived_b["scope"]["files"])  # A is not bundled into B
        self.assertNotEqual(ident_a, derived_b["identity"])

    def test_bundled_staging_candidate_shows_both_features_and_needs_the_approver_to_see_them(self):
        gh = self.gh
        for n, br in ((1, "feat-a"), (2, "feat-b")):
            gh.add_pr(n, br, self.base, merged=True)
        head = gh.add_pr(3, "staging", self.base)
        scope = verify_candidate_scope(manifest(3, head, self.base, ["20260101_0001"], ["20260102_0002"]), api=gh)
        self.assertEqual([m["pr"] for m in scope["members"]], [1, 2])  # nothing silent: both are in the bound scope

    def test_unmerged_foreign_commit_or_revert_in_a_candidate_is_refused(self):
        gh, g = self.gh, self.git
        g("checkout", "-q", "-b", "cand", "feat-a")
        g("revert", "--no-edit", "-n", "HEAD")  # a revert of A's own change riding in the candidate
        g("commit", "-q", "-m", "revert", "--allow-empty")
        g("checkout", "-q", "main")
        # the foreign work: B's commit appears in the candidate without being merged anywhere
        g("checkout", "-q", "cand")
        g("cherry-pick", "feat-b")
        g("checkout", "-q", "main")
        head = gh.add_pr(4, "cand", self.base)
        gh.prs[4]["commits"] = gh.prs[4]["commits"][:1]  # only the first commit is the PR's own
        with self.assertRaisesRegex(ValueError, "not explained"):
            verify_candidate_scope(manifest(4, head, self.base, ["20260101_0001"], ["20260101_0001"]), api=gh)

    def test_failed_required_check_blocks_the_candidate(self):
        gh = self.gh
        head = gh.add_pr(1, "feat-a", self.base)
        gh.checks_ok = False
        with self.assertRaisesRegex(ValueError, "Required check"):
            verify_candidate_scope(manifest(1, head, self.base, ["20260101_0001"], ["20260101_0001"]), api=gh)


if __name__ == "__main__":
    unittest.main()
