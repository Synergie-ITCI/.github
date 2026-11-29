"""The sync release review is exact, short-lived, and grants no QA exception."""

import base64
import copy
import json
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402
from issued_windows import verify_issued_windows  # noqa: E402


REPOSITORY = "Synergie-ITCI/programme-management-platform"
HEAD = "2ca496646c82ea82a3d3b60de9e8ed4e225e4316"
BASE = "29124c8a6b7b039c493ce74fb13e5158c84779ca"
MERGE = "08b9c6b49715362fa2f9148cd965cd37d13141eb"


def review() -> dict:
    policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
    matches = [
        row for row in policy["one_time_baseline_alignments"]
        if row.get("repository") == REPOSITORY and row.get("pr_number") == 893
    ]
    if len(matches) != 1:
        raise AssertionError("Expected one exact PR #893 authorization")
    return matches[0]


class FieldzillaPr893SyncReleaseAuthorizationTests(unittest.TestCase):
    def test_exact_review_has_no_relaxation_or_execution_authority(self) -> None:
        row = review()
        self.assertIs(row["enabled"], True)
        self.assertEqual(row["repository_id"], 1315697868)
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual(
            (row["head_ref"], row["base_ref"]),
            ("feat/sync-bootstrap-performance", "main"),
        )
        self.assertEqual(
            (row["allowed_changed_files"], row["allowed_effective_additions"]),
            (32, 1729),
        )
        self.assertEqual(row["relaxations"], [])
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])
        self.assertIn(MERGE, row["purpose"])
        self.assertIn("No QA relaxation", row["purpose"])
        issued = datetime.fromisoformat(row["issued_at"])
        expires = datetime.fromisoformat(row["expires_after"])
        self.assertLess(issued, expires)
        self.assertLessEqual(expires, issued + timedelta(hours=12))

    def test_image_authorization_rejects_changed_source_base_pr_and_expiry(self) -> None:
        row = review()
        issued = datetime.fromisoformat(row["issued_at"])
        policy = {"version": 1, "one_time_baseline_alignments": [row]}
        encoded = base64.b64encode(json.dumps(policy).encode()).decode()
        manifest = {
            "scope": "production-images",
            "operation": "prepare",
            "promotion_pr": 893,
            "application": {"source_sha": HEAD},
            "base_sha": BASE,
            "caller_sha": MERGE,
            "review_authorizations": {"baseline": row["authorization_id"], "sql": None},
            "expires_at": (issued + timedelta(hours=2)).isoformat(),
        }

        def api(path: str):
            if path.startswith(f"repos/{REPOSITORY}/pulls/") and "/files?" in path:
                return [{"filename": "apps/api/app/modules/media/service.py"}]
            if path == "repos/Synergie-ITCI/.github/git/ref/heads/main":
                return {"object": {"sha": "a" * 40}}
            if path.startswith("repos/Synergie-ITCI/.github/contents/policy/pr-qa-policy.json?"):
                return {"type": "file", "encoding": "base64", "content": encoded}
            raise AssertionError(path)

        activated = {"policy/pr-qa-policy.json": policy}
        verify_issued_windows(
            manifest, api=api, activated_policies=activated,
            now=issued + timedelta(minutes=1),
        )
        for key, value in (("source_sha", "0" * 40), ("base_sha", "0" * 40)):
            with self.subTest(key=key):
                changed = copy.deepcopy(manifest)
                if key == "source_sha":
                    changed["application"][key] = value
                else:
                    changed[key] = value
                with self.assertRaisesRegex(ValueError, "no longer binds this exact candidate"):
                    verify_issued_windows(
                        changed, api=api, activated_policies=activated,
                        now=issued + timedelta(minutes=1),
                    )
        changed_pr = {**manifest, "promotion_pr": 894}
        with self.assertRaisesRegex(ValueError, "no longer binds this exact candidate"):
            verify_issued_windows(
                changed_pr, api=api, activated_policies=activated,
                now=issued + timedelta(minutes=1),
            )
        with self.assertRaisesRegex(ValueError, "review window"):
            verify_issued_windows(
                manifest, api=api, activated_policies=activated,
                now=datetime.fromisoformat(row["expires_after"]).astimezone(UTC),
            )


if __name__ == "__main__":
    unittest.main()
