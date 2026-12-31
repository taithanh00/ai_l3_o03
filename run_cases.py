"""Chạy thật vòng tổng hợp, chấm, sửa. Kết quả ghi vào evidence/ và data/reports.db.

Chạy: python run_cases.py
"""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.data import seed
from app.faults import Faults
from app.pipeline import Outcome, handle
from app.report import MAX_ROUNDS
from app.store import Store

ROOT = Path(__file__).resolve().parent
LAN = {"customer": "lan", "text": "Tôi cứ bị văng ra khỏi tài khoản sau vài phút, mà thanh toán xong cũng không thấy hóa đơn mới."}
TUAN = {"customer": "tuan", "text": "Trang web chậm kinh khủng từ 10 giờ sáng, tôi thanh toán rồi mà mãi chưa có hóa đơn."}
PLANTED = """Khách bị văng ra vì refresh token hết hạn sau 5 phút theo cấu hình mới. [worker: auth-worker]
Nguyên nhân sâu xa là đợt tấn công DDoS vào máy chủ xác thực, ảnh hưởng 3200 khách. [worker: auth-worker]"""
CASES = {  # tên: (mô tả, sự cố, lỗi tiêm, bản nháp cài sẵn)
    "1-natural-lan": ("Bản nháp do model tự viết, đủ hai worker", LAN, {}, None),
    "2-natural-tuan": ("Bản nháp do model tự viết, sự cố khác", TUAN, {}, None),
    "3-partial": ("billing-worker lỗi 400, bản nháp do model tự viết", LAN, {"billing-worker": ["400"]}, None),
    "4-planted": ("CỐ Ý CÀI bản nháp bịa nguyên nhân, bịa số và giấu phần thiếu", LAN, {"billing-worker": ["400"]}, PLANTED),
}


def show(name: str, out: Outcome) -> str:
    parts = [f"# {name}: {CASES[name][0]}\n", "## Log\n", "```", *out.log, "```", "\n## Kết quả gốc của worker\n"]
    parts += [f"- `{r.worker}`: {f['text']} ({', '.join(f['refs'])})" for r in out.results for f in r.findings]
    for number, version in enumerate(out.versions):
        parts += [f"\n## {'Bản nháp' if number == 0 else f'Sau khi sửa vòng {number}/{MAX_ROUNDS}'}\n"]
        parts += [f"{i}. {line}" for i, line in enumerate(version.text.splitlines(), 1)]
        parts += ["\n**Nhận xét của evaluator:**\n"]
        parts += [f"- dòng {i['line'] or 'chung'}, `{i['criterion']}` ({i['by']}): {i['reason']}" for i in version.issues] or ["- Đạt"]
    return "\n".join([*parts, "\n## Báo cáo trả ra\n", "```", out.report, "```", ""])


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    (ROOT / "evidence").mkdir(exist_ok=True)
    db, path = seed(), ROOT / "data" / "reports.db"
    path.unlink(missing_ok=True)
    store = Store(path)

    def run(name: str) -> str:
        _, incident, plan, planted = CASES[name]
        out = handle(incident | {"id": name}, db, store, Faults(plan), planted=planted)
        text = show(name, out)
        (ROOT / "evidence" / f"{name}.md").write_text(text, encoding="utf-8")
        return text

    with ThreadPoolExecutor(4) as pool:
        print(*pool.map(run, CASES), sep="\n")


if __name__ == "__main__":
    main()
