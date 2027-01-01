"""R2 request-level availability proof v2: pure VERIFIER, raw-log re-verifier and PROBER core (SOURCE ONLY; nothing executed; no network, AWS or credential code lives here).
v2 closes the V15 gaps: windows carry absolute times bound to the actual RunTask start and the actual ledger flip; the DDL duration must equal the measured start/finish; the heartbeat
interval is derived from source, not claimed; the adapter evidence is the real dash-case (service, action) pairs plus a hashed trace; the raw probe log is hashed and re-verifiable; the prober cannot
catch up in bursts, never overlaps requests, never retries, aborts on 401/429, and refresh is capped; class R is pinned to the report_exports read.
Thresholds are literals here, never read from a manifest or receipt."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from typing import Callable

CLASSES = ("H", "A", "R", "U")                       # class D (Admin DB path) is out of scope; a proof that carries it is refused
INTERVAL_MS = 1000
MIN_GAP_MS, MAX_GAP_MS = 900, 5000                   # anti-burst floor (a request issued to "catch up" has a gap < 900 ms) and the stall ceiling
REQUEST_TIMEOUT_MS = 2000                            # per request; also the hard latency cap
HARD_CAP_MS = REQUEST_TIMEOUT_MS
CONCURRENCY_PER_CLASS = 1
ABORT_STATUSES = frozenset({401, 429})               # authentication failure or throttling aborts the whole run, never a retry
MIN_BASELINE_S, MIN_TAIL_S = 600, 300
MAX_OVERLAP_AFTER_FLIP_MS = 30 * 60 * 1000           # the migration/overlap window may extend at most this long after the ledger flip (old-image restart, rollout)
SLOW_FRACTION_PPM = 1000
MAX_DDL_HOLD_MS = 120_000                            # statement_timeout bound of the pinned wrapper
ACCESS_TOKEN_SECONDS = 15 * 60                       # source: access token lifetime 15 minutes
REFRESH_EVERY_S = 12 * 60                            # refresh before expiry; the cap below follows from it
MAX_LOGINS = 1
# The four classes' exact requests. R reads report_exports: ExportHistory -> service.history -> ReportRepository.list_exports -> SELECT ... FROM report_exports (verified in source by class_r_reads_report_exports).
PATHS = {"H": "/api/v1/health/ready", "A": "/", "R": "/api/v1/tenants/{tenant_id}/reports/exports?limit=1&offset=0", "U": "/api/v1/tenants/{tenant_id}/projects"}
EXPECTED_STATUS = {c: {200} for c in CLASSES}
# The production ApiAws adapter's own table (patch/api_only_runner.new.py ALLOWED, dash-case). A test pins this to that source.
ADAPTER_ALLOWED = {
    "autoscaling": {"describe-auto-scaling-groups"},
    "ecs": {"describe-services", "list-tasks", "describe-tasks", "list-container-instances", "describe-container-instances", "describe-task-definition", "register-task-definition", "update-service", "run-task"},
    "elbv2": {"describe-target-health"}, "ecr": {"describe-images"},
    "iam": {"get-role", "list-role-policies", "list-attached-role-policies", "get-role-policy", "get-policy", "get-policy-version"},
    "logs": {"start-query", "get-query-results", "get-log-events"}, "cloudwatch": {"get-metric-statistics"},
}
REQUIRED_ADAPTER_ACTIONS = (("ecs", "describe-task-definition"), ("ecs", "run-task"), ("ecs", "describe-tasks"), ("logs", "get-log-events"), ("cloudwatch", "get-metric-statistics"), ("ecs", "update-service"))
FORBIDDEN_IN_R2 = {("ecs", "register-task-definition"), ("iam", "get-role"), ("iam", "get-policy")}   # nothing in R2 registers task definitions or reads IAM; production-only reads are not exercised here
SHA = re.compile(r"^sha256:[0-9a-f]{64}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
NOT_REMEASURED = ("guard_function_text", "check_constraint_definition", "unauthenticated_refusals", "r3_pytest_tests", "worker_heartbeat_metric")   # the lock-holder is NOT in this list any more: R2 measures it
WINDOW_KEYS = {"n", "max_ms", "p99_ms", "over_2x_p99", "non_expected", "timeouts", "conn_errors", "min_gap_ms", "max_gap_ms", "start_ms", "end_ms"}
CLASS_KEYS = {"baseline", "migration", "tail"}
LB_KEYS = {"elb_5xx", "target_5xx", "rejected_connections", "unhealthy_host_max", "target_response_time_max_ms", "start_ms", "end_ms"}
PROOF_KEYS = {"classes", "lb", "unplanned_task_replacements", "worker_continuity_max_gap_s", "worker_loop_interval_s", "worker_loop_interval_overridden", "run_task_started_ms", "ledger_flip_ms",
              "ddl", "ddl_hold_ms", "digests", "ledger_final", "old_image_ready_on_upgraded_schema", "new_image_ready", "adapter_trace", "adapter_trace_sha256", "probe_log_sha256",
              "class_paths", "not_remeasured", "logins", "refreshes", "login_failures", "auth_aborts", "concurrency", "request_timeout_ms",
              "lock_check", "image_copy", "isolation", "worker_relation", "artifact", "old_image", "worker_liveness_basis"}
FACT_KEYS = {"digests", "ledger_final", "worker_loop_interval_s", "class_r_source_ok", "archives", "wrapper_sha256", "ledger_before", "pg_version", "artifact", "schema"}
# v17 ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
PRODUCTION_ACCOUNT = "918870682888"                   # the one Synergie account hosts production AND staging: R2 never targets it (no exception exists in this code)
ISOLATION_LABEL = "isolated-staging-class-copy"       # what this rehearsal is: a synthetic copy of the staging CLASS, not staging, not production, not a restore of real data
DATA_CLASS = "clean-synthetic-seed"
LOCK_TIMEOUT_MS = 5000
LOCK_MIN_ELAPSED_MS, LOCK_MAX_ELAPSED_MS = 4500, 15000
LOCK_KEYS = {"wrapper_sha256", "exit_status", "elapsed_ms", "lock_timeout_ms", "lock_timeout_in_output", "done_marker_absent", "ledger_before", "ledger_after", "finished_ms"}
# v18: five DISTINCT identities per image, each preserved and verified for what it is (never compared to the others):
#   archive_sha256        sha256 of the OCI archive FILE (the bytes the publisher loads)            -> pinned as api/admin_archive_sha256
#   image_digest          the ROOT descriptor digest (an OCI index for a buildx archive)            -> what skopeo --digestfile and ECR report for the tag; pinned as api/admin_image_digest
#   arm64_digest          the single runnable linux/arm64 image manifest under that root
#   config_digest         the image CONFIG blob of that manifest
#   layers_sha256         fingerprint of that manifest's ordered layer digests
COPY_KEYS = {"archive_sha256", "image_digest", "arm64_digest", "config_digest", "layers_sha256", "skopeo_digest", "registry_image_digest", "registry_arm64_digest",
             "registry_config_digest", "registry_layers_sha256"}
ARTIFACT_KEYS = {"run_id", "artifact_id", "artifact_zip_sha256", "created_ms", "expires_ms", "downloaded_ms", "platform", "build_run_id", "build_attempt", "toolchain"}
PLATFORM = "linux/arm64"
LIVENESS_BASIS = "ecs-task-running-continuity"      # the product emits no worker heartbeat in this tree: R2 measures that the same worker task kept RUNNING; the production metric is not re-measured
OLD_IMAGE_KEYS = {"skopeo_digest", "registry_image_digest", "registry_arm64_digest", "source_account"}
SCHEMA_BASIS = "catalog-only: no table data, no production catalog; the only external reference is a read-only staging catalog fingerprint taken AFTER the reviewed migration"
SCHEMA_FACT_KEYS = {"chain_pre", "chain_post", "staging_catalog_post"}
SCHEMA_PROOF_KEYS = {"chain_pre", "chain_post", "catalog_pre", "catalog_post", "basis"}
FLOOR_LABEL = "report_exports is a ZERO-ROW FLOOR: DDL timing on it is not production-volume"
PUBLISH_WINDOW_MS = 4 * 3600 * 1000       # the receipt, review and publication still need the artifact after R2 ends: R2 must finish this long before it expires


def layers_fingerprint(layer_digests: list) -> str:
    return hashlib.sha256(json.dumps(list(layer_digests), separators=(",", ":")).encode()).hexdigest()
ISOLATION_KEYS = {"label", "data_class", "account_id", "separate_account", "seed_manifest_sha256", "server_version", "ledger_before", "tenants", "report_exports_rows",
                  "force_rls_on_tenant_tables", "migration_role_superuser", "definer_role_superuser", "snapshot_restored", "production_resources_touched", "schema_fingerprints", "volume_label", "volume_rows"}
WORKER_RELATIONS = ("same_image_as_old_api", "distinct")


def worker_relation(digests: dict) -> str:
    """Explicit worker/API digest relationship. The release is API-only: the worker stays on the running build, so it is never the candidate API image; it may be the same image as the
    running API (one image, two commands) or a distinct one, and which of the two is recorded, not assumed."""
    return "same_image_as_old_api" if digests["worker"] == digests["old_api"] else "distinct"


def digest_relations(d: dict) -> None:
    _need(d["api"] != d["old_api"], "The candidate API image is the running API image: nothing new would be measured")
    _need(d["api"] != d["worker"], "The candidate API image is the running worker image: an API-only release does not change the worker")
    _need(d["admin"] not in (d["api"], d["old_api"], d["worker"]), "The admin image digest equals an API or worker image digest")


class AvailabilityFailed(RuntimeError):
    pass


class ProbeAbort(RuntimeError):
    pass


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise AvailabilityFailed(message)


def _int(v, lo=0, hi=1 << 50) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def trace_sha256(trace: list) -> str:
    return hashlib.sha256(canonical(trace)).hexdigest()


def refresh_cap(total_seconds: int) -> int:
    """At most one refresh per REFRESH_EVERY_S of the whole run, rounded up, plus none spare: the run logs in ONCE."""
    return -(-total_seconds // REFRESH_EVERY_S)


def derive_worker_loop_interval(loop_source: str) -> int:
    """The worker LOOP interval (not an emitted heartbeat: the product emits none in this tree) is the default of APP_WORKER_INTERVAL_SECONDS in the exact source at the release head (worker/loop.py); never claimed by the receipt."""
    found = re.findall(r'int\(os\.getenv\("APP_WORKER_INTERVAL_SECONDS",\s*"([0-9]{1,4})"\)\)', loop_source)
    _need(len(found) == 1 and 1 <= int(found[0]) <= 600, "The worker interval default is not found exactly once in the worker loop source")
    return int(found[0])


def class_r_reads_report_exports(api_source: str, service_source: str, repository_source: str) -> bool:
    """Static proof (at the release head) that the pinned class R request reads report_exports: the route exists, it calls service.history, which calls repository.list_exports, which selects ReportExport."""
    route = re.search(r'@router\.get\(\s*"/tenants/\{tenant_id\}/reports/exports",.*?async def export_history\(.*?service\.history\(', api_source, re.S) is not None
    hist = re.search(r"async def history\(.*?self\.repository\.list_exports\(", service_source, re.S) is not None
    lst = re.search(r"async def list_exports\(.*?select\(ReportExport\)", repository_source, re.S) is not None
    return route and hist and lst


def verify(proof, facts) -> dict:
    _need(isinstance(proof, dict) and set(proof) == PROOF_KEYS, "The availability proof has missing or unknown fields")
    _need(isinstance(facts, dict) and set(facts) == FACT_KEYS, "The runner facts are missing")
    _need(proof["class_paths"] == PATHS, "The probe requests are not exactly the pinned ones (class R must read report_exports)")
    _need(facts["class_r_source_ok"] is True, "The source at the release head does not show the class R request reading report_exports")
    _need(set(proof["classes"]) == set(CLASSES), "Every probe class must be present, and no other")
    _need(proof["concurrency"] == CONCURRENCY_PER_CLASS and proof["request_timeout_ms"] == REQUEST_TIMEOUT_MS, "Concurrency or request timeout differs from the pinned values")
    starts, ends = [], []
    for cls in CLASSES:
        c = proof["classes"][cls]
        _need(isinstance(c, dict) and set(c) == CLASS_KEYS, "Class %s has missing or unknown windows" % cls)
        for name in ("baseline", "migration", "tail"):
            w = c[name]
            _need(isinstance(w, dict) and set(w) == WINDOW_KEYS and all(_int(w[k]) for k in WINDOW_KEYS), "Class %s window %s is malformed" % (cls, name))
            _need(w["n"] > 0, "Class %s window %s has zero samples: zero is a failure, not a pass" % (cls, name))
            _need(w["non_expected"] == 0 and w["timeouts"] == 0 and w["conn_errors"] == 0, "Class %s window %s has a non-expected status, timeout or connection error (no tolerance)" % (cls, name))
            _need(w["end_ms"] > w["start_ms"], "Class %s window %s has no duration" % (cls, name))
            secs = (w["end_ms"] - w["start_ms"]) // 1000
            _need(w["n"] * 10 >= secs * 9 and w["n"] <= secs + 1, "Class %s window %s sample count does not fit one request per second (too few, or a catch-up burst)" % (cls, name))
            _need(w["n"] == 1 or w["min_gap_ms"] >= MIN_GAP_MS, "Class %s window %s has requests closer than %d ms (catch-up burst)" % (cls, name, MIN_GAP_MS))
            _need(w["max_gap_ms"] <= MAX_GAP_MS, "Class %s window %s has a gap above %d ms" % (cls, name, MAX_GAP_MS))
            _need(w["max_ms"] <= HARD_CAP_MS, "Class %s window %s has a request above the %d ms timeout/hard cap" % (cls, name, HARD_CAP_MS))
        b, m, t = c["baseline"], c["migration"], c["tail"]
        _need(b["end_ms"] <= m["start_ms"] + 1000 and m["end_ms"] <= t["start_ms"] + 1000, "Class %s windows overlap or are out of order" % cls)
        _need((b["end_ms"] - b["start_ms"]) // 1000 >= MIN_BASELINE_S, "Class %s baseline is shorter than %d s" % (cls, MIN_BASELINE_S))
        _need((t["end_ms"] - t["start_ms"]) // 1000 >= MIN_TAIL_S, "Class %s tail is shorter than %d s" % (cls, MIN_TAIL_S))
        bound = max(3 * b["p99_ms"], b["p99_ms"] + 500)
        _need(max(m["max_ms"], t["max_ms"]) <= min(bound, HARD_CAP_MS), "Class %s has a request above max(3 x baseline p99, p99 + 0.5 s) or the %d ms hard cap" % (cls, HARD_CAP_MS))
        _need(m["over_2x_p99"] * 1_000_000 <= SLOW_FRACTION_PPM * m["n"], "Class %s has more than 0.1%% of migration-window requests above 2 x baseline p99" % cls)
        starts.append((b["start_ms"], m["start_ms"], m["end_ms"], t["end_ms"]))
    _need(len({s[1] for s in starts}) == 1 and len({s[2] for s in starts}) == 1, "The classes do not share one migration window")
    mig_start, mig_end = starts[0][1], starts[0][2]
    rt, flip = proof["run_task_started_ms"], proof["ledger_flip_ms"]
    _need(_int(rt) and _int(flip) and rt < flip, "The RunTask start and the ledger flip are missing or out of order")
    _need(abs(mig_start - rt) <= INTERVAL_MS, "The migration window does not start at the actual RunTask start")
    _need(mig_end >= flip and mig_end - flip <= MAX_OVERLAP_AFTER_FLIP_MS, "The migration window does not cover the actual ledger flip (or extends too far past it)")
    d = proof["ddl"]
    _need(isinstance(d, dict) and set(d) == {"started_ms", "finished_ms"} and _int(d["started_ms"]) and _int(d["finished_ms"]) and rt <= d["started_ms"] < d["finished_ms"] <= flip,
          "The DDL interval is missing or not inside RunTask start .. ledger flip")
    _need(proof["ddl_hold_ms"] == d["finished_ms"] - d["started_ms"] and 0 < proof["ddl_hold_ms"] <= MAX_DDL_HOLD_MS, "The DDL hold is not the measured duration, or is above the statement_timeout bound")
    lb = proof["lb"]
    _need(isinstance(lb, dict) and set(lb) == LB_KEYS and all(_int(lb[k]) for k in LB_KEYS), "The load balancer block is malformed")
    _need(lb["start_ms"] == min(s[0] for s in starts) and lb["end_ms"] == max(s[3] for s in starts), "The load balancer time range is not exactly the probe range")
    _need(lb["elb_5xx"] == 0 and lb["target_5xx"] == 0 and lb["rejected_connections"] == 0 and lb["unhealthy_host_max"] == 0, "The load balancer shows 5xx, rejected connections or an unhealthy host")
    _need(lb["target_response_time_max_ms"] <= HARD_CAP_MS, "A 60 s LB TargetResponseTime maximum is above the hard cap")
    _need(proof["unplanned_task_replacements"] == 0 and _int(proof["unplanned_task_replacements"]), "A task was replaced outside the plan")
    iv = proof["worker_loop_interval_s"]
    _need(proof["worker_loop_interval_overridden"] is False and iv == facts["worker_loop_interval_s"], "The worker loop interval is not the one derived from the source (or the task overrides it)")
    _need(_int(proof["worker_continuity_max_gap_s"]) and proof["worker_continuity_max_gap_s"] <= 2 * iv, "The worker task-continuity gap exceeds twice the worker loop interval")
    dg, want = proof["digests"], facts["digests"]
    _need(isinstance(dg, dict) and set(dg) == {"api", "admin", "worker", "old_api"} and all(isinstance(v, str) and SHA.match(v) for v in dg.values()), "Image digests must be exact")
    _need(dg == want, "The image digests differ from the staged candidate record")
    _need(isinstance(proof["ledger_final"], list) and proof["ledger_final"] == facts["ledger_final"] and proof["ledger_final"] == sorted(proof["ledger_final"]), "The final ledger is not exactly the reviewed one")
    _need(proof["old_image_ready_on_upgraded_schema"] is True and proof["new_image_ready"] is True, "Old or new image was not ready on the upgraded schema")
    tr = proof["adapter_trace"]
    _need(isinstance(tr, list) and tr and all(isinstance(e, dict) and set(e) == {"service", "action", "request_sha256", "ok"} for e in tr), "The adapter trace is missing or malformed")
    pairs = {(e["service"], e["action"]) for e in tr}
    _need(all(isinstance(e["request_sha256"], str) and HEX64.match(e["request_sha256"]) and e["ok"] is True for e in tr), "An adapter trace entry has no request hash or was refused")
    _need(all(a in ADAPTER_ALLOWED.get(s, ()) for s, a in pairs), "The adapter trace contains an action outside the production adapter's table")
    _need(not (pairs & FORBIDDEN_IN_R2), "The adapter trace contains an action R2 must not use")
    _need(set(REQUIRED_ADAPTER_ACTIONS) <= pairs, "The adapter trace lacks one of the six required dash-case actions")
    _need(proof["adapter_trace_sha256"] == trace_sha256(tr), "The adapter trace hash does not match the trace")
    _need(isinstance(proof["probe_log_sha256"], str) and HEX64.match(proof["probe_log_sha256"]), "The raw probe log hash is missing")
    _need(sorted(proof["not_remeasured"]) == sorted(NOT_REMEASURED), "The receipt must state exactly what R2 does not re-measure")
    total = (lb["end_ms"] - lb["start_ms"]) // 1000
    _need(proof["logins"] == MAX_LOGINS and proof["login_failures"] == 0 and proof["auth_aborts"] == 0, "Authentication was not exactly one clean login")
    _need(_int(proof["refreshes"]) and proof["refreshes"] <= refresh_cap(total), "Token refreshes exceed the cap for the run length")
    # ---- v17: relationships, image copy identity, lock-holder measured in R2, and the isolation statement
    digest_relations(dg)
    _need(proof["worker_relation"] in WORKER_RELATIONS and proof["worker_relation"] == worker_relation(dg), "The worker/API digest relationship is not the one the digests show")
    lc = proof["lock_check"]
    _need(isinstance(lc, dict) and set(lc) == LOCK_KEYS, "The lock-holder measurement is missing or malformed")
    _need(lc["wrapper_sha256"] == facts["wrapper_sha256"] and isinstance(facts["wrapper_sha256"], str) and HEX64.match(facts["wrapper_sha256"]), "The lock-holder measurement did not run the pinned in-image wrapper")
    _need(_int(lc["exit_status"], 0, 255) and lc["exit_status"] != 0 and lc["done_marker_absent"] is True and lc["lock_timeout_in_output"] is True, "The blocked DDL did not fail with a lock timeout and no completion marker")
    _need(lc["lock_timeout_ms"] == LOCK_TIMEOUT_MS and _int(lc["elapsed_ms"]) and LOCK_MIN_ELAPSED_MS <= lc["elapsed_ms"] <= LOCK_MAX_ELAPSED_MS, "The blocked DDL was not cancelled at the lock timeout bound")
    _need(lc["ledger_before"] == facts["ledger_before"] and lc["ledger_after"] == facts["ledger_before"], "The ledger changed (or was not the reviewed pre-state) around the lock-holder measurement")
    _need(_int(lc["finished_ms"]) and lc["finished_ms"] < min(s[0] for s in starts), "The lock-holder measurement must finish before the probe baseline starts (a queued DDL stalls reads)")
    ic = proof["image_copy"]
    _need(isinstance(ic, dict) and set(ic) == {"api", "admin"}, "The image copy proof must cover exactly the candidate API and admin images")
    for kind in ("api", "admin"):
        c = ic[kind]
        _need(isinstance(c, dict) and set(c) == COPY_KEYS, "The %s image copy proof is malformed" % kind)
        _need(all(isinstance(c[k], str) for k in COPY_KEYS), "The %s image copy proof has a non-text identity" % kind)
        _need(HEX64.match(c["archive_sha256"]) and c["archive_sha256"] == facts["archives"][kind], "The %s archive file is not the one the release pins" % kind)
        for k in ("image_digest", "arm64_digest", "config_digest", "skopeo_digest", "registry_image_digest", "registry_arm64_digest", "registry_config_digest"):
            _need(SHA.match(c[k]), "The %s %s is not an exact digest" % (kind, k))
        _need(HEX64.match(c["layers_sha256"]) and HEX64.match(c["registry_layers_sha256"]), "The %s layer fingerprints are missing" % kind)
        # each identity is carried through the copy by ITS OWN readback; none is compared to a different kind of identity
        _need(c["image_digest"] == c["skopeo_digest"] == c["registry_image_digest"] == dg[kind], "The %s root image digest was not preserved by the copy (archive, skopeo and registry readback must agree with the pin)" % kind)
        _need(c["arm64_digest"] == c["registry_arm64_digest"], "The %s runnable arm64 manifest digest differs between the archive and the registry" % kind)
        _need(c["config_digest"] == c["registry_config_digest"], "The %s image config digest differs between the archive and the registry" % kind)
        _need(c["layers_sha256"] == c["registry_layers_sha256"], "The %s layers differ between the archive and the registry" % kind)
        file_id = "sha256:" + c["archive_sha256"]
        _need(file_id not in (c["image_digest"], c["arm64_digest"], c["config_digest"]), "The archive file hash is recorded as an image identity: they are different things")
        _need(c["config_digest"] not in (c["image_digest"], c["arm64_digest"]), "The config digest is recorded as a manifest digest: they are different things")
    _need(ic["api"]["archive_sha256"] != ic["admin"]["archive_sha256"] and ic["api"]["config_digest"] != ic["admin"]["config_digest"], "API and admin images are not distinct")
    art = proof["artifact"]
    fa = facts["artifact"]
    _need(isinstance(art, dict) and set(art) == ARTIFACT_KEYS and all(_int(art[k]) for k in ("run_id", "artifact_id", "created_ms", "expires_ms", "downloaded_ms")), "The candidate artifact statement is missing or malformed")
    _need(isinstance(fa, dict) and art["run_id"] == fa["run_id"] and art["artifact_id"] == fa["artifact_id"] and HEX64.match(str(art["artifact_zip_sha256"])) and art["artifact_zip_sha256"] == fa["zip_sha256"],
          "R2 did not consume the artifact of the build run the release names")
    _need(art["created_ms"] < art["downloaded_ms"] < art["expires_ms"], "The artifact was downloaded outside its life")
    _need(art["platform"] == PLATFORM and art["build_run_id"] == art["run_id"] and art["build_attempt"] == 1 and isinstance(art["toolchain"], dict)
          and set(art["toolchain"]) >= {"docker", "buildx"} and all(isinstance(v, str) and v for v in art["toolchain"].values()), "The artifact is not a first-attempt linux/arm64 build of the named run with a recorded toolchain")
    _need(lb["end_ms"] + PUBLISH_WINDOW_MS <= art["expires_ms"], "R2 ended too close to the artifact's expiry: publication of the same bytes could no longer follow")
    old = proof["old_image"]
    _need(isinstance(old, dict) and set(old) == OLD_IMAGE_KEYS and old["skopeo_digest"] == old["registry_image_digest"] == facts["digests"]["old_api"] and isinstance(old["registry_arm64_digest"], str)
          and SHA.match(old["registry_arm64_digest"]) and isinstance(old["source_account"], str) and re.fullmatch(r"[0-9]{12}", old["source_account"]) is not None,
          "The old API image was not copied with its digest preserved")
    _need(proof["worker_liveness_basis"] == LIVENESS_BASIS, "The worker liveness basis is not the stated one")
    iso = proof["isolation"]
    _need(isinstance(iso, dict) and set(iso) == ISOLATION_KEYS, "The isolation statement is missing or malformed")
    _need(iso["label"] == ISOLATION_LABEL and iso["data_class"] == DATA_CLASS and iso["snapshot_restored"] is False, "The rehearsal is not labelled an isolated synthetic copy, or a snapshot was restored")
    _need(isinstance(iso["account_id"], str) and re.fullmatch(r"[0-9]{12}", iso["account_id"]) is not None and iso["account_id"] != PRODUCTION_ACCOUNT and iso["separate_account"] is True,
          "The rehearsal did not run in a separate account")
    _need(iso["production_resources_touched"] == 0 and isinstance(iso["seed_manifest_sha256"], str) and HEX64.match(iso["seed_manifest_sha256"]), "Production resources were touched, or the seed is not pinned")
    _need(isinstance(iso["server_version"], str) and iso["server_version"].split(" ")[0] == facts["pg_version"], "The PostgreSQL version differs from the staging class")
    _need(iso["ledger_before"] == facts["ledger_before"] and _int(iso["tenants"]) and iso["tenants"] >= 2 and _int(iso["report_exports_rows"]) and iso["report_exports_rows"] == 0, "The seed has the wrong ledger, fewer than two tenants, or report_exports rows")
    sf, want_sf = iso["schema_fingerprints"], facts["schema"]
    _need(isinstance(want_sf, dict) and set(want_sf) == SCHEMA_FACT_KEYS and all(isinstance(v, str) and HEX64.match(v) for v in want_sf.values()), "The schema facts are malformed")
    _need(isinstance(sf, dict) and set(sf) == SCHEMA_PROOF_KEYS and sf["basis"] == SCHEMA_BASIS and all(isinstance(sf[k], str) and HEX64.match(sf[k]) for k in SCHEMA_PROOF_KEYS - {"basis"}),
          "The schema fingerprints are missing, malformed or not catalog-only")
    _need(sf["chain_pre"] == want_sf["chain_pre"] and sf["chain_post"] == want_sf["chain_post"] and sf["chain_pre"] != sf["chain_post"],
          "The migration chain behind the seed or the upgrade is not the exact reviewed chain")
    _need(sf["catalog_post"] == want_sf["staging_catalog_post"], "The upgraded schema does not match the staging catalog fingerprint")
    _need(sf["catalog_pre"] != sf["catalog_post"], "The seeded schema before the upgrade equals the upgraded schema: the migration changed nothing")
    vr = iso["volume_rows"]
    _need(iso["volume_label"] == FLOOR_LABEL and isinstance(vr, dict) and "report_exports" not in vr and all(_int(v) and v >= 0 for v in vr.values()),
          "The volume statement is not the labelled zero-row floor (report_exports is never cloned)")
    _need(iso["force_rls_on_tenant_tables"] is True and iso["migration_role_superuser"] is False and iso["definer_role_superuser"] is False, "The seed lacks FORCE RLS, or a role is a superuser")
    return {"classes": list(CLASSES), "verdict": "pass", "migration_window_ms": [mig_start, mig_end]}


# ------------------------------------------------------------------ raw log re-verification and the prober core
def percentile99(values: list[int]) -> int:
    _need(bool(values), "No samples")
    s = sorted(values)
    return s[min(len(s) - 1, (99 * len(s) + 99) // 100 - 1)]


def summarize(samples: list[tuple[int, int, int | None]], expected: set[int], *, start_ms: int, end_ms: int, baseline_p99_ms: int | None = None) -> dict:
    """samples: (t_ms absolute, latency_ms, status); status None = timeout/connection failure."""
    _need(bool(samples) and end_ms > start_ms, "No samples")
    lat = [s[1] for s in samples]
    p99 = percentile99(lat)
    ts = [s[0] for s in samples]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    ref = baseline_p99_ms if baseline_p99_ms is not None else p99
    return {"n": len(samples), "max_ms": max(lat), "p99_ms": p99, "over_2x_p99": sum(1 for x in lat if x > 2 * ref),
            "non_expected": sum(1 for s in samples if s[2] is not None and s[2] not in expected), "timeouts": sum(1 for s in samples if s[2] is None), "conn_errors": 0,
            "min_gap_ms": min(gaps) if gaps else 0, "max_gap_ms": max(gaps) if gaps else 0, "start_ms": start_ms, "end_ms": end_ms}


def verify_raw(raw: bytes, proof: dict) -> None:
    """Recompute every class/window summary from the raw JSON-lines probe log and require it, and the log hash, to equal the proof. Used in the workflow and by the independent reviewer with the retained raw artifact."""
    _need(hashlib.sha256(raw).hexdigest() == proof["probe_log_sha256"], "The raw probe log does not match its hash")
    rows: dict = {}
    for line in raw.decode().splitlines():
        r = json.loads(line)
        _need(set(r) == {"cls", "window", "t_ms", "lat_ms", "status"} and r["cls"] in CLASSES and r["window"] in CLASS_KEYS, "A raw probe row is malformed")
        rows.setdefault((r["cls"], r["window"]), []).append((r["t_ms"], r["lat_ms"], r["status"]))
    for cls in CLASSES:
        base_p99 = None
        for name in ("baseline", "migration", "tail"):
            w = proof["classes"][cls][name]
            got = summarize(rows.get((cls, name), []), EXPECTED_STATUS[cls], start_ms=w["start_ms"], end_ms=w["end_ms"], baseline_p99_ms=base_p99)
            if name == "baseline":
                base_p99 = got["p99_ms"]
            _need(got == w, "Class %s window %s differs from its raw log" % (cls, name))
            _need(all(w["start_ms"] <= s[0] <= w["end_ms"] for s in rows[(cls, name)]), "A raw sample lies outside its window")
    _need(sum(len(v) for v in rows.values()) == sum(proof["classes"][c][n]["n"] for c in CLASSES for n in CLASS_KEYS), "The raw log has rows outside the proof")


def run_window(request: Callable[[], tuple[int, int | None]], *, start_ms: int, seconds: int, now_ms: Callable[[], int], sleep_ms: Callable[[int], None]) -> list[tuple[int, int, int | None]]:
    """One probe class, strictly sequential (concurrency 1), one request per grid slot, never closer than the grid to the previous request. A slot already a full interval past
    when the loop reaches it is SKIPPED (the gap shows in max_gap_ms), never caught up with an extra request. 401/429 raise ProbeAbort at once. No retry. The transport must enforce
    REQUEST_TIMEOUT_MS itself (a timeout is reported as status None)."""
    out, last = [], None
    for i in range(seconds):
        due = start_ms + i * INTERVAL_MS
        if now_ms() - due >= INTERVAL_MS:
            continue                                              # the slot is lost: skip it, do not burst
        floor = due if last is None else max(due, last + INTERVAL_MS)
        wait = floor - now_ms()
        if wait > 0:
            sleep_ms(wait)
        t = now_ms()
        lat, status = request()
        if status in ABORT_STATUSES:
            raise ProbeAbort("HTTP %s: the run is aborted (no retry, no further refresh)" % status)
        out.append((t, min(lat, REQUEST_TIMEOUT_MS + 1), status))
        last = t
    return out


def _revision_constants(text: str) -> tuple:
    revision, down = None, None
    for node in ast.parse(text).body:
        targets = [node.target] if isinstance(node, ast.AnnAssign) else (node.targets if isinstance(node, ast.Assign) else [])
        for t in targets:
            if isinstance(t, ast.Name) and t.id in ("revision", "down_revision") and getattr(node, "value", None) is not None:
                value = ast.literal_eval(node.value)
                if t.id == "revision":
                    revision = value
                else:
                    down = value
    return revision, down


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def chain_fingerprint(sources: dict, targets: list) -> str:
    """The exact migration chain behind a ledger state: every revision reachable from the ledger's revisions through down_revision (a side-branch row, such as the
    seed's 20260909_0041, contributes its own ancestors), each as revision|down_revisions|git blob sha of the migration FILE, sorted, hashed. `sources` is path -> exact file text of the
    versions directory at the commit under review. Pure; reads no database. A missing revision, a duplicate revision id or an unreachable target is a refusal."""
    by_rev = {}
    for path, text in sources.items():
        rev, down = _revision_constants(text)
        _need(isinstance(rev, str) and re.fullmatch(r"[0-9]{8}_[0-9]{4}[A-Za-z0-9_]*", rev) is not None and rev not in by_rev, "A migration file has no exact, unique revision id")
        downs = tuple(down) if isinstance(down, (tuple, list)) else ((down,) if down is not None else ())
        _need(all(isinstance(d, str) for d in downs), "A migration down_revision is malformed")
        by_rev[rev] = (downs, git_blob_sha(text.encode("utf-8")))
    _need(isinstance(targets, list) and targets and all(t in by_rev for t in targets), "A ledger revision is not in the migration source")
    seen, todo = set(), list(targets)
    while todo:
        rev = todo.pop()
        if rev in seen:
            continue
        _need(rev in by_rev, "The migration chain references a revision that is not in the source")
        seen.add(rev)
        todo.extend(by_rev[rev][0])
    lines = ["%s|%s|%s" % (rev, ",".join(sorted(by_rev[rev][0])), by_rev[rev][1]) for rev in sorted(seen)]
    return hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()
