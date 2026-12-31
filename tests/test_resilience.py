import json
import sqlite3
import threading
import time

import pytest

from app import llm, pipeline
from app.data import seed
from app.faults import Faults
from app.llm import Answer, LLMError
from app.pipeline import MAX_WORKERS, handle
from app.report import Report, Version
from app.resilience import MAX_RETRIES, Budget, BudgetExceeded, PermanentError, TransientError, is_transient, retry
from app.store import Store
from app.workers import WORKERS, WorkerResult

INCIDENT = {"id": "x", "customer": "lan", "text": "bị văng ra và không có hóa đơn"}
BOTH = ["auth-worker", "billing-worker"]


def fake_compose(results, missing, budget, log, planted):
    budget.reserve(2500)
    budget.settle(2500, 100)
    version = Version("tóm tắt", judged=True)
    return Report([version], version)


@pytest.mark.parametrize("exc, expected", [
    (TransientError(), True), (TimeoutError(), True), (LLMError("429", True), True), (sqlite3.OperationalError("database is locked"), True),
    (PermanentError(), False), (LLMError("400", False), False), (ValueError("sai schema"), False),
    (sqlite3.OperationalError("no such table"), False), (RuntimeError("lạ"), False),
])
def test_classification(exc, expected):
    assert is_transient(exc) is expected


def run_retry(errors, seconds=60):
    calls, waits = [], []

    def call(attempt):
        calls.append(attempt)
        if errors:
            raise errors.pop(0)
        return "ok"

    try:
        return retry(call, Budget(1, seconds), lambda _: None, waits.append), calls, waits
    except Exception as exc:
        return exc, calls, waits


def test_transient_is_retried_with_growing_delay():
    result, calls, waits = run_retry([TransientError(), TransientError()])
    assert result == "ok" and calls == [1, 2, 3]
    assert 0.8 <= waits[0] <= 1.2 and 1.6 <= waits[1] <= 2.4


def test_retry_has_a_limit():
    result, calls, _ = run_retry([TransientError()] * 9)
    assert isinstance(result, TransientError) and len(calls) == MAX_RETRIES + 1


def test_permanent_is_never_retried():
    result, calls, waits = run_retry([ValueError("sai")])
    assert isinstance(result, PermanentError) and calls == [1] and waits == []


def test_no_waiting_past_the_deadline():
    result, _, waits = run_retry([TransientError()], seconds=0.5)
    assert isinstance(result, BudgetExceeded) and waits == []


def test_reservation_stops_two_workers_spending_the_same_tokens():
    budget = Budget(3000, 60)
    budget.reserve(2000)
    with pytest.raises(BudgetExceeded):
        budget.reserve(2000)
    budget.settle(2000, 500)
    budget.reserve(2000)


@pytest.fixture
def run(tmp_path, monkeypatch):
    db, store, calls = seed(tmp_path / "ops.db"), Store(tmp_path / "out.db"), []
    monkeypatch.setattr(llm, "ask", lambda *_: Answer(json.dumps({"workers": run_.workers}), 90, 10, 0.1, "fake"))
    monkeypatch.setattr(pipeline, "compose", fake_compose)

    def worker(name, *_):
        calls.append(name)
        return WorkerResult(name, [{"text": f"phát hiện của {name}", "refs": ["a#1"]}], 1000, 0.1)

    monkeypatch.setattr(pipeline, "run_worker", worker)

    def run_(plan=None, **limits):
        return handle(INCIDENT, db, store, Faults(plan), sleep=lambda _: None, **limits)

    run_.workers, run_.calls, run_.store = BOTH, calls, store
    return run_


def test_all_good(run):
    out = run()
    assert out.status == "complete" and out.tokens == 2200 and run.store.counts() == {"auth-worker": 1, "billing-worker": 1}


def test_transient_fault_recovers(run):
    assert run({"billing-worker": ["timeout", "429"]}).status == "complete"


def test_permanent_fault_gives_partial_and_keeps_the_other_branch(run):
    out = run({"billing-worker": ["400"]})
    assert out.status == "partial" and out.done == ["auth-worker"]
    assert "billing-worker" in out.report and run.calls.count("billing-worker") == 0


def test_lost_acknowledgement_does_not_duplicate(run):
    out = run({"billing-worker": ["ack_lost"]})
    assert out.status == "complete" and run.store.counts()["billing-worker"] == 1 and run.calls.count("billing-worker") == 1


def test_running_the_same_incident_again_reuses_results(run):
    run()
    out = run()
    assert out.status == "complete" and len(run.calls) == 2 and set(run.store.counts().values()) == {1}


def test_out_of_budget_returns_partial_with_real_findings(run):
    out = run(max_tokens=2700)
    assert out.status == "partial" and len(out.done) == 1
    assert "hết ngân sách" in out.report and f"phát hiện của {out.done[0]}" in out.report


def test_everything_failing_is_reported_not_raised(run):
    out = run({name: ["400"] for name in BOTH})
    assert out.status == "failed" and "Thiếu auth-worker" in out.report


def test_never_more_than_max_workers(run, monkeypatch):
    running, peak, lock = 0, 0, threading.Lock()

    def slow(name, *_):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return WorkerResult(name, [], 10, 0.05)

    monkeypatch.setattr(pipeline, "run_worker", slow)
    run.workers = list(WORKERS)
    out = run()
    assert peak == MAX_WORKERS and out.status == "partial" and "vượt trần" in out.missing["database-worker"]
