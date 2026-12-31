"""Tiêm lỗi để thử nghiệm. Đây là lỗi GIẢ LẬP, chỉ bật khi gọi với --fault."""
import threading

from app.resilience import PermanentError, TransientError

KINDS = {
    "timeout": TransientError("[TIÊM LỖI] timeout"),
    "429": TransientError("[TIÊM LỖI] HTTP 429 quá nhiều yêu cầu"),
    "400": PermanentError("[TIÊM LỖI] HTTP 400 sai tham số"),
    "ack_lost": TransientError("[TIÊM LỖI] mất kết nối SAU khi đã ghi DB"),
}


class Faults:
    """Mỗi worker có một hàng đợi lỗi, mỗi lần thử lấy ra một lỗi."""

    def __init__(self, plan: dict[str, list[str]] | None = None):
        self.plan = {worker: list(kinds) for worker, kinds in (plan or {}).items()}
        unknown = {kind for kinds in self.plan.values() for kind in kinds} - set(KINDS)
        if unknown:
            raise ValueError(f"loại lỗi không có: {unknown}")
        self._lock = threading.Lock()

    def fire(self, worker: str, after_write: bool) -> None:
        """Gọi trước khi làm việc (after_write=False) và ngay sau khi ghi DB (after_write=True)."""
        with self._lock:
            queue = self.plan.get(worker)
            if not queue or (queue[0] == "ack_lost") != after_write:
                return
            kind = queue.pop(0)
        raise KINDS[kind]
