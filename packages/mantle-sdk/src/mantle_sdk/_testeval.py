"""Test-set evaluation under the lock (m32 §4.3, §7.4).

    with mantle.test_eval(variant="edge-pool/v1", run_id=rid, checkpoint="ckpt/best.pt", step=41) as ev:
        ev.record(evaluate(model, test_loader))

The request waits for your approval in Mantle (browser, with step-up). Rejected, timed out or an
existing live evaluation raise ``TestEvalRejected``. ``record`` can be called once.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from ._client import Client, TestEvalRejected, connect


class Evaluation:
    def __init__(self, client: Client, record: dict[str, Any]) -> None:
        self.client, self.data = client, record
        self.id: str = record["id"]
        self._done = False

    def record(self, metrics: Mapping[str, float], split_hash: str = "") -> dict[str, Any]:
        if self._done:
            raise TestEvalRejected("This test evaluation already has a result")
        reply = self.client.test_eval_record(self.id, metrics, split_hash)
        self._done = True
        self.data = reply
        return reply


@contextmanager
def test_eval(
    *,
    variant: str,
    run_id: str,
    checkpoint: str,
    step: int | None = None,
    rule: str = "best_val",
    wait: bool = True,
    timeout_s: float = 86400,
    poll_s: float = 15,
    supersede_reason: str = "",
    scope: str | None = None,
    client: Client | None = None,
) -> Iterator[Evaluation]:
    client = client or connect(scope)
    record = client.test_eval_request(
        variant,
        run_id,
        checkpoint,
        step=step,
        rule=rule,
        supersede_reason=supersede_reason,
        scope=scope,
    )
    deadline = time.monotonic() + timeout_s
    while record["state"] == "requested":
        if not wait or time.monotonic() >= deadline:
            raise TestEvalRejected(f"Test evaluation {record['id']} is still waiting for approval")
        time.sleep(poll_s)
        record = client.test_eval(record["id"])
    if record["state"] != "approved":
        raise TestEvalRejected(f"Test evaluation {record['id']} was {record['state']}")
    yield Evaluation(client, record)
