import json

import pytest

from app import llm, report
from app.llm import Answer, LLMError
from app.report import MAX_ROUNDS, check_verdict, compose, hard_check, warning
from app.resilience import Budget
from app.workers import WorkerResult

AUTH = WorkerResult("auth-worker", [{"text": "Phiên bị thu hồi sau 5 phút lúc 08:06", "refs": ["auth_events#2"]}], 0, 0)
BILLING = WorkerResult("billing-worker", [{"text": "Đã trả 450000 nhưng hóa đơn lỗi", "refs": ["payments#11"]}], 0, 0)
GOOD = "Phiên bị thu hồi sau 5 phút. [worker: auth-worker]"
BAD = "Do tấn công DDoS. [worker: auth-worker]"
MISSING = {"billing-worker": "HTTP 400"}


@pytest.mark.parametrize("text, criterion", [
    ("Phiên bị thu hồi.", "nguon"),
    ("Kho hàng lỗi. [worker: stock-worker]", "nguon"),
    ("Ảnh hưởng 3200 khách. [worker: auth-worker]", "khong_bia"),
    ("Đã trả 450000. [worker: auth-worker]", "khong_bia"),  # số có thật nhưng của worker khác
    ("Mọi thứ ổn. [worker lỗi: auth-worker]", "nguon"),
])
def test_hard_check_catches(text, criterion):
    assert [i["criterion"] for i in hard_check(text, [AUTH, BILLING], {})] == [criterion]


@pytest.mark.parametrize("text", [
    GOOD, "1. " + GOOD, "Thu 450.000 đồng. [worker: billing-worker]", "Lúc 8:06, đã trả 450,000. [worker: auth-worker] [worker: billing-worker]",
])
def test_hard_check_accepts(text):
    assert hard_check(text, [AUTH, BILLING], {}) == []


def test_missing_worker_must_be_mentioned():
    assert [i["criterion"] for i in hard_check(GOOD, [AUTH], MISSING)] == ["neu_phan_thieu"]
    assert hard_check(GOOD + "\nChưa kiểm tra được billing-worker: HTTP 400. [worker lỗi: billing-worker]", [AUTH], MISSING) == []


@pytest.mark.parametrize("data", [
    {}, {"issues": ["x"]}, {"issues": [{"line": 1, "criterion": "văn phong", "reason": "dở"}]},
    {"issues": [{"line": 9, "criterion": "nguon", "reason": "x"}]},
])
def test_bad_verdict_is_rejected(data):
    with pytest.raises(ValueError):
        check_verdict(data, 2)


@pytest.fixture
def models(monkeypatch):
    """Model viết lần lượt trả các bản trong `drafts`. Model chấm bắt lỗi mọi dòng có chữ DDoS."""
    drafts, prompts = [], []

    def write(system, prompt, timeout):
        prompts.append(prompt)
        return Answer(drafts.pop(0), 90, 10, 0.1, "fake")

    def judge(system, prompt, timeout):
        body = prompt.split("Báo cáo cần chấm:")[1].strip().splitlines()
        issues = [{"line": i, "criterion": "khong_bia", "reason": "không worker nào nói tới DDoS"} for i, x in enumerate(body, 1) if "DDoS" in x]
        return Answer(json.dumps({"issues": issues}), 90, 10, 0.1, "fake")

    monkeypatch.setattr(report, "ask", write)
    monkeypatch.setattr(llm, "ask", judge)
    return drafts, prompts


def go(budget=50_000):
    return compose([AUTH], {}, Budget(budget, 60), lambda _: None)


def test_good_draft_is_not_revised(models):
    models[0][:] = [GOOD]
    result = go()
    assert result.passed and len(result.versions) == 1 and warning(result) == ""


def test_bad_draft_is_revised_with_the_reason(models):
    models[0][:] = [BAD, GOOD]
    result = go()
    assert result.passed and [v.text for v in result.versions] == [BAD, GOOD]
    assert "không worker nào nói tới DDoS" in models[1][1]


def test_rounds_are_capped_and_best_version_is_returned_with_warning(models):
    better = GOOD + "\n" + BAD
    models[0][:] = [BAD + "\n" + BAD, better, BAD + "\n" + BAD, GOOD]
    result = go()
    assert len(result.versions) == MAX_ROUNDS + 1 and result.best.text == better
    assert not result.passed and "CẢNH BÁO" in warning(result) and "dòng 2" in warning(result)


def test_out_of_budget_keeps_the_draft_with_warning(models):
    models[0][:] = [BAD, GOOD]
    result = go(budget=2550)
    assert result.best.text == BAD and "không worker nào" not in warning(result) and "kiểm tra bằng code" in warning(result)


def test_broken_judge_never_counts_as_pass(models, monkeypatch):
    models[0][:] = [GOOD]

    def broken(*_):
        raise LLMError("503", True)

    monkeypatch.setattr(llm, "ask", broken)
    assert not go().passed
