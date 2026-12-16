"""Bounded authenticated traffic probe for the isolated P0 synthetic tenant.

The password is supplied by the protected staging GitHub environment. Never log
credentials, tokens, response bodies, or beneficiary data.
"""

import asyncio
import json
import os
import time
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.request import Request, urlopen

STAGING = "https://fieldzilla-staging.synergieinsights.in"
PRODUCTION = "https://fieldzilla.synergieinsights.in"
TENANT_ID = "0b187cd0-972c-4960-ac37-0d8be23d9fb4"
EMAIL = "p0-reliability-20261216@synthetic.example.com"


@dataclass(frozen=True)
class Result:
    status: int
    seconds: float
    body: object


def request(
    base: str, method: str, path: str, *, token: str | None = None, payload: object | None = None
) -> Result:
    if base not in (STAGING, PRODUCTION) or not path.startswith("/api/v1/"):
        raise ValueError("Unexpected test target")
    body = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    started = time.monotonic()
    try:
        with urlopen(
            Request(base + path, data=body, headers=headers, method=method), timeout=15
        ) as response:
            raw = response.read(2_000_000)
            return Result(response.status, time.monotonic() - started, json.loads(raw))
    except HTTPError as error:
        error.close()
        return Result(error.code, time.monotonic() - started, None)


def percentile(values: list[float], percent: int) -> float:
    ordered = sorted(values)
    index = max(0, (len(ordered) * percent + 99) // 100 - 1)
    return round(ordered[index], 3)


def checked(result: Result, status: int, operation: str) -> object:
    if result.status != status:
        raise RuntimeError(f"{operation}: HTTP {result.status}, expected {status}")
    return result.body


def stable_dashboard(body: object) -> dict[str, object]:
    if not isinstance(body, dict) or not isinstance(body.get("generated_at"), str):
        raise RuntimeError("Dashboard response is missing its generated timestamp")
    return {key: value for key, value in body.items() if key != "generated_at"}


async def stage(token: str, concurrency: int, expected: object) -> dict[str, object]:
    path = f"/api/v1/tenants/{TENANT_ID}/dashboard"
    samples: list[Result] = []
    for _ in range(3):
        wave = await asyncio.gather(
            *[
                asyncio.to_thread(request, STAGING, "GET", path, token=token)
                for _ in range(concurrency)
            ]
        )
        samples.extend(wave)
        if any(item.status != 200 or stable_dashboard(item.body) != expected for item in wave):
            raise RuntimeError(f"dashboard response mismatch at concurrency {concurrency}")
        checked(request(STAGING, "GET", "/api/v1/health"), 200, "staging health")
    timings = [item.seconds for item in samples]
    return {
        "concurrency": concurrency,
        "requests": len(samples),
        "errors": 0,
        "p50_seconds": percentile(timings, 50),
        "p95_seconds": percentile(timings, 95),
        "p99_seconds": percentile(timings, 99),
    }


def ensure_synthetic_programme(token: str) -> tuple[str, str]:
    projects = checked(
        request(STAGING, "GET", f"/api/v1/tenants/{TENANT_ID}/projects", token=token),
        200,
        "synthetic projects",
    )
    if not isinstance(projects, list):
        raise RuntimeError("Synthetic project list is invalid")
    matching = [item for item in projects if item.get("code") == "P0RELIABILITY"]
    if len(matching) > 1:
        raise RuntimeError("Duplicate synthetic projects")
    if matching:
        project = matching[0]
    else:
        project = checked(
            request(
                STAGING,
                "POST",
                f"/api/v1/tenants/{TENANT_ID}/projects",
                token=token,
                payload={"code": "P0RELIABILITY", "name": "Synthetic P0 Reliability"},
            ),
            201,
            "create synthetic project",
        )
    if not isinstance(project, dict) or project.get("tenant_id") != TENANT_ID:
        raise RuntimeError("Synthetic project escaped its tenant")
    project_id = project["id"]
    programmes = checked(
        request(
            STAGING,
            "GET",
            f"/api/v1/tenants/{TENANT_ID}/projects/{project_id}/programmes",
            token=token,
        ),
        200,
        "synthetic programmes",
    )
    if not isinstance(programmes, list):
        raise RuntimeError("Synthetic programme list is invalid")
    matching = [item for item in programmes if item.get("code") == "P0RELIABILITY"]
    if len(matching) > 1:
        raise RuntimeError("Duplicate synthetic programmes")
    if matching:
        programme = matching[0]
    else:
        programme = checked(
            request(
                STAGING,
                "POST",
                f"/api/v1/tenants/{TENANT_ID}/projects/{project_id}/programmes",
                token=token,
                payload={
                    "code": "P0RELIABILITY",
                    "name": "Synthetic P0 Reliability",
                    "purpose_code": "synthetic_reliability",
                    "purpose_statement": (
                        "Measure bounded staging API reliability with synthetic records."
                    ),
                },
            ),
            201,
            "create synthetic programme",
        )
    if (
        not isinstance(programme, dict)
        or programme.get("tenant_id") != TENANT_ID
        or programme.get("project_id") != project_id
    ):
        raise RuntimeError("Synthetic programme escaped its project")
    return project_id, programme["id"]


async def main() -> None:
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Only protected main may use the staging test credential")
    password = os.environ.pop("FZ_P0_SYNTHETIC_PASSWORD")
    checked(request(STAGING, "GET", "/api/v1/health"), 200, "staging health")
    login = checked(
        request(
            STAGING, "POST", "/api/v1/auth/login", payload={"email": EMAIL, "password": password}
        ),
        200,
        "staging login",
    )
    if not isinstance(login, dict) or not isinstance(login.get("access_token"), str):
        raise RuntimeError("Staging login did not issue a token")
    token = login["access_token"]
    user = checked(request(STAGING, "GET", "/api/v1/auth/me", token=token), 200, "staging identity")
    if (
        not isinstance(user, dict)
        or user.get("email") != EMAIL
        or user.get("is_super_admin") is not False
    ):
        raise RuntimeError("Synthetic account is not the restricted staging user")
    tenants = checked(
        request(STAGING, "GET", "/api/v1/tenants", token=token), 200, "tenant membership"
    )
    if not isinstance(tenants, list) or {item.get("id") for item in tenants} != {TENANT_ID}:
        raise RuntimeError("Synthetic account tenant isolation failed")
    checked(
        request(
            PRODUCTION, "POST", "/api/v1/auth/login", payload={"email": EMAIL, "password": password}
        ),
        401,
        "production isolation",
    )
    project_id, programme_id = ensure_synthetic_programme(token)
    baseline = checked(
        request(STAGING, "GET", f"/api/v1/tenants/{TENANT_ID}/dashboard", token=token),
        200,
        "dashboard baseline",
    )
    stages = []
    for concurrency in (1, 3, 5):
        stages.append(await stage(token, concurrency, stable_dashboard(baseline)))
    print(
        json.dumps(
            {
                "runtime_image_identity": "UNCONFIRMED - verify ECS task image digest separately",
                "tenant_id": TENANT_ID,
                "identity": "restricted synthetic staging owner",
                "project_id": project_id,
                "programme_id": programme_id,
                "production_login": "rejected",
                "dashboard_equal": True,
                "stages": stages,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as error:
        print(f"staging_reliability_probe_failed={error.__class__.__name__}: {error}")
        raise SystemExit(1) from None
