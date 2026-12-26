"""Authority for non-deploying image publication from reviewed main source, with no owner comment.

Publishing an image to the production registry grants nothing: the registry tag is immutable and equal to the
reviewed head, the publisher role is ECR-only, and nothing runs until the owner's single Gate D comment binds the
exact digests, source, scope and recovery targets. The remaining job of this class is therefore narrow and strict:
only the release owner's own dispatch of this exact run may publish, the run is never retried, and each source head
can be published once. The caller-side context, QA and review-window checks still run before every mutation.
"""

from __future__ import annotations

import re
import time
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
        sleep: Callable[[float], None] = time.sleep,
        readback_attempts: int = 5,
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
        self.sleep = sleep
        self.readback_attempts = readback_attempts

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

    def _matches(self, row):
        payload = payload_of(row)
        return (
            row.get("id") == self.receipt_id
            and payload.get("manifest_sha256") == self.digest
            and payload.get("run_id") == self.run
            and payload.get("run_attempt") == 1
            and payload.get("caller_sha") == self.caller
        )

    def verify(self):
        existing = self._existing()
        if self.receipt_id is None:
            if existing:
                raise ValueError("This reviewed head was already published; use reviewed recovery")
        elif len(existing) != 1 or not self._matches(existing[0]):
            raise ValueError("Publication record no longer uniquely belongs to this run")

    def _confirm(self):
        """Read the record back until it is visible, tolerating only delayed visibility.

        Zero rows may be listing lag, so retry a bounded number of times. One row that is not ours, or more than one
        row (a concurrent creator), is a hard stop: both racers then fail and neither publishes.
        """
        for attempt in range(self.readback_attempts):
            existing = self._existing()
            if len(existing) == 1 and self._matches(existing[0]):
                return
            if existing:
                raise ValueError("Publication record is contested; do not publish or retry")
            if attempt + 1 < self.readback_attempts:
                self.sleep(attempt + 1)
        raise ValueError("Publication record not confirmed after creation; do not retry, use reviewed recovery")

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
        self._confirm()
        return identity
