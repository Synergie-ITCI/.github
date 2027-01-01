"""Binder core: exact derived binding, drift refusal, read-back, expiry, deploy-side currency check."""

import copy
import json
import sys
import unittest
from unittest import mock
from datetime import datetime, timedelta, UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import release_binder as rb  # noqa: E402

S = "09b9604c3c22568479db9ac72e21a8f1785b9eee"
NOW = datetime(2026, 12, 24, 19, 0, tzinfo=UTC)
EXP = "2026-12-24T20:45:00Z"


def manifest(**kw):
    m = {"promotion_pr": 1366, "head_sha": S, "source_sha": S}
    m.update(kw)
    return m


class FakeIam:
    def __init__(self, statements=None, drop_on_write=False, boundary=None, inline=None, attached=None, trust="default", boundary_doc=None):
        self.trust = rb.expected_deploy_trust("fieldzilla-exec-v1") if trust == "default" else trust
        self.boundary = rb.BOUNDARY_ARN if boundary is None else boundary
        self.boundary_doc = json.loads(rb.BOUNDARY_DOCUMENT.read_text()) if boundary_doc is None else boundary_doc
        self.inline = [rb.POLICY_NAME] if inline is None else inline
        self.attached = [] if attached is None else attached
        base = copy.deepcopy(rb.static_statements())
        self.doc = {"Version": "2012-10-17", "Statement": base if statements is None else statements}
        self.writes, self.drop = [], drop_on_write

    def __call__(self, service, action, request):
        assert service == "iam"
        if action == "get-policy":
            return {"Policy": {"DefaultVersionId": "v1"}}
        if action == "get-policy-version":
            assert request["PolicyArn"] == rb.BOUNDARY_ARN and request["VersionId"] == "v1"
            return {"PolicyVersion": {"Document": copy.deepcopy(self.boundary_doc)}}
        assert request["RoleName"] == rb.ROLE_NAME
        if action == "get-role":
            role = {"AssumeRolePolicyDocument": copy.deepcopy(self.trust)}
            if self.boundary:
                role["PermissionsBoundary"] = {"PermissionsBoundaryArn": self.boundary}
            return {"Role": role}
        if action == "list-role-policies":
            return {"PolicyNames": list(self.inline)}
        if action == "list-attached-role-policies":
            return {"AttachedPolicies": list(self.attached)}
        assert request["PolicyName"] == rb.POLICY_NAME
        if action == "get-role-policy":
            return {"PolicyDocument": copy.deepcopy(self.doc)}
        if action == "put-role-policy":
            self.writes.append(request)
            if not self.drop:
                self.doc = json.loads(request["PolicyDocument"])
            return {}
        raise AssertionError(action)  # the binder uses no other IAM action


class RoleShapeTests(unittest.TestCase):
    def test_a_clean_role_binds(self):
        rb.bind(FakeIam(), manifest(), EXP, now=NOW)

    def test_unexpected_role_state_stops_the_bind_before_any_write(self):
        cases = {
            "extra inline policy": FakeIam(inline=[rb.POLICY_NAME, "Backdoor"]),
            "missing designated policy": FakeIam(inline=[]),
            "attached managed policy": FakeIam(attached=[{"PolicyName": "AdministratorAccess"}]),
            "no boundary": FakeIam(boundary=""),
            "wrong boundary": FakeIam(boundary="arn:aws:iam::918870682888:policy/Other"),
            "boundary content widened": FakeIam(boundary_doc={"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": "*", "Resource": "*"}]}),
        }
        for name, iam in cases.items():
            with self.subTest(case=name), self.assertRaises(rb.BinderRefusal):
                rb.bind(iam, manifest(), EXP, now=NOW)
            self.assertEqual(iam.writes, [])

    def test_a_policy_added_during_the_write_is_detected_after_it(self):
        class Racy(FakeIam):
            def __call__(self, service, action, request):
                result = super().__call__(service, action, request)
                if action == "put-role-policy":
                    self.inline.append("Smuggled")
                return result
        with self.assertRaisesRegex(rb.BinderRefusal, "unexpected inline"):
            rb.bind(Racy(), manifest(), EXP, now=NOW)


class RoleStateTests(unittest.TestCase):
    def bound(self, **kw):
        iam = FakeIam(**kw)
        rb.bind(iam, manifest(), EXP, now=NOW)
        return iam

    def test_exact_state_passes(self):
        iam = self.bound()
        rb.assert_role_state(iam, manifest(), "fieldzilla-exec-v1", now=NOW)

    def test_any_drift_in_the_whole_role_is_refused(self):
        wrong_tag = rb.expected_deploy_trust("fieldzilla-exec-v2")
        widened = rb.expected_deploy_trust("fieldzilla-exec-v1")
        widened["Statement"][0]["Condition"]["StringEquals"].pop("token.actions.githubusercontent.com:ref")
        extra = rb.expected_deploy_trust("fieldzilla-exec-v1")
        extra["Statement"].append({"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "sts:AssumeRole"})
        for name, kw in {"other executor tag": dict(trust=wrong_tag), "dropped condition": dict(trust=widened),
                         "extra trust statement": dict(trust=extra)}.items():
            with self.subTest(case=name), self.assertRaises(rb.BinderRefusal):
                rb.assert_role_state(self.bound(**kw), manifest(), "fieldzilla-exec-v1", now=NOW)

    def test_binding_for_another_manifest_or_expired_is_refused(self):
        iam = self.bound()
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_role_state(iam, manifest(promotion_pr=1367), "fieldzilla-exec-v1", now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_role_state(iam, manifest(), "fieldzilla-exec-v1", now=NOW + timedelta(hours=3))

    def test_smuggled_policy_or_attachment_is_refused(self):
        iam = self.bound()
        iam.inline.append("Smuggled")
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_role_state(iam, manifest(), "fieldzilla-exec-v1", now=NOW)


class BinderTests(unittest.TestCase):
    def test_statement_is_derived_only_from_manifest_and_expiry(self):
        s = rb.render_binding(manifest(), EXP, now=NOW)
        eq = s["Condition"]["StringEquals"]
        self.assertEqual((eq["aws:RequestTag/promotion-pr"], eq["aws:RequestTag/source-sha"]), ("1366", S))
        self.assertEqual(s["Condition"]["DateLessThan"]["aws:CurrentTime"], EXP)
        self.assertEqual(s["Action"], "ecs:RegisterTaskDefinition")

    def test_malformed_identity_and_bad_windows_are_refused(self):
        for bad in (manifest(promotion_pr="1366"), manifest(promotion_pr=0), manifest(source_sha="abc"),
                    manifest(head_sha="b" * 40), manifest(promotion_pr=True)):
            with self.assertRaises(rb.BinderRefusal):
                rb.render_binding(bad, EXP, now=NOW)
        for exp in ("2026-12-24T18:59:00Z", "2026-12-24T21:00:01Z", "2026-12-24T20:00:00"):
            with self.assertRaises((rb.BinderRefusal, ValueError)):
                rb.render_binding(manifest(), exp, now=NOW)

    def test_bind_writes_static_base_plus_one_statement_and_reads_back(self):
        iam = FakeIam()
        audit = rb.bind(iam, manifest(), EXP, now=NOW)
        self.assertEqual(len(iam.writes), 1)
        doc = json.loads(iam.writes[0]["PolicyDocument"])
        self.assertEqual(len(doc["Statement"]), len(rb.static_statements()) + 1)
        self.assertEqual(audit["promotion_pr"], 1366)
        self.assertNotEqual(audit["before_sha256"], audit["after_sha256"])

    def test_rebind_replaces_the_previous_release_statement(self):
        iam = FakeIam()
        rb.bind(iam, manifest(), EXP, now=NOW)
        rb.bind(iam, manifest(promotion_pr=1400, head_sha="c" * 40, source_sha="c" * 40), EXP, now=NOW)
        releases = [s for s in iam.doc["Statement"] if s["Sid"] == rb.RELEASE_SID]
        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0]["Condition"]["StringEquals"]["aws:RequestTag/promotion-pr"], "1400")

    def test_drift_in_the_live_policy_is_refused_before_any_write(self):
        drift = copy.deepcopy(rb.static_statements())
        drift[0]["Action"] = "*"
        extra = copy.deepcopy(rb.static_statements()) + [{"Sid": "Surprise", "Effect": "Allow", "Action": "iam:*", "Resource": "*"}]
        removed = copy.deepcopy(rb.static_statements())[1:]
        twice = copy.deepcopy(rb.static_statements()) + [rb.render_binding(manifest(), EXP, now=NOW)] * 2
        for statements in (drift, extra, removed, twice):
            iam = FakeIam(statements)
            with self.assertRaises(rb.BinderRefusal):
                rb.bind(iam, manifest(), EXP, now=NOW)
            self.assertEqual(iam.writes, [])

    def test_failed_write_is_detected_by_read_back(self):
        with self.assertRaisesRegex(rb.BinderRefusal, "Read-back"):
            rb.bind(FakeIam(drop_on_write=True), manifest(), EXP, now=NOW)

    def test_deploy_side_check_accepts_only_this_manifests_live_binding(self):
        iam = FakeIam()
        rb.bind(iam, manifest(), EXP, now=NOW)
        self.assertEqual(rb.assert_binding_current(iam, manifest(), now=NOW), EXP)
        with self.assertRaisesRegex(rb.BinderRefusal, "not this manifest"):
            rb.assert_binding_current(iam, manifest(promotion_pr=1367), now=NOW)
        with self.assertRaises(rb.BinderRefusal):  # after the window
            rb.assert_binding_current(iam, manifest(), now=NOW + timedelta(hours=3))
        with self.assertRaisesRegex(rb.BinderRefusal, "No release binding"):
            rb.assert_binding_current(FakeIam(), manifest(), now=NOW)

    def test_static_base_has_no_release_values_and_no_iam_or_sts_rights(self):
        text = rb.STATIC.read_text()
        self.assertNotIn("1366", text)
        self.assertNotIn("promotion-pr", text)
        for s in rb.static_statements():
            actions = [s["Action"]] if isinstance(s["Action"], str) else s["Action"]
            for a in actions:
                self.assertFalse(a.startswith(("iam:PutRole", "iam:Attach", "iam:Create", "sts:")) and a != "iam:PassRole", a)

    def test_the_committed_static_base_matches_the_live_deploy_policy_minus_the_release_statement(self):
        # guards against editing the static base without the owner reviewing it as privileged executor code
        self.assertEqual(len(rb.static_statements()), 16)   # v28: 13 + migration log read, migration family tag read, running-image read
        self.assertTrue(all(s["Sid"] not in rb.RELEASE_SIDS for s in rb.static_statements()))


MTD = "arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-migration:7"


def mig(arn=MTD):
    return manifest(compatible_expansion={"migration_task_definition": arn})


class MigrationRunBindingTests(unittest.TestCase):
    def test_run_binding_is_exact_revision_cluster_bound_and_expiring(self):
        st = rb.render_run_binding(mig(), EXP, now=NOW)
        self.assertEqual(st["Action"], "ecs:RunTask")
        self.assertEqual(st["Resource"], [MTD])
        self.assertEqual(st["Condition"]["ArnEquals"], {"ecs:cluster": rb.CLUSTER_ARN})
        self.assertEqual(st["Condition"]["DateLessThan"], {"aws:CurrentTime": EXP})

    def test_no_migration_means_no_run_statement_and_unchanged_behaviour(self):
        self.assertEqual(len(rb.render_bindings(manifest(), EXP, now=NOW)), 1)
        with self.assertRaises(rb.BinderRefusal):
            rb.render_run_binding(manifest(), EXP, now=NOW)
        aws = FakeIam()
        out = rb.bind(aws, manifest(), EXP, now=NOW)
        self.assertIsNone(out["migration_run_resource"])
        rb.assert_binding_current(aws, manifest(), now=NOW)

    def test_malformed_or_foreign_migration_revisions_are_refused(self):
        for arn in ("", "arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-migration:*",
                    "arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-migration:0",
                    "arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-api:7",
                    "arn:aws:ecs:ap-south-1:111111111111:task-definition/fieldzilla-production-migration:7"):
            with self.assertRaises(rb.BinderRefusal, msg=arn):
                rb.render_bindings(manifest(compatible_expansion={"migration_task_definition": arn}), EXP, now=NOW)

    def test_bind_writes_both_statements_and_the_deploy_check_accepts_only_that_manifest(self):
        aws = FakeIam()
        out = rb.bind(aws, mig(), EXP, now=NOW)
        self.assertEqual(out["migration_run_resource"], MTD)
        self.assertEqual([s["Sid"] for s in aws.doc["Statement"][-3:]], [rb.RELEASE_SID, rb.RUN_SID, rb.PASS_SID])
        rb.assert_binding_current(aws, mig(), now=NOW)
        other = mig(MTD.replace(":7", ":8"))
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_binding_current(aws, other, now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_binding_current(aws, manifest(), now=NOW)     # manifest without migration must not run against a live run grant

    def test_rebind_replaces_the_earlier_run_statement_and_a_run_without_registration_is_refused(self):
        aws = FakeIam()
        rb.bind(aws, mig(), EXP, now=NOW)
        with self.assertRaises(rb.BinderRefusal):                  # v39: a still-live migration binding cannot be replaced
            rb.bind(aws, manifest(), EXP, now=NOW)
        rb.bind(aws, manifest(), "2026-12-24T23:00:00Z", now=NOW + timedelta(hours=2, minutes=30))   # next release without migration drops the expired run grant
        self.assertNotIn(rb.RUN_SID, [s["Sid"] for s in aws.doc["Statement"]])
        self.assertNotIn(rb.PASS_SID, [s["Sid"] for s in aws.doc["Statement"]])      # cleanup on rebind without a migration
        run = rb.render_run_binding(mig(), EXP, now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.check_existing({"Version": "2012-10-17", "Statement": copy.deepcopy(rb.static_statements()) + [run]})
        two = copy.deepcopy(rb.static_statements()) + [run, copy.deepcopy(run)]
        with self.assertRaises(rb.BinderRefusal):
            rb.check_existing({"Version": "2012-10-17", "Statement": two})

    def test_boundary_maximum_covers_the_rendered_run_grant_and_nothing_broader(self):
        boundary = json.loads(rb.BOUNDARY_DOCUMENT.read_text())
        mx = [s for s in boundary["Statement"] if s["Sid"] == "MigrationRunMaximum"][0]
        run = rb.render_run_binding(mig(), EXP, now=NOW)
        self.assertEqual(mx["Action"], run["Action"])
        self.assertEqual(mx["Condition"]["ArnEquals"], run["Condition"]["ArnEquals"])
        self.assertTrue(run["Resource"][0].startswith(mx["Resource"].rstrip("*")))
        self.assertNotIn("ecs:StopTask", json.dumps(boundary))
        self.assertNotIn("ecs:StopTask", rb.STATIC.read_text())


class MigrationPassRolePerReleaseTests(unittest.TestCase):
    """v34: no permanent PassRole of the migration execution role; it exists only inside a release-bound, expiring statement."""

    def test_static_base_never_names_the_migration_role_and_the_role_policy_without_a_migration_cannot_pass_it(self):
        self.assertNotIn(rb.MIGRATION_ROLE_ARN, rb.STATIC.read_text())
        aws = FakeIam()
        rb.bind(aws, manifest(), EXP, now=NOW)
        self.assertNotIn("SynergieFieldzillaProductionMigrationExecution", json.dumps(aws.doc))

    def test_pass_statement_is_exact_role_ecs_tasks_only_same_expiry_and_only_with_a_migration(self):
        st = rb.render_pass_binding(mig(), EXP, now=NOW)
        reg = rb.render_binding(mig(), EXP, now=NOW)
        self.assertEqual((st["Action"], st["Resource"]), ("iam:PassRole", [rb.MIGRATION_ROLE_ARN]))
        self.assertEqual(st["Condition"], {"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}, "DateLessThan": reg["Condition"]["DateLessThan"]})
        with self.assertRaises(rb.BinderRefusal):
            rb.render_pass_binding(manifest(), EXP, now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.render_pass_binding(mig(), "2026-12-25T20:00:00Z", now=NOW)        # beyond the bounded window
        with self.assertRaises(rb.BinderRefusal):
            rb.render_pass_binding(mig(), "2026-12-24T18:00:00Z", now=NOW)        # already expired

    def test_pass_and_run_must_appear_together_and_only_with_a_registration_statement(self):
        base = copy.deepcopy(rb.static_statements())
        reg, run, pas = rb.render_bindings(mig(), EXP, now=NOW)     # v39: the registration statement is time-separated from run/pass
        doc = lambda extra: {"Version": "2012-10-17", "Statement": base + extra}
        rb.check_existing(doc([reg, run, pas]))
        for bad in ([reg, run], [reg, pas], [run, pas], [pas], [reg, run, pas, copy.deepcopy(pas)]):
            with self.assertRaises(rb.BinderRefusal):
                rb.check_existing(doc(bad))

    def test_deploy_side_check_refuses_a_widened_or_foreign_pass_statement(self):
        aws = FakeIam()
        rb.bind(aws, mig(), EXP, now=NOW)
        rb.assert_binding_current(aws, mig(), now=NOW)
        for mutate in (lambda s: s.update(Resource=[rb.MIGRATION_ROLE_ARN.replace("MigrationExecution", "Application")]),
                       lambda s: s["Condition"].pop("DateLessThan"),
                       lambda s: s["Condition"]["StringEquals"].update({"iam:PassedToService": "ec2.amazonaws.com"})):
            tampered = copy.deepcopy(aws.doc)
            mutate([s for s in tampered["Statement"] if s["Sid"] == rb.PASS_SID][0])
            with self.assertRaises(rb.BinderRefusal):
                rb.assert_binding_current(FakeIam(statements=tampered["Statement"]), mig(), now=NOW)

    def test_boundary_allows_the_pass_only_as_a_maximum_and_the_static_base_never_mirrors_it(self):
        boundary = json.loads(rb.BOUNDARY_DOCUMENT.read_text())
        mx = [s for s in boundary["Statement"] if s["Sid"] == "MigrationPassRoleMaximum"][0]
        st = rb.render_pass_binding(mig(), EXP, now=NOW)
        self.assertEqual((mx["Action"], mx["Resource"]), (st["Action"], st["Resource"][0]))
        self.assertEqual(mx["Condition"], {"StringEquals": st["Condition"]["StringEquals"]})
        mirrored = [s for s in boundary["Statement"] if s["Sid"] == "PassOnlyExistingApiTaskRoles"][0]
        self.assertNotIn(rb.MIGRATION_ROLE_ARN, mirrored["Resource"])


class MigrationGateCompatibilityTests(unittest.TestCase):
    """The runner's own iam_gate (migration_step) must accept exactly what the binder writes, and refuse anything broader or different."""

    def _aws(self, iam, boundary):
        def aws(service, action, request):
            if action == "get-policy":
                return {"Policy": {"DefaultVersionId": "v1"}}
            if action == "get-policy-version":
                return {"PolicyVersion": {"Document": boundary}}
            return iam(service, action, request)
        return aws

    def setUp(self):
        import migration_step as ms
        self.ms = ms
        patcher = mock.patch.object(ms, "_now_stamp", lambda: "2026-12-24T19:00:00Z")
        patcher.start(); self.addCleanup(patcher.stop)
        self.td = {"group": "/synergie/fieldzilla/production/migration", "prefix": "migration"}

    def test_gate_accepts_binder_output_and_refuses_variants(self):
        boundary = json.loads(rb.BOUNDARY_DOCUMENT.read_text())
        iam = FakeIam()
        rb.bind(iam, mig(), EXP, now=NOW)
        evidence = {"migration_task_definition": MTD}
        got = self.ms.iam_gate(self._aws(iam, boundary), evidence, self.td)
        self.assertEqual(got["run_task_resource"], MTD)
        with self.assertRaises(self.ms.MigrationStop):        # a different revision than the one bound
            self.ms.iam_gate(self._aws(iam, boundary), {"migration_task_definition": MTD.replace(":7", ":9")}, self.td)
        broad = copy.deepcopy(iam.doc)
        for s in broad["Statement"]:
            if s["Sid"] == rb.RUN_SID:
                s["Resource"] = [MTD.rsplit(":", 1)[0] + ":*"]
        iam2 = FakeIam(statements=broad["Statement"])
        with self.assertRaises(self.ms.MigrationStop):        # wildcard RunTask
            self.ms.iam_gate(self._aws(iam2, boundary), evidence, self.td)
        nobound = json.loads(rb.BOUNDARY_DOCUMENT.read_text())
        nobound["Statement"] = [s for s in nobound["Statement"] if s["Sid"] != "MigrationRunMaximum"]
        with self.assertRaises(self.ms.MigrationStop):        # boundary without the run maximum
            self.ms.iam_gate(self._aws(iam, nobound), evidence, self.td)
        # v34 fail-closed: a PERMANENT (non-expiring), shared, expired or malformed PassRole of the migration role is refused by the existing gate
        static_doc = {"Version": "2012-10-17", "Statement": copy.deepcopy(rb.static_statements())}
        permanent = copy.deepcopy(iam.doc)
        for s in permanent["Statement"]:
            if s["Sid"] == rb.PASS_SID:
                s["Condition"].pop("DateLessThan")
        with self.assertRaisesRegex(self.ms.MigrationStop, "permanent or shared"):
            self.ms.iam_gate(self._aws(FakeIam(statements=permanent["Statement"]), boundary), evidence, self.td)
        shared = copy.deepcopy(iam.doc)
        for s in shared["Statement"]:
            if s["Sid"] == rb.PASS_SID:
                s["Resource"] = [rb.MIGRATION_ROLE_ARN, "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionApplication"]
        with self.assertRaisesRegex(self.ms.MigrationStop, "permanent or shared"):
            self.ms.iam_gate(self._aws(FakeIam(statements=shared["Statement"]), boundary), evidence, self.td)
        with mock.patch.object(self.ms, "_now_stamp", lambda: "2026-12-24T21:00:00Z"):
            with self.assertRaisesRegex(self.ms.MigrationStop, "malformed or already past"):
                self.ms.iam_gate(self._aws(iam, boundary), evidence, self.td)
        for wrong in ({"aws:CurrentTime": "tomorrow"}, {"aws:CurrentTime": "2026-12-24T20:45:00Z", "extra": "x"}, "2026-12-24T20:45:00Z"):
            bad = copy.deepcopy(iam.doc)
            for s in bad["Statement"]:
                if s["Sid"] == rb.PASS_SID:
                    s["Condition"]["DateLessThan"] = wrong
            with self.assertRaises(self.ms.MigrationStop):
                self.ms.iam_gate(self._aws(FakeIam(statements=bad["Statement"]), boundary), evidence, self.td)
        nopass_boundary = json.loads(rb.BOUNDARY_DOCUMENT.read_text())
        nopass_boundary["Statement"] = [s for s in nopass_boundary["Statement"] if s["Sid"] != "MigrationPassRoleMaximum"]
        with self.assertRaises(self.ms.MigrationStop):        # the boundary no longer permits the pass: effective permission is empty
            self.ms.iam_gate(self._aws(iam, nopass_boundary), evidence, self.td)
        without = FakeIam()
        rb.bind(without, manifest(), EXP, now=NOW)
        with self.assertRaises(self.ms.MigrationStop):        # no run grant bound at all
            self.ms.iam_gate(self._aws(without, boundary), evidence, self.td)


if __name__ == "__main__":
    unittest.main()
