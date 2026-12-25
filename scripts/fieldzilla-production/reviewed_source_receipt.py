"""Authority for non-deploying image publication from reviewed main source, with no owner comment.

Publishing an image to the production registry grants nothing: the registry tag is immutable and equal to the
reviewed head, the publisher role is ECR-only, and nothing runs until the owner's single Gate D comment binds the
exact digests, source, scope and recovery targets. The remaining job of this class is therefore narrow and strict:
only the release owner's own dispatch of this exact run may publish, the run is never retried, and each source head
can be published once. The caller-side context, QA and review-window checks still run before every mutation.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from approval_receipts import ENVIRONMENT, payload_of
from execution_gate import REPOSITORY, manifest_digest

OWNER_LOGIN = "SaurabhVermaIN"
TASK = "fieldzilla-production-image-publication"


class ReviewedSourceReceipt:
    def __init__(
        self,
        *,
        api: Callable,
        raw_manifest: bytes,
        source_sha: str,
        caller_sha: str,
        run_id: str,
        run_attempt: str,
        actor: str,
        triggering_actor: str,
        owner: str = OWNER_LOGIN,
    ):
        if (
            not re.fullmatch(r"[0-9a-f]{40}", source_sha)
            or not re.fullmatch(r"[0-9a-f]{40}", caller_sha)
            or not re.fullmatch(r"[1-9][0-9]*", run_id)
            or run_attempt != "1"
        ):
            raise ValueError("Invalid or retried publication identity")
        if actor != owner or triggering_actor != owner:
            raise ValueError("Only the release owner may publish production images")
        self.api = api
        self.digest = manifest_digest(raw_manifest)
        self.source = source_sha
        self.caller = caller_sha
        self.run = run_id
        self.marker = f"fieldzilla-image-publication:{source_sha}"
        self.receipt_id: int | None = None

    @property
    def receipt(self):
        return self  # image_runner records receipt.receipt.receipt_id

    def _existing(self) -> list[dict[str, Any]]:
        found = []
        for page in range(1, 101):
            rows = self.api(
                f"repos/{REPOSITORY}/deployments?environment={ENVIRONMENT}&per_page=100&page={page}"
            )
            if not isinstance(rows, list):
                raise TypeError("Publication history unavailable")
            found.extend(r for r in rows if payload_of(r).get("authorization") == self.marker)
            if len(rows) < 100:
                return found
        raise ValueError("Publication history too large to prove uniqueness")

    def verify(self):
        existing = self._existing()
        if self.receipt_id is None:
            if existing:
                raise ValueError("This reviewed head was already published; use reviewed recovery")
        elif (
            len(existing) != 1
            or existing[0].get("id") != self.receipt_id
            or payload_of(existing[0]).get("manifest_sha256") != self.digest
            or payload_of(existing[0]).get("run_id") != self.run
            or payload_of(existing[0]).get("caller_sha") != self.caller
        ):
            raise ValueError("Publication record no longer uniquely belongs to this run")

    def consume(self):
        if self.receipt_id is not None:
            raise ValueError("Do not consume a publication record twice")
        self.verify()
        created = self.api(
            f"repos/{REPOSITORY}/deployments",
            "POST",
            {
                "ref": self.caller,
                "environment": ENVIRONMENT,
                "task": TASK,
                "auto_merge": False,
                "required_contexts": [],
                "payload": {
                    "authorization": self.marker,
                    "manifest_sha256": self.digest,
                    "operation": "publish-images",
                    "run_id": self.run,
                    "run_attempt": 1,
                    "caller_sha": self.caller,
                },
            },
        )
        identity = created.get("id")
        if type(identity) is not int or identity < 1:
            raise ValueError("Publication record outcome ambiguous; do not retry")
        self.receipt_id = identity
        self.verify()
        return identity
