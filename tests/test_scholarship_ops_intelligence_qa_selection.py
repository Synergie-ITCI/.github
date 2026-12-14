"""Scholarship Ops Intelligence resolves to the new scoped finding-waiver release;
no other repository's selection changes."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from release_pin import resolve_consumer_release

PREVIOUS_SELECTION = {
    "Synergie-ITCI/BDPP": {"release": "pr-qa-v1-rc218", "commit": "ec03dcee66773539100b286afe530f6700c0bd50"},
    "Synergie-ITCI/Castrol": {"release": "pr-qa-v1-rc420", "commit": "f73e5ecbd9ffcfea2b4e90e3753826da7f4abff0"},
    "Synergie-ITCI/csr-intelligence-engine": {"release": "pr-qa-v1-rc227", "commit": "854c27f46e9c827b6d75d2dfa5282dffbbd5af92"},
    "Synergie-ITCI/programme-management-platform": {"release": "pr-qa-v1-rc294", "commit": "cbe53c5dbc19b2adf3420aad0daf1197d0ae2cb4", "protected_main_selection": True},
    "Synergie-ITCI/fis.synergielms.com": {"release": "pr-qa-v1-rc413", "commit": "aae965179bbde399484b23bbd3760b2614aca1fe"},
    "Synergie-ITCI/synergielms.com": {"release": "pr-qa-v1-rc439", "commit": "9c86aa7c055f788a561d5514245a6c53dcb55002"},
    "Synergie-ITCI/mobilekids.synergieinsights.in": {"release": "pr-qa-v1-rc405", "commit": "066b67650e6852ab67d645f9c91d593e96ad817d"},
    "Synergie-ITCI/scholarships": {"release": "pr-qa-v1-rc543", "commit": "8d8e807690088736add8f75ec9c7951cd57d8e6c"},
    "Synergie-ITCI/saksham": {"release": "pr-qa-v1-rc552", "commit": "a1deff0514f521ed76b2cd8eabd8ce27b233aa9d"},
    "Synergie-ITCI/muskaan": {"release": "pr-qa-v1-rc549", "commit": "f122b448fd3173fc4b3354b568013e22bddd06d6"},
    "Synergie-ITCI/Vlsipl": {"release": "pr-qa-v1-rc551", "commit": "4914aa368eb3211ce9a809e03a213673a79253ca"},
    "Synergie-ITCI/LoginSSO": {"release": "pr-qa-v1-rc554", "commit": "c063975e61df6e8f6612948078921d65921056d1"},
    "Synergie-ITCI/scholarship-ops-intelligence": {"release": "pr-qa-v1-rc555", "commit": "83b608cacbe91350a8b5bbbd600652497ec989bf"},
}


class ScholarshipOpsIntelligenceQaSelectionTests(unittest.TestCase):
    def test_exact_consumer_selection(self):
        manifest = json.loads((ROOT / "policy/framework-releases.json").read_text())
        with patch("release_pin.verify_bound_release") as verify:
            release, entry = resolve_consumer_release(manifest, "Synergie-ITCI/scholarship-ops-intelligence")
        self.assertEqual(release, "pr-qa-v1-rc556")
        self.assertEqual(entry, {"commit": "f8893eae47375ff51cebf87c51edd6638226b6c8"})
        verify.assert_called_once()
        self.assertEqual(verify.call_args.args[:2], (release, entry["commit"]))

    def test_no_other_repository_selection_changed(self):
        manifest = json.loads((ROOT / "policy/framework-releases.json").read_text())
        current = manifest["consumer_release_selection"]["repositories"]
        for repository, expected in PREVIOUS_SELECTION.items():
            if repository == "Synergie-ITCI/scholarship-ops-intelligence":
                continue
            self.assertEqual(
                current[repository], expected,
                f"{repository}'s PR-QA release selection must not change while scoping this activation",
            )
        self.assertEqual(
            set(current) - {"Synergie-ITCI/scholarship-ops-intelligence"},
            set(PREVIOUS_SELECTION) - {"Synergie-ITCI/scholarship-ops-intelligence"},
            "no repository may be added or removed by this change",
        )


if __name__ == "__main__":
    unittest.main()
