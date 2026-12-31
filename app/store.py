"""Ghi kết quả vào SQLite. Khóa idempotency bảo đảm retry bao nhiêu lần cũng chỉ có một bản ghi."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS worker_results (
    idempotency_key TEXT PRIMARY KEY, incident_id TEXT, worker TEXT, findings TEXT, tokens INTEGER);
CREATE TABLE IF NOT EXISTS reports (
    incident_id TEXT PRIMARY KEY, status TEXT, done TEXT, missing TEXT, report TEXT, tokens INTEGER, seconds REAL);
CREATE TABLE IF NOT EXISTS report_versions (
    incident_id TEXT, version INTEGER, text TEXT, issues TEXT, PRIMARY KEY (incident_id, version));
"""


def key_for(incident: dict, worker: str) -> str:
    """Cùng sự cố, cùng nội dung, cùng worker thì cùng khóa, dù chạy lại từ tiến trình khác."""
    raw = json.dumps([incident["id"], incident["customer"], incident["text"], worker], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self._open()) as conn, conn:
            conn.executescript(SCHEMA)

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def find_result(self, key: str) -> list[dict] | None:
        with closing(self._open()) as conn:
            row = conn.execute("SELECT findings FROM worker_results WHERE idempotency_key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_result(self, key: str, incident_id: str, worker: str, findings: list[dict], tokens: int) -> bool:
        """True nếu ghi mới, False nếu khóa đã có (không ghi gì)."""
        with closing(self._open()) as conn, conn:
            done = conn.execute(
                "INSERT INTO worker_results VALUES (?, ?, ?, ?, ?) ON CONFLICT(idempotency_key) DO NOTHING",
                (key, incident_id, worker, json.dumps(findings, ensure_ascii=False), tokens))
            return done.rowcount == 1

    def save_report(self, incident_id: str, status: str, done: list[str], missing: dict[str, str],
                    report: str, tokens: int, seconds: float) -> None:
        with closing(self._open()) as conn, conn:
            conn.execute(
                "INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(incident_id) DO UPDATE SET "
                "status=excluded.status, done=excluded.done, missing=excluded.missing, report=excluded.report, "
                "tokens=excluded.tokens, seconds=excluded.seconds",
                (incident_id, status, json.dumps(done), json.dumps(missing, ensure_ascii=False), report, tokens, seconds))

    def save_versions(self, incident_id: str, versions: list[tuple[str, list[dict]]]) -> None:
        """Lưu bản trước và sau khi sửa. Chạy lại cùng sự cố thì thay lịch sử cũ."""
        rows = [(incident_id, i, text, json.dumps(issues, ensure_ascii=False)) for i, (text, issues) in enumerate(versions)]
        with closing(self._open()) as conn, conn:
            conn.execute("DELETE FROM report_versions WHERE incident_id = ?", (incident_id,))
            conn.executemany("INSERT INTO report_versions VALUES (?, ?, ?, ?)", rows)

    def counts(self) -> dict[str, int]:
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT worker, COUNT(*) FROM worker_results GROUP BY worker ORDER BY worker").fetchall()
        return dict(rows)
