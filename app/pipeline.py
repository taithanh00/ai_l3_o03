"""Điều phối một sự cố: chọn worker, chạy song song có retry, tổng hợp có chấm lại, và luôn trả về một trạng thái rõ ràng."""
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from app.faults import Faults
from app.llm import LLMError
from app.report import Version, compose, warning
from app.resilience import Budget, BudgetExceeded, PermanentError, TransientError, retry
from app.routing import plan_workers
from app.store import Store, key_for
from app.workers import WorkerResult, run_worker

MAX_WORKERS = 2
MAX_TOKENS = 25_000  # cao hơn O02 vì thêm tối đa 6 lời gọi cho chấm và sửa
MAX_SECONDS = 90
WORKER_COST = 2_500  # token giữ chỗ cho một worker


@dataclass
class Outcome:
    status: str = "failed"  # complete | partial | failed | not_technical
    done: list[str] = field(default_factory=list)
    missing: dict[str, str] = field(default_factory=dict)  # worker -> lý do
    results: list[WorkerResult] = field(default_factory=list)
    report: str = ""
    versions: list[Version] = field(default_factory=list)  # bản nháp và các bản sửa
    tokens: int = 0
    seconds: float = 0
    log: list[str] = field(default_factory=list)


def handle(incident: dict, db: Path, store: Store, faults: Faults | None = None, max_tokens: int = MAX_TOKENS,
           max_seconds: float = MAX_SECONDS, sleep: Callable[[float], None] = time.sleep, planted: str | None = None) -> Outcome:
    out, budget, faults, started = Outcome(), Budget(max_tokens, max_seconds), faults or Faults(), time.monotonic()
    lock = threading.Lock()

    def log(text: str) -> None:
        with lock:
            out.log.append(f"{time.monotonic() - started:5.1f}s  {text}")

    def work(name: str) -> WorkerResult | str:
        """Một nhánh. Mọi lỗi dừng ở đây, không làm hỏng nhánh khác."""
        key = key_for(incident, name)

        def attempt(number: int) -> WorkerResult:
            saved = store.find_result(key)
            if saved is not None:
                log(f"{name}: lần {number}, đã có kết quả với khóa {key[:8]}, dùng lại, không gọi model và không ghi thêm")
                return WorkerResult(name, saved, 0, 0)
            log(f"{name}: lần {number}")
            faults.fire(name, after_write=False)
            budget.reserve(WORKER_COST)
            used = 0
            try:
                result = run_worker(name, incident, db, max(budget.seconds_left(), 0.1))
                used = result.tokens
            finally:
                budget.settle(WORKER_COST, used)
            created = store.save_result(key, incident["id"], name, result.findings, result.tokens)
            log(f"{name}: ghi DB, khóa {key[:8]}, {'bản ghi mới' if created else 'đã có, bỏ qua'}")
            faults.fire(name, after_write=True)
            return result

        try:
            result = retry(attempt, budget, lambda text: log(f"{name}: {text}"), sleep)
        except BudgetExceeded as exc:
            reason = f"hết ngân sách ({exc})"
        except PermanentError as exc:
            reason = f"lỗi vĩnh viễn ({exc})"
        except (TransientError, LLMError, OSError) as exc:
            reason = f"vẫn lỗi sau khi thử lại ({exc})"
        else:
            log(f"{name}: xong, {len(result.findings)} phát hiện")
            return result
        log(f"{name}: BỎ NHÁNH, {reason}")
        return reason

    try:
        chosen, dropped, answer = plan_workers(incident["text"], MAX_WORKERS, budget.seconds_left())
        budget.settle(0, answer.tokens)
        log(f"định tuyến: {chosen or 'không cần worker'}, {answer.tokens} token")
        out.missing = {name: f"vượt trần {MAX_WORKERS} worker" for name in dropped}
        if chosen:
            with ThreadPoolExecutor(MAX_WORKERS) as pool:
                for name, item in zip(chosen, pool.map(work, chosen)):
                    if isinstance(item, str):
                        out.missing[name] = item
                    else:
                        out.results.append(item)
                        out.done.append(name)
            out.status = "failed" if not out.done else "partial" if out.missing else "complete"
            out.report = write_report(incident, out, store, budget, log, planted)
        else:
            out.status, out.report = "not_technical", "Không phải sự cố kỹ thuật, chuyển bộ phận chăm sóc khách hàng."
    except (LLMError, ValueError) as exc:
        out.report = f"Không định tuyến được: {exc}"
        log(f"DỪNG ở bước định tuyến: {exc}")
    out.tokens, out.seconds = budget.used, round(time.monotonic() - started, 1)
    store.save_report(incident["id"], out.status, out.done, out.missing, out.report, out.tokens, out.seconds)
    log(f"KẾT THÚC: {out.status}, {out.tokens}/{max_tokens} token, {out.seconds}/{max_seconds}s")
    return out


def write_report(incident: dict, out: Outcome, store: Store, budget: Budget, log: Callable[[str], None], planted: str | None) -> str:
    """Dòng trạng thái và cảnh báo do code viết. Phần thân đã qua vòng chấm và sửa."""
    status = f"TRẠNG THÁI: {out.status}. Xong: {', '.join(out.done) or 'không có'}."
    status += "".join(f" Thiếu {name}: {reason}." for name, reason in out.missing.items())
    if not any(result.findings for result in out.results):
        return status
    try:
        report = compose(out.results, out.missing, budget, log, planted)
    except (BudgetExceeded, LLMError) as exc:
        log(f"không viết được báo cáo ({exc}), trả phát hiện gốc")
        return "\n".join([status, *(f"{f['text']} [worker: {r.worker}]" for r in out.results for f in r.findings)])
    out.versions = report.versions
    store.save_versions(incident["id"], [(v.text, v.issues) for v in report.versions])
    return f"{status}\n{report.best.text}{warning(report)}"
