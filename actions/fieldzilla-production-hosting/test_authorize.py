"""Safety contract for the production-only OpenTofu plan verifier."""

import importlib.util
import hashlib
import io
import json
import re
import tempfile
import unittest
from email.message import Message
from urllib.error import HTTPError
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("hosting_authorize", Path(__file__).with_name("authorize.py"))
authorize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(authorize)
import verify_partial_state as partial_state
import verify_interrupted_state as interrupted_state
import verify_kms_residual_state as kms_residual_state


class PlanSafetyTest(unittest.TestCase):
    def test_probe_reads_exact_owner_comment_without_authorizing_or_consuming(self):
        comment = {
            "id": 123, "user": {"login": "SaurabhVermaIN", "id": 52234089},
            "author_association": "MEMBER", "body": "existing owner approval",
            "issue_url": f"https://api.github.com/repos/{authorize.REPOSITORY}/issues/674",
        }
        argv = ["authorize.py", "probe", "--source-sha", "a" * 40,
                "--caller-sha", "b" * 40, "--workflow-tag", "refs/tags/pr-qa-v1-rc224",
                "--phase", "phase1", "--approval-comment-id", "123"]
        output = io.StringIO()
        with patch.object(authorize.sys, "argv", argv), \
                patch.object(authorize, "require_identity") as identity, \
                patch.object(authorize, "api", return_value=comment) as api, \
                patch.object(authorize, "verify_artifact", side_effect=AssertionError("artifact validation in probe")), \
                patch.object(authorize, "verify_owner_approval", side_effect=AssertionError("approval in probe")), \
                patch.object(authorize.sys, "stdout", output):
            authorize.main()
        identity.assert_called_once()
        api.assert_called_once_with(f"repos/{authorize.REPOSITORY}/issues/comments/123")
        evidence = json.loads(output.getvalue())
        self.assertEqual(evidence["comment_id"], 123)
        self.assertEqual(evidence["body_sha256"], hashlib.sha256(comment["body"].encode()).hexdigest())
        self.assertFalse(evidence["approval_granted"])
        self.assertFalse(evidence["approval_consumed"])
        comment["issue_url"] = "https://api.github.com/repos/Synergie-ITCI/.github/issues/437"
        with patch.object(authorize, "api", return_value=comment), self.assertRaises(SystemExit):
            authorize.probe_owner_comment(SimpleNamespace(approval_comment_id=123))
        with patch.object(authorize, "api") as api, self.assertRaises(SystemExit):
            authorize.probe_owner_comment(SimpleNamespace(approval_comment_id=0))
        api.assert_not_called()

    def test_probe_skips_every_aws_and_opentofu_step(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/fieldzilla-production-hosting.yml").read_text()
        guarded = []
        for step in re.split(r"\n      - name: ", workflow)[1:]:
            if any(text in step for text in ("aws-actions/configure-aws-credentials", "opentofu/setup-opentofu", "aws ", "tofu -")):
                self.assertTrue(any(guard in step for guard in (
                    "inputs.mode != 'probe'", "inputs.mode == 'plan'", "inputs.mode == 'apply'"
                )), step.splitlines()[0])
                guarded.append(step.splitlines()[0])
        self.assertGreaterEqual(len(guarded), 6)

    def test_api_failure_reports_permission_and_rate_context_without_token(self):
        headers = Message()
        headers["X-Accepted-GitHub-Permissions"] = "pull_requests=read"
        headers["X-RateLimit-Remaining"] = "500"
        path = f"repos/{authorize.REPOSITORY}/issues/comments/123"
        error = HTTPError("https://api.github.com/" + path, 403, "Forbidden", headers, None)
        with patch.dict(authorize.os.environ, {"GITHUB_TOKEN": "private-test-token"}), \
                patch.object(authorize.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(SystemExit) as caught:
                authorize.api(path)
        message = str(caught.exception)
        self.assertIn("HTTP 403", message)
        self.assertIn("pull_requests=read", message)
        self.assertIn("rate limit remaining: 500", message)
        self.assertNotIn("private-test-token", message)

    def test_workflow_checks_pr_read_access_before_aws_identity(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/fieldzilla-production-hosting.yml").read_text()
        permissions = workflow.split("\npermissions:\n", 1)[1].split("\n\n", 1)[0]
        self.assertEqual(re.findall(r"^  pull-requests: (\S+)$", permissions, re.MULTILINE), ["read"])
        probe = workflow.index("- name: Verify hosting PR comment read access")
        identity = workflow.index("- name: Verify GitHub OIDC production identity")
        self.assertLess(probe, identity)
        probe_step = workflow[probe:identity]
        self.assertIn("GH_TOKEN: ${{ github.token }}", probe_step)
        self.assertIn('gh api "repos/${GITHUB_REPOSITORY}/issues/674/comments?per_page=1" --silent', probe_step)

    def verify(self, changes, phase):
        with tempfile.TemporaryDirectory() as directory:
            plan = Path(directory) / "plan.json"
            plan.write_text(json.dumps({"resource_changes": changes}))
            authorize.check_plan(plan, phase)

    @staticmethod
    def change(address, kind="aws_s3_bucket", actions=None, after=None):
        return {
            "address": address,
            "mode": "managed",
            "type": kind,
            "change": {"actions": actions or ["create"], "before": (after or {}) if actions == ["no-op"] else None, "after": after or {}},
        }

    def test_phase_one_accepts_isolated_addition(self):
        self.verify([self.change("aws_s3_bucket.production", after={"bucket": "fieldzilla-production"})], "phase1")

    def test_production_network_repair_is_exactly_two_host_scoped_ports(self):
        def rule(name, port):
            return self.change(
                f"aws_vpc_security_group_egress_rule.{name}",
                kind="aws_vpc_security_group_egress_rule",
                after={
                    "security_group_id": "sg-0d86252daff26172b",
                    "referenced_security_group_id": "sg-0d9cdc2a3d5ef9243",
                    "ip_protocol": "tcp", "from_port": port, "to_port": port,
                },
            )

        correct = [rule("production_admin_from_alb", 80), rule("production_api_from_alb", 8000)]
        self.verify(correct, "production-network-repair")
        for unsafe in (
            [correct[0]],
            [correct[0], rule("production_api_from_alb", 8080)],
            [correct[0], self.change("aws_security_group_rule.staging", after={"name": "staging"})],
        ):
            with self.assertRaises(SystemExit):
                self.verify(unsafe, "production-network-repair")

    def test_production_bootstrap_adds_only_six_identities_and_two_dark_targets(self):
        def rule(kind, priority, host, target):
            return self.change(
                f"aws_lb_listener_rule.private_validation_{kind}[0]", "aws_lb_listener_rule",
                after={
                    "priority": priority,
                    "listener_arn": "arn:aws:elasticloadbalancing:ap-south-1:918870682888:listener/app/fieldzilla/abd764c361a9627c/a6e9b94e09bf76f8",
                    "action": [{"type": "forward", "target_group_arn": target}],
                    "condition": [
                        {"host_header": [{"values": [host]}]},
                        {"source_ip": [{"values": ["192.0.2.1/32"]}]},
                    ],
                },
            )
        api = rule("api", 302, "api.fieldzilla-validation.invalid", "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-api/07cce0ebb89838ce")
        admin = rule("admin", 303, "admin.fieldzilla-validation.invalid", "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-admin/25d953f6c0365619")
        bootstrap = [self.change(address, address.split(".")[0]) for address in (
            "aws_secretsmanager_secret.migration",
            "aws_iam_role.admin_execution",
            "aws_iam_role_policy_attachment.admin_execution",
            "aws_iam_role.migration_execution",
            "aws_iam_role_policy_attachment.migration_execution",
            "aws_iam_role_policy.migration_secret",
        )]
        self.verify([api, admin, *bootstrap], "production-bootstrap")
        for unsafe in (
            [api, admin, *bootstrap[:-1]],
            [api, admin, *bootstrap, self.change("aws_iam_role.production", "aws_iam_role")],
            [{**api, "change": {**api["change"], "after": {**api["change"]["after"], "priority": 299}}}, admin, *bootstrap],
            [{**api, "change": {**api["change"], "after": {**api["change"]["after"], "condition": [{"host_header": [{"values": ["fieldzilla.synergieinsights.in"]}]}, {"source_ip": [{"values": ["0.0.0.0/0"]}]}]}}}, admin, *bootstrap],
        ):
            with self.assertRaises(SystemExit):
                self.verify(unsafe, "production-bootstrap")

        # A failed first apply may leave exactly six reviewed resources in state.
        # The follow-up may create only the secret and its scoped role policy.
        existing = []
        for change in [api, admin, *bootstrap[1:5]]:
            copy = json.loads(json.dumps(change))
            address = copy["address"].split("[")[0]
            after = copy["change"]["after"]
            if address == "aws_iam_role.admin_execution":
                after["name"] = "SynergieFieldzillaProductionAdminExecution"
            if address == "aws_iam_role.migration_execution":
                after["name"] = "SynergieFieldzillaProductionMigrationExecution"
            if address.startswith("aws_iam_role_policy_attachment."):
                suffix = address.split(".")[1]
                after["role"] = ("SynergieFieldzillaProductionAdminExecution" if suffix == "admin_execution"
                                 else "SynergieFieldzillaProductionMigrationExecution")
                after["policy_arn"] = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
            copy["change"]["actions"] = ["no-op"]
            copy["change"]["before"] = json.loads(json.dumps(after))
            existing.append(copy)
        residual = [bootstrap[0], bootstrap[5], *existing]
        self.verify(residual, "production-bootstrap")
        for unsafe in (
            [bootstrap[0], *existing],
            [*residual, self.change("aws_iam_role.unexpected", "aws_iam_role")],
            [*residual[:-1]],
            [{**existing[0], "change": {**existing[0]["change"], "after": {
                **existing[0]["change"]["after"], "priority": 301}}}, *residual[:2], *existing[1:]],
        ):
            with self.assertRaises(SystemExit):
                self.verify(unsafe, "production-bootstrap")

    def test_rehearsal_requires_complete_isolated_target_and_rejects_live_changes(self):
        required = [
            self.change("aws_vpc.rehearsal", "aws_vpc", after={"cidr_block": "10.77.0.0/20"}),
            self.change("aws_db_instance.rehearsal", "aws_db_instance", after={"identifier": "fieldzilla-production-rehearsal"}),
            self.change("aws_s3_bucket.attachments", after={"bucket": "syn-fz-rehearsal-attachments-918870682888-aps1"}),
            self.change("aws_s3_bucket_logging.attachments", "aws_s3_bucket_logging"),
            self.change("aws_lb.rehearsal", "aws_lb", after={"name": "fieldzilla-production-rehearsal"}),
            self.change("aws_ecs_cluster.rehearsal", "aws_ecs_cluster", after={"name": "fieldzilla-production-rehearsal"}),
            self.change("aws_cloudwatch_log_group.container_insights", "aws_cloudwatch_log_group", after={"name": "/aws/ecs/containerinsights/fieldzilla-production-rehearsal/performance"}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps({"resource_changes": required}))
            authorize.check_rehearsal_plan(path)
            for extra in (
                self.change("aws_lb_listener_rule.production", "aws_lb_listener_rule", after={"name": "fieldzilla-production"}),
                self.change("aws_db_instance.staging", "aws_db_instance", actions=["update"]),
                self.change("aws_s3_bucket.attachments", after={"bucket": "fieldzilla-production-live"}),
            ):
                with self.subTest(extra=extra["address"]), self.assertRaises(SystemExit):
                    path.write_text(json.dumps({"resource_changes": required + [extra]}))
                    authorize.check_rehearsal_plan(path)

    def test_rehearsal_cleanup_requires_only_rds_protection_then_owned_deletes(self):
        rds = self.change("aws_db_instance.rehearsal", "aws_db_instance", actions=["update"], after={"deletion_protection": False})
        rds["change"]["before"] = {"deletion_protection": True}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps({"resource_changes": [rds]}))
            authorize.check_rehearsal_plan(path, "cleanup-protection")
            bad = self.change("aws_vpc.rehearsal", "aws_vpc", actions=["update"])
            path.write_text(json.dumps({"resource_changes": [rds, bad]}))
            with self.assertRaises(SystemExit):
                authorize.check_rehearsal_plan(path, "cleanup-protection")
            required = [
                self.change(address, actions=["delete"], after={}) for address in (
                    "aws_vpc.rehearsal", "aws_db_instance.rehearsal",
                    "aws_s3_bucket.attachments", "aws_s3_bucket_logging.attachments",
                    "aws_lb.rehearsal", "aws_ecs_cluster.rehearsal",
                    "aws_cloudwatch_log_group.container_insights",
                )
            ]
            path.write_text(json.dumps({"resource_changes": required}))
            authorize.check_rehearsal_plan(path, "cleanup-destroy")
            path.write_text(json.dumps({"resource_changes": required[:-1]}))
            with self.assertRaises(SystemExit):
                authorize.check_rehearsal_plan(path, "cleanup-destroy")

    def test_partial_rehearsal_cleanup_is_exact_destroy_only(self):
        changes = []
        for base, count in partial_state.PARTIAL_COUNTS.items():
            for index in range(count):
                address = f'{base}["{index}"]' if count > 1 else base
                changes.append(self.change(address, base.split(".")[0], actions=["delete"], after={}))
                changes[-1]["change"]["before"] = {"tags_all": partial_state.EXPECTED_TAGS}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps({"resource_changes": changes}))
            authorize.check_rehearsal_plan(path, "cleanup-partial", partial_state.SOURCE, partial_state.EXPIRY)
            untagged = json.loads(json.dumps(changes))
            untagged[0]["change"]["before"]["tags_all"] = {}
            path.write_text(json.dumps({"resource_changes": untagged}))
            with self.assertRaises(SystemExit):
                authorize.check_rehearsal_plan(path, "cleanup-partial", partial_state.SOURCE, partial_state.EXPIRY)
            for altered in (changes[:-1], changes + [self.change("aws_db_instance.production", actions=["delete"])],
                            [{**changes[0], "change": {**changes[0]["change"], "actions": ["update"]}}, *changes[1:]]):
                with self.assertRaises(SystemExit):
                    path.write_text(json.dumps({"resource_changes": altered}))
                    authorize.check_rehearsal_plan(path, "cleanup-partial", partial_state.SOURCE, partial_state.EXPIRY)
            path.write_text(json.dumps({"resource_changes": changes}))
            with self.assertRaises(SystemExit):
                authorize.check_rehearsal_plan(path, "cleanup-partial", "a" * 40, partial_state.EXPIRY)

    def test_interrupted_cleanup_is_bound_to_full_inventory_and_deletes_only(self):
        changes = []
        for base, count in interrupted_state.COUNTS.items():
            for index in range(count):
                address = f'{base}["{index}"]' if count > 1 else base
                changes.append(self.change(address, base.split(".")[0], actions=["delete"], after={}))
                changes[-1]["change"]["before"] = {"tags_all": interrupted_state.TAGS}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            def check(rows, source=interrupted_state.SOURCE):
                path.write_text(json.dumps({"resource_changes": rows}))
                with patch.object(authorize, "identity_digest", return_value=interrupted_state.ID_SHA256):
                    authorize.check_rehearsal_plan(path, "cleanup-interrupted", source, interrupted_state.EXPIRY)
            check(changes)
            path.write_text(json.dumps({"resource_changes": changes}))
            with self.assertRaises(SystemExit):
                authorize.check_rehearsal_plan(path, "cleanup-interrupted", interrupted_state.SOURCE, interrupted_state.EXPIRY)
            for rows in (
                changes[:-1],
                changes + [self.change("aws_db_instance.production", actions=["delete"])],
                [{**changes[0], "change": {**changes[0]["change"], "actions": ["update"]}}, *changes[1:]],
                [{**changes[0], "change": {**changes[0]["change"], "before": {"tags_all": {}}}}, *changes[1:]],
            ):
                with self.assertRaises(SystemExit):
                    check(rows)
            with self.assertRaises(SystemExit):
                check(changes, "a" * 40)

    def test_kms_residual_cleanup_requires_exact_two_deletes(self):
        alias = self.change("aws_kms_alias.rehearsal", "aws_kms_alias", actions=["delete"], after={})
        alias["change"]["before"] = {
            "id": kms_residual_state.ALIAS, "name": kms_residual_state.ALIAS,
            "target_key_id": kms_residual_state.KEY_ID,
        }
        key = self.change("aws_kms_key.rehearsal", "aws_kms_key", actions=["delete"], after={})
        key["change"]["before"] = {
            "id": kms_residual_state.KEY_ID, "tags_all": kms_residual_state.TAGS,
            "deletion_window_in_days": 7, "is_enabled": True,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            def check(rows, source=kms_residual_state.SOURCE):
                path.write_text(json.dumps({"resource_changes": rows}))
                authorize.check_rehearsal_plan(path, "cleanup-kms-residual", source, kms_residual_state.EXPIRY)
            check([alias, key])
            for rows in ([alias], [alias, key, self.change("aws_vpc.rehearsal", "aws_vpc", actions=["delete"])],
                         [{**alias, "change": {**alias["change"], "before": {**alias["change"]["before"], "target_key_id": "other"}}}, key],
                         [alias, {**key, "change": {**key["change"], "actions": ["update"]}}]):
                with self.assertRaises(SystemExit):
                    check(rows)
            with self.assertRaises(SystemExit):
                check([alias, key], "a" * 40)

    def test_kms_residual_state_rejects_alias_and_key_drift(self):
        def resource(kind, name, attributes, mode="managed"):
            return {"mode": mode, "type": kind, "name": name,
                    "instances": [{"attributes": attributes}]}
        state = {
            "lineage": interrupted_state.LINEAGE, "serial": kms_residual_state.SERIAL,
            "outputs": {}, "resources": [
                resource("aws_kms_alias", "rehearsal", {
                    "id": kms_residual_state.ALIAS, "name": kms_residual_state.ALIAS,
                    "target_key_id": kms_residual_state.KEY_ID}),
                resource("aws_kms_key", "rehearsal", {
                    "id": kms_residual_state.KEY_ID, "tags_all": kms_residual_state.TAGS,
                    "deletion_window_in_days": 7, "is_enabled": True}),
                resource("aws_caller_identity", "current", {}, "data"),
                resource("aws_iam_policy_document", "rehearsal_kms", {}, "data"),
            ],
        }
        kms_residual_state.verify(state, kms_residual_state.SOURCE, kms_residual_state.EXPIRY)
        for change in ({"serial": 36}, {"outputs": {"target": {}}},
                       {"resources": state["resources"][:-1]}):
            with self.assertRaises(ValueError):
                kms_residual_state.verify({**state, **change}, kms_residual_state.SOURCE, kms_residual_state.EXPIRY)
        altered = json.loads(json.dumps(state))
        altered["resources"][0]["instances"][0]["attributes"]["target_key_id"] = "other"
        with self.assertRaises(ValueError):
            kms_residual_state.verify(altered, kms_residual_state.SOURCE, kms_residual_state.EXPIRY)

    def test_partial_state_verifier_rejects_drift(self):
        resources = []
        for address, count in partial_state.PARTIAL_COUNTS.items():
            typ, name = address.split(".")
            if address == "aws_vpc_endpoint.services":
                keys = sorted(partial_state.ENDPOINTS)
            elif address == "aws_iam_role.execution":
                keys = sorted(partial_state.EXECUTION_ROLES)
            else:
                keys = [None]
            resources.append({"mode": "managed", "type": typ, "name": name,
                              "instances": [{"index_key": key,
                                             **({"status": "tainted"} if key in partial_state.TAINTED.get(address, set()) else {}),
                                             "attributes": {"tags_all": partial_state.EXPECTED_TAGS}} for key in keys]})
        for address in partial_state.DATA_SOURCES:
            typ, name = address.split(".")
            resources.append({"mode": "data", "type": typ, "name": name, "instances": [{}]})
        state = {"lineage": partial_state.LINEAGE, "serial": partial_state.SERIAL,
                 "outputs": {}, "resources": resources}
        partial_state.verify(state, partial_state.SOURCE, partial_state.EXPIRY)
        for changed in ({**state, "serial": state["serial"] + 1},
                        {**state, "outputs": {"target": {"value": {}}}},
                        {**state, "resources": resources[:-1]}):
            with self.assertRaises(ValueError):
                partial_state.verify(changed, partial_state.SOURCE, partial_state.EXPIRY)

    def test_phase_one_rejects_existing_resource_mutation(self):
        with self.assertRaises(SystemExit):
            self.verify([self.change("aws_db_instance.staging", "aws_db_instance", ["update"])], "phase1")

    def test_phase_one_rejects_shared_listener_addition(self):
        with self.assertRaises(SystemExit):
            self.verify([self.change("aws_lb_listener_rule.hosting_health", "aws_lb_listener_rule")], "phase1")

    def test_phase_one_rejects_staging_reference_in_new_resource(self):
        with self.assertRaises(SystemExit):
            self.verify([self.change("aws_iam_role.production", "aws_iam_role", after={"name": "staging-role"})], "phase1")

    def test_phase_two_accepts_only_three_shared_additions(self):
        self.verify([
            self.change("aws_lb_listener_certificate.production", "aws_lb_listener_certificate"),
            self.change("aws_lb_listener_rule.hosting_health", "aws_lb_listener_rule"),
            self.change("aws_lb_listener_rule.application_pending", "aws_lb_listener_rule"),
        ], "phase2")

    def test_phase_two_rejects_other_addition(self):
        with self.assertRaises(SystemExit):
            self.verify([
                self.change("aws_lb_listener_certificate.production", "aws_lb_listener_certificate"),
                self.change("aws_lb_listener_rule.hosting_health", "aws_lb_listener_rule"),
                self.change("aws_lb_listener_rule.application_pending", "aws_lb_listener_rule"),
                self.change("aws_db_instance.unreviewed", "aws_db_instance"),
            ], "phase2")

    def test_production_routing_allows_only_api_path_and_admin_cutover(self):
        listener = "arn:aws:elasticloadbalancing:ap-south-1:918870682888:listener/app/fieldzilla/abd764c361a9627c/a6e9b94e09bf76f8"
        host = {"host_header": [{"values": ["fieldzilla.synergieinsights.in"]}]}
        api = self.change(
            "aws_lb_listener_rule.application_api[0]", "aws_lb_listener_rule",
            after={
                "listener_arn": listener, "priority": 299,
                "action": [{"type": "forward", "target_group_arn": "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-api/07cce0ebb89838ce"}],
                "condition": [host, {"path_pattern": [{"values": ["/api/v1/*"]}]}],
            },
        )
        before = {
            "listener_arn": listener, "priority": 301, "condition": [host],
            "action": [{"type": "fixed-response", "fixed_response": [{
                "content_type": "text/plain", "message_body": "FieldZilla team application not deployed", "status_code": "503",
            }]}],
        }
        after = {**before, "action": [{
            **before["action"][0],
            "type": "forward",
            "target_group_arn": "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-admin/25d953f6c0365619",
        }]}
        admin = self.change("aws_lb_listener_rule.application_pending[0]", "aws_lb_listener_rule", ["update"], after)
        admin["change"]["before"] = before
        self.verify([api, admin], "production-routing")
        for altered in (
            [api],
            [api, admin, self.change("aws_lb_listener_rule.staging", "aws_lb_listener_rule")],
            [{**api, "change": {**api["change"], "after": {**api["change"]["after"], "priority": 50}}}, admin],
            [api, {**admin, "change": {**admin["change"], "after": {**after, "priority": 50}}}],
            [api, {**admin, "change": {**admin["change"], "after": {**after, "action": [{**after["action"][0], "fixed_response": []}]}}}],
        ):
            with self.subTest(altered=altered), self.assertRaises(SystemExit):
                self.verify(altered, "production-routing")

    def monitoring_plan(self):
        creates = []
        for address, kind in authorize.MONITORING_CREATES.items():
            after = {}
            unknown = {}
            if kind == "aws_sns_topic_subscription":
                after = {"protocol": "email", "endpoint": authorize.ALARM_RECIPIENT}
            if kind == "aws_cloudwatch_metric_alarm":
                unknown = {"alarm_actions": [True], "ok_actions": [True]}
            change = self.change(address, kind, after=after)
            change["change"]["after_unknown"] = unknown
            creates.append(change)
        health = {"path": "/api/v1/health", "matcher": "200", "interval": 30}
        target = self.change("aws_lb_target_group.api", "aws_lb_target_group", ["update"],
                             {"name": "pmp-production-api", "health_check": [{**health, "path": "/api/v1/health/ready"}]})
        target["change"]["before"] = {"name": "pmp-production-api", "health_check": [health]}
        quiet = self.change("aws_db_instance.production", "aws_db_instance", ["no-op"], {"x": 1})
        quiet["change"]["before"] = {"x": 1}
        return creates, target, quiet

    def test_production_monitoring_allows_exactly_the_reviewed_alarms_and_health_path(self):
        creates, target, quiet = self.monitoring_plan()
        self.verify(creates + [target, quiet], "production-monitoring")

    def test_production_monitoring_rejects_any_other_subscriber_or_unnotified_alarm(self):
        creates, target, quiet = self.monitoring_plan()
        subscription = next(c for c in creates if c["type"] == "aws_sns_topic_subscription")
        alarm = next(c for c in creates if c["type"] == "aws_cloudwatch_metric_alarm")
        variants = {
            "other recipient": [{**subscription, "change": {**subscription["change"], "after": {"protocol": "email", "endpoint": "someone.else@example.com"}}}],
            "sms subscriber": [{**subscription, "change": {**subscription["change"], "after": {"protocol": "sms", "endpoint": authorize.ALARM_RECIPIENT}}}],
            "alarm without notification": [{**alarm, "change": {**alarm["change"], "after_unknown": {"alarm_actions": [True]}}}],
        }
        for name, replacement in variants.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                swapped = [replacement[0] if c["address"] == replacement[0]["address"] else c for c in creates]
                self.verify(swapped + [target, quiet], "production-monitoring")

    def test_production_monitoring_update_may_change_only_the_health_check_path(self):
        creates, target, quiet = self.monitoring_plan()
        before, after = target["change"]["before"], target["change"]["after"]
        variants = {
            "other path": {**after, "health_check": [{**after["health_check"][0], "path": "/"}]},
            "matcher changed": {**after, "health_check": [{**after["health_check"][0], "matcher": "200-499"}]},
            "other attribute": {**after, "name": "renamed"},
        }
        for name, changed in variants.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.verify(creates + [{**target, "change": {**target["change"], "after": changed}}, quiet], "production-monitoring")
        _ = before

    def test_production_monitoring_rejects_missing_extra_destructive_or_other_updates(self):
        creates, target, quiet = self.monitoring_plan()
        cases = {
            "missing create": creates[1:] + [target, quiet],
            "missing health update": creates + [quiet],
            "extra create": creates + [target, quiet, self.change("aws_s3_bucket.extra")],
            "other update": creates + [target, self.change("aws_db_instance.production", "aws_db_instance", ["update"])],
            "delete": creates + [target, self.change("aws_db_instance.production", "aws_db_instance", ["delete"])],
            "replace target": creates + [{**target, "change": {**target["change"], "actions": ["delete", "create"]}}, quiet],
            "staging": creates + [target, quiet, self.change("aws_s3_bucket.staging")],
        }
        for name, changes in cases.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.verify(changes, "production-monitoring")

    def p0_monitoring_plan(self):
        topic = authorize.P0_TOPIC
        alarm_fields = {
            "comparison_operator": "GreaterThanOrEqualToThreshold",
            "actions_enabled": True,
            "evaluation_periods": 2,
            "period": 60,
            "treat_missing_data": "notBreaching",
            "alarm_actions": [topic],
            "ok_actions": [topic],
        }
        alb = self.change("aws_cloudwatch_metric_alarm.alb_5xx", "aws_cloudwatch_metric_alarm", after={
            **alarm_fields, "alarm_name": "fieldzilla-shared-alb-generated-5xx",
            "metric_name": "HTTPCode_ELB_5XX_Count", "namespace": "AWS/ApplicationELB",
            "statistic": "Sum", "threshold": 5,
            "dimensions": {"LoadBalancer": "app/fieldzilla/abd764c361a9627c"},
        })
        memory = self.change("aws_cloudwatch_metric_alarm.api_memory", "aws_cloudwatch_metric_alarm", after={
            **alarm_fields, "alarm_name": "fieldzilla-production-api-memory-high",
            "metric_name": "MemoryUtilization", "namespace": "AWS/ECS",
            "statistic": "Maximum", "threshold": 80,
            "dimensions": {"ClusterName": "fieldzilla-production", "ServiceName": "fieldzilla-production-api"},
        })
        pattern = {
            "source": ["aws.ecs"], "detail-type": ["ECS Task State Change"],
            "detail": {"clusterArn": [authorize.P0_CLUSTER],
                       "group": ["service:fieldzilla-production-api"],
                       "lastStatus": ["STOPPED"],
                       "stopCode": ["EssentialContainerExited", "TaskFailedToStart"]},
        }
        rule = self.change("aws_cloudwatch_event_rule.api_unexpected_stop", "aws_cloudwatch_event_rule",
                           after={"name": authorize.P0_RULE, "event_pattern": json.dumps(pattern), "is_enabled": True, "event_bus_name": "default"})
        target = self.change("aws_cloudwatch_event_target.api_unexpected_stop", "aws_cloudwatch_event_target",
                             after={"rule": authorize.P0_RULE, "arn": topic, "role_arn": None, "event_bus_name": "default",
                                    "input_transformer": [{"input_paths": {
                                        "task": "$.detail.taskArn", "stopped_reason": "$.detail.stoppedReason",
                                        "exit_code": "$.detail.containers[0].exitCode",
                                        "container_reason": "$.detail.containers[0].reason"},
                                        "input_template": "\"FieldZilla production API task stopped unexpectedly. Task: <task>. Stop: <stopped_reason>. Exit: <exit_code>. Container: <container_reason>.\""}]})
        policy = {
            "Id": "__default_policy_ID", "Version": "2012-10-17", "Statement": [
                {"Sid": "__default_statement_ID", "Effect": "Allow", "Principal": {"AWS": "*"},
                 "Action": ["SNS:GetTopicAttributes", "SNS:SetTopicAttributes", "SNS:AddPermission",
                            "SNS:RemovePermission", "SNS:DeleteTopic", "SNS:Subscribe",
                            "SNS:ListSubscriptionsByTopic", "SNS:Publish"],
                 "Resource": topic, "Condition": {"StringEquals": {"AWS:SourceOwner": "918870682888"}}},
                {"Sid": "AllowFieldZillaApiStopEvent", "Effect": "Allow",
                 "Principal": {"Service": "events.amazonaws.com"}, "Action": "SNS:Publish",
                 "Resource": topic, "Condition": {"ArnEquals": {"aws:SourceArn": authorize.P0_RULE_ARN}}},
            ],
        }
        topic_policy = self.change("aws_sns_topic_policy.alerts_with_ecs_events", "aws_sns_topic_policy",
                                   after={"arn": topic, "policy": json.dumps(policy)})
        quiet = self.change("aws_db_instance.production", "aws_db_instance", ["no-op"], {"id": "existing"})
        return [alb, memory, rule, target, topic_policy, quiet]

    def test_p0_monitoring_accepts_only_reviewed_additions(self):
        self.verify(self.p0_monitoring_plan(), "production-monitoring")

    def test_p0_monitoring_partial_apply_continuation_requires_exact_existing_resources(self):
        partial = self.p0_monitoring_plan()
        for index in (1, 4):
            partial[index]["change"]["actions"] = ["no-op"]
            partial[index]["change"]["before"] = partial[index]["change"]["after"]
        partial[1]["change"]["after"]["datapoints_to_alarm"] = 0
        partial[1]["change"]["before"] = partial[1]["change"]["after"]
        self.verify(partial, "production-monitoring")

        cases = {
            "missing memory alarm": [change for change in partial if change["address"] != "aws_cloudwatch_metric_alarm.api_memory"],
            "missing topic policy": [change for change in partial if change["address"] != "aws_sns_topic_policy.alerts_with_ecs_events"],
            "duplicate memory alarm": partial + [json.loads(json.dumps(partial[1]))],
            "memory alarm update": json.loads(json.dumps(partial)),
            "one of two alarm datapoints": json.loads(json.dumps(partial)),
            "changed topic policy": json.loads(json.dumps(partial)),
        }
        cases["memory alarm update"][1]["change"]["actions"] = ["update"]
        cases["one of two alarm datapoints"][1]["change"]["after"]["datapoints_to_alarm"] = 1
        cases["one of two alarm datapoints"][1]["change"]["before"] = cases["one of two alarm datapoints"][1]["change"]["after"]
        cases["changed topic policy"][4]["change"]["after"]["policy"] = "{}"
        cases["changed topic policy"][4]["change"]["before"] = cases["changed topic policy"][4]["change"]["after"]
        for name, changes in cases.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.verify(changes, "production-monitoring")

    def test_p0_monitoring_rejects_broader_alerts_permissions_and_mutations(self):
        baseline = self.p0_monitoring_plan()
        variants = {
            "lower alert threshold": (0, "threshold", 0),
            "mismatched ALB unit": (0, "unit", "Percent"),
            "mismatched memory unit": (1, "unit", "Count"),
            "created alarm default zero": (1, "datapoints_to_alarm", 0),
            "disabled alarm actions": (0, "actions_enabled", False),
            "wrong event bus": (2, "event_bus_name", "custom-bus"),
            "wrong target bus": (3, "event_bus_name", "custom-bus"),
            "unreviewed dead-letter route": (3, "dead_letter_config", [{"arn": "arn:aws:sqs:ap-south-1:918870682888:other"}]),
            "unreviewed retry override": (3, "retry_policy", [{"maximum_retry_attempts": 0}]),
            "other target ARN": (3, "arn", "arn:aws:sns:ap-south-1:918870682888:other"),
            "wildcard event source": (2, "event_pattern", json.dumps({"source": ["aws.ecs"]})),
            "unverifiable policy": (4, "policy", ""),
        }
        for name, (index, key, value) in variants.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                changed = json.loads(json.dumps(baseline))
                changed[index]["change"]["after"][key] = value
                self.verify(changed, "production-monitoring")
        for name, mutate in {
            "extra event content": lambda plan: plan[3]["change"]["after"]["input_transformer"][0].update(
                input_template='"<task> <container_reason> <stopped_reason> <exit_code> <secret>"'),
            "duplicate policy Sid": lambda plan: plan[4]["change"]["after"].update(
                policy=json.dumps({**json.loads(plan[4]["change"]["after"]["policy"]),
                                   "Statement": json.loads(plan[4]["change"]["after"]["policy"])["Statement"]
                                   + [{"Sid": "__default_statement_ID", "Effect": "Allow",
                                       "Principal": "*", "Action": "SNS:Publish", "Resource": "*"}]})),
        }.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                changed = json.loads(json.dumps(baseline))
                mutate(changed)
                self.verify(changed, "production-monitoring")
        for name, changed in {
            "missing alarm": baseline[1:],
            "extra resource": baseline + [self.change("aws_s3_bucket.extra")],
            "database update": baseline + [self.change("aws_db_instance.production", "aws_db_instance", ["update"])],
        }.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.verify(changed, "production-monitoring")

    def capacity_plan(self):
        template_id = "lt-091c01b8d831cae36"
        template_before = {"id": template_id, "instance_type": "c6g.medium", "image_id": "ami-current", "default_version": 1, "latest_version": 1}
        template_after = {**template_before, "instance_type": "c6g.large", "default_version": None, "latest_version": None}
        template = self.change("aws_launch_template.production", "aws_launch_template", ["update"], template_after)
        template["change"]["before"] = template_before
        template["change"]["after_unknown"] = {"default_version": True, "latest_version": True}
        group_before = {"name": "fieldzilla-production-ecs", "min_size": 2, "max_size": 2,
                        "desired_capacity": 2, "launch_template": [{"id": template_id, "name": "production", "version": "1"}]}
        group_after = {**group_before, "launch_template": [{"id": template_id, "name": "production"}]}
        group = self.change("aws_autoscaling_group.production", "aws_autoscaling_group", ["update"], group_after)
        group["change"]["before"] = group_before
        group["change"]["after_unknown"] = {"launch_template": [{"version": True}]}
        unchanged = self.change("aws_db_instance.production", "aws_db_instance", ["no-op"], {"instance_class": "db.t3.medium"})
        return [template, group, unchanged]

    def test_production_capacity_allows_only_existing_two_host_cpu_upgrade(self):
        self.verify(self.capacity_plan(), "production-capacity")

    def test_production_capacity_rejects_other_changes(self):
        plan = self.capacity_plan()
        template, group, unchanged = plan
        variants = {
            "missing group": [template, unchanged],
            "wrong host size": [{**template, "change": {**template["change"], "after": {**template["change"]["after"], "instance_type": "c6g.xlarge"}}}, group, unchanged],
            "other template field": [{**template, "change": {**template["change"], "after": {**template["change"]["after"], "image_id": "ami-other"}}}, group, unchanged],
            "scale out": [template, {**group, "change": {**group["change"], "after": {**group["change"]["after"], "desired_capacity": 3}}}, unchanged],
            "wrong template": [template, {**group, "change": {**group["change"], "after": {**group["change"]["after"], "launch_template": [{"id": "lt-other", "name": "production"}]}}}, unchanged],
            "unchanged group version": [template, {**group, "change": {**group["change"], "after": {**group["change"]["after"], "launch_template": group["change"]["before"]["launch_template"]}}}, unchanged],
            "unbound group version": [template, {**group, "change": {**group["change"], "after_unknown": {}}}, unchanged],
            "unbound default version": [{**template, "change": {**template["change"], "after_unknown": {"latest_version": True}}}, group, unchanged],
            "changed default version": [{**template, "change": {**template["change"], "after": {**template["change"]["after"], "default_version": 3}}}, group, unchanged],
            "database update": [template, group, self.change("aws_db_instance.production", "aws_db_instance", ["update"])],
            "alarm deletion": [template, group, self.change("aws_sns_topic_subscription.alert_email", "aws_sns_topic_subscription", ["delete"])],
            "template replacement": [{**template, "change": {**template["change"], "actions": ["delete", "create"]}}, group, unchanged],
            "staging change": [template, group, self.change("aws_s3_bucket.staging")],
        }
        for name, changes in variants.items():
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.verify(changes, "production-capacity")

    def test_partial_recovery_preserves_unchanged_production_resources(self):
        unchanged = self.change("aws_lb_target_group.api", "aws_lb_target_group", ["no-op"], {"name": "pmp-production-api"})
        unchanged["change"]["before"] = unchanged["change"]["after"].copy()
        self.verify([unchanged, self.change("aws_db_instance.production", "aws_db_instance")], "phase1")

    def test_noop_does_not_hide_mutation_move_import_or_staging(self):
        addition = self.change("aws_db_instance.production", "aws_db_instance")
        for patch_value in (
            {"change": {"actions": ["no-op"], "before": {"x": 1}, "after": {"x": 2}}},
            {"previous_address": "aws_s3_bucket.old"},
            {"change": {"actions": ["no-op"], "before": {}, "after": {}, "importing": {"id": "bucket"}}},
            {"address": "aws_s3_bucket.staging"},
        ):
            with self.subTest(patch_value=patch_value), self.assertRaises(SystemExit):
                unchanged = self.change("aws_s3_bucket.production", actions=["no-op"])
                unchanged.update(patch_value)
                self.verify([addition, unchanged], "phase1")

    def test_recovery_rejects_delete_update_and_both_replacement_orders(self):
        for actions in (["update"], ["delete"], ["delete", "create"], ["create", "delete"]):
            with self.subTest(actions=actions), self.assertRaises(SystemExit):
                self.verify([self.change("aws_lb_target_group.api", "aws_lb_target_group", actions)], "phase1")

    def test_phase_two_counts_additions_without_recreating_existing_hosting(self):
        self.verify([
            self.change("aws_s3_bucket.production", actions=["no-op"]),
            self.change("aws_lb_listener_certificate.production", "aws_lb_listener_certificate"),
            self.change("aws_lb_listener_rule.hosting_health", "aws_lb_listener_rule"),
            self.change("aws_lb_listener_rule.application_pending", "aws_lb_listener_rule"),
        ], "phase2")

    def test_phase_one_rejects_shared_alb_even_when_marked_unchanged(self):
        with self.assertRaises(SystemExit):
            self.verify([
                self.change("aws_s3_bucket.production"),
                self.change("aws_lb_listener_rule.hosting_health", "aws_lb_listener_rule", ["no-op"]),
            ], "phase1")

    def test_phase_two_shared_noops_cannot_mask_other_creates(self):
        with self.assertRaises(SystemExit):
            self.verify([
                self.change("aws_lb_listener_certificate.production", "aws_lb_listener_certificate", ["no-op"]),
                self.change("aws_lb_listener_rule.hosting_health", "aws_lb_listener_rule", ["no-op"]),
                self.change("aws_lb_listener_rule.application_pending", "aws_lb_listener_rule", ["no-op"]),
                *[self.change(f"aws_s3_bucket.extra_{i}") for i in range(3)],
            ], "phase2")

    def test_noop_only_plan_cannot_authorize_apply(self):
        with self.assertRaises(SystemExit):
            self.verify([self.change("aws_s3_bucket.production", actions=["no-op"])], "phase1")

    def test_approval_must_be_owner_comment_on_consumer_pr(self):
        args = SimpleNamespace(
            approval_comment_id=123, phase="phase1", source_sha="a" * 40,
            caller_sha="b" * 40, plan_run_id=42, artifact_id=43,
            artifact_digest="c" * 64, plan_sha256="d" * 64,
        )
        body = (
            "APPROVE FIELDZILLA PRODUCTION HOSTING phase1\n"
            f"Source: {args.source_sha}\nCaller: {args.caller_sha}\n"
            "Plan run: 42\nArtifact ID: 43\n"
            f"Artifact SHA-256: {args.artifact_digest}\nPlan SHA-256: {args.plan_sha256}\n"
            f"State key: {authorize.STATE_KEY}"
        )
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        comment = {
            "user": {"login": "SaurabhVermaIN", "id": 52234089},
            "author_association": "OWNER", "body": body,
            "issue_url": f"https://api.github.com/repos/{authorize.REPOSITORY}/issues/674",
            "created_at": now, "updated_at": now,
        }

        def fake_api(path):
            if "/environments/" in path:
                return {"protection_rules": []}
            if "/issues/comments/" in path:
                return comment
            if "/deployments?" in path:
                return []
            raise AssertionError(path)

        with patch.object(authorize, "api", side_effect=fake_api):
            self.assertEqual(authorize.verify_owner_approval(args), "fieldzilla-hosting-approval:123")
            comment["body"] = body.replace("\n", "\r\n")
            self.assertEqual(authorize.verify_owner_approval(args), "fieldzilla-hosting-approval:123")
            comment["body"] = comment["body"].replace("Plan run: 42", "Plan run: 44")
            with self.assertRaises(SystemExit):
                authorize.verify_owner_approval(args)
            comment["body"] = body
            comment["issue_url"] = "https://api.github.com/repos/Synergie-ITCI/.github/issues/437"
            with self.assertRaises(SystemExit):
                authorize.verify_owner_approval(args)

    def test_plan_upload_produces_exact_rehearsal_owner_comment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan = root / "hosting.tfplan"
            plan.write_bytes(b"reviewed binary plan")
            plan_sha = hashlib.sha256(plan.read_bytes()).hexdigest()
            args = SimpleNamespace(
                target="rehearsal", phase="cleanup-kms-residual",
                source_sha=interrupted_state.SOURCE, caller_sha="b" * 40,
                plan_run_id=42, artifact_id=43, artifact_digest="c" * 64,
                plan_sha256=plan_sha, expires_at="2026-11-14T15:30:00Z",
                resource_expires_at=interrupted_state.EXPIRY,
                artifact_dir=str(root), template_output=str(root / "approval.txt"),
            )
            metadata = {
                "repository": authorize.REPOSITORY, "source_sha": args.source_sha,
                "caller_sha": args.caller_sha, "phase": args.phase,
                "target": args.target, "expires_at": args.expires_at,
                "resource_expires_at": args.resource_expires_at,
                "state_key": authorize.REHEARSAL_STATE_KEY,
                "plan_sha256": plan_sha,
            }
            (root / "metadata.json").write_text(json.dumps(metadata))
            with patch.dict(authorize.os.environ, {"GITHUB_RUN_ID": "42"}):
                authorize.render_approval_template(args)
                self.assertEqual((root / "approval.txt").read_text(), authorize.approval_text(args) + "\n")
                metadata["caller_sha"] = "a" * 40
                (root / "metadata.json").write_text(json.dumps(metadata))
                with self.assertRaises(SystemExit):
                    authorize.render_approval_template(args)
                metadata["caller_sha"] = args.caller_sha
                (root / "metadata.json").write_text(json.dumps(metadata))
                plan.write_bytes(b"changed binary plan")
                with self.assertRaises(SystemExit):
                    authorize.render_approval_template(args)


class MonitoringPhaseWorkflowTests(unittest.TestCase):
    """The reusable workflow can create only the designated owner as alarm subscriber."""

    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        cls.source = (root / ".github/workflows/fieldzilla-production-hosting.yml").read_text()

    def test_phase_gets_a_fixed_single_recipient_and_other_phases_get_none(self):
        self.assertIn("production-monitoring", self.source)
        self.assertEqual(self.source.count("alarm_notification_emails="), 1)
        self.assertIn("alarm_emails='[\"saurabh.verma@synergie.in\"]'", self.source)
        self.assertEqual(self.source.count("@synergie.in"), 1)
        self.assertIn("alarm_emails='[]'", self.source)
        self.assertIn('if [ "${PHASE}" = production-monitoring ] || [ "${PHASE}" = production-capacity ]; then alarm_emails=', self.source)

    def test_phase_is_accepted_for_production_and_keeps_the_established_flags(self):
        phases = [line for line in self.source.splitlines() if "production-monitoring" in line]
        self.assertGreaterEqual(len(phases), 5)
        for flag in ("attach=true", "private_validation=true", "activate_application=true"):
            self.assertTrue(any(flag in line and "production-monitoring" in line for line in phases), flag)

    def test_capacity_phase_preserves_live_routing_and_alarm_inputs(self):
        phases = [line for line in self.source.splitlines() if "production-capacity" in line]
        self.assertGreaterEqual(len(phases), 6)
        for flag in ("attach=true", "private_validation=true", "activate_application=true", "alarm_emails="):
            self.assertTrue(any(flag in line for line in phases), flag)


if __name__ == "__main__":
    unittest.main()
