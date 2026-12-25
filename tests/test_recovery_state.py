"""Automatic recovery driven through execute_recovery from realistic mocked AWS replies (no prebuilt snapshots)."""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import api_only_rollout as rollout  # noqa: E402
import api_only_runner as runner  # noqa: E402
from test_fieldzilla_pr1023_api_only import owner_v3_fixture  # noqa: E402

API, ADMIN, WORKER = rollout.API, rollout.ADMIN, rollout.WORKER


class Receipt:
    def __init__(self):
        self.consumed = 0

    def consume(self):
        self.consumed += 1


class Cluster:
    """Stateful mock of the AWS replies the real collectors and checks consume."""

    def __init__(self):
        self.manifest, snapshot, _ = owner_v3_fixture()
        m = self.manifest
        self.prior = m["prior_api_task_definition"]
        self.candidate = self.prior.replace(":44", ":45")
        self.ec2 = {m["old_host"]: "i-0aaaaaaaaaaaaaaaa", m["new_host"]: "i-0bbbbbbbbbbbbbbbb"}
        self.tasks = {n: dict(snapshot["tasks"][n], group="service:" + n) for n in (ADMIN, WORKER)}
        self.service = copy.deepcopy(snapshot["services"][API])
        self.service["deployments"] = [{"status": "PRIMARY", "rolloutState": "COMPLETED", "taskDefinition": self.prior}]
        self.service["loadBalancers"] = []
        self.api_tasks = []
        self.api_targets = []
        self.updates = []
        self.converge_after = 0       # API target-health reads before the restored task shows healthy
        self.reads = 0
        self.candidate_record = {"taskDefinition": {
            "taskDefinitionArn": self.candidate, "family": API,
            "containerDefinitions": [{"image": rollout.API_REPOSITORY + "@" + m["api_digest"]}]},
            "tags": [{"key": "promotion-pr", "value": str(m["promotion_pr"])},
                     {"key": "source-sha", "value": m["source_sha"]}, {"key": "environment", "value": "production"}]}
        self.admin_targets = [(m["new_host"], "healthy")]
        self.set_prior_running()

    # ---- scenarios -------------------------------------------------------------------------------------------
    def task(self, definition, host, digest, ident):
        return {"taskArn": f"arn:aws:ecs:ap-south-1:918870682888:task/fieldzilla-production/{ident * 32}",
                "taskDefinitionArn": definition, "containerInstanceArn": host, "lastStatus": "RUNNING",
                "group": "service:" + API, "containers": [{"imageDigest": digest}]}

    def set_prior_running(self):
        m = self.manifest
        self.service.update(taskDefinition=self.prior, runningCount=1, pendingCount=0)
        self.service["deployments"] = [{"status": "PRIMARY", "rolloutState": "COMPLETED", "taskDefinition": self.prior}]
        self.api_tasks = [dict(self.task(self.prior, m["old_host"], m["prior_api_digest"], "1"), taskArn=m["api_task_arn"])]
        self.api_targets = [(m["old_host"], "healthy")]

    def in_flight(self, *, targets):
        """Two running tasks, one pending, two deployments: the real shape of a rollout that never converged."""
        m = self.manifest
        self.service.update(taskDefinition=self.candidate, runningCount=2, pendingCount=1)
        self.service["deployments"] = [
            {"status": "PRIMARY", "rolloutState": "IN_PROGRESS", "taskDefinition": self.candidate},
            {"status": "ACTIVE", "rolloutState": "COMPLETED", "taskDefinition": self.prior}]
        self.api_tasks = [dict(self.task(self.prior, m["old_host"], m["prior_api_digest"], "1"), taskArn=m["api_task_arn"]),
                          self.task(self.candidate, m["new_host"], m["api_digest"], "9")]
        self.api_targets = targets

    def zero_tasks(self, *, state="initial"):
        self.service.update(taskDefinition=self.candidate, runningCount=0, pendingCount=0)
        self.service["deployments"] = [{"status": "PRIMARY", "rolloutState": "FAILED", "taskDefinition": self.candidate}]
        self.api_tasks = []
        self.api_targets = [(self.manifest["new_host"], state)]

    # ---- AWS surface -----------------------------------------------------------------------------------------
    def __call__(self, service, action, request):
        m = self.manifest
        if (service, action) == ("autoscaling", "describe-auto-scaling-groups"):
            return {"AutoScalingGroups": [{"AutoScalingGroupName": rollout.ASG, "MinSize": 2, "DesiredCapacity": 2, "MaxSize": 2,
                                           "Instances": [{"InstanceId": i, "LifecycleState": "InService", "HealthStatus": "Healthy"}
                                                         for i in self.ec2.values()]}]}
        if (service, action) == ("ecs", "describe-services"):
            rows = {API: self.service, ADMIN: self.admin_service(ADMIN), WORKER: self.admin_service(WORKER)}
            return {"services": [rows[n] for n in request["services"]]}
        if (service, action) == ("ecs", "list-tasks"):
            n = request["serviceName"]
            return {"taskArns": [t["taskArn"] for t in (self.api_tasks if n == API else [self.tasks[n]])]}
        if (service, action) == ("ecs", "describe-tasks"):
            pool = {t["taskArn"]: t for t in self.api_tasks + list(self.tasks.values())}
            return {"tasks": [pool[a] for a in request["tasks"]]}
        if (service, action) == ("ecs", "list-container-instances"):
            return {"containerInstanceArns": list(self.ec2)}
        if (service, action) == ("ecs", "describe-container-instances"):
            return {"containerInstances": [{"containerInstanceArn": a, "ec2InstanceId": self.ec2[a], "status": "ACTIVE"}
                                           for a in request["containerInstances"]]}
        if (service, action) == ("elbv2", "describe-target-health"):
            if request["TargetGroupArn"] == rollout.ADMIN_TARGET_GROUP:
                rows = [(h, s, 80) for h, s in self.admin_targets]
            else:
                self.reads += 1
                if self.updates and self.reads <= self.converge_after:
                    rows = [(m["old_host"], "initial", 8000)]
                else:
                    if self.updates and not self.restored:
                        self.restore()
                    rows = [(h, s, 8000) for h, s in self.api_targets]
            return {"TargetHealthDescriptions": [{"Target": {"Id": self.ec2[h], "Port": p}, "TargetHealth": {"State": s}}
                                                 for h, s, p in rows]}
        if (service, action) == ("ecs", "describe-task-definition"):
            assert request["taskDefinition"] == self.candidate
            return self.candidate_record
        if (service, action) == ("ecs", "update-service"):
            assert request == rollout.rollback_request(m)
            self.updates.append(request)
            self.restored = False
            return {}
        if (service, action) == ("ecr", "describe-images"):
            return {"imageDetails": [{"imageDigest": m["api_digest"], "imageTags": [m["source_sha"]]}]}
        raise AssertionError((service, action, request))

    restored = True

    def restore(self):
        self.set_prior_running()
        self.restored = True

    def admin_service(self, name):
        key = "admin" if name == ADMIN else "worker"
        return {"serviceName": name, "status": "ACTIVE", "desiredCount": 1, "runningCount": 1, "pendingCount": 0,
                "taskDefinition": self.manifest[key + "_task_definition"],
                "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED"}]}


def recover(cluster, candidate="default", receipt=None, sleeps=None):
    receipt = receipt or Receipt()
    candidate = cluster.candidate if candidate == "default" else candidate
    result = runner.execute_recovery(cluster.manifest, receipt, cluster, candidate,
                                     sleep=(sleeps.append if sleeps is not None else (lambda n: None)),
                                     deadline=runner.Deadline(None))
    return result, receipt


class RecoveryThroughRealCollectorsTests(unittest.TestCase):
    def test_old_new_overlap_in_flight_with_unhealthy_new_target_is_restored(self):
        m, c = None, Cluster()
        c.in_flight(targets=[(c.manifest["old_host"], "healthy"), (c.manifest["new_host"], "unhealthy")])
        result, receipt = recover(c)
        self.assertEqual(result["status"], "PRIOR_API_RUNTIME_RESTORED")
        self.assertEqual((receipt.consumed, len(c.updates)), (1, 1))

    def test_two_running_one_pending_and_no_healthy_target_still_reaches_recovery(self):
        c = Cluster()
        c.in_flight(targets=[(c.manifest["old_host"], "draining"), (c.manifest["new_host"], "initial")])
        result, receipt = recover(c)
        self.assertEqual(result["status"], "PRIOR_API_RUNTIME_RESTORED")
        self.assertEqual(receipt.consumed, 1)

    def test_zero_running_tasks_and_initial_target_are_recoverable(self):
        c = Cluster()
        c.zero_tasks()
        result, _ = recover(c)
        self.assertEqual(result["status"], "PRIOR_API_RUNTIME_RESTORED")

    def test_polling_continues_while_no_target_is_healthy_yet(self):
        c = Cluster()
        c.zero_tasks()
        c.converge_after = 4
        sleeps = []
        result, _ = recover(c, sleeps=sleeps)
        self.assertEqual(result["status"], "PRIOR_API_RUNTIME_RESTORED")
        self.assertGreater(len(sleeps), 0)

    def test_already_restored_consumes_nothing_and_writes_nothing(self):
        c = Cluster()
        result, receipt = recover(c)
        self.assertEqual(result["status"], "PRIOR_API_RUNTIME_RESTORED")
        self.assertEqual((receipt.consumed, c.updates), (0, []))

    def test_an_unrelated_newer_revision_is_not_authorised(self):
        c = Cluster()
        c.in_flight(targets=[(c.manifest["old_host"], "healthy")])
        newer = c.candidate.replace(":45", ":99")
        c.service["taskDefinition"] = newer
        c.service["deployments"][0]["taskDefinition"] = newer
        receipt = Receipt()
        with self.assertRaises(rollout.UnsafeRollout):
            recover(c, receipt=receipt)
        self.assertEqual((receipt.consumed, c.updates), (0, []))

    def test_run_that_registered_nothing_cannot_recover_a_foreign_definition(self):
        c = Cluster()
        c.in_flight(targets=[(c.manifest["old_host"], "healthy")])
        receipt = Receipt()
        with self.assertRaises(rollout.UnsafeRollout):
            recover(c, candidate=None, receipt=receipt)
        self.assertEqual((receipt.consumed, c.updates), (0, []))

    def test_a_candidate_definition_with_wrong_digest_or_tags_is_refused(self):
        for name, mutate in {
                "digest": lambda r: r["taskDefinition"]["containerDefinitions"][0].update(image=rollout.API_REPOSITORY + "@sha256:" + "0" * 64),
                "promotion tag": lambda r: r["tags"].__setitem__(0, {"key": "promotion-pr", "value": "1"}),
                "family": lambda r: r["taskDefinition"].update(family="other")}.items():
            with self.subTest(case=name):
                c = Cluster()
                c.in_flight(targets=[(c.manifest["old_host"], "healthy")])
                mutate(c.candidate_record)
                receipt = Receipt()
                with self.assertRaises(rollout.UnsafeRollout):
                    recover(c, receipt=receipt)
                self.assertEqual((receipt.consumed, c.updates), (0, []))

    def test_an_unexpected_task_host_or_deployment_is_refused(self):
        def foreign_task(c):
            c.api_tasks[1]["containers"] = [{"imageDigest": "sha256:" + "f" * 64}]

        def unknown_deployment(c):
            c.service["deployments"].append({"status": "ACTIVE", "rolloutState": "COMPLETED",
                                             "taskDefinition": c.candidate.replace(":45", ":77")})
        for name, mutate in {"foreign image on a task": foreign_task, "third deployment": unknown_deployment}.items():
            with self.subTest(case=name):
                c = Cluster()
                c.in_flight(targets=[(c.manifest["old_host"], "healthy")])
                mutate(c)
                with self.assertRaises(rollout.UnsafeRollout):
                    recover(c)
                self.assertEqual(c.updates, [])

    def test_writer_settings_and_circuit_breaker_drift_stop_before_consumption(self):
        def admin_drift(c):
            c.tasks[ADMIN]["containers"] = [{"imageDigest": "sha256:" + "e" * 64}]

        def worker_moved(c):
            c.tasks[WORKER]["containerInstanceArn"] = c.manifest["old_host"]

        def breaker_off(c):
            c.service["deploymentConfiguration"]["deploymentCircuitBreaker"]["rollback"] = False

        def max_percent(c):
            c.service["deploymentConfiguration"]["maximumPercent"] = 100
        for name, mutate in {"admin drift": admin_drift, "worker moved": worker_moved,
                             "circuit breaker rollback off": breaker_off, "deployment settings": max_percent}.items():
            with self.subTest(case=name):
                c = Cluster()
                c.in_flight(targets=[(c.manifest["old_host"], "healthy")])
                mutate(c)
                receipt = Receipt()
                with self.assertRaises(rollout.UnsafeRollout):
                    recover(c, receipt=receipt)
                self.assertEqual((receipt.consumed, c.updates), (0, []))

    def test_an_unconverged_recovery_escalates_instead_of_claiming_success(self):
        c = Cluster()
        c.zero_tasks()
        c.converge_after = 10 ** 6
        ticks = iter(range(0, 10 ** 6, 400))
        deadline = runner.Deadline(1000, clock=lambda: next(ticks))
        with self.assertRaisesRegex(rollout.UnsafeRollout, "escalate"):
            runner.execute_recovery(c.manifest, Receipt(), c, c.candidate, sleep=lambda n: None, deadline=deadline)


if __name__ == "__main__":
    unittest.main()
