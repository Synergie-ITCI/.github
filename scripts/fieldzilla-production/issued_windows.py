"""Execution-time expiry/revocation check; never issues or relaxes QA policy.

QA remains authoritative for content, SQL fingerprints and dependencies. This
extra execution guard prevents a previously green run from extending the life
of its centrally issued, exact-PR review records.
"""

import base64
import hashlib
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from execution_gate import REPOSITORY
from merge_metadata_recovery import verify_merge_metadata_recovery

ROOT = Path(__file__).resolve().parents[2]
PR1007_API_FILES = frozenset({
    "apps/api/app/modules/identity_access/repository.py",
    "apps/api/app/modules/identity_access/service.py",
    "apps/api/app/modules/photo_evidence/quality.py",
    "apps/api/app/modules/photo_evidence/repository.py",
    "apps/api/app/modules/photo_evidence/review.py",
    "apps/api/tests/architecture/test_admin_invitation_contracts.py",
    "apps/api/tests/architecture/test_photo_evidence_review_labelling_foundation.py",
    "apps/api/tests/unit/test_photo_review_scope.py",
    "docs/operations/nidaan-medical-photo-access.md",
})
PR1007_API_HEAD = "3a4d4c18947bd5a866719bfd39cfbf1c7c73447d"
PR1007_API_BASE = "7a789447796d3c1e026d7535a0f7742f2f8e4f55"
PR1007_API_MERGE = "3733b0568812462683b8131903a9495b7b8e6eb8"
PR1007_QA_RELEASE = "pr-qa-v1-rc497"
PR1007_QA_SHA = "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8"
PR1007_QA_RUN = 47062940009
PR1007_QA_ARTIFACT = 15698111523
PR1007_QA_ARCHIVE = "a699765860d91e263b3ce168056ffbef04753b5d32d75ff8926c934a5733ca2a"
PR1005_ADMIN_FILES = frozenset({
    "apps/admin-web/src/analytics/FieldPerformancePanel.test.tsx",
    "apps/admin-web/src/analytics/FieldPerformancePanel.tsx",
    "apps/admin-web/src/analytics/RiskBreakdown.test.tsx",
    "apps/admin-web/src/analytics/RiskBreakdown.tsx",
    "apps/admin-web/src/analytics/widgets.test.tsx",
    "apps/admin-web/src/analytics/widgets.tsx",
    "apps/admin-web/src/styles.css",
    "docs/nidaan-dashboard-visual-layouts.json",
})
PR1005_ADMIN_HEAD = "235d86ffcadd8a631fb78b99bb53972bea773d6e"
PR1005_ADMIN_BASE = "0e2c70e4db13d4060a801d3db8bfd37fa8dd6cee"
PR1005_ADMIN_MERGE = "7a789447796d3c1e026d7535a0f7742f2f8e4f55"
PR1005_QA_RELEASE = "pr-qa-v1-rc500"
PR1005_QA_SHA = "8f698fc846262d1e55f7683d387681ee81fdbb66"
PR1005_QA_RUN = 47049166076
PR1005_QA_ARTIFACT = 15692780366
PR1005_QA_ARCHIVE = "038157a952bc44b80f74233b5b61242a00f2b855ca8a249ab885a8ea69bd9778"
PR1023_DASHBOARD_FILES = frozenset({
    "apps/admin-web/src/analytics/AnalyticsDashboard.tsx",
    "apps/admin-web/src/analytics/DashboardPreview.test.tsx",
    "apps/admin-web/src/analytics/DashboardPreview.tsx",
    "apps/admin-web/src/analytics/DashboardSetup.tsx",
    "apps/admin-web/src/analytics/RiskBreakdown.test.tsx",
    "apps/admin-web/src/analytics/RiskBreakdown.tsx",
    "apps/admin-web/src/analytics/chartOptions.test.ts",
    "apps/admin-web/src/analytics/chartOptions.ts",
    "apps/admin-web/src/analytics/types.ts",
    "apps/admin-web/src/analytics/widgets.test.tsx",
    "apps/admin-web/src/analytics/widgets.tsx",
    "apps/admin-web/src/styles.css",
    "apps/api/app/modules/reporting/dashboard_config.py",
    "apps/api/tests/unit/test_dashboard_analytics.py",
    "docs/nidaan-dashboard-visual-layouts.json",
})
PR1023_DASHBOARD_HEAD = "d74bd2d55e3e66923b7759a77dac476550aea52f"
PR1023_DASHBOARD_BASE = "68c54e032df1d04030a677291756ca3c6cfbe4e0"
PR1023_DASHBOARD_MERGE = "8b28ff26cba8e54ca61e156004621b46bb7c1156"
PR1023_QA_RELEASE = "pr-qa-v1-rc497"
PR1023_QA_SHA = "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8"
PR1023_QA_RUN = 47141331189
PR1023_QA_ARTIFACT = 15743778340
PR1023_QA_ARCHIVE = "dbe5ede4b1b13d8034b05810a5e3264ab3c1db30c7a7be806b8cec26bedcfcb4"
PR1023_QA_WORKFLOW_SHA = "8a501b85d6f540ca39216a9dccaf677578b0291e"
PR1026_FILTER_FILES = frozenset({
    "apps/admin-web/src/App.test.tsx",
    "apps/admin-web/src/App.tsx",
    "apps/admin-web/src/clinicalOperations.test.tsx",
    "apps/admin-web/src/clinicalOperations.tsx",
    "apps/admin-web/src/components.test.tsx",
    "apps/admin-web/src/components.tsx",
    "apps/admin-web/src/photoEvidenceReview.test.tsx",
    "apps/admin-web/src/photoEvidenceReview.tsx",
    "apps/admin-web/src/styles.css",
    "apps/admin-web/src/tenantAdministration.tsx",
    "apps/api/app/modules/beneficiaries/api.py",
    "apps/api/app/modules/beneficiaries/repository.py",
    "apps/api/app/modules/cases/api.py",
    "apps/api/app/modules/cases/repository.py",
    "apps/api/app/modules/clinical/api.py",
    "apps/api/app/modules/households/api.py",
    "apps/api/app/modules/households/repository.py",
    "apps/api/app/modules/photo_evidence/api.py",
    "apps/api/app/modules/photo_evidence/repository.py",
    "apps/api/app/modules/photo_evidence/review.py",
    "apps/api/app/modules/submissions/api.py",
    "apps/api/app/modules/submissions/repository.py",
    "apps/api/tests/api/test_photo_evidence_api.py",
    "apps/api/tests/architecture/test_photo_evidence_review_labelling_foundation.py",
    "apps/api/tests/unit/test_acceptance_record_isolation.py",
    "apps/api/tests/unit/test_clinical_scope.py",
    "apps/api/tests/unit/test_photo_review_asset_lookup.py",
    "apps/api/tests/unit/test_photo_review_scope.py",
    "apps/api/tests/unit/test_resource_list_filter_scope.py",
})
PR1026_FILTER_HEAD = "df3da189ef486f315b301c135ad5bdd122db3e34"
PR1026_FILTER_BASE = "735a5f4165fd3baca8e7aa7cbe407175cecc0351"
PR1026_FILTER_MERGE = "0eeb6ecac6294f82f32f6ff6494dc12586994fac"
PR1026_QA_RELEASE = "pr-qa-v1-rc497"
PR1026_QA_SHA = "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8"
PR1026_QA_RUN = 47168253626
PR1026_QA_ARTIFACT = 15757756213
PR1026_QA_ARCHIVE = "9ff679a6538eeaf98303f828af5c06d9363c172bdff632ce6642b156d32eda82"
PR1026_QA_WORKFLOW_SHA = "dda2fddff51857188e42cea0a26ca564efe3e644"
PR1042_FONT_FILES = frozenset({
    "apps/admin-web/package-lock.json",
    "apps/admin-web/package.json",
    "apps/admin-web/public/font-licenses/FjallaOne-OFL.txt",
    "apps/admin-web/public/font-licenses/IBMPlexMono-OFL.txt",
    "apps/admin-web/public/font-licenses/SourceSans3-OFL.txt",
    "apps/admin-web/src/styles.css",
})
PR1042_FONT_HEAD = "330501a3d1a7b4fc79f7716450a1ffa34ab4b5e8"
PR1042_FONT_BASE = "6201770cb73295c19c06e1ec7b590eb73f6a0acc"
PR1042_FONT_MERGE = "9179030ddfb34de96dc47709a0f7cba34c51d7c3"
PR1042_QA_RUN = 47269595593
PR1042_QA_ARTIFACT = 15811160385
PR1042_QA_ARCHIVE = "302875336c47ab44bd3ce112670979a7579592d505d801d4bc7d899ba58e796f"
PR1042_QA_WORKFLOW_SHA = "56142832669a54a969df988a91fca73984596b4e"
SQL_FREE_PRODUCTION_SOURCE = "08026deb18c37ec3dcb845abca93209625a2fc88"
SQL_FREE_PRODUCTION_BASE = "0e6ab78dfeeb8348a9c3ab0c097e4989e4468fce"
SQL_FREE_PRODUCTION_MIGRATION = "apps/api/alembic/versions/20261113_0074_tenant_bootstrap_owner_rls.py"
SQL_FREE_PRODUCTION_MIGRATION_SHA256 = "3f3650808b57bedbe2f339278a98c03226a3af9c16af22cd4d612a9af7d6b3cf"
SQL_FREE_UPDATE_SOURCE = "7ab72476c96b853a6c18a5b91223622fbba9e173"
SQL_FREE_UPDATE_BASE = "52ae1bedaffe089f611048e13199dfaaa769d553"
SQL_FREE_PR783_SOURCE = "2817ab3ad079e7795ca723e9cd6fbbc705f2bc8f"
SQL_FREE_PR783_BASE = "79b9676aac733a9a78a6901af48e76fa93688828"
SQL_FREE_PR802_SOURCE = "b55cf18a881c1722d307cac4c04114667e8379ea"
SQL_FREE_PR802_BASE = "cfbdc0e4d5ac2478ea33befff657e23570507e48"
SQL_FREE_PR804_SOURCE = "0d82540f4e2ca19a5edceea34d78728fea57fa46"
SQL_FREE_PR804_BASE = "254484811fe33ddcaa6c8bd5a105f76d8384d6eb"
SQL_FREE_PR806_SOURCE = "670b7482120cda2375fad491a270e0b00f833450"
SQL_FREE_PR806_BASE = "aa23b1b0bebbf4c5bf5dadc768e38a049e6b07d0"
SQL_FREE_PR808_SOURCE = "5d92dd585eda25391297bfd9d408c585f556a4d6"
SQL_FREE_PR808_BASE = "bd9b3bd3d6b0fa4d7e27448e09a674de3c601aa0"
SQL_FREE_PR811_SOURCE = "410badf52529ace7a7e05295f012c8ff6b50be3a"
SQL_FREE_PR811_BASE = "6a41100ee099ee7f0ed1d12ca222c4df7dcd704d"
SQL_FREE_PR814_SOURCE = "6b2b91e65452a705ae856678dfda1441f8377c6e"
SQL_FREE_PR814_BASE = "8ebd9e87912aa134d00462e08d9fdc757a3cb98b"
SQL_FREE_PR816_SOURCE = "d0760117e67cdff1c9b7aa9de7920533da4a35eb"
SQL_FREE_PR816_BASE = "85ee72c6e93a53411db87607dbb171aec638a149"
SQL_FREE_PR819_SOURCE = "59e520f20481ed2cc192d1c9a0ba569d480a5e90"
SQL_FREE_PR819_BASE = "ea29a5727ae4ac81b3c5aa6f2bad91eac1d546df"
SQL_FREE_PR841_SOURCE = "42730e5659959ba708fcfea4d37c80edde71fc9f"
SQL_FREE_PR841_BASE = "8646fe3583dfdd4985ec6e13fbb5c01fa7bdfb4d"
SQL_FREE_PR844_SOURCE = "a4389d10fc8fde01b2b940ce912d748457901e8e"
SQL_FREE_PR844_BASE = "99286a60b4b0e21ca6431d6d5b8708d55ec884d6"
SQL_FREE_PR853_SOURCE = "bfd3315a3847e3723940ec8548852d4e9c4c43fa"
SQL_FREE_PR853_BASE = "e36a5eefeb2c940c7b7807963273fed5ebcdc27b"
SQL_FREE_PR861_SOURCE = "541489c4d4645c73a8103e08e152b6eda380e16a"
SQL_FREE_PR861_BASE = "a28b22e427f929b95b394d1524a8712a1e24bd74"
SQL_FREE_UPDATE_REVISIONS = ["20260909_0041", "20261113_0074"]
SQL_FREE_PR802_REVISIONS = ["20260909_0041", "20261117_0077"]
SQL_FREE_PR841_REVISIONS = ["20260909_0041", "20261121_0078"]
SQL_FREE_PR861_REVISIONS = ["20260909_0041", "20261123_0079"]
SQL_FREE_PR893_SOURCE = "2ca496646c82ea82a3d3b60de9e8ed4e225e4316"
SQL_FREE_PR893_BASE = "29124c8a6b7b039c493ce74fb13e5158c84779ca"
SQL_FREE_PR893_REVISIONS = ["20260909_0041", "20261128_0082"]
PR893_MERGE = "08b9c6b49715362fa2f9148cd965cd37d13141eb"
PR915_SOURCE = "a4488b59f7a58e92195abb6e1196a8a1bcb9240a"
PR915_BASE = "7a3d88fc734398de6aa0f75c564e2e847057cdf7"
PR915_MERGE = "b42e5db02451b11f25de95c5fd0cd3bb3442ff06"
PR915_MIGRATION = "apps/api/alembic/versions/20261130_0083_dashboard_aggregate_export.py"
PR915_MIGRATION_SHA256 = "e4fcfdf0295f7e4e150d29d33aa931c273ffd9432f06fe0b006721ab86c57789"
PR923_SOURCE = "c02a430e18a7f1caaf9e8ace7d8a9a7e991b30e8"
PR923_BASE = "05284504c9d14d8d909c66b6677b77828ef484aa"
PR923_MERGE = "8f1b1d0db144bdaa46d0175934cc22cf390bba7e"
PR923_REVISIONS = ["20260909_0041", "20261130_0083"]
PR929_SOURCE = "62524b28e24605f68f63a6c4a6d51886f98bf179"
PR929_BASE = "8438a407d843fa614d647bb0278bbc4d32fa1c83"
PR929_MERGE = "b9250ebec78cba1e547a871c181a32ea4fc7b9d6"
PR929_REVISIONS = ["20260909_0041", "20261130_0083"]
PR957_SOURCE = "4762aa41fba978516817e5161f1f099c340be544"
PR957_BASE = "31b23702172e7eb27682d8c577cb685a426a7a02"
PR957_MERGE = "c5104868b5b72e5eaa012e5cac38fd1719d7079f"
PR957_REVISIONS = ["20260909_0041", "20261201_0084"]
PR966_SOURCE = "44afd49d05d150b3dcd6808dd24724f0642b7392"
PR966_BASE = "e217853031a90ae876736477be5abe5447e0b140"
PR966_MERGE = "03acee5f1f8f548f401a99d61f3d733d80edcda1"
PR966_REVISIONS = PR957_REVISIONS
PR983_SOURCE = "a374e017873ee0ba2a230a6fea6577cbbc61df49"
PR983_BASE = "caa81ac95920cec36fb9022d4d1418f458f15fea"
PR983_MERGE = "ac8444afe57952477ec3f19a6e7161e358c8be6d"
PR983_REVISIONS = PR957_REVISIONS
PR988_SOURCE = "a3f0e75aa6bded702a8f8b3bbdd5c7b764d7218f"
PR988_BASE = "da393efb0c28cd43384c5369a503394670cdd401"
PR988_MERGE = "0c9fca69552487169863e0044e762302cbdd6a45"
PR988_REVISIONS = PR957_REVISIONS
PR974_SOURCE = "d87e6471d98bbcb5c72d5981dfdc516d01d54d57"
PR974_BASE = "67c0a83b81b5c01043212ea0787fddac0ec9d7d2"
PR974_MERGE = "118203cc1d9ddf3c9c306c8fc28a82545555aefd"
PR974_REVISIONS = PR957_REVISIONS
PR935_SOURCE = "1d3808784bb680865b191270216bdf8adf9aee12"
PR935_BASE = "afb04094cb244f3eb71e458e1905b99ba5846ef0"
PR935_MERGE = "c17b8bee0b9bdd8eed6acd57681411b20cfe6812"
PR935_MIGRATION = "apps/api/alembic/versions/20261201_0084_nidaan_score_corrections.py"
PR935_MIGRATION_SHA256 = "b3b6cd03551355414a880b6f41fddbd94d2172f0bb8f4fc485ba5c67cc2322e3"
PR938_SOURCE = "3f59300c6168e4251e44c2657738fb0c4c94d3b6"
PR938_BASE = "5780d538c7d7644a7a596b6caece4711c7cab695"
PR938_MERGE = "64146d2a964541e0a5cafd9e0074e1d09b0bd43f"
PR938_FILES = {
    "apps/api/scripts/reconcile_nidaan_scores.py",
    "apps/api/tests/unit/test_nidaan_reconciliation_stream.py",
}
# Legacy reference only. It is NOT a gate any more: a routine SQL-free release binds
# the live revisions it attests (before == after) and must not need a central code
# change every time a reviewed migration ships. Kept so exact-PR history and tests
# that import it keep working.
CURRENT_PRODUCTION_REVISIONS = ["20260909_0041", "20261221_0110"]
REVISION_ID = re.compile(r"[0-9]{8}_[0-9]{4}")
UUID_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_ORDINARY_RELEASE_WINDOW = timedelta(hours=24)
SQL_FREE_UPDATE_BINDINGS = {
    780: (SQL_FREE_UPDATE_SOURCE, SQL_FREE_UPDATE_BASE, SQL_FREE_UPDATE_REVISIONS),
    783: (SQL_FREE_PR783_SOURCE, SQL_FREE_PR783_BASE, SQL_FREE_UPDATE_REVISIONS),
    802: (SQL_FREE_PR802_SOURCE, SQL_FREE_PR802_BASE, SQL_FREE_PR802_REVISIONS),
    804: (SQL_FREE_PR804_SOURCE, SQL_FREE_PR804_BASE, SQL_FREE_PR802_REVISIONS),
    806: (SQL_FREE_PR806_SOURCE, SQL_FREE_PR806_BASE, SQL_FREE_PR802_REVISIONS),
    808: (SQL_FREE_PR808_SOURCE, SQL_FREE_PR808_BASE, SQL_FREE_PR802_REVISIONS),
    811: (SQL_FREE_PR811_SOURCE, SQL_FREE_PR811_BASE, SQL_FREE_PR802_REVISIONS),
    814: (SQL_FREE_PR814_SOURCE, SQL_FREE_PR814_BASE, SQL_FREE_PR802_REVISIONS),
    816: (SQL_FREE_PR816_SOURCE, SQL_FREE_PR816_BASE, SQL_FREE_PR802_REVISIONS),
    819: (SQL_FREE_PR819_SOURCE, SQL_FREE_PR819_BASE, SQL_FREE_PR802_REVISIONS),
    841: (SQL_FREE_PR841_SOURCE, SQL_FREE_PR841_BASE, SQL_FREE_PR841_REVISIONS),
    844: (SQL_FREE_PR844_SOURCE, SQL_FREE_PR844_BASE, SQL_FREE_PR841_REVISIONS),
    853: (SQL_FREE_PR853_SOURCE, SQL_FREE_PR853_BASE, SQL_FREE_PR841_REVISIONS),
    861: (SQL_FREE_PR861_SOURCE, SQL_FREE_PR861_BASE, SQL_FREE_PR861_REVISIONS),
    893: (SQL_FREE_PR893_SOURCE, SQL_FREE_PR893_BASE, SQL_FREE_PR893_REVISIONS),
    923: (PR923_SOURCE, PR923_BASE, PR923_REVISIONS),
    929: (PR929_SOURCE, PR929_BASE, PR929_REVISIONS),
    957: (PR957_SOURCE, PR957_BASE, PR957_REVISIONS),
    966: (PR966_SOURCE, PR966_BASE, PR966_REVISIONS),
    983: (PR983_SOURCE, PR983_BASE, PR983_REVISIONS),
    988: (PR988_SOURCE, PR988_BASE, PR988_REVISIONS),
    974: (PR974_SOURCE, PR974_BASE, PR974_REVISIONS),
}
PR787_SOURCE = "a6e35a7ad36fbc21417a8575bb723a7948a5e8c7"
PR787_BASE = "739fd2759b949e3228affb69cd090b64613b159a"
PR786_HEAD = "2b0753f08aaabdacb780d1abd35fc2d5e80bc181"
PR786_BASE = "576fba59c0d5958cb623351b29201b4d4aef589c"
PR786_TREE = "5af21a0fe5f9d89a7d96dd1d50230318e67a63d2"
PR787_MIGRATION = "apps/api/alembic/versions/20261116_0075_operational_role_permissions.py"
PR787_MIGRATION_SHA256 = "2432a1c42d5a8a65e4e5f67f1535450d77526edaa25c1bb2d96761daae967dc4"
PR787_FILES = {
    ".github/workflows/fieldzilla-production-hosting.yml",
    "deploy/production/hosting/prepare_application_manifest.py",
    "deploy/production/hosting/test_prepare_application_manifest.py",
}
PR791_SOURCE = "8821f317a4316ec7bca639ac7b6d22e9f903cfd9"
PR791_BASE = "a1b883710bdd37ce915901dcfa86a837733a7b7b"
PR791_MIGRATION = "apps/api/alembic/versions/20261117_0076_tenant_owner_operational_delegation.py"
PR791_MIGRATION_SHA256 = "30bea9f387d9d9e50304a8e8f3dac1db7bb6e7adeda092d896b023c37c3b8681"
PR835_SOURCE = "54069e56d92bfc4546d924c7963e23db4a24e439"
PR835_BASE = "d63120d3a4664b163e5871aaf40eab6ad361af40"
PR835_MIGRATION = "apps/api/alembic/versions/20261121_0078_password_reset_tenant_lookup_rls.py"
PR835_MIGRATION_SHA256 = "e2e6991cc2f2807942b8e37d9d0f2ae65087f084f3694805426dfdb66b88cf35"
PR857_SOURCE = "e1c5f8ecdc4e5e791580cf0b5a81daf19f79a8f9"
PR857_BASE = "601fd19e8fef1a93e3881cca0d0b28423d4d360b"
PR857_MIGRATION = "apps/api/alembic/versions/20261123_0079_team_reporting_relationships.py"
PR857_MIGRATION_SHA256 = "1d0252e6d44e16f48d2974eff7bebb6b7d30f46098933681e4cdf6d1ad2da256"
PR865_SOURCE = "5b7f9551b7f388e67578a06c784a0303ac63b8b9"
PR865_BASE = "74cece4e62866ebb514efed623866d431f0e3939"
PR865_MIGRATION = "apps/api/alembic/versions/20261125_0080_dashboard_configuration.py"
PR865_MIGRATION_SHA256 = "49ae1d5be93654f0fa4a913bb4bd602658e5a963d2f09f5cbe43dad8e13fab60"
PR835_FILES = {
    PR835_MIGRATION,
    "apps/api/docs/password-reset-migration-0078.md",
    "apps/api/tests/architecture/test_password_management_contracts.py",
}
PR791_SQL_REVIEW = "50e42152-16ec-43c3-8bce-b8df5f4f10cf"
PR798_SOURCE = "ee2b975c9c5a4881d71c6cd46d17af4e2f33aeae"
PR798_BASE = "4c31546a984e3bda42d52b11a2ce268989991eab"
PR798_MERGE = "42566a33d50b9a0924b89e7603857446858703cb"
PR797_HEAD = "fd220a932b07a466ceb400d56ebcf22e6c06653c"
PR796_HEAD = "e080a80d6b1c6e3059d003a939e8c117134e7951"
PR794_HEAD = "0352baa1de50b44050e6061b028edc29995faa3f"
PR794_BASE = "35c22710266b12d595c83e37c4bd7249e94077ce"
PR794_MERGE = "2bb27d09cd8f9643ccc1fc75d3775753798e9dab"
PR796_MERGE = "4444cd46683eac6350e54336796610b82c5b6f82"
PR794_TREE = "828f27b5c1eee6862590adc22e751f3731274d6f"
PR796_TREE = "8d5087bf59c700e7f00ff88d6a70a778323596f4"
PR797_TREE = "7bd0d2cb95fb2c8a83265de8382e00d844b3fc6e"
PR798_TREE = "b2b70f169808e4d04a321049a3982c256caae995"
PR798_SQL_REVIEW = "b0f5dab9-3c63-4273-a8cb-4ca891f7c8ee"
PR798_REVIEWED_FILES = {
    "apps/api/alembic/versions/20261117_0077_mother_schema_bridge.py": "ce13743006d75236e47706abb27419388f85889d30a5bf94ae0bfd1c652ce5aa",
    "apps/api/alembic/versions/20261117_0076_tenant_owner_operational_delegation.py": PR791_MIGRATION_SHA256,
    "apps/api/alembic/production_bridge/otp_policy.py": "d996aab759d75bed5f93831f71163129a7deffdfd692dbc30f9cb8ad054bb71d",
    "apps/api/alembic/production_bridge/policy_correction_audit.py": "484242306a3ea50e7cc4015edd0b6a687f458a5558af82217cbdbedc053e20c5",
    "apps/api/alembic/production_bridge/production_baseline.py": "adebe0a50757125c18db47bebff23956ae85558a065151c77e94126908d0be0b",
    "apps/api/alembic/production_bridge/role_permissions.py": "376ac7a3d0cf0dc1dfe032739b4dc398f3e48e0c162908a408cca8093633d572",
}
sys.path.insert(0, str(ROOT / "pr-qa"))
from baseline_authorization import schema_errors


def legacy_sql_free_update(manifest):
    """Exact historical per-PR SQL-free bindings. Frozen: never extend this table."""
    source_and_base = SQL_FREE_UPDATE_BINDINGS.get(manifest.get("promotion_pr"))
    return (
        manifest.get("scope") == "production"
        and manifest.get("operation") == "rollout"
        and source_and_base is not None
        and manifest.get("base_sha") == source_and_base[1]
        and manifest.get("application", {}).get("source_sha") == source_and_base[0]
        and manifest.get("review_authorizations", {}).get("sql") is None
        and manifest.get("database") == {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": source_and_base[2],
            "after": source_and_base[2],
        }
    )


def is_sql_free_update(manifest):
    """Keep the current DB only for a bounded SQL-free release (legacy or generic)."""
    if legacy_sql_free_update(manifest):
        return True
    authorizations = manifest.get("review_authorizations")
    application = manifest.get("application")
    database = manifest.get("database")
    return (
        manifest.get("scope") == "production"
        and manifest.get("operation") == "rollout"
        and type(manifest.get("promotion_pr")) is int
        and manifest["promotion_pr"] > 0
        and isinstance(manifest.get("base_sha"), str)
        and re.fullmatch(r"[0-9a-f]{40}", manifest["base_sha"]) is not None
        and isinstance(application, dict)
        and isinstance(application.get("source_sha"), str)
        and re.fullmatch(r"[0-9a-f]{40}", application["source_sha"]) is not None
        and application["source_sha"] != manifest["base_sha"]
        and isinstance(authorizations, dict)
        and set(authorizations) == {"baseline", "sql"}
        # A baseline record is optional here: it is only needed when QA itself used
        # an alignment, and that is enforced separately against the immutable QA
        # report. A malformed identifier still fails closed.
        and (
            authorizations["baseline"] is None
            or (
                isinstance(authorizations["baseline"], str)
                and UUID_ID.fullmatch(authorizations["baseline"]) is not None
            )
        )
        and (authorizations["sql"] is None or (isinstance(authorizations["sql"], str) and authorizations["sql"].startswith("release:")))
        and isinstance(database, dict)
        and set(database) == {"name", "role", "before", "after"}
        and database["name"] == "fieldzilla_production"
        and database["role"] == "pmp_fieldzilla_prod_migrator"
        # No schema change: the revision set the executor attests live before and
        # after is the same. SQL freedom of the diff is proved separately by
        # verify_no_changed_sql, and the executor re-attests the live database.
        and revisions_unchanged(database)
    )


def revisions_unchanged(database):
    before, after = database.get("before"), database.get("after")
    return (
        isinstance(before, list)
        and before == after
        and 0 < len(before) <= 8
        and len(set(before)) == len(before)
        and all(
            isinstance(row, str) and REVISION_ID.fullmatch(row) is not None
            for row in before
        )
    )


def verify_ordinary_release_window(manifest, *, now=None):
    """Bound an ordinary release that needs no centrally issued record.

    The record normally carries a 24-hour window. Without one, the execution
    window itself must still be in the future and no longer than that.
    """
    now = now or datetime.now(UTC)
    try:
        end = datetime.fromisoformat(manifest["expires_at"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Execution window is missing or malformed") from error
    if now.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("Execution window must include a timezone")
    if not now < end <= now + MAX_ORDINARY_RELEASE_WINDOW:
        raise ValueError("Execution window must be in the future and at most 24 hours")


def verify_no_changed_sql(manifest, *, api):
    """Bind SQL-free publication or an exact reviewed production rollout."""
    scope = manifest.get("scope")
    if scope == "production" and not is_sql_free_update(manifest):
        # PR743's reviewed additive RLS migration is inherited by the exact
        # PR772 image. No other production source or DB transition may use this
        # exception to the existing exact-PR SQL-review requirement.
        database = manifest.get("database", {})
        if (
            not isinstance(database, dict)
            or manifest.get("promotion_pr") != 772
            or manifest.get("base_sha") != SQL_FREE_PRODUCTION_BASE
            or manifest.get("application", {}).get("source_sha") != SQL_FREE_PRODUCTION_SOURCE
            or database.get("before") != ["20260909_0041", "20261109_0073"]
            or database.get("after") != ["20260909_0041", "20261113_0074"]
        ):
            raise ValueError("SQL-free production rollout binding differs")
        content = api(
            f"repos/{REPOSITORY}/contents/{SQL_FREE_PRODUCTION_MIGRATION}"
            f"?ref={SQL_FREE_PRODUCTION_SOURCE}"
        )
        if content.get("type") != "file" or content.get("encoding") != "base64":
            raise ValueError("Reviewed production migration source is unavailable")
        encoded = content.get("content", "")
        if not isinstance(encoded, str) or len(encoded) > 65536:
            raise ValueError("Reviewed production migration source is oversized")
        migration = base64.b64decode(encoded.replace("\n", ""), validate=True)
        if hashlib.sha256(migration).hexdigest() != SQL_FREE_PRODUCTION_MIGRATION_SHA256:
            raise ValueError("Reviewed production migration bytes differ")
    elif scope not in {"production", "production-images"}:
        raise ValueError("Only image publication or the exact reviewed rollout may omit SQL review")
    if manifest.get("scope_baseline_sha") is not None:
        # The release PR itself carries no change: the changed files are those of the exact
        # baseline..source span, read once and never truncated. No SQL or migration may be among them.
        from candidate_scope import candidate_files, verify_scope_baseline

        verify_scope_baseline(manifest, api=api)
        names = candidate_files(api, manifest["scope_baseline_sha"], manifest["application"]["source_sha"])
        if not names or any(not isinstance(n, str) or not n or len(n) > 1024 for n in names):
            raise ValueError("Baseline changed-file evidence is empty or malformed")
        if any(n.lower().endswith(".sql") or n.lower().startswith("apps/api/alembic/") for n in names):
            raise ValueError("Changed SQL or migration requires exact SQL review")
    for page in range(1, 11):
        rows = api(
            f"repos/{REPOSITORY}/pulls/{manifest['promotion_pr']}/files"
            f"?per_page=100&page={page}"
        )
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("Exact PR changed-file evidence is unavailable")
        if page == 1 and not rows and manifest.get("scope_baseline_sha") is None:
            raise ValueError("Exact PR changed-file evidence is empty")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Exact PR changed-file evidence is malformed")
            for key in ("filename", "previous_filename"):
                path = row.get(key)
                if path is None and key == "previous_filename":
                    continue
                if not isinstance(path, str) or not path or len(path) > 1024:
                    raise ValueError("Exact PR changed-file path is malformed")
                if path.lower().endswith(".sql") or path.lower().startswith("apps/api/alembic/"):
                    raise ValueError("Changed SQL or migration requires exact SQL review")
        if len(rows) < 100:
            return
    raise ValueError("Exact PR changed-file evidence exceeds the bounded read")


def verify_pr787_inherited_migration(manifest, *, api):
    """Prove the audited migration is inherited unchanged from the PR #786 merge."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 787:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR787_SOURCE
        or manifest.get("base_sha") != PR787_BASE
        or manifest.get("review_authorizations", {}).get("sql")
        != "407d605f-815b-4516-b714-5b72bf6c1422"
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261113_0074"],
            "after": ["20260909_0041", "20261116_0075"],
        }
    ):
        raise ValueError("PR #787 inherited migration binding differs")
    base = api(f"repos/{REPOSITORY}/git/commits/{PR787_BASE}")
    original = api(f"repos/{REPOSITORY}/git/commits/{PR786_HEAD}")
    source = api(f"repos/{REPOSITORY}/git/commits/{PR787_SOURCE}")
    if (
        base.get("sha") != PR787_BASE
        or [row.get("sha") for row in base.get("parents", [])] != [PR786_BASE, PR786_HEAD]
        or base.get("tree", {}).get("sha") != PR786_TREE
        or base.get("verification", {}).get("verified") is not True
        or original.get("tree", {}).get("sha") != PR786_TREE
        or source.get("sha") != PR787_SOURCE
        or [row.get("sha") for row in source.get("parents", [])] != [PR787_BASE]
    ):
        raise ValueError("Reviewed PR #786 merge or PR #787 ancestry differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR787_MIGRATION}?ref={PR787_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR787_MIGRATION_SHA256
    ):
        raise ValueError("Inherited migration 0075 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/787/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != len(PR787_FILES)
        or any(not isinstance(row, dict) or row.get("previous_filename") is not None for row in files)
        or {row.get("filename") for row in files} != PR787_FILES
    ):
        raise ValueError("PR #787 changed files differ from reviewed caller-only patch")


def verify_pr791_migration(manifest, *, api):
    """Bind the forward role guard to the exact source and reviewed bytes."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 791:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR791_SOURCE
        or manifest.get("base_sha") != PR791_BASE
        or manifest.get("review_authorizations", {}).get("sql") != PR791_SQL_REVIEW
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261116_0075"],
            "after": ["20260909_0041", "20261117_0076"],
        }
    ):
        raise ValueError("PR #791 role migration binding differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR791_MIGRATION}?ref={PR791_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR791_MIGRATION_SHA256
    ):
        raise ValueError("Reviewed migration 0076 bytes differ")


def verify_pr798_inherited_migration(manifest, *, api):
    """Bind the mother release to the reviewed production bridge and merge chain."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 798:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR798_SOURCE
        or manifest.get("base_sha") != PR798_BASE
        or manifest.get("review_authorizations", {}).get("sql") != PR798_SQL_REVIEW
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261117_0076"],
            "after": ["20260909_0041", "20261117_0077"],
        }
    ):
        raise ValueError("PR #798 inherited bridge binding differs")
    chain = (
        (PR794_MERGE, [PR794_BASE, PR794_HEAD], PR794_TREE),
        (PR796_MERGE, [PR794_MERGE, PR796_HEAD], PR796_TREE),
        (PR798_BASE, [PR796_MERGE, PR797_HEAD], PR797_TREE),
        (PR798_MERGE, [PR798_BASE, PR798_SOURCE], PR798_TREE),
    )
    for sha, parents, tree in chain:
        commit = api(f"repos/{REPOSITORY}/git/commits/{sha}")
        if (
            commit.get("sha") != sha
            or [row.get("sha") for row in commit.get("parents", [])] != parents
            or commit.get("tree", {}).get("sha") != tree
            or commit.get("verification", {}).get("verified") is not True
        ):
            raise ValueError("Reviewed mother merge ancestry or tree differs")
    for sha, tree in (
        (PR794_HEAD, PR794_TREE),
        (PR796_HEAD, PR796_TREE),
        (PR797_HEAD, PR797_TREE),
        (PR798_SOURCE, PR798_TREE),
    ):
        commit = api(f"repos/{REPOSITORY}/git/commits/{sha}")
        if commit.get("sha") != sha or commit.get("tree", {}).get("sha") != tree:
            raise ValueError("Reviewed mother PR head tree differs")
    for path, expected in PR798_REVIEWED_FILES.items():
        content = api(f"repos/{REPOSITORY}/contents/{path}?ref={PR798_SOURCE}")
        encoded = content.get("content", "")
        if (
            content.get("type") != "file"
            or content.get("encoding") != "base64"
            or not isinstance(encoded, str)
            or len(encoded) > 131072
            or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
            != expected
        ):
            raise ValueError(f"Reviewed mother production bridge bytes differ: {path}")
    files = api(f"repos/{REPOSITORY}/pulls/798/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != 37
        or any(
            not isinstance(row, dict)
            or row.get("previous_filename") is not None
            or not str(row.get("filename", "")).startswith("apps/mobile/")
            for row in files
        )
    ):
        raise ValueError("PR #798 changed files differ from reviewed mobile-only patch")


def verify_pr835_password_reset_migration(manifest, *, api):
    """Bind the restricted lookup migration to exact source and reviewed bytes."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 835:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR835_SOURCE
        or manifest.get("base_sha") != PR835_BASE
        or not manifest.get("review_authorizations", {}).get("sql")
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261117_0077"],
            "after": ["20260909_0041", "20261121_0078"],
        }
    ):
        raise ValueError("PR #835 password reset migration binding differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR835_MIGRATION}?ref={PR835_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR835_MIGRATION_SHA256
    ):
        raise ValueError("Reviewed migration 0078 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/835/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != len(PR835_FILES)
        or any(not isinstance(row, dict) or row.get("previous_filename") for row in files)
        or {row.get("filename") for row in files} != PR835_FILES
    ):
        raise ValueError("PR #835 changed files differ from reviewed patch")


def verify_pr857_team_hierarchy_migration(manifest, *, api):
    """Bind additive team migration 0079 to the merged, reviewed source."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 857:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR857_SOURCE
        or manifest.get("base_sha") != PR857_BASE
        or manifest.get("review_authorizations", {}).get("sql")
        != "ed8579c7-5f04-442b-ad24-05dc3caeb1e9"
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261121_0078"],
            "after": ["20260909_0041", "20261123_0079"],
        }
    ):
        raise ValueError("PR #857 team hierarchy migration binding differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR857_MIGRATION}?ref={PR857_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR857_MIGRATION_SHA256
    ):
        raise ValueError("Reviewed migration 0079 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/857/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != 48
        or any(not isinstance(row, dict) or row.get("previous_filename") for row in files)
        or {row.get("filename") for row in files if str(row.get("filename", "")).startswith("apps/api/alembic/")}
        != {PR857_MIGRATION}
    ):
        raise ValueError("PR #857 changed migration files differ from reviewed patch")


def verify_pr865_dashboard_migration(manifest, *, api):
    """Bind additive dashboard migration 0080 to the merged, reviewed source."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 865:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR865_SOURCE
        or manifest.get("base_sha") != PR865_BASE
        or manifest.get("review_authorizations", {}).get("sql")
        != "2a5b916f-67af-441e-94e8-c1187c40166a"
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261123_0079"],
            "after": ["20260909_0041", "20261125_0080"],
        }
    ):
        raise ValueError("PR #865 dashboard migration binding differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR865_MIGRATION}?ref={PR865_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR865_MIGRATION_SHA256
    ):
        raise ValueError("Reviewed migration 0080 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/865/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != 30
        or any(not isinstance(row, dict) or row.get("previous_filename") for row in files)
        or {
            row.get("filename")
            for row in files
            if str(row.get("filename", "")).startswith("apps/api/alembic/")
        }
        != {PR865_MIGRATION}
    ):
        raise ValueError("PR #865 changed migration files differ from reviewed patch")


def verify_pr915_dashboard_export_migration(manifest, *, api):
    """Bind the corrected, data-preserving 0083 migration and exact DB transition."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 915:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR915_SOURCE
        or manifest.get("base_sha") != PR915_BASE
        or manifest.get("review_authorizations", {}).get("sql")
        != "840ede90-5881-46b2-82ae-d3bf585b3abf"
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261128_0082"],
            "after": ["20260909_0041", "20261130_0083"],
        }
    ):
        raise ValueError("PR #915 dashboard export migration binding differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR915_MIGRATION}?ref={PR915_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR915_MIGRATION_SHA256
    ):
        raise ValueError("Reviewed migration 0083 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/915/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != 1
        or files[0].get("filename") != PR915_MIGRATION
        or files[0].get("previous_filename")
    ):
        raise ValueError("PR #915 changed files differ from reviewed migration")


def verify_pr935_clinical_correction_migration(manifest, *, api):
    """Bind only reviewed append-only 0084 migration and exact schema transition."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 935:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR935_SOURCE
        or manifest.get("base_sha") != PR935_BASE
        or manifest.get("review_authorizations", {}).get("sql")
        != "1070ff20-4306-4f81-ae06-bd669b815aa6"
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261130_0083"],
            "after": ["20260909_0041", "20261201_0084"],
        }
    ):
        raise ValueError("PR #935 clinical correction migration binding differs")
    reply = api(f"repos/{REPOSITORY}/contents/{PR935_MIGRATION}?ref={PR935_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR935_MIGRATION_SHA256
    ):
        raise ValueError("Reviewed migration 0084 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/935/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or sum(str(row.get("filename", "")).startswith("apps/api/alembic/") for row in files)
        != 1
        or not any(row.get("filename") == PR935_MIGRATION and not row.get("previous_filename") for row in files)
    ):
        raise ValueError("PR #935 changed migration files differ from reviewed patch")


def verify_pr938_inherited_clinical_migration(manifest, *, api):
    """Bind the unchanged reviewed 0084 migration to the memory-safe successor."""
    if manifest.get("scope") != "production" or manifest.get("promotion_pr") != 938:
        return
    if (
        manifest.get("application", {}).get("source_sha") != PR938_SOURCE
        or manifest.get("base_sha") != PR938_BASE
        or manifest.get("review_authorizations", {}).get("sql")
        != "b3d37fc5-2a87-4b4a-a4c2-d4876c864e7b"
        or manifest.get("database") != {
            "name": "fieldzilla_production",
            "role": "pmp_fieldzilla_prod_migrator",
            "before": ["20260909_0041", "20261130_0083"],
            "after": ["20260909_0041", "20261201_0084"],
        }
    ):
        raise ValueError("PR #938 inherited clinical migration binding differs")
    ancestry = api(f"repos/{REPOSITORY}/compare/{PR935_MERGE}...{PR938_BASE}")
    if (
        ancestry.get("status") != "ahead"
        or ancestry.get("behind_by") != 0
        or ancestry.get("merge_base_commit", {}).get("sha") != PR935_MERGE
    ):
        raise ValueError("PR #938 base does not inherit the reviewed PR #935 merge")
    reply = api(f"repos/{REPOSITORY}/contents/{PR935_MIGRATION}?ref={PR938_SOURCE}")
    encoded = reply.get("content", "")
    if (
        reply.get("type") != "file"
        or reply.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 65536
        or hashlib.sha256(base64.b64decode(encoded.replace("\n", ""), validate=True)).hexdigest()
        != PR935_MIGRATION_SHA256
    ):
        raise ValueError("Inherited clinical migration 0084 bytes differ")
    files = api(f"repos/{REPOSITORY}/pulls/938/files?per_page=100&page=1")
    if (
        not isinstance(files, list)
        or len(files) != len(PR938_FILES)
        or any(row.get("previous_filename") for row in files)
        or {row.get("filename") for row in files} != PR938_FILES
    ):
        raise ValueError("PR #938 changed files differ from reviewed bounded-memory fix")


def verify_pr1007_api_image_scope(manifest, *, api):
    """Exact, credential-free API image preparation; no production rollout authority.

    PR #1007 passed ordinary QA without baseline alignment. Its immutable rc500
    release cannot retrospectively contain a new baseline review row. This
    exception is confined to image preparation/publication; publication still
    consumes a separate one-use owner receipt before any ECR write.
    """
    proof = manifest.get("qa_evidence", {})
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1007
        or manifest.get("application") != {"source_sha": PR1007_API_HEAD}
        or manifest.get("base_sha") != PR1007_API_BASE
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None}
        or not isinstance(manifest.get("recipes"), dict)
        or set(manifest["recipes"]) != {"api"}
        or not isinstance(proof, dict)
        or any(proof.get(key) != value for key, value in {
            "policy_release": PR1007_QA_RELEASE,
            "policy_sha": PR1007_QA_SHA,
            "run_id": PR1007_QA_RUN,
            "artifact_id": PR1007_QA_ARTIFACT,
            "archive_sha256": PR1007_QA_ARCHIVE,
        }.items())
    ):
        raise ValueError("PR #1007 API image authority differs")
    pr = api("repos/Synergie-ITCI/programme-management-platform/pulls/1007")
    if (
        not isinstance(pr, dict)
        or pr.get("head", {}).get("sha") != PR1007_API_HEAD
        or pr.get("base", {}).get("sha") != PR1007_API_BASE
        or pr.get("merge_commit_sha") != PR1007_API_MERGE
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1007 reviewed merge identity differs")
    files = api("repos/Synergie-ITCI/programme-management-platform/pulls/1007/files?per_page=100")
    if (
        not isinstance(files, list)
        or len(files) != len(PR1007_API_FILES)
        or {row.get("filename") for row in files if isinstance(row, dict)} != PR1007_API_FILES
    ):
        raise ValueError("PR #1007 API-only file scope differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1005_admin_image_scope(manifest, *, api):
    """Exact, credential-free Admin image preparation; no production rollout authority.

    PR #1005 passed ordinary QA without baseline alignment. Its immutable rc500
    release cannot retrospectively contain a new baseline review row. This
    exception is confined to image preparation/publication; publication still
    consumes a separate one-use owner receipt before any ECR write.
    """
    proof = manifest.get("qa_evidence", {})
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1005
        or manifest.get("application") != {"source_sha": PR1005_ADMIN_HEAD}
        or manifest.get("base_sha") != PR1005_ADMIN_BASE
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"admin-web": None}
        or not isinstance(manifest.get("recipes"), dict)
        or set(manifest["recipes"]) != {"admin-web"}
        or not isinstance(proof, dict)
        or any(proof.get(key) != value for key, value in {
            "policy_release": PR1005_QA_RELEASE,
            "policy_sha": PR1005_QA_SHA,
            "run_id": PR1005_QA_RUN,
            "artifact_id": PR1005_QA_ARTIFACT,
            "archive_sha256": PR1005_QA_ARCHIVE,
        }.items())
    ):
        raise ValueError("PR #1005 Admin image authority differs")
    pr = api("repos/Synergie-ITCI/programme-management-platform/pulls/1005")
    if (
        not isinstance(pr, dict)
        or pr.get("head", {}).get("sha") != PR1005_ADMIN_HEAD
        or pr.get("base", {}).get("sha") != PR1005_ADMIN_BASE
        or pr.get("merge_commit_sha") != PR1005_ADMIN_MERGE
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1005 reviewed merge identity differs")
    files = api("repos/Synergie-ITCI/programme-management-platform/pulls/1005/files?per_page=100")
    if (
        not isinstance(files, list)
        or len(files) != len(PR1005_ADMIN_FILES)
        or {row.get("filename") for row in files if isinstance(row, dict)} != PR1005_ADMIN_FILES
    ):
        raise ValueError("PR #1005 Admin-only file scope differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1023_dashboard_image_scope(manifest, *, api):
    """Bind API and Admin candidates to the exact reviewed dashboard diff.

    Only image preparation is authorised here. Registry publication still needs
    a separate one-use owner receipt and the protected production environment.
    """
    proof = manifest.get("qa_evidence", {})
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1023
        or manifest.get("application") != {"source_sha": PR1023_DASHBOARD_HEAD}
        or manifest.get("base_sha") != PR1023_DASHBOARD_BASE
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None, "admin-web": None}
        or not isinstance(manifest.get("recipes"), dict)
        or set(manifest["recipes"]) != {"api", "admin-web"}
        or not isinstance(proof, dict)
        or any(proof.get(key) != value for key, value in {
            "policy_release": PR1023_QA_RELEASE,
            "policy_sha": PR1023_QA_SHA,
            "run_id": PR1023_QA_RUN,
            "artifact_id": PR1023_QA_ARTIFACT,
            "archive_sha256": PR1023_QA_ARCHIVE,
        }.items())
    ):
        raise ValueError("PR #1023 dashboard image authority differs")
    pr = api("repos/Synergie-ITCI/programme-management-platform/pulls/1023")
    if (
        not isinstance(pr, dict)
        or pr.get("head", {}).get("sha") != PR1023_DASHBOARD_HEAD
        or pr.get("base", {}).get("sha") != PR1023_DASHBOARD_BASE
        or pr.get("merge_commit_sha") != PR1023_DASHBOARD_MERGE
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1023 reviewed merge identity differs")
    run = api(f"repos/Synergie-ITCI/programme-management-platform/actions/runs/{PR1023_QA_RUN}")
    workflows = run.get("referenced_workflows") if isinstance(run, dict) else None
    if workflows != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": PR1023_QA_WORKFLOW_SHA,
    }]:
        raise ValueError("PR #1023 executing QA workflow identity differs")
    files = api("repos/Synergie-ITCI/programme-management-platform/pulls/1023/files?per_page=100")
    if (
        not isinstance(files, list)
        or len(files) != len(PR1023_DASHBOARD_FILES)
        or {row.get("filename") for row in files if isinstance(row, dict)} != PR1023_DASHBOARD_FILES
    ):
        raise ValueError("PR #1023 dashboard file scope differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1026_filter_image_scope(manifest, *, api):
    """Bind the two filter images to reviewed source and the owner exception."""
    proof = manifest.get("qa_evidence", {})
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1026
        or manifest.get("application") != {"source_sha": PR1026_FILTER_HEAD}
        or manifest.get("base_sha") != PR1026_FILTER_BASE
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None, "admin-web": None}
        or not isinstance(manifest.get("recipes"), dict)
        or set(manifest["recipes"]) != {"api", "admin-web"}
        or not isinstance(proof, dict)
        or any(proof.get(key) != value for key, value in {
            "policy_release": PR1026_QA_RELEASE,
            "policy_sha": PR1026_QA_SHA,
            "run_id": PR1026_QA_RUN,
            "artifact_id": PR1026_QA_ARTIFACT,
            "archive_sha256": PR1026_QA_ARCHIVE,
        }.items())
    ):
        raise ValueError("PR #1026 filter image authority differs")
    root = "repos/Synergie-ITCI/programme-management-platform"
    pr = api(f"{root}/pulls/1026")
    if (
        not isinstance(pr, dict)
        or pr.get("head", {}).get("sha") != PR1026_FILTER_HEAD
        or pr.get("base", {}).get("sha") != PR1026_FILTER_BASE
        or pr.get("merge_commit_sha") != PR1026_FILTER_MERGE
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1026 reviewed merge identity differs")
    run = api(f"{root}/actions/runs/{PR1026_QA_RUN}")
    workflows = run.get("referenced_workflows") if isinstance(run, dict) else None
    if workflows != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": PR1026_QA_WORKFLOW_SHA,
    }]:
        raise ValueError("PR #1026 executing QA workflow identity differs")
    files = api(f"{root}/pulls/1026/files?per_page=100")
    if (
        not isinstance(files, list)
        or len(files) != len(PR1026_FILTER_FILES)
        or {row.get("filename") for row in files if isinstance(row, dict)} != PR1026_FILTER_FILES
    ):
        raise ValueError("PR #1026 filter file scope differs")
    comment = api(f"{root}/issues/comments/7387337613")
    if (
        not isinstance(comment, dict)
        or comment.get("user", {}).get("login") != "SaurabhVermaIN"
        or comment.get("issue_url") != f"https://api.github.com/{root}/issues/1026"
        or comment.get("created_at") != comment.get("updated_at")
        or comment.get("body") != (
            "ACCEPT FIELDZILLA FILTER 1026 STAGING DATA GAP AT "
            f"{PR1026_FILTER_HEAD} FOR PRODUCTION READ-ONLY ACCEPTANCE"
        )
    ):
        raise ValueError("PR #1026 owner staging exception differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1042_admin_font_image_scope(manifest, *, api):
    """Bind the no-migration Admin image to its exact reviewed font-only PR."""
    proof = manifest.get("qa_evidence", {})
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1042
        or manifest.get("application") != {"source_sha": PR1042_FONT_HEAD}
        or manifest.get("base_sha") != PR1042_FONT_BASE
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"admin-web": None}
        or not isinstance(manifest.get("recipes"), dict)
        or set(manifest["recipes"]) != {"admin-web"}
        or not isinstance(proof, dict)
        or any(proof.get(key) != value for key, value in {
            "policy_release": "pr-qa-v1-rc497",
            "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
            "run_id": PR1042_QA_RUN,
            "artifact_id": PR1042_QA_ARTIFACT,
            "archive_sha256": PR1042_QA_ARCHIVE,
        }.items())
    ):
        raise ValueError("PR #1042 Admin image authority differs")
    root = "repos/Synergie-ITCI/programme-management-platform"
    pr = api(f"{root}/pulls/1042")
    if (
        not isinstance(pr, dict)
        or pr.get("head", {}).get("sha") != PR1042_FONT_HEAD
        or pr.get("base", {}).get("sha") != PR1042_FONT_BASE
        or pr.get("merge_commit_sha") != PR1042_FONT_MERGE
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1042 reviewed merge identity differs")
    run = api(f"{root}/actions/runs/{PR1042_QA_RUN}")
    workflows = run.get("referenced_workflows") if isinstance(run, dict) else None
    if workflows != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": PR1042_QA_WORKFLOW_SHA,
    }]:
        raise ValueError("PR #1042 executing QA workflow identity differs")
    files = api(f"{root}/pulls/1042/files?per_page=100")
    if (
        not isinstance(files, list)
        or len(files) != len(PR1042_FONT_FILES)
        or {row.get("filename") for row in files if isinstance(row, dict)}
        != PR1042_FONT_FILES
    ):
        raise ValueError("PR #1042 Admin-only file scope differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1039_responsive_admin_image_scope(manifest, *, api):
    """Permit only the reviewed Admin candidate and recorded staging exception."""
    root = "repos/Synergie-ITCI/programme-management-platform"
    head = "10c4563dfd72b8e0448409f19ddd28935d1db95d"
    base = "86741be9c9f7b6ab11e91f62188803357dede72e"
    merge = "6201770cb73295c19c06e1ec7b590eb73f6a0acc"
    evidence = {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47258998726,
        "artifact_id": 15805413046,
        "archive_sha256": "8a40c641b0d13766f394ab2f83456689c22bb4bffc09edb22d0858a223d1d591",
    }
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1039
        or manifest.get("application") != {"source_sha": head}
        or manifest.get("base_sha") != base
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"admin-web": None}
        or set(manifest.get("recipes", {})) != {"admin-web"}
        or manifest.get("qa_evidence") != evidence
    ):
        raise ValueError("PR #1039 Admin image authority differs")
    pr = api(f"{root}/pulls/1039")
    if (
        pr.get("head", {}).get("sha") != head
        or pr.get("base", {}).get("sha") != base
        or pr.get("merge_commit_sha") != merge
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1039 reviewed merge identity differs")
    run = api(f"{root}/actions/runs/{evidence['run_id']}")
    if run.get("referenced_workflows") != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": "56142832669a54a969df988a91fca73984596b4e",
    }]:
        raise ValueError("PR #1039 executing QA workflow identity differs")
    files = api(f"{root}/pulls/1039/files?per_page=100")
    allowed = {
        "apps/admin-web/src/SurveyorAssignments.tsx",
        "apps/admin-web/src/components.test.tsx",
        "apps/admin-web/src/components.tsx",
        "apps/admin-web/src/styles.css",
        "docs/acceptance/responsive-layout-2026-12-04/after-1024.png",
        "docs/acceptance/responsive-layout-2026-12-04/before-1024.png",
        "docs/acceptance/responsive-layout-2026-12-04/viewport-audit.md",
    }
    if not isinstance(files, list) or len(files) != len(allowed) or {
        row.get("filename") for row in files if isinstance(row, dict)
    } != allowed:
        raise ValueError("PR #1039 Admin source file scope differs")
    comment = api(f"{root}/issues/comments/7400954594")
    if (
        comment.get("user", {}).get("login") != "SaurabhVermaIN"
        or comment.get("issue_url") != f"https://api.github.com/{root}/issues/1039"
        or comment.get("created_at") != comment.get("updated_at")
        or comment.get("body") != (
            "ACCEPT FIELDZILLA RESPONSIVE 1039 STAGING VISUAL GAP AT "
            f"{head} FOR PRODUCTION READ-ONLY ACCEPTANCE"
        )
    ):
        raise ValueError("PR #1039 owner staging exception differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1051_performance_image_scope(manifest, *, api):
    """Bind the API/Admin performance image to its reviewed staging exception."""
    root = "repos/Synergie-ITCI/programme-management-platform"
    head = "e930f84ef0078053e25fd00f510446259b3ab05d"
    base = "ce7bc228d36127cdf3f9a1e53d39e598a6652d42"
    merge = "02752949250793224bb60d4d56342be91e5b1fee"
    evidence = {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47297181157,
        "artifact_id": 15822338972,
        "archive_sha256": "02bc7cd23ed150ab918e2baed3ff84e1ee513e937e09776600f6c5c7f1ad8bd1",
    }
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1051
        or manifest.get("application") != {"source_sha": head}
        or manifest.get("base_sha") != base
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None, "admin-web": None}
        or set(manifest.get("recipes", {})) != {"api", "admin-web"}
        or manifest.get("qa_evidence") != evidence
    ):
        raise ValueError("PR #1051 performance image authority differs")
    pr = api(f"{root}/pulls/1051")
    if (
        pr.get("head", {}).get("sha") != head
        or pr.get("base", {}).get("sha") != base
        or pr.get("merge_commit_sha") != merge
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1051 reviewed merge identity differs")
    run = api(f"{root}/actions/runs/{evidence['run_id']}")
    if run.get("referenced_workflows") != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": "fca7081ec2dc33d2cb2e66ee9b91b9aa51e394b1",
    }]:
        raise ValueError("PR #1051 executing QA workflow identity differs")
    files = api(f"{root}/pulls/1051/files?per_page=100")
    allowed = {
        "apps/admin-web/nginx.conf",
        "apps/api/app/modules/reporting/analytics.py",
        "apps/api/app/modules/reporting/dashboard_config.py",
        "apps/api/app/modules/reporting/repository.py",
        "apps/api/tests/unit/test_dashboard_configuration.py",
    }
    if not isinstance(files, list) or len(files) != len(allowed) or {
        row.get("filename") for row in files if isinstance(row, dict)
    } != allowed:
        raise ValueError("PR #1051 API/Admin source file scope differs")
    comment = api(f"{root}/issues/comments/7406204455")
    if (
        comment.get("user", {}).get("login") != "SaurabhVermaIN"
        or comment.get("issue_url") != f"https://api.github.com/{root}/issues/1051"
        or comment.get("created_at") != comment.get("updated_at")
        or comment.get("body") != (
            "ACCEPT FIELDZILLA PERFORMANCE 1051 STAGING GAP AT "
            f"{head} FOR PRODUCTION READ-ONLY ACCEPTANCE"
        )
    ):
        raise ValueError("PR #1051 owner staging exception differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1048_sync_image_scope(manifest, *, api):
    """Bind the sync recovery API image to its reviewed files; no SQL, no Admin."""
    root = "repos/Synergie-ITCI/programme-management-platform"
    head = "a771d7f80fbbe43e20066fedf220a5256e5b4f89"
    base = "02752949250793224bb60d4d56342be91e5b1fee"
    merge = "65c48ec6ea7428d046da15d2a8b7fdcda3bd2f7c"
    evidence = {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47299945383,
        "artifact_id": 15822394201,
        "archive_sha256": "7fd9599daa40d3e2ca2fb85fffcad7b4a549046544f3e8abd99bc329ce64d3a2",
    }
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1048
        or manifest.get("application") != {"source_sha": head}
        or manifest.get("base_sha") != base
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None}
        or set(manifest.get("recipes", {})) != {"api"}
        or manifest.get("qa_evidence") != evidence
    ):
        raise ValueError("PR #1048 API image authority differs")
    pr = api(f"{root}/pulls/1048")
    if (
        pr.get("head", {}).get("sha") != head
        or pr.get("base", {}).get("sha") != base
        or pr.get("merge_commit_sha") != merge
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1048 reviewed merge identity differs")
    run = api(f"{root}/actions/runs/{evidence['run_id']}")
    if run.get("referenced_workflows") != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": "d8a8ede0c038453b0ab124f120c391a9e264d5a8",
    }]:
        raise ValueError("PR #1048 executing QA workflow identity differs")
    allowed = {
        "apps/api/app/modules/assignments/service.py",
        "apps/api/app/modules/media/api.py",
        "apps/api/app/modules/media/service.py",
        "apps/api/app/modules/sync/api.py",
        "apps/api/tests/architecture/test_p1d_evidence_contracts.py",
        "apps/api/tests/unit/test_assignment_refusal_reasons.py",
    }
    files = api(f"{root}/pulls/1048/files?per_page=100")
    if not isinstance(files, list) or len(files) != len(allowed) or {
        row.get("filename") for row in files if isinstance(row, dict)
    } != allowed:
        raise ValueError("PR #1048 API source file scope differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1059_dashboard_api_image_scope(manifest, *, api):
    """Bind the API-only query image to the exact reviewed production exception."""
    root = "repos/Synergie-ITCI/programme-management-platform"
    head = "28a2f7ee53fb5cb9cd61581509ecbcb1a009331f"
    base = "df352f70353d44d495b29437683775390b9fcfab"
    merge = "7e9312cf32d395d48be4b1def39535d3b2e9a1a3"
    evidence = {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47335959568,
        "artifact_id": 15841863118,
        "archive_sha256": "ea2b1fd426cd58d34c53ebc7e17a000885f289ec8ab0ebe3a18d9551eb1ca823",
    }
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1059
        or manifest.get("application") != {"source_sha": head}
        or manifest.get("base_sha") != base
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None}
        or set(manifest.get("recipes", {})) != {"api"}
        or manifest.get("qa_evidence") != evidence
    ):
        raise ValueError("PR #1059 API image authority differs")
    pr = api(f"{root}/pulls/1059")
    if (
        pr.get("head", {}).get("sha") != head
        or pr.get("base", {}).get("sha") != base
        or pr.get("merge_commit_sha") != merge
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1059 reviewed merge identity differs")
    exception = api(f"{root}/pulls/1062")
    if (
        exception.get("head", {}).get("sha")
        != "d2298eb93e7d7ed5022d96181878f323977d5aa1"
        or exception.get("merge_commit_sha")
        != "60d3f161f0693a6b0feffbfa38ed6cc1310a112d"
        or not exception.get("merged_at")
        or exception.get("base", {}).get("ref") != "development"
    ):
        raise ValueError("PR #1059 governance exception is not merged")
    run = api(f"{root}/actions/runs/{evidence['run_id']}")
    if run.get("referenced_workflows") != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": "f26e20010401c100f50629113b24557500928c2c",
    }]:
        raise ValueError("PR #1059 executing QA workflow identity differs")
    allowed = {
        "apps/api/app/modules/reporting/repository.py",
        "apps/api/tests/unit/test_outreach_metric_contract.py",
    }
    files = api(f"{root}/pulls/1059/files?per_page=100")
    if not isinstance(files, list) or len(files) != len(allowed) or {
        row.get("filename") for row in files if isinstance(row, dict)
    } != allowed:
        raise ValueError("PR #1059 API source file scope differs")
    comment = api(f"{root}/issues/comments/7412246201")
    if (
        comment.get("user", {}).get("login") != "SaurabhVermaIN"
        or comment.get("issue_url") != f"https://api.github.com/{root}/issues/1059"
        or comment.get("created_at") != comment.get("updated_at")
        or comment.get("body") != (
            "ACCEPT FIELDZILLA DASHBOARD 1059 STAGING GAP AT "
            f"{head} FOR PRODUCTION READ-ONLY ACCEPTANCE"
        )
    ):
        raise ValueError("PR #1059 owner staging exception differs")
    verify_no_changed_sql(manifest, api=api)


def verify_pr1049_upload_api_image_scope(manifest, *, api):
    """Bind the API image to the reviewed migration and isolated upload acceptance."""
    root = "repos/Synergie-ITCI/programme-management-platform"
    head = "059c4360628015ec16faf6e1370732b4412fac02"
    base = "4101ec0e5f0461b307a5cb6e1cd98c9e5e3d5b5f"
    merge = "e2ed5a5f1ffcc3fc08842eb2f193316fae2d8524"
    evidence = {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47391567907,
        "artifact_id": 15870052233,
        "archive_sha256": "c79aa56a99c727717638745864f9675a25dee8a393ef6dd35f379c724127807c",
    }
    if (
        manifest.get("scope") != "production-images"
        or manifest.get("operation") != "prepare"
        or manifest.get("promotion_pr") != 1049
        or manifest.get("application") != {"source_sha": head}
        or manifest.get("base_sha") != base
        or manifest.get("review_authorizations") != {"baseline": None, "sql": None}
        or manifest.get("existing_images") != {"api": None}
        or set(manifest.get("recipes", {})) != {"api"}
        or manifest.get("qa_evidence") != evidence
    ):
        raise ValueError("PR #1049 API image authority differs")
    pr = api(f"{root}/pulls/1049")
    if (
        pr.get("head", {}).get("sha") != head
        or pr.get("base", {}).get("sha") != base
        or pr.get("merge_commit_sha") != merge
        or not pr.get("merged_at")
    ):
        raise ValueError("PR #1049 reviewed merge identity differs")
    qa_run = api(f"{root}/actions/runs/{evidence['run_id']}")
    if qa_run.get("referenced_workflows") != [{
        "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
        "ref": "refs/heads/main",
        "sha": "3323b830f8153ae19e7cac67190de0100a6e5ebb",
    }]:
        raise ValueError("PR #1049 executing QA workflow identity differs")
    allowed = {
        "apps/api/alembic/versions/20261204_0085_reopen_expired_private_uploads.py",
        "apps/api/pyproject.toml",
        "apps/api/tests/architecture/test_architecture_governance.py",
        "apps/api/tests/architecture/test_case_identity_uniqueness.py",
        "apps/api/tests/architecture/test_consent_resumable_artifacts.py",
        "apps/api/tests/architecture/test_development_form_scoped_otp_lineage.py",
        "apps/api/tests/architecture/test_managed_kms_field_encryption.py",
        "apps/api/tests/architecture/test_normalized_submissions.py",
        "apps/api/tests/architecture/test_p1l_audit_contracts.py",
        "apps/api/tests/architecture/test_phase1_delta_sync.py",
        "apps/api/tests/architecture/test_phase1_incentives.py",
        "apps/api/tests/architecture/test_submission_finalization_migration.py",
        "apps/api/tests/architecture/test_submission_reviews_amendments.py",
    }
    files = api(f"{root}/pulls/1049/files?per_page=100")
    if not isinstance(files, list) or len(files) != len(allowed) or {
        row.get("filename") for row in files if isinstance(row, dict)
    } != allowed:
        raise ValueError("PR #1049 source file scope differs")
    acceptance = api(f"{root}/actions/runs/47416617726")
    if (
        acceptance.get("head_sha") != "c54d53b7378d1a0b80b6753a12700e978b0bb07e"
        or acceptance.get("path") != ".github/workflows/fieldzilla-staging-images.yml"
        or acceptance.get("event") != "workflow_dispatch"
        or acceptance.get("run_attempt") != 1
        or acceptance.get("conclusion") != "success"
    ):
        raise ValueError("PR #1049 isolated staging acceptance differs")
    gate_c = api(f"{root}/issues/comments/7423335632")
    if (
        gate_c.get("user", {}).get("login") != "SaurabhVermaIN"
        or gate_c.get("issue_url") != f"https://api.github.com/{root}/issues/1049"
        or gate_c.get("created_at") != gate_c.get("updated_at")
        or gate_c.get("body") != f"GATE C APPROVED target_sha={head}"
    ):
        raise ValueError("PR #1049 Gate C receipt differs")


def verify_issued_windows(
    manifest, *, api, activated_policies, now=None, scope_verifier=None, chain_hooks=None, scope_phase="full"
):
    import csv_image_scope

    if manifest.get("promotion_pr") == csv_image_scope.CSV_PR:
        # scope_phase="prebuild" is passed ONLY by the credentialless candidate build (nothing it produces can be verified before it exists); every other stage gets the strict default.
        csv_image_scope.verify_scope(manifest, api=api, activated_policies=activated_policies, now=now, phase=scope_phase)
        return
    if manifest.get("promotion_pr") == 1049:
        verify_pr1049_upload_api_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1059:
        verify_pr1059_dashboard_api_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1048:
        verify_pr1048_sync_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1051:
        verify_pr1051_performance_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1007:
        verify_pr1007_api_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1005:
        verify_pr1005_admin_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1023:
        verify_pr1023_dashboard_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1026:
        verify_pr1026_filter_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1042:
        verify_pr1042_admin_font_image_scope(manifest, api=api)
        return
    if manifest.get("promotion_pr") == 1039:
        verify_pr1039_responsive_admin_image_scope(manifest, api=api)
        return
    verify_pr938_inherited_clinical_migration(manifest, api=api)
    verify_pr935_clinical_correction_migration(manifest, api=api)
    verify_pr915_dashboard_export_migration(manifest, api=api)
    verify_pr865_dashboard_migration(manifest, api=api)
    verify_pr857_team_hierarchy_migration(manifest, api=api)
    verify_pr835_password_reset_migration(manifest, api=api)
    verify_pr787_inherited_migration(manifest, api=api)
    verify_pr791_migration(manifest, api=api)
    verify_pr798_inherited_migration(manifest, api=api)
    if activated_policies.get("__merge_metadata_recovery__") is True:
        verify_merge_metadata_recovery(
            manifest, api=api,
            activated_sha=manifest.get("qa_evidence", {}).get("policy_sha"),
            now=now,
        )
    expected = manifest.get("review_authorizations", {})
    if (
        activated_policies.get("__ordinary_release__") is True
        and isinstance(expected, dict)
        and expected.get("baseline") is None
        and isinstance(expected.get("sql"), str)
        and expected["sql"].startswith("release:")
    ):
        # The immutable QA report already proved: exact source/base, no baseline
        # alignment requested or used, no relaxed check, no migration, workflow or
        # governance change. There is nothing a central record could add, so none is
        # required and no new framework release is needed. Fail closed otherwise.
        verify_ordinary_release_window(manifest, now=now)
        verify_no_changed_sql(manifest, api=api)
        # Expected revisions come from the reviewed graph at the exact source commit, never from
        # the caller; the scope is derived; both are bound by the release identity in the manifest.
        from release_identity import verify_release_identity

        hooks = {"scope_verifier": scope_verifier} if scope_verifier else {}
        verify_release_identity(manifest, api=api, ordinary=True, **hooks, chain_hooks=chain_hooks)
        return
    if (
        activated_policies.get("__generic_migration__") is True
        and isinstance(expected, dict)
        and expected.get("baseline") is None
    ):
        # Migration-bearing release: the exact chain is derived from the reviewed code
        # and bound by identity into the manifest the human approves (Gate D).
        from release_identity import verify_release_identity

        verify_ordinary_release_window(manifest, now=now)
        hooks = {"scope_verifier": scope_verifier} if scope_verifier else {}
        verify_release_identity(
            manifest, api=api, binding=activated_policies.get("__qa_binding__", {}),
            chain_hooks=chain_hooks, **hooks,
        )
        return
    if (
        not isinstance(expected, dict)
        or set(expected) != {"baseline", "sql"}
        or not isinstance(expected["baseline"], str)
        or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", expected["baseline"])
        or (expected["sql"] is not None and (
            not isinstance(expected["sql"], str)
            or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", expected["sql"])
        ))
    ):
        raise ValueError("Exact central review identities must be bound")
    if expected["sql"] is None:
        verify_no_changed_sql(manifest, api=api)
    main = (
        api("repos/Synergie-ITCI/.github/git/ref/heads/main")
        .get("object", {})
        .get("sha", "")
    )
    if not re.fullmatch(r"[0-9a-f]{40}", main):
        raise ValueError("Live central policy source unavailable")
    now = now or datetime.now(UTC)
    end = datetime.fromisoformat(manifest["expires_at"])
    if now.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("Execution window must include a timezone")
    for kind, path, expiry_key in (
        ("baseline", "policy/pr-qa-policy.json", "expires_after"),
        ("sql", "policy/audited-migration-authorizations.json", "expires_at"),
    ):
        if kind == "sql" and expected["sql"] is None:
            continue
        content = api(f"repos/Synergie-ITCI/.github/contents/{path}?ref={main}")
        if content.get("type") != "file" or content.get("encoding") != "base64":
            raise ValueError("Live central review records unavailable")
        encoded = content.get("content", "")
        if not isinstance(encoded, str) or len(encoded) > 1_500_000:
            raise ValueError("Central review record size or encoding differs")
        payload = json.loads(base64.b64decode(encoded))
        if kind == "baseline" and (
            not isinstance(payload, dict) or payload.get("version") != 1
        ):
            raise TypeError("Central policy schema differs")
        rows = (
            payload.get("one_time_baseline_alignments")
            if kind == "baseline"
            else payload
        )
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise TypeError("Central review records are malformed")
        matches = [row for row in rows if row.get("authorization_id") == expected[kind]]
        if len(matches) != 1:
            raise ValueError("Central review identity is absent, revoked or ambiguous")
        row = matches[0]
        # These files come only from verify_qa_policy_evidence: the selected,
        # protected immutable QA release proved by the successful detector and
        # final report. Executor code is a separate immutable reference.
        bundled = activated_policies[path]
        bundled_rows = (
            bundled["one_time_baseline_alignments"] if kind == "baseline" else bundled
        )
        activated = [
            item
            for item in bundled_rows
            if item.get("authorization_id") == expected[kind]
        ]
        if activated != [row]:
            raise ValueError(
                "Live review differs from the activated immutable QA release"
            )
        schema_path = (
            "one-time-baseline.schema.json"
            if kind == "baseline"
            else "audited-migration-authorizations.schema.json"
        )
        schema = json.loads((ROOT / "schemas" / schema_path).read_text())
        if schema_errors(row if kind == "baseline" else [row], schema):
            raise ValueError(
                "Activated review schema is incompatible with this executor"
            )
        binding = {
            "repository": REPOSITORY,
            "repository_id": 1315697868,
            "pr_number": manifest["promotion_pr"],
            "base_ref": "main",
            "expected_head_sha": manifest["application"]["source_sha"],
            "expected_base_sha": manifest["base_sha"],
        }
        if any(row.get(key) != value for key, value in binding.items()) or (
            kind == "baseline" and row.get("enabled") is not True
        ):
            raise ValueError("Central review no longer binds this exact candidate")
        issued = datetime.fromisoformat(row["issued_at"])
        expiry = datetime.fromisoformat(row[expiry_key])
        if (
            issued.utcoffset() is None
            or expiry.utcoffset() is None
            or not issued <= now < end <= expiry
            or not timedelta(0) < expiry - issued <= timedelta(hours=24)
        ):
            raise ValueError("Execution exceeds the current central review window")
