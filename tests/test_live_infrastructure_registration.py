"""Live infrastructure registrations: exact, expiring, central, fail closed."""

import base64
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

import baseline_authorization as binding
import infrastructure_registration as registration
import pr_qa as qa
from adapters.base import PRContext

REPOSITORY = "Synergie-ITCI/programme-management-platform"
CHANGED = "infra/aws/added.tf"
MODIFIED = "infra/aws/main.tf"
REMOVED = "infra/aws/old.tf"
MAIN = "a" * 40


def stamp(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


class Response:
    status = 200

    def __init__(self, value):
        self.body = json.dumps(value).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, limit):
        return self.body[:limit]


def central_api(records, main=MAIN, blob_sha=None, requests=None):
    """Transport fixture for the real reader: only the URL-level API is faked."""
    raw = json.dumps(records).encode()
    sha = blob_sha or hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()

    class Opener:
        def open(self, request, timeout):
            if requests is not None:
                requests.append(request.full_url)
            if request.full_url.endswith("git/ref/heads/main"):
                return Response({"ref": "refs/heads/main",
                                 "object": {"type": "commit", "sha": main}})
            return Response({"type": "file", "encoding": "base64", "sha": sha,
                             "content": base64.b64encode(raw).decode()})

    return patch.object(binding.urllib.request, "build_opener", return_value=Opener())


class LiveInfrastructureRegistrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name).resolve()
        self.git("init", "-q", "-b", "main")
        self.write(MODIFIED, "old\n")
        self.write(REMOVED, "remove me\n")
        self.base = self.commit()
        self.write(MODIFIED, "new\n")
        self.write(CHANGED, "added\n")
        (self.repo / REMOVED).unlink()
        self.head = self.commit()
        self.record = {
            "repository": REPOSITORY, "pr_number": 1215, "base_ref": "main",
            "expected_base_sha": self.base, "expected_head_sha": self.head,
            "issued_at": stamp(timedelta(hours=-1)), "expires_after": stamp(timedelta(days=1)),
            "approved_by": "SaurabhVermaIN", "paths": [CHANGED, MODIFIED],
            "file_sha256": {CHANGED: self.digest("added\n"), MODIFIED: self.digest("new\n")},
            "deleted_paths": [REMOVED], "required_reviewers": ["infra"],
            "required_controls": ["plan-apply-separation"], "risk": "high",
        }
        env = patch.dict(os.environ, {
            "PR_QA_LIVE_AUTHORIZATIONS": "true", "GITHUB_REPOSITORY": REPOSITORY,
            "GH_TOKEN": "fixture", "GITHUB_TOKEN": "fixture",
        })
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", *args],
            cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, rel, text):
        (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / rel).write_text(text)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    @staticmethod
    def digest(text):
        return hashlib.sha256(text.encode()).hexdigest()

    def context(self, number=1215, base=None, head=None, base_ref="main", repository=REPOSITORY):
        base = base or self.base
        head = head or self.head
        changed = self.git("diff", "--name-only", "--diff-filter=ACMRTUXB",
                           f"{self.base}...HEAD").splitlines()
        return PRContext(
            repo=self.repo, config={}, policy={}, changed_files=changed,
            head_ref="feature/x", base_ref=base_ref,
            event={"repository": {"full_name": repository},
                   "pull_request": {"number": number, "base": {"sha": base},
                                    "head": {"sha": head}}},
        )

    def grant(self, records=None, ctx=None, rel=CHANGED, **api):
        with central_api([self.record] if records is None else records, **api):
            return qa.governed_critical_infrastructure_authorization(ctx or self.context(), rel)

    def mutated(self, **changes):
        return {**copy.deepcopy(self.record), **changes}

    def test_unexpired_exact_record_authorises_from_pinned_central_main(self):
        requests = []
        ctx = self.context()
        self.assertEqual(self.grant(ctx=ctx, requests=requests), self.record)
        self.assertEqual(self.grant(ctx=ctx, rel=MODIFIED, requests=requests), self.record)
        prefix = "https://api.github.com/repos/Synergie-ITCI/.github/"
        self.assertEqual(requests, [
            prefix + "git/ref/heads/main",
            prefix + f"contents/policy/live-infrastructure-registrations.json?ref={MAIN}",
        ])

    def test_a_snapshot_pinned_earlier_in_the_run_is_reused(self):
        ctx = self.context()
        qa.context_cache(ctx)["central_policy_main_sha"] = "b" * 40
        requests = []
        self.assertTrue(self.grant(ctx=ctx, requests=requests))
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].endswith("?ref=" + "b" * 40))

    def test_unbound_path_gets_nothing(self):
        self.assertIsNone(self.grant(rel="infra/aws/other.tf"))
        self.assertIsNone(self.grant([self.mutated(paths=[MODIFIED])]))

    def test_expiry_window(self):
        for issued, expires in (
            (timedelta(days=-2), timedelta(days=-1)),      # expired
            (timedelta(hours=1), timedelta(days=1)),       # future-dated
            (timedelta(hours=-1), timedelta(days=7)),      # over seven days
            (timedelta(hours=-1), timedelta(hours=-1)),    # empty
        ):
            record = self.mutated(issued_at=stamp(issued), expires_after=stamp(expires))
            self.assertIsNone(self.grant([record]), (issued, expires))
        now = datetime.now(timezone.utc)
        exact = self.mutated(issued_at=now.isoformat(),
                             expires_after=(now + timedelta(days=7)).isoformat())
        registration.validate_records([exact])
        self.assertTrue(registration.current(exact, now))
        self.assertFalse(registration.current(exact, now + timedelta(days=7)))
        self.assertFalse(registration.current(exact, now - timedelta(seconds=1)))

    def test_every_modified_field_fails_closed(self):
        changes = {
            "repository": "Synergie-ITCI/other", "pr_number": 1216, "base_ref": "staging",
            "expected_base_sha": "1" * 40, "expected_head_sha": "2" * 40,
            "issued_at": "2026-01-01T00:00:00", "expires_after": "never",
            "approved_by": "someone-else", "paths": ["infra/aws/**"],
            "file_sha256": {**self.record["file_sha256"], CHANGED: "0" * 64},
            "deleted_paths": [], "required_reviewers": [], "required_controls": "none",
            "risk": "",
        }
        self.assertEqual(set(changes), registration.KEYS)
        for key, value in changes.items():
            with self.subTest(key):
                self.assertIsNone(self.grant([self.mutated(**{key: value})]))
            for bad in (None, ["x"], {"x": 1}, 7.5):
                if bad == ["x"] and key in ("required_reviewers", "required_controls"):
                    continue  # well-formed review notes; see the next test
                with self.subTest(key=key, value=bad):
                    self.assertIsNone(self.grant([self.mutated(**{key: bad})]))

    def test_review_notes_are_whatever_protected_main_records(self):
        """No signature binds these; changing them needs a merge to central main."""
        record = self.mutated(required_reviewers=["x"], required_controls=["y"], risk="low")
        self.assertEqual(self.grant([record]), record)

    def test_missing_unknown_duplicate_or_malformed_rejects_the_whole_file(self):
        missing = self.mutated()
        del missing["expires_after"]
        other = self.mutated(pr_number=9, approved_by="nobody")
        for records in (
            [missing], [self.mutated(note="x")], [self.record, self.record],
            [self.record, self.mutated(risk="low")], [self.record, other],
            {"records": [self.record]}, [self.record, "x"], "records",
        ):
            self.assertIsNone(self.grant(records), records)

    def test_wrong_pull_request_context(self):
        for ctx in (
            self.context(number=1216),                 # replay on another PR
            self.context(base="1" * 40),               # main moved
            self.context(head="2" * 40),               # event head differs
            self.context(base_ref="staging"),
            self.context(repository="Synergie-ITCI/other"),
        ):
            self.assertIsNone(self.grant(ctx=ctx))
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": "Synergie-ITCI/other"}):
            self.assertIsNone(self.grant())
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": "Synergie-ITCI/other"}):
            self.assertIsNone(self.grant(ctx=self.context(repository="Synergie-ITCI/other")))

    def test_checked_out_commit_must_be_the_registered_head(self):
        ctx = self.context()
        self.write("note.txt", "x\n")
        self.commit()
        self.assertIsNone(self.grant(ctx=ctx))

    def test_change_set_must_be_exact(self):
        files = self.record["file_sha256"]
        for name, record in {
            "extra file in PR": self.mutated(paths=[CHANGED], file_sha256={CHANGED: files[CHANGED]}),
            "missing file in PR": self.mutated(file_sha256={**files, "infra/aws/x.tf": "0" * 64}),
            "modified content": self.mutated(file_sha256={**files, MODIFIED: self.digest("old\n")}),
            "unregistered deletion": self.mutated(deleted_paths=[]),
            "deletion that did not happen": self.mutated(deleted_paths=[REMOVED, "infra/aws/x.tf"]),
        }.items():
            with self.subTest(name):
                self.assertFalse(registration.change_matches(self.repo, record))
                self.assertIsNone(self.grant([record]))
        self.assertTrue(registration.change_matches(self.repo, self.record))

    def test_rename_source_counts_as_a_deletion(self):
        self.git("mv", MODIFIED, "docs.tf")
        head = self.commit()
        record = self.mutated(expected_head_sha=head, paths=[CHANGED], deleted_paths=[REMOVED],
                              file_sha256={CHANGED: self.digest("added\n"),
                                           "docs.tf": self.digest("new\n")})
        self.assertFalse(registration.change_matches(self.repo, record))
        record["deleted_paths"] = [REMOVED, MODIFIED]
        self.assertTrue(registration.change_matches(self.repo, record))

    def test_uncommitted_worktree_edits_do_not_change_the_bound_content(self):
        self.write(CHANGED, "tampered by a build step\n")
        self.assertTrue(registration.change_matches(self.repo, self.record))

    def test_unreadable_source_fails_closed(self):
        self.assertIsNone(self.grant(blob_sha="0" * 40))
        self.assertIsNone(self.grant(main="not-a-sha"))
        for error in (urllib.error.URLError("down"), OSError("down"), ValueError("bad")):
            with patch.object(binding.urllib.request, "build_opener", side_effect=error):
                self.assertIsNone(qa.governed_critical_infrastructure_authorization(
                    self.context(), CHANGED))
        with patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_TOKEN": ""}):
            self.assertIsNone(self.grant())

    def test_consumer_pull_request_cannot_supply_the_source(self):
        planted = "policy/live-infrastructure-registrations.json"
        self.write(planted, json.dumps([self.record]))
        ctx = self.context()
        ctx.policy["live_infrastructure_registrations"] = [self.record]
        self.assertIsNone(self.grant([], ctx=ctx))

    def test_local_run_or_unset_switch_never_reads(self):
        for flag in ("", "false", "1"):
            with patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": flag}):
                requests = []
                self.assertIsNone(self.grant(requests=requests))
                self.assertEqual(requests, [])

    def test_removal_or_expiry_during_the_run_withdraws_the_grant(self):
        ctx = self.context()
        self.assertTrue(self.grant(ctx=ctx))
        qa.refresh_authorization_snapshot(ctx)
        with central_api([], main="c" * 40):
            results = qa.recheck_live_infrastructure(ctx)
        self.assertEqual([(r.gate, r.is_blocking_failure()) for r in results],
                         [("Protected Resources", True)])

        ctx = self.context()
        self.assertTrue(self.grant(ctx=ctx))
        qa.refresh_authorization_snapshot(ctx)
        with patch.object(registration, "current", return_value=False), central_api([self.record]):
            self.assertTrue(qa.recheck_live_infrastructure(ctx))

        ctx = self.context()
        self.assertTrue(self.grant(ctx=ctx))
        qa.refresh_authorization_snapshot(ctx)
        with central_api([self.record], main="c" * 40):
            self.assertEqual(qa.recheck_live_infrastructure(ctx), [])

    def test_replay_after_removal_fails(self):
        self.assertTrue(self.grant())
        self.assertIsNone(self.grant([]))

    def test_existing_bundled_entries_are_unaffected(self):
        bundled = {"repository": REPOSITORY, "paths": ["infra/aws/**"]}
        ctx = self.context()
        ctx.policy["governance"] = {"critical_infrastructure_paths": [bundled]}
        with patch.object(binding.urllib.request, "build_opener", side_effect=OSError):
            self.assertEqual(
                qa.governed_critical_infrastructure_authorization(ctx, CHANGED), bundled)

    def test_committed_registration_file_is_valid_without_duplicate_keys(self):
        def unique(pairs):
            self.assertEqual(len(pairs), len(dict(pairs)), "duplicate JSON key")
            return dict(pairs)

        registration.validate_records(json.loads(
            (ROOT / registration.POLICY_PATH).read_text(), object_pairs_hook=unique))


if __name__ == "__main__":
    unittest.main()
