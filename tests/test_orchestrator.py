import json
import sqlite3

import pytest

from app import llm, workers
from app.data import query, seed
from app.llm import Answer, ask_json, parse_json
from app.pipeline import MAX_WORKERS
from app.routing import limit_workers
from app.workers import WORKERS, check_findings

INCIDENT = {"customer": "lan", "text": "bị văng ra và không có hóa đơn"}


@pytest.fixture
def db(tmp_path):
    return seed(tmp_path / "ops.db")


def answer(data):
    return Answer(json.dumps(data, ensure_ascii=False), 100, 10, 0.1, "fake")


def test_worker_count_has_a_hard_limit():
    chosen, dropped = limit_workers([*WORKERS, *WORKERS], MAX_WORKERS)
    assert len(chosen) == MAX_WORKERS and len(dropped) == 1


@pytest.mark.parametrize("proposed", [None, "auth-worker", ["hacker-worker"]])
def test_bad_plan_is_refused(proposed):
    with pytest.raises(ValueError):
        limit_workers(proposed, 2)


@pytest.mark.parametrize("data", [
    {}, {"findings": [{"text": "a"}]}, {"findings": [{"text": "a", "refs": []}]}, {"findings": [{"text": "a", "refs": ["payments#999"]}]},
])
def test_findings_need_real_refs(data):
    with pytest.raises(ValueError):
        check_findings(data, {"payments#11"})


def test_worker_only_sees_its_own_tables(db, monkeypatch):
    seen = {}
    monkeypatch.setattr(llm, "ask", lambda system, prompt, timeout: seen.update(prompt=prompt) or answer({"findings": []}))
    workers.run_worker("auth-worker", INCIDENT, db, 5)
    assert "auth_events#2" in seen["prompt"] and "invoices#" not in seen["prompt"] and "auth_events#5" not in seen["prompt"]


def test_queries_are_read_only_and_parameterized(db):
    assert query(db, "payments", "x' OR '1'='1") == []
    with pytest.raises(sqlite3.OperationalError):
        sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True).execute("DELETE FROM payments")


def test_parse_json():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json("[1]")


def test_bad_format_gets_exactly_one_more_try(monkeypatch):
    replies = [Answer("", 10, 1, 0.1, "fake"), answer({"a": 1})]
    monkeypatch.setattr(llm, "ask", lambda *_: replies.pop(0))
    data, total = ask_json("", "", lambda d: d, 5)
    assert data == {"a": 1} and total.tokens == 121
    replies = [Answer("", 10, 1, 0.1, "fake")] * 2
    with pytest.raises(ValueError):
        ask_json("", "", lambda d: d, 5)
    assert replies == []
