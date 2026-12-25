"""Automatic recovery on the real lower-level functions: recoverable states restore only the approved prior API."""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import api_only_rollout as rollout  # noqa: E402
from test_fieldzilla_pr1023_api_only import owner_v3_fixture  # noqa: E402


def candidate(manifest, restored, *, healthy, converged=True):
    state = copy.deepcopy(restored)
    new = manifest["prior_api_task_definition"].replace(":44", ":45")
    state["services"][rollout.API]["taskDefinition"] = new
    if converged:
        state["tasks"][rollout.API].update({
            "taskArn": manifest["api_task_arn"].replace("1", "9"), "taskDefinitionArn": new,
            "containerInstanceArn": manifest["new_host"], "containers": [{"imageDigest": manifest["api_digest"]}]})
    state["api_target_host"] = manifest["new_host"]
    state["api_target_health"] = "healthy" if healthy else "unhealthy"
    return state


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, service, action, request):
        self.calls.append((service, action, request))


class RecoveryStateTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.restored, _ = owner_v3_fixture()

    def recover(self, state, *, authorized=None):
        aws, consumed = Recorder(), authorized if authorized is not None else []
        acted = rollout.begin_recovery(state, self.manifest, authorize=lambda: consumed.append("receipt"),
                                       read_snapshot=lambda: state, aws=aws)
        return acted, aws.calls, consumed

    def test_the_legacy_guard_really_refuses_an_unhealthy_candidate(self):
        unhealthy = candidate(self.manifest, self.restored, healthy=False)
        with self.assertRaisesRegex(rollout.UnsafeRollout, "not healthy"):
            rollout.begin_rollback(unhealthy, self.manifest, authorize=lambda: None,
                                   read_snapshot=lambda: unhealthy, aws=Recorder())

    def test_unhealthy_partial_and_healthy_breach_candidates_are_all_restored_to_the_prior_only(self):
        for name, state in {
                "unhealthy candidate": candidate(self.manifest, self.restored, healthy=False),
                "partial convergence (service moved, old task still running)":
                    candidate(self.manifest, self.restored, healthy=False, converged=False),
                "ordinary breach on a healthy candidate": candidate(self.manifest, self.restored, healthy=True)}.items():
            with self.subTest(case=name):
                acted, calls, consumed = self.recover(state)
                self.assertTrue(acted)
                self.assertEqual(consumed, ["receipt"])
                self.assertEqual(calls, [("ecs", "update-service", rollout.rollback_request(self.manifest))])

    def test_already_restored_state_consumes_nothing_and_writes_nothing(self):
        acted, calls, consumed = self.recover(self.restored)
        self.assertFalse(acted)
        self.assertEqual((calls, consumed), ([], []))

    def test_drift_stops_recovery_before_the_receipt_is_consumed(self):
        base = candidate(self.manifest, self.restored, healthy=False)
        drifts = {}
        admin = copy.deepcopy(base)
        admin["tasks"][rollout.ADMIN]["containers"][0]["imageDigest"] = "sha256:" + "e" * 64
        drifts["admin writer drift"] = admin
        worker = copy.deepcopy(base)
        worker["services"][rollout.WORKER]["taskDefinition"] += "9"
        drifts["worker definition drift"] = worker
        hosts = copy.deepcopy(base)
        hosts["container_instances"] = set(hosts["container_instances"]) | {"arn:aws:ecs:ap-south-1:918870682888:container-instance/x/extra"}
        drifts["unexpected host"] = hosts
        settings = copy.deepcopy(base)
        settings["services"][rollout.API]["deploymentConfiguration"]["maximumPercent"] = 100
        drifts["deployment settings drift"] = settings
        foreign = copy.deepcopy(base)
        foreign["services"][rollout.API]["taskDefinition"] = "arn:aws:ecs:ap-south-1:918870682888:task-definition/other:3"
        drifts["foreign family"] = foreign
        older = copy.deepcopy(base)
        older["services"][rollout.API]["taskDefinition"] = self.manifest["prior_api_task_definition"].replace(":44", ":43")
        drifts["older revision than the approved prior"] = older
        draining = copy.deepcopy(base)
        draining["api_draining_hosts"] = {"arn:aws:ecs:ap-south-1:918870682888:container-instance/x/other"}
        drifts["unexpected draining host"] = draining
        for name, state in drifts.items():
            with self.subTest(case=name), self.assertRaises(rollout.UnsafeRollout):
                aws, consumed = Recorder(), []
                rollout.begin_recovery(state, self.manifest, authorize=lambda: consumed.append("receipt"),
                                       read_snapshot=lambda: state, aws=aws)
            self.assertEqual((aws.calls, consumed), ([], []))

    def test_state_that_changes_between_consumption_and_write_is_rechecked(self):
        first = candidate(self.manifest, self.restored, healthy=False)
        drifted = copy.deepcopy(first)
        drifted["tasks"][rollout.WORKER]["containers"][0]["imageDigest"] = "sha256:" + "d" * 64
        aws = Recorder()
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.begin_recovery(first, self.manifest, authorize=lambda: None, read_snapshot=lambda: drifted, aws=aws)
        self.assertEqual(aws.calls, [])


if __name__ == "__main__":
    unittest.main()
