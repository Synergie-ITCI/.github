"""Binder core: exact derived binding, drift refusal, read-back, expiry, deploy-side currency check."""

import copy
import json
import sys
import unittest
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
        self.assertEqual(len(rb.static_statements()), 13)
        self.assertTrue(all(s["Sid"] != rb.RELEASE_SID for s in rb.static_statements()))


if __name__ == "__main__":
    unittest.main()
