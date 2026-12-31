"""Dữ liệu vận hành mẫu trong SQLite: log đăng nhập, thanh toán, hóa đơn, số đo database."""
import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "ops.db"

SCHEMA = """
CREATE TABLE auth_events (id INTEGER PRIMARY KEY, time TEXT, customer TEXT, event TEXT, detail TEXT);
CREATE TABLE payments (id INTEGER PRIMARY KEY, time TEXT, customer TEXT, amount REAL, status TEXT);
CREATE TABLE invoices (id INTEGER PRIMARY KEY, payment_id INTEGER, customer TEXT, status TEXT, detail TEXT);
CREATE TABLE db_metrics (id INTEGER PRIMARY KEY, time TEXT, metric TEXT, value REAL, detail TEXT);
"""
AUTH = [
    (1, "2026-12-30T08:01", "lan", "login_ok", "chrome"),
    (2, "2026-12-30T08:06", "lan", "session_revoked", "refresh token hết hạn sau 5 phút, cấu hình mới 2026-12-30"),
    (3, "2026-12-30T08:07", "lan", "login_ok", "chrome"),
    (4, "2026-12-30T08:12", "lan", "session_revoked", "refresh token hết hạn sau 5 phút, cấu hình mới 2026-12-30"),
    (5, "2026-12-30T09:00", "minh", "login_ok", "safari"),
    (6, "2026-12-30T09:30", "hoa", "login_failed", "sai mật khẩu 5 lần, tài khoản bị khóa 30 phút"),
    (7, "2026-12-30T10:00", "tuan", "login_ok", "chrome"),
]
PAYMENTS = [
    (11, "2026-12-30T08:03", "lan", 450000, "succeeded"),
    (12, "2026-12-30T09:05", "minh", 990000, "succeeded"),
    (13, "2026-12-30T09:06", "minh", 990000, "succeeded"),
    (14, "2026-12-30T10:05", "tuan", 120000, "succeeded"),
]
INVOICES = [
    (21, 11, "lan", "failed", "thiếu mã số thuế trong hồ sơ khách hàng"),
    (22, 12, "minh", "issued", ""),
    (23, 13, "minh", "issued", "trùng số tiền với thanh toán 12, cách nhau 1 phút"),
    (24, 14, "tuan", "pending", "chờ worker xuất hóa đơn, hàng đợi 1840 việc"),
]
METRICS = [
    (31, "2026-12-30T10:00", "connections", 100, "đạt trần max_connections = 100"),
    (32, "2026-12-30T10:01", "slow_query_ms", 8200, "SELECT trên invoices thiếu index payment_id"),
    (33, "2026-12-30T10:02", "replica_lag_s", 2, "bình thường"),
]


def seed(path: Path = DB) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(SCHEMA)
        for table, rows in (("auth_events", AUTH), ("payments", PAYMENTS), ("invoices", INVOICES), ("db_metrics", METRICS)):
            conn.executemany(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?)", rows)
    return path


def query(path: Path, table: str, customer: str | None) -> list[dict]:
    """Đọc một bảng, chỉ đọc. Mỗi dòng có mã `ref` để trích dẫn, ví dụ auth_events#2."""
    where, params = (" WHERE customer = ?", (customer,)) if customer else ("", ())
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(f"SELECT * FROM {table}{where} ORDER BY id", params).fetchall()  # tên bảng là hằng số trong code
    return [{"ref": f"{table}#{row['id']}", **{k: row[k] for k in row.keys() if k != "id"}} for row in rows]
