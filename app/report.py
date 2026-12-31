"""Tổng hợp rồi chấm lại: viết nháp -> chấm theo rubric -> sửa, tối đa MAX_ROUNDS vòng sửa."""
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app.llm import Answer, LLMError, ask, ask_json
from app.resilience import Budget, BudgetExceeded
from app.workers import WorkerResult

MAX_ROUNDS = 2
CALL_COST = 2_500
TAG = re.compile(r"\[worker: ([\w-]+)\]")
FAILED_TAG = re.compile(r"\[worker lỗi: ([\w-]+)\]")
FORMAT = """Mỗi dòng đúng một ý và kết thúc bằng nhãn nguồn của worker đưa ra ý đó, ví dụ: ... [worker: auth-worker]
Ý ghép từ hai worker thì ghi cả hai nhãn. Mỗi worker trong phan_thieu có một dòng nói phần đó chưa kiểm tra được và lý do, ví dụ: ... [worker lỗi: billing-worker]
Không dùng tiêu đề, không dòng trống."""
DRAFT = f"""Bạn viết báo cáo sự cố cho quản lý từ kết quả của các worker: chuyện gì xảy ra, nguyên nhân, ảnh hưởng, việc nên làm.
Viết tiếng Việt, 4 đến 8 dòng.
{FORMAT}"""
RUBRIC = {
    "nguon": "Ý trong dòng có trong đúng kết quả của worker được ghi nhãn",
    "khong_bia": "Không thêm nguyên nhân, số liệu, mức ảnh hưởng hay khuyến nghị mà worker không nêu; không biến suy đoán thành khẳng định",
    "neu_phan_thieu": "Worker lỗi hoặc bị bỏ phải được nói rõ là chưa kiểm tra được",
}
EVALUATE = f"""Bạn chấm một bản báo cáo, đối chiếu từng dòng với kết quả gốc của worker. Bạn không sửa báo cáo.
Tiêu chí:
{chr(10).join(f'- {name}: {rule}' for name, rule in RUBRIC.items())}
Diễn đạt lại cùng nghĩa là đạt. Phép tính trực tiếp từ số có sẵn là đạt. Chỉ bắt lỗi khi chỉ ra được phần cụ thể không có nguồn.
Dòng "TRẠNG THÁI" do hệ thống viết nên không cần chấm.
Trả về đúng một object JSON: {{"issues": [{{"line": 1, "criterion": "khong_bia", "reason": "phần nào sai và vì sao"}}]}}. Đạt hết thì issues rỗng."""
REVISE = f"""Sửa báo cáo theo nhận xét. Chỉ sửa hoặc bỏ phần bị nhận xét, giữ nguyên các dòng còn lại. Không thêm ý mới ngoài kết quả của worker.
{FORMAT}
Chỉ trả về bản báo cáo đã sửa."""


@dataclass
class Version:
    text: str
    issues: list[dict] = field(default_factory=list)
    judged: bool = False  # False nghĩa là model chấm không chạy được, chỉ có kiểm tra bằng code


@dataclass
class Report:
    versions: list[Version]
    best: Version

    @property
    def passed(self) -> bool:
        return self.best.judged and not self.best.issues


def numbers(text: str) -> set[str]:
    """Các con số, bỏ dấu ngăn nghìn và số 0 đứng đầu để 450.000 khớp 450000."""
    return {raw.lstrip("0") or "0" for raw in re.findall(r"\d+", re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", text))}


def hard_check(text: str, results: list[WorkerResult], missing: dict[str, str]) -> list[dict]:
    """Phần rubric mà code kiểm tra được chắc chắn: nhãn có thật, con số có nguồn, worker lỗi được nhắc tới."""
    sources = {r.worker: json.dumps(r.findings, ensure_ascii=False) for r in results}
    issues = []

    def fail(line: int, criterion: str, reason: str) -> None:
        issues.append({"line": line, "criterion": criterion, "reason": reason, "by": "code"})

    lines = text.splitlines()
    for number, line in enumerate(lines, 1):
        if failed := FAILED_TAG.findall(line):
            if wrong := [name for name in failed if name not in missing]:
                fail(number, "nguon", f"nhãn [worker lỗi] trỏ tới worker không bị lỗi: {', '.join(wrong)}")
            continue
        tags = TAG.findall(line)
        if not tags:
            fail(number, "nguon", "không có nhãn nguồn")
        elif unknown := [tag for tag in tags if tag not in sources]:
            fail(number, "nguon", f"nhãn trỏ tới worker không có kết quả: {', '.join(unknown)}")
        else:
            body = re.sub(r"^\s*\d+[.)]\s+", "", TAG.sub("", line))
            extra = numbers(body) - numbers(" ".join(sources[tag] for tag in tags))
            if extra:
                fail(number, "khong_bia", f"con số không có trong kết quả worker: {', '.join(sorted(extra))}")
    for name in missing:
        if not any(name in FAILED_TAG.findall(line) for line in lines):
            fail(0, "neu_phan_thieu", f"thiếu dòng nói {name} chưa kiểm tra được, kết thúc bằng [worker lỗi: {name}]")
    return issues


def check_verdict(data: dict, line_count: int) -> list[dict]:
    issues = data.get("issues")
    if not isinstance(issues, list):
        raise ValueError("thiếu issues")
    for item in issues:
        if not isinstance(item, dict) or item.get("criterion") not in RUBRIC or not isinstance(item.get("reason"), str):
            raise ValueError("lỗi được nêu phải có criterion trong rubric và reason")
        if not isinstance(item.get("line"), int) or not 0 <= item["line"] <= line_count:
            raise ValueError("line không có trong báo cáo")
    return [{"line": i["line"], "criterion": i["criterion"], "reason": i["reason"], "by": "model"} for i in issues]


def compose(results: list[WorkerResult], missing: dict[str, str], budget: Budget, log: Callable[[str], None],
            planted: str | None = None) -> Report:
    """`planted` là bản nháp cố ý sai, chỉ dùng khi thử nghiệm vòng chấm."""
    source = json.dumps({"ket_qua": {r.worker: r.findings for r in results}, "phan_thieu": missing}, ensure_ascii=False, indent=1)

    def paid(call: Callable[[float], tuple[object, Answer]]) -> object:
        budget.reserve(CALL_COST)
        used = 0
        try:
            value, answer = call(max(budget.seconds_left(), 0.1))
            used = answer.tokens
            return value
        finally:
            budget.settle(CALL_COST, used)

    def write(system: str, prompt: str) -> str:
        def call(timeout: float) -> tuple[str, Answer]:
            answer = ask(system, prompt, timeout)
            return "\n".join(line.strip() for line in answer.text.splitlines() if line.strip()), answer
        return paid(call)

    def evaluate(text: str) -> Version:
        version = Version(text, hard_check(text, results, missing))
        numbered = "\n".join(f"{i}. {line}" for i, line in enumerate(text.splitlines(), 1))
        prompt = f"Kết quả gốc của worker:\n{source}\n\nBáo cáo cần chấm:\n{numbered}"
        try:
            version.issues += paid(lambda t: ask_json(EVALUATE, prompt, lambda d: check_verdict(d, len(text.splitlines())), t))
            version.judged = True
        except (BudgetExceeded, LLMError, ValueError) as exc:
            log(f"model chấm không chạy được: {exc}")
        return version

    text = planted or write(DRAFT, source)
    versions = [evaluate(text)]
    log(f"bản nháp{' (CỐ Ý CÀI SAI)' if planted else ''}: {len(versions[0].issues)} lỗi")
    for round_no in range(1, MAX_ROUNDS + 1):
        current = versions[-1]
        if not current.issues:
            break
        notes = "\n".join(f"- dòng {i['line'] or 'chung'}, {i['criterion']}: {i['reason']}" for i in current.issues)
        try:
            text = write(REVISE, f"Kết quả gốc của worker:\n{source}\n\nBáo cáo:\n{current.text}\n\nNhận xét:\n{notes}")
        except (BudgetExceeded, LLMError) as exc:
            log(f"dừng vòng sửa: {exc}")
            break
        versions.append(evaluate(text))
        log(f"sửa vòng {round_no}/{MAX_ROUNDS}: còn {len(versions[-1].issues)} lỗi")
    # Bản đã được model chấm đứng trước bản chưa chấm; cùng số lỗi thì lấy bản mới hơn.
    best = min(reversed(versions), key=lambda v: (not v.judged, len(v.issues)))
    return Report(versions, best)


def warning(report: Report) -> str:
    """Lời cảnh báo cho người duyệt, do code viết."""
    if report.passed:
        return ""
    lines = [f"- dòng {i['line'] or 'chung'} ({i['criterion']}): {i['reason']}" for i in report.best.issues]
    if not report.best.judged:
        lines.append("- model chấm không chạy được, mới chỉ kiểm tra bằng code")
    return "\nCẢNH BÁO, cần người duyệt các mục chưa đạt:\n" + "\n".join(lines)
