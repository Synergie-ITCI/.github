"""The initial import decision is exact, bounded, and changes no defaults."""
import copy
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "9c2e9c85c0103e9c477eda211d305c52355b61a5"
REVIEWED = "c60ca7a7288e09713786aaf2422c06893f5a686d"
FAILED_PHASE_ONE = "02a48b243a111da79b740e254b77124384668458"
PRE_RUFF_REBIND = "c4cf19b96a7672cef86dc2773b242b8982592cef"
PRE_MOBILE_REBIND = "eda726eabd4a207fbd88a64099be49f8a95a9d02"
PRE_AUDIT_TEST_REBIND = "06b87aed06be8552d01338196015f68c5b144b82"
PRE_FINAL_AUDIT_BINDING = "070c81425ac3fded481958e7ca74ed2a00c63fb1"
PROPOSAL = ROOT / "operations/fieldzilla-pr712-historical-final-review/proposal.json"


class FieldzillaImportSizeTests(unittest.TestCase):
    def test_historical_review_changes_only_exact_fieldzilla_record(self):
        current = json.loads(subprocess.check_output(
            ["git", "show", f"{REVIEWED}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        prior = json.loads(subprocess.check_output(
            ["git", "show", f"{SOURCE}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        proposed = json.loads(PROPOSAL.read_text())
        rows = current["one_time_baseline_alignments"]
        new = [r for r in rows if r.get("repository_id") == 1315697868 and r.get("pr_number") == 712]
        self.assertEqual(new, [proposed["baseline"]])
        normalized = copy.deepcopy(current)
        normalized["one_time_baseline_alignments"][rows.index(new[0])] = proposed["previous_baseline"]
        self.assertEqual(normalized, prior)
        review = new[0]
        self.assertEqual((review["expected_head_sha"], review["expected_base_sha"]),
                         ("31d5986ed69ba68f453b1b10cfc04cb161f2bd19",
                          "8ae3caaa067b3698713e514e1a834412781a93dc"))
        self.assertEqual((review["allowed_changed_files"], review["minimum_changed_files"],
                          review["allowed_effective_additions"]), (905, 905, 149054))
        self.assertEqual(review["relaxations"], ["changed_file_count", "diff_size"])
        overlay = review["source_overlay"]
        previous = proposed["previous_baseline"]["source_overlay"]
        self.assertEqual(len(overlay["paths"]), 47)
        self.assertEqual(set(overlay["paths"]) - set(previous["paths"]), {
            "apps/api/scripts/production_historical_migrate.py",
            "apps/api/tests/architecture/test_production_historical_migrate.py",
        })
        self.assertEqual(set(overlay["paths"]), set(overlay["allowed_paths"]))
        changed = {path for path in previous["paths"]
                   if overlay["paths"][path] != previous["paths"][path]}
        self.assertEqual(changed, {
            ".gitleaksignore",
            "apps/api/tests/architecture/test_production_application_plan.py",
            "deploy/production/application_plan.py",
        })
        self.assertEqual(overlay["paths"][".gitleaksignore"]["candidate_sha256"],
                         "3f0d4a1d7003c681f8d357f2f4fafdbb0014fa08df71b905adcd1b77a1b0c639")
        self.assertFalse(proposed["activation_authorized"])

    def test_phase_one_accounting_correction_preserves_exact_review(self):
        reviewed = json.loads(subprocess.check_output(
            ["git", "show", f"{REVIEWED}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        current = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_RUFF_REBIND}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        old = next(row for row in reviewed["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        new = next(row for row in current["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        self.assertEqual((old["minimum_changed_files"], old["allowed_changed_files"]), (905, 905))
        self.assertEqual((new["minimum_changed_files"], new["allowed_changed_files"]), (846, 846))
        self.assertEqual(new["allowed_effective_additions"], 149054)
        source_present = {
            ".github/CODEOWNERS",
            ".github/workflows/architecture-governance.yml",
            ".github/workflows/pr-qa.yml",
            "apps/api/tests/architecture/test_p0a_domain_contracts.py",
        }
        for path in source_present:
            self.assertEqual(old["source_overlay"]["paths"][path]["source"], "present")
            self.assertEqual(new["source_overlay"]["paths"][path]["source"], "present")
        normalized = copy.deepcopy(new)
        normalized["minimum_changed_files"] = 905
        normalized["allowed_changed_files"] = 905
        self.assertEqual(normalized, old)
        current["one_time_baseline_alignments"] = reviewed["one_time_baseline_alignments"]
        self.assertEqual(current, reviewed)

        failed = json.loads(subprocess.check_output(
            ["git", "show", f"{FAILED_PHASE_ONE}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        failed_row = next(row for row in failed["one_time_baseline_alignments"]
                          if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        for path in source_present:
            self.assertEqual(failed_row["source_overlay"]["paths"][path]["source"], "absent")
            failed_row["source_overlay"]["paths"][path]["source"] = "present"
        self.assertEqual(failed_row, new)

    def test_ruff_rebind_changes_only_exact_head_and_three_reviewed_hashes(self):
        previous = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_RUFF_REBIND}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        current = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_MOBILE_REBIND}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        old = next(row for row in previous["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        new = next(row for row in current["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        self.assertEqual((new["expected_head_sha"], new["expected_base_sha"]),
                         ("56e565b6e4c729ce139e4f88243a03db6674bab3",
                          "8ae3caaa067b3698713e514e1a834412781a93dc"))
        self.assertEqual((new["allowed_changed_files"], new["minimum_changed_files"],
                          new["allowed_effective_additions"]), (846, 846, 149054))
        self.assertEqual(new["source_overlay"]["paths"]["apps/api/scripts/production_historical_migrate.py"]["candidate_sha256"],
                         "a24c1a33733de79de72aa4d1b9edda0edf491ac192f4f7a64d8271f573df079f")
        self.assertEqual(new["source_overlay"]["paths"]["apps/api/tests/architecture/test_production_historical_migrate.py"]["candidate_sha256"],
                         "a622292b9650c8040baef2ba2b71cb2fda8bfa506b50c712555c42c54c4aed6c")
        self.assertEqual(new["source_overlay"]["paths"]["apps/api/tests/architecture/test_production_application_plan.py"]["candidate_sha256"],
                         "a5789126f1a08eb7bd52d15de61b5a4a8645f264d2a92d7d2e8708ef9040682f")
        self.assertEqual(new["expires_after"], old["expires_after"])
        normalized = copy.deepcopy(new)
        for field in ("expected_head_sha", "authorization_id", "required_pr_body_marker", "purpose"):
            normalized[field] = old[field]
        for path in (
            "apps/api/scripts/production_historical_migrate.py",
            "apps/api/tests/architecture/test_production_historical_migrate.py",
            "apps/api/tests/architecture/test_production_application_plan.py",
        ):
            normalized["source_overlay"]["paths"][path] = old["source_overlay"]["paths"][path]
        self.assertEqual(normalized, old)
        current["one_time_baseline_alignments"] = previous["one_time_baseline_alignments"]
        self.assertEqual(current, previous)

    def test_mobile_expiry_rebind_changes_only_head_and_approved_baseline_hash(self):
        previous = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_MOBILE_REBIND}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        current = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_AUDIT_TEST_REBIND}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        old = next(row for row in previous["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        new = next(row for row in current["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        self.assertEqual((new["expected_head_sha"], new["expected_base_sha"]),
                         ("ebc473f6a169c3dd35dc534fb9e5b5ad7140d484",
                          "8ae3caaa067b3698713e514e1a834412781a93dc"))
        self.assertEqual((new["allowed_changed_files"], new["minimum_changed_files"],
                          new["allowed_effective_additions"]), (846, 846, 149054))
        path = "apps/mobile/security/mobile-audit-baseline.json"
        self.assertEqual(new["source_overlay"]["paths"][path]["candidate_sha256"],
                         "43e47805c5008b5699cd879f2ab5b4290a5721c3904d5422208d18dd63187037")
        self.assertEqual(new["expires_after"], old["expires_after"])
        normalized = copy.deepcopy(new)
        for field in ("expected_head_sha", "authorization_id", "required_pr_body_marker", "purpose"):
            normalized[field] = old[field]
        normalized["source_overlay"]["paths"][path] = old["source_overlay"]["paths"][path]
        self.assertEqual(normalized, old)
        current["one_time_baseline_alignments"] = previous["one_time_baseline_alignments"]
        self.assertEqual(current, previous)

        old_sql = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_MOBILE_REBIND}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        new_sql = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_AUDIT_TEST_REBIND}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        old_row = next(row for row in old_sql if row.get("pr_number") == 712)
        new_row = next(row for row in new_sql if row.get("pr_number") == 712)
        self.assertEqual(new_row["expected_head_sha"], "ebc473f6a169c3dd35dc534fb9e5b5ad7140d484")
        normalized_sql = copy.deepcopy(new_row)
        for field in ("expected_head_sha", "authorization_id", "purpose"):
            normalized_sql[field] = old_row[field]
        self.assertEqual(normalized_sql, old_row)
        new_sql[new_sql.index(new_row)] = old_row
        self.assertEqual(new_sql, old_sql)

    def test_audit_test_hash_rebind_changes_only_exact_fieldzilla_review(self):
        previous = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_AUDIT_TEST_REBIND}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        current = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_FINAL_AUDIT_BINDING}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        old = next(row for row in previous["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        new = next(row for row in current["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        self.assertEqual(new["expected_head_sha"], "89bff181006c7fa06da54839e1b23dbed91a005c")
        self.assertEqual(new["expected_base_sha"], old["expected_base_sha"])
        path = "apps/api/tests/architecture/test_mobile_audit_baseline.py"
        self.assertEqual(new["source_overlay"]["paths"][path]["candidate_sha256"],
                         "cd12274f813f3804e78bda293c25ca7ad0f2ea52b4b1e32f5d333eb1806787f6")
        self.assertEqual(new["expires_after"], old["expires_after"])
        normalized = copy.deepcopy(new)
        for field in ("expected_head_sha", "authorization_id", "required_pr_body_marker", "purpose"):
            normalized[field] = old[field]
        normalized["source_overlay"]["paths"][path] = old["source_overlay"]["paths"][path]
        self.assertEqual(normalized, old)
        current["one_time_baseline_alignments"] = previous["one_time_baseline_alignments"]
        self.assertEqual(current, previous)

        previous_sql = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_AUDIT_TEST_REBIND}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        current_sql = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_FINAL_AUDIT_BINDING}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        old_sql = next(row for row in previous_sql if row.get("pr_number") == 712)
        new_sql = next(row for row in current_sql if row.get("pr_number") == 712)
        self.assertEqual(new_sql["expected_head_sha"], new["expected_head_sha"])
        normalized_sql = copy.deepcopy(new_sql)
        for field in ("expected_head_sha", "authorization_id", "purpose"):
            normalized_sql[field] = old_sql[field]
        self.assertEqual(normalized_sql, old_sql)
        current_sql[current_sql.index(new_sql)] = old_sql
        self.assertEqual(current_sql, previous_sql)

    def test_final_audit_expiry_test_binding_changes_only_exact_fieldzilla_review(self):
        previous = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_FINAL_AUDIT_BINDING}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        current = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        # Check the complete ordered list before normalizing any historical approvals.
        before_1433 = "6fd120d03501881cd73c5e08f114f6f5ad9c4b05"
        prior = json.loads(subprocess.check_output(
            ["git", "show", f"{before_1433}:policy/pr-qa-policy.json"], cwd=ROOT,
        ))
        approved_1433 = {
            "enabled": True,
            "repository": "Synergie-ITCI/programme-management-platform",
            "repository_id": 1315697868,
            "pr_number": 1433,
            "expected_head_sha": "a03f2972d5bf18de5b3328994a5c60a2034894c8",
            "head_ref": "qa/fz-flow2-hygiene-20261231",
            "base_ref": "development",
            "expected_base_sha": "90aafe880f1dbb7856184b0f900b00864959372e",
            "allowed_effective_additions": 15424,
            "allowed_changed_files": 127,
            "minimum_changed_files": 127,
            "required_pr_body_marker": "Linear QA successor to #1432 on the current development branch.",
            "purpose": "Exact Flow 2 recovery candidate size authorization for PR 1433. All other governance and release gates remain enforced.",
            "issued_at": "2026-12-31T09:05:36Z",
            "expires_after": "2027-01-01T08:05:36Z",
            "authorization_id": "de3c4728-e410-4936-957e-023d5b343195",
            "relaxations": ["diff_size"],
        }
        rows = current["one_time_baseline_alignments"]
        expected = prior["one_time_baseline_alignments"] + [approved_1433]
        # JSON comparison also distinguishes true from 1 and integers from floats.
        self.assertEqual(json.dumps(rows, sort_keys=True), json.dumps(expected, sort_keys=True))
        rows.pop()

        old = next(row for row in previous["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        new = next(row for row in current["one_time_baseline_alignments"]
                   if row.get("repository_id") == 1315697868 and row.get("pr_number") == 712)
        self.assertEqual((new["expected_head_sha"], new["expected_base_sha"]),
                         ("973bee62d487f4b5c1bd58b269e0a358492fd5bf", old["expected_base_sha"]))
        path = "apps/api/tests/architecture/test_mobile_audit_baseline.py"
        self.assertEqual(new["source_overlay"]["paths"][path]["candidate_sha256"],
                         "2f9a220e41811a0cd648ce22fae80401eee1d8158f24781bfed3b708c752df2f")
        self.assertEqual((new["allowed_changed_files"], new["minimum_changed_files"],
                          new["allowed_effective_additions"], new["expires_after"]),
                         (846, 846, 149054, old["expires_after"]))
        normalized = copy.deepcopy(new)
        for field in ("expected_head_sha", "authorization_id", "required_pr_body_marker", "purpose"):
            normalized[field] = old[field]
        normalized["source_overlay"]["paths"][path] = old["source_overlay"]["paths"][path]
        self.assertEqual(normalized, old)
        current["one_time_baseline_alignments"][current["one_time_baseline_alignments"].index(new)] = old
        roadsense_pr214 = {
            "enabled": True,
            "repository": "Synergie-ITCI/roadsense-production-dashboard",
            "repository_id": 1426678649,
            "pr_number": 214,
            "expected_head_sha": "7ec554ec93ebbdbc5665db24546292af7506beec",
            "expected_base_sha": "7cc0e936da2bb1e0252864d18cc3411dd7ba0b6e",
            "head_ref": "feature/morth-2025-integration",
            "base_ref": "development",
            "allowed_effective_additions": 66331,
            "allowed_changed_files": 189,
            "minimum_changed_files": 189,
            "purpose": (
                "One-time exact-head size review for RoadSense PR #214: 29,163 independently "
                "certified MoRTH 2025 direct observations, 87 derived severity observations, "
                "50 checksum-bound candidate/manifest pairs, source validators and the "
                "116-reference completeness ledger. This report-wide data and certification "
                "evidence must stay with the same reviewed candidate; splitting it would detach "
                "source-cell decisions from the exact PR head and fragment the existing governed "
                "branch/PR. Relax only diff_size for exactly 66,331 effective additions and 189 "
                "files. All security, data-integrity, testing, review, publication, merge, "
                "Gate C and Gate D controls remain mandatory. This grants no data publication, "
                "merge or deployment authority."
            ),
            "issued_at": "2026-12-14T21:20:42Z",
            "expires_after": "2026-12-15T20:20:42Z",
            "authorization_id": "7604a17b-bd9c-424c-9515-fd5cdd53c85c",
            "required_pr_body_marker": "ROADSENSE-PR214-EXACT-HEAD-SIZE-7604A17B",
            "relaxations": ["diff_size"],
        }
        self.assertEqual(
            [entry for entry in current["one_time_baseline_alignments"]
             if (entry.get("repository"), entry.get("pr_number")) ==
             ("Synergie-ITCI/roadsense-production-dashboard", 214)],
            [roadsense_pr214],
        )
        current["one_time_baseline_alignments"].remove(roadsense_pr214)
        roadsense_pr216 = {
            "enabled": True,
            "repository": "Synergie-ITCI/roadsense-production-dashboard",
            "repository_id": 1426678649,
            "pr_number": 216,
            "expected_head_sha": "f23b3e9dc90cd1d8215e2d9f148a7987a697ab8a",
            "expected_base_sha": "522baf9b2cd01786140a7e9a7ec97dacdea791a1",
            "head_ref": "development",
            "base_ref": "staging",
            "allowed_effective_additions": 66815,
            "allowed_changed_files": 194,
            "minimum_changed_files": 194,
            "purpose": (
                "One-time exact-head size review for RoadSense PR #216: promote the already reviewed MoRTH 2025 candidate, "
                "29,163 certified direct and 87 derived observations, 50 checksum-bound certification pairs, the "
                "116-reference coverage ledger, and the exact publication policy from protected development to staging. "
                "The 66,815 additions and 194 files are the same integrated report-wide source and validation scope; "
                "splitting them would detach certification evidence from the candidate and break canonical branch "
                "promotion. Relax only diff_size; all other security, data-integrity, tests, review, staging acceptance, "
                "Gate C and Gate D controls remain mandatory. This grants no merge, production publication or deployment authority."
            ),
            "issued_at": "2026-12-15T09:39:50Z",
            "expires_after": "2026-12-16T08:39:50Z",
            "authorization_id": "d1b75d12-0e52-4f7f-aab2-1b96491c8c60",
            "required_pr_body_marker": "ROADSENSE-PR216-EXACT-HEAD-SIZE-D1B75D12",
            "relaxations": ["diff_size"],
        }
        self.assertEqual(
            [entry for entry in current["one_time_baseline_alignments"]
             if (entry.get("repository"), entry.get("pr_number")) ==
             ("Synergie-ITCI/roadsense-production-dashboard", 216)],
            [roadsense_pr216],
        )
        current["one_time_baseline_alignments"].remove(roadsense_pr216)
        roadsense_pr222 = {
            "enabled": True,
            "repository": "Synergie-ITCI/roadsense-production-dashboard",
            "repository_id": 1426678649,
            "pr_number": 222,
            "expected_head_sha": "9cd97167cf3f7532e419f240f3e4f0bfe52c3198",
            "expected_base_sha": "ce4da18032ea8aefa0b56c579ea3789c043ccc90",
            "head_ref": "staging",
            "base_ref": "main",
            "allowed_effective_additions": 66817,
            "allowed_changed_files": 196,
            "minimum_changed_files": 196,
            "purpose": (
                "One-time exact-head size review for RoadSense PR #222: promote the staged MoRTH 2025 candidate, "
                "29,163 certified direct and 87 derived observations, 50 checksum-bound certification pairs, the "
                "116-reference coverage ledger, exact publication policy, and protected v13 release callers from staging to main. "
                "The 66,817 effective additions and 196 files are the integrated reviewed data and evidence scope; "
                "splitting it would detach certification from the candidate. Relax only diff_size. Every security, "
                "data-integrity, QA, review, Gate C, Gate D, backup and deployment control remains mandatory. "
                "This grants no Gate C approval, main merge, production publication or deployment authority."
            ),
            "issued_at": "2026-12-15T10:32:18Z",
            "expires_after": "2026-12-16T09:32:18Z",
            "authorization_id": "3eb5179b-a1f8-4e04-a5b9-e133b3cc5e03",
            "required_pr_body_marker": "ROADSENSE-PR222-EXACT-HEAD-SIZE-3EB5179B",
            "relaxations": ["diff_size"],
        }
        self.assertEqual(
            [entry for entry in current["one_time_baseline_alignments"]
             if (entry.get("repository"), entry.get("pr_number")) ==
             ("Synergie-ITCI/roadsense-production-dashboard", 222)],
            [roadsense_pr222],
        )
        current["one_time_baseline_alignments"].remove(roadsense_pr222)
        current["one_time_baseline_alignments"] = [
            row for row in current["one_time_baseline_alignments"]
            if row.get("pr_number") not in (744, 754, 756, 772, 780, 783, 786, 787, 791, 798, 802, 804, 806, 808, 811, 814, 816, 819, 835, 840, 841, 844, 853, 857, 861, 865, 872, 877, 880, 883, 886, 889, 893, 913, 915, 923)
            and (row.get("repository"), row.get("pr_number")) != ("Synergie-ITCI/mobilekids.synergieinsights.in", 11)
            and (row.get("repository"), row.get("pr_number")) != ("Synergie-ITCI/Vlsipl", 14)
            # This later exact authorization has its own scope regression.
            and (row.get("repository"), row.get("pr_number")) != ("Synergie-ITCI/roadsense-production-dashboard", 187)
        ]
        governed = next(
            row for row in current["governance"]["critical_infrastructure_paths"]
            if row.get("repository") == "Synergie-ITCI/programme-management-platform"
        )
        governed_previous = next(
            row for row in previous["governance"]["critical_infrastructure_paths"]
            if row.get("repository") == "Synergie-ITCI/programme-management-platform"
        )
        added = "deploy/production/application_preflight.py"
        self.assertEqual(
            governed["paths"],
            governed_previous["paths"][:3] + [added, ".github/synergie-pr-qa-release.json"] + governed_previous["paths"][3:],
        )
        governed["paths"].remove(added)
        governed["paths"].remove(".github/synergie-pr-qa-release.json")
        old_scholarships = next(
            row for row in previous["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/scholarships" and row.get("pr_number") == 7
        )
        new_scholarships = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/scholarships" and row.get("pr_number") == 7
        )
        normalized_scholarships = copy.deepcopy(new_scholarships)
        for field in ("expected_base_sha", "issued_at", "expires_after", "authorization_id"):
            normalized_scholarships[field] = old_scholarships[field]
        self.assertEqual(normalized_scholarships, old_scholarships)
        current["one_time_baseline_alignments"][current["one_time_baseline_alignments"].index(new_scholarships)] = old_scholarships
        scholarships_pr68 = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/scholarships" and row.get("pr_number") == 68
        )
        self.assertEqual(
            (scholarships_pr68["expected_head_sha"], scholarships_pr68["expected_base_sha"],
             scholarships_pr68["allowed_changed_files"], scholarships_pr68["allowed_effective_additions"],
             scholarships_pr68["relaxations"]),
            ("c99aa25f31af725ba4b46922ff669810eb67eb0c",
             "da1d5b78e4a34512a6584c7f4ba4e6d4a990ebd3",
             275, 15714, ["changed_file_count", "diff_size"]),
        )
        current["one_time_baseline_alignments"].remove(scholarships_pr68)
        scholarships_pr70 = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/scholarships" and row.get("pr_number") == 70
        )
        self.assertEqual(
            (scholarships_pr70["expected_head_sha"], scholarships_pr70["expected_base_sha"],
             scholarships_pr70["allowed_changed_files"], scholarships_pr70["allowed_effective_additions"],
             scholarships_pr70["relaxations"]),
            ("6661d6c04d6fe6ab08cae016dcdba7a36c5a3723",
             "1379352d5ef26cc7e867e52185315083ec63eebe",
             142, 10470, ["changed_file_count", "diff_size"]),
        )
        current["one_time_baseline_alignments"].remove(scholarships_pr70)
        # This historical snapshot predates the separately pinned FIS follow-on
        # release and promotion; their exact scopes have their own regressions.
        current["governance"]["critical_infrastructure_paths"] = [
            row for row in current["governance"]["critical_infrastructure_paths"]
            if not (row.get("repository") == "Synergie-ITCI/fis.synergielms.com"
                    and row.get("pr_number") in (55, 56, 57))
        ]
        fis_review = next(
            row for row in current["governance"]["critical_infrastructure_paths"]
            if row.get("repository") == "Synergie-ITCI/fis.synergielms.com"
        )
        self.assertEqual(fis_review["pr_number"], 36)
        self.assertEqual(fis_review["expected_base_sha"], "3ab557316f79dfa6168ce37f744a319bbd94e293")
        self.assertEqual(fis_review["expected_head_sha"], "b84e1531fe9060c041944cc9d4742686cc35b4e5")
        self.assertEqual(len(fis_review["file_sha256"]), 19)
        self.assertEqual(set(fis_review["paths"]), {
            path for path in fis_review["file_sha256"]
            if path.startswith("deploy/") or path.startswith(".github/workflows/")
        })
        fis_promotion = next(
            row for row in current["governance"]["critical_infrastructure_paths"]
            if row.get("repository") == "Synergie-ITCI/fis.synergielms.com"
            and row.get("pr_number") == 30
        )
        self.assertEqual(fis_promotion["expected_base_sha"], "27204807a0f92ee0f2f56f0d3f769b603c75abf8")
        self.assertEqual(fis_promotion["protected_staging_ancestor_sha"], "437d3792631321dd12843568ba51b250949f4d42")
        self.assertNotIn("expected_head_sha", fis_promotion)
        self.assertEqual(len(fis_promotion["file_sha256"]), 47)
        self.assertEqual(set(fis_promotion["paths"]), set(fis_promotion["file_sha256"]))
        self.assertEqual(len(fis_promotion["paths"]), 47)
        self.assertEqual(fis_promotion["required_controls"], fis_review["required_controls"])
        for path, digest in fis_review["file_sha256"].items():
            if path == ".github/workflows/pr-qa.yml":
                self.assertEqual(fis_promotion["file_sha256"][path], "c9bd5139846d05fb47a7ab2a57cbd78dca3cfcd8fb75c7a590b5657e5974395b")
            else:
                self.assertEqual(fis_promotion["file_sha256"][path], digest)
        current["governance"]["critical_infrastructure_paths"].remove(fis_promotion)
        current["governance"]["critical_infrastructure_paths"].remove(fis_review)
        fis_size = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/fis.synergielms.com"
            and row.get("pr_number") == 30
        )
        current["one_time_baseline_alignments"].remove(fis_size)
        # This historical Fieldzilla snapshot also predates LMS PR #95's
        # separately tested, exact-head size allowance.
        lms_size = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/synergielms.com"
            and row.get("pr_number") == 95
        )
        current["one_time_baseline_alignments"].remove(lms_size)
        # The historical snapshot also predates LMS PR #96's exact-head
        # reconciliation size allowance.
        lms_reconciliation_size = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/synergielms.com"
            and row.get("pr_number") == 96
        )
        current["one_time_baseline_alignments"].remove(lms_reconciliation_size)
        # This historical snapshot also predates the separately bound LMS
        # development-to-staging promotion allowance.
        lms_staging_size = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/synergielms.com"
            and row.get("pr_number") == 97
        )
        current["one_time_baseline_alignments"].remove(lms_staging_size)
        # The historical Fieldzilla snapshot predates the separately tested
        # exact-content LMS staging-to-main size allowance.
        lms_main_size = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/synergielms.com"
            and row.get("pr_number") == 101
            and row.get("required_pr_body_marker") == "LMS-PR100-EXACT-PROMOTION-1aa7db5b"
        )
        current["one_time_baseline_alignments"].remove(lms_main_size)
        # The historical snapshot also predates the separately reviewed
        # FieldZilla PR #929 dashboard candidate authorization.
        dashboard_otp = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 929
        )
        current["one_time_baseline_alignments"].remove(dashboard_otp)
        # The separately reviewed PR #935 clinical release is not part of the
        # historical pre-audit snapshot either.
        clinical_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 935
        )
        current["one_time_baseline_alignments"].remove(clinical_release)
        # PR #938 is a separately reviewed bounded-memory successor to #935.
        streamed_clinical_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 938
        )
        current["one_time_baseline_alignments"].remove(streamed_clinical_release)
        # PR #957 has a separately reviewed, exact-source candidate window.
        nidaan_metric_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 957
        )
        self.assertEqual(
            (nidaan_metric_release["expected_head_sha"], nidaan_metric_release["expected_base_sha"]),
            (
                "4762aa41fba978516817e5161f1f099c340be544",
                "31b23702172e7eb27682d8c577cb685a426a7a02",
            ),
        )
        self.assertEqual(nidaan_metric_release["relaxations"], [])
        current["one_time_baseline_alignments"].remove(nidaan_metric_release)
        # PR #966 has its own exact-source dashboard candidate window.
        dashboard_visual_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 966
        )
        self.assertEqual(
            (dashboard_visual_release["expected_head_sha"], dashboard_visual_release["expected_base_sha"]),
            (
                "44afd49d05d150b3dcd6808dd24724f0642b7392",
                "e217853031a90ae876736477be5abe5447e0b140",
            ),
        )
        self.assertEqual(dashboard_visual_release["relaxations"], [])
        current["one_time_baseline_alignments"].remove(dashboard_visual_release)
        # PR #983 has a separately tested, exact-source preview candidate window.
        dashboard_preview_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 983
        )
        self.assertEqual(dashboard_preview_release["relaxations"], [])
        current["one_time_baseline_alignments"].remove(dashboard_preview_release)
        # PR #988 has a separately tested, exact-source chart candidate window.
        chart_readability_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 988
        )
        self.assertEqual(chart_readability_release["relaxations"], [])
        current["one_time_baseline_alignments"].remove(chart_readability_release)
        mobile_backend_release = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 974
        )
        self.assertEqual(mobile_backend_release["relaxations"], [])
        current["one_time_baseline_alignments"].remove(mobile_backend_release)
        # Dhansamvaad PR #89 has its own exact-head, size-only authorization.
        dhansamvaad_alignment = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1117288929
            and row.get("pr_number") == 89
        )
        self.assertEqual(dhansamvaad_alignment["relaxations"], ["diff_size"])
        current["one_time_baseline_alignments"].remove(dhansamvaad_alignment)
        # MyScholar PR #26 has its own exact-head, exact-base, size-only authorization.
        myscholar_alignment = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 986067390
            and row.get("pr_number") == 26
        )
        self.assertEqual(myscholar_alignment["relaxations"], ["diff_size"])
        current["one_time_baseline_alignments"].remove(myscholar_alignment)
        # FieldZilla alignment PRs #1287 and #1288 have their own exact-head, exact-base
        # size authorizations (changed_file_count and diff_size), consumed when they merge.
        for alignment_pr in (1287, 1288):
            alignment = next(
                row for row in current["one_time_baseline_alignments"]
                if row.get("repository_id") == 1315697868
                and row.get("pr_number") == alignment_pr
            )
            self.assertEqual(alignment["relaxations"], ["changed_file_count", "diff_size"])
            current["one_time_baseline_alignments"].remove(alignment)
        # FieldZilla CODEOWNERS normalisation PRs #1297 (staging) and #1298 (development) have
        # exact-head, exact-base, hash-bound CODEOWNERS-only overlays with no size relaxation,
        # consumed when they merge.
        for normalisation_pr in (1297, 1298):
            normalisation = next(
                row for row in current["one_time_baseline_alignments"]
                if row.get("repository_id") == 1315697868
                and row.get("pr_number") == normalisation_pr
            )
            self.assertEqual(normalisation["relaxations"], [])
            self.assertEqual(
                normalisation["source_overlay"]["allowed_paths"], [".github/CODEOWNERS"]
            )
            current["one_time_baseline_alignments"].remove(normalisation)
        # FieldZilla production promotion PR #284 has exact-head, exact-base, zero-relaxation
        # baseline and audited-chain records, consumed when the release completes.
        pr284 = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 284
        )
        self.assertEqual(pr284["relaxations"], [])
        current["one_time_baseline_alignments"].remove(pr284)
        # FieldZilla production promotion PR #1318: exact-head, exact-base, zero-relaxation.
        pr1318 = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 1318
        )
        self.assertEqual(pr1318["relaxations"], [])
        current["one_time_baseline_alignments"].remove(pr1318)
        pr1322 = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 1322
        )
        self.assertEqual(pr1322["relaxations"], [])
        current["one_time_baseline_alignments"].remove(pr1322)
        # FieldZilla production promotion PR #1348 (batch 2): exact-head, exact-base, zero-relaxation.
        pr1348 = next(
            row for row in current["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868
            and row.get("pr_number") == 1348
        )
        self.assertEqual(pr1348["relaxations"], [])
        current["one_time_baseline_alignments"].remove(pr1348)
        # Scholarship Intelligence PR #10 has its own separately tested exact-file exception.
        scholarship_exception = next(
            row for row in current["governance"]["critical_infrastructure_paths"]
            if row.get("repository") == "Synergie-ITCI/scholarship-ops-intelligence"
            and row.get("pr_number") == 10
        )
        current["governance"]["critical_infrastructure_paths"].remove(scholarship_exception)
        # So do its promotions, PR #12 and PR #13.
        for row in list(current["governance"]["critical_infrastructure_paths"]):
            if (row.get("repository") == "Synergie-ITCI/scholarship-ops-intelligence"
                    and row.get("pr_number") in (12, 13)):
                current["governance"]["critical_infrastructure_paths"].remove(row)
        # Bridgestone's reviewed per-site PHP settings file, pinned to exact bytes.
        self.assertEqual(
            current["verified_webserver_protections"].pop("Synergie-ITCI/bridgestone.synergieinsights.in"),
            {"public/.user.ini": "f79d629cfa869a29f7fdc18827fa25889fad15c9d1d5a44a8c7e19f52c1a81eb"},
        )
        self.assertEqual(current, previous)

        previous_sql = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_FINAL_AUDIT_BINDING}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        current_sql = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        old_sql = next(row for row in previous_sql if row.get("pr_number") == 712)
        new_sql = next(row for row in current_sql if row.get("pr_number") == 712)
        self.assertEqual(new_sql["expected_head_sha"], new["expected_head_sha"])
        normalized_sql = copy.deepcopy(new_sql)
        for field in ("expected_head_sha", "authorization_id", "purpose"):
            normalized_sql[field] = old_sql[field]
        self.assertEqual(normalized_sql, old_sql)
        current_sql[current_sql.index(new_sql)] = old_sql
        self.assertEqual([row for row in current_sql if row.get("pr_number") not in (284, 744, 1348, 786, 787, 791, 798, 835, 857, 865, 872, 889, 913, 915, 935, 938)], previous_sql)

    def test_historical_sql_review_preserves_audited_bytes_and_reviewer(self):
        proposed = json.loads(PROPOSAL.read_text())
        current = json.loads(subprocess.check_output(
            ["git", "show", f"{PRE_RUFF_REBIND}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        prior = json.loads(subprocess.check_output(
            ["git", "show", f"{SOURCE}:policy/audited-migration-authorizations.json"], cwd=ROOT,
        ))
        normalized = copy.deepcopy(current)
        normalized[normalized.index(proposed["sql"])] = proposed["previous_sql"]
        self.assertEqual(normalized, prior)
        for key in ("migration_path", "migration_sha256", "delete_fingerprints", "approved_reviewer"):
            self.assertEqual(proposed["sql"][key], proposed["previous_sql"][key])
        self.assertEqual(proposed["sql"]["expected_head_sha"], proposed["application_head_sha"])
        self.assertEqual(proposed["sql"]["expected_base_sha"], proposed["application_base_sha"])
        self.assertEqual(proposed["status"], "PROPOSED_NOT_APPROVED_NOT_ACTIVE")

    def test_format_overlay_changes_only_one_existing_reviewed_hash(self):
        proposal = json.loads((ROOT / "operations/fieldzilla-pr712-format-issuance/proposal.json").read_text())
        current = copy.deepcopy(proposal["baseline"]["source_overlay"])
        previous = proposal["previous_baseline"]["source_overlay"]
        path = "apps/api/tests/architecture/test_mobile_audit_baseline.py"
        self.assertEqual(set(current["paths"]), set(previous["paths"]))
        self.assertNotEqual(current["paths"][path]["candidate_sha256"],
                            previous["paths"][path]["candidate_sha256"])
        current["paths"][path] = previous["paths"][path]
        self.assertEqual(current, previous)
        self.assertEqual(proposal["baseline"]["allowed_effective_additions"] -
                         proposal["previous_baseline"]["allowed_effective_additions"], 24)
        self.assertEqual(proposal["baseline"]["expires_after"],
                         proposal["previous_baseline"]["expires_after"])

    def test_caller_rebind_adds_only_two_exact_base_paths_without_widening_caps(self):
        proposal = json.loads(
            (
                ROOT / "operations/fieldzilla-pr712-caller-base-issuance/proposal.json"
            ).read_text()
        )
        current = copy.deepcopy(proposal["baseline"]["source_overlay"])
        previous = proposal["previous_baseline"]["source_overlay"]
        extras = proposal["new_exact_base_paths"]
        self.assertEqual(
            extras,
            [
                "deploy/production/hosting/prepare_application_manifest.py",
                "deploy/production/hosting/test_prepare_application_manifest.py",
            ],
        )
        for path in extras:
            self.assertEqual(
                current["paths"].pop(path), {"source": "absent", "candidate": "base"}
            )
            current["allowed_paths"].remove(path)
        self.assertEqual(current, previous)
        for key in (
            "allowed_effective_additions",
            "allowed_changed_files",
            "minimum_changed_files",
            "expires_after",
            "relaxations",
        ):
            self.assertEqual(
                proposal["baseline"][key], proposal["previous_baseline"][key]
            )
        self.assertEqual(len(proposal["reviewed_deployment_paths_unchanged"]), 40)
        self.assertFalse(proposal["activation_authorized"])

    def test_final_rebind_adds_only_rehearsal_paths_bound_to_exact_base(self):
        proposal = json.loads((ROOT / "operations/fieldzilla-pr712-final-base-issuance/proposal.json").read_text())
        current = copy.deepcopy(proposal["baseline"]["source_overlay"])
        previous = proposal["previous_baseline"]["source_overlay"]
        extras = proposal["new_exact_base_paths"]
        self.assertEqual(len(extras), 13)
        self.assertEqual(extras, sorted(extras))
        self.assertTrue(all(path.startswith("deploy/production/hosting/rehearsal/") for path in extras))
        for path in extras:
            self.assertEqual(current["paths"].pop(path), {"source": "absent", "candidate": "base"})
            current["allowed_paths"].remove(path)
        self.assertEqual(current, previous)
        for key in ("allowed_effective_additions", "allowed_changed_files", "minimum_changed_files", "expires_after", "relaxations"):
            self.assertEqual(proposal["baseline"][key], proposal["previous_baseline"][key])
        self.assertEqual(proposal["sql"]["migration_sha256"], proposal["previous_sql"]["migration_sha256"])
        self.assertEqual(proposal["sql"]["delete_fingerprints"], proposal["previous_sql"]["delete_fingerprints"])
        self.assertFalse(proposal["activation_authorized"])

    def test_expired_review_renewal_preserves_exact_scope(self):
        proposal = json.loads((ROOT / "operations/fieldzilla-pr712-review-renewal/proposal.json").read_text())
        for current, previous, expiry_key in (
            (proposal["baseline"], proposal["previous_baseline"], "expires_after"),
            (proposal["sql"], proposal["previous_sql"], "expires_at"),
        ):
            stable = set(current) - {"issued_at", "authorization_id", expiry_key, "purpose", "required_pr_body_marker"}
            self.assertEqual({key: current[key] for key in stable}, {key: previous[key] for key in stable})
            self.assertEqual(previous[expiry_key], "2026-11-11T07:04:04Z")
            self.assertEqual(current[expiry_key], "2026-11-12T07:04:04Z")
            self.assertNotEqual(current["authorization_id"], previous["authorization_id"])
        self.assertEqual(proposal["status"], "PROPOSED_NOT_APPROVED_NOT_ACTIVE")
        self.assertFalse(proposal["activation_authorized"])

    def test_gitleaks_rebind_changes_only_exact_reviewed_hash_and_head(self):
        proposal = json.loads((ROOT / "operations/fieldzilla-pr712-gitleaks-head-issuance/proposal.json").read_text())
        current = copy.deepcopy(proposal["baseline"])
        previous = copy.deepcopy(proposal["previous_baseline"])
        path = ".gitleaksignore"
        self.assertEqual(proposal["changed_application_paths"], [path])
        self.assertEqual(current["source_overlay"]["paths"][path]["candidate_sha256"],
                         "df13693a489e9d5b778571a8973e89633acc79029f6154ea30f785afa6a98c77")
        self.assertNotEqual(current["source_overlay"]["paths"][path],
                            previous["source_overlay"]["paths"][path])
        current["source_overlay"]["paths"][path] = previous["source_overlay"]["paths"][path]
        for key in ("expected_head_sha", "issued_at", "authorization_id", "required_pr_body_marker", "purpose"):
            current[key] = previous[key]
        self.assertEqual(current, previous)
        current_sql = copy.deepcopy(proposal["sql"])
        previous_sql = proposal["previous_sql"]
        for key in ("expected_head_sha", "issued_at", "authorization_id", "purpose"):
            current_sql[key] = previous_sql[key]
        self.assertEqual(current_sql, previous_sql)
        self.assertFalse(proposal["activation_authorized"])
