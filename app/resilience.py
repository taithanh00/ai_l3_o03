"""Phân loại lỗi, retry có giới hạn và ngân sách tổng."""
import random
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from app.llm import LLMError

T = TypeVar("T")
MAX_RETRIES = 2
BASE_DELAY = 1.0  # giây: chờ khoảng 1s rồi 2s


class TransientError(Exception):
    """Thử lại có thể thành công: timeout, 429, 503."""


class PermanentError(Exception):
    """Thử lại cũng vô ích: 400, sai schema, thiếu dữ liệu."""


class BudgetExceeded(Exception):
    """Hết token hoặc hết giờ của cả sự cố."""


def is_transient(exc: Exception) -> bool:
    """Bảng phân loại. Lỗi không nhận ra được coi là vĩnh viễn, để không retry mù quáng."""
    if isinstance(exc, LLMError):
        return exc.transient
    if isinstance(exc, sqlite3.OperationalError):
        return "locked" in str(exc) or "busy" in str(exc)
    return isinstance(exc, (TransientError, TimeoutError, ConnectionError))


class Budget:
    """Ngân sách chung cho các worker chạy song song, nên phải khóa khi cộng trừ."""

    def __init__(self, max_tokens: int, max_seconds: float):
        self.max_tokens, self.max_seconds = max_tokens, max_seconds
        self.used = self.reserved = 0
        self.deadline = time.monotonic() + max_seconds
        self._lock = threading.Lock()

    def seconds_left(self) -> float:
        return self.deadline - time.monotonic()

    def reserve(self, tokens: int) -> None:
        """Giữ chỗ trước khi gọi model: hai worker cùng lúc không thể cùng tiêu một khoản."""
        with self._lock:
            if self.seconds_left() <= 0:
                raise BudgetExceeded("hết thời gian")
            if self.used + self.reserved + tokens > self.max_tokens:
                raise BudgetExceeded(f"cần {tokens} token, còn {self.max_tokens - self.used - self.reserved}")
            self.reserved += tokens

    def settle(self, reserved: int, used: int) -> None:
        """Trả lại phần giữ chỗ và ghi số đã dùng thật."""
        with self._lock:
            self.reserved -= reserved
            self.used += used


def retry(call: Callable[[int], T], budget: Budget, log: Callable[[str], None],
          sleep: Callable[[float], None] = time.sleep) -> T:
    """Gọi `call(lần thử)`. Lỗi tạm thời thì chờ rồi thử lại, tối đa MAX_RETRIES lần. Lỗi vĩnh viễn thì ném ngay."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            return call(attempt + 1)
        except BudgetExceeded:
            raise
        except Exception as exc:
            if not is_transient(exc):
                log(f"lỗi VĨNH VIỄN, không thử lại: {exc}")
                raise PermanentError(str(exc)) from exc
            if attempt == MAX_RETRIES:
                log(f"lỗi tạm thời lần {attempt + 1}, đã hết {MAX_RETRIES} lần thử lại: {exc}")
                raise
            delay = BASE_DELAY * 2 ** attempt * random.uniform(0.8, 1.2)  # jitter để các worker không thử lại cùng lúc
            if delay >= budget.seconds_left():
                raise BudgetExceeded("không đủ thời gian để chờ thử lại") from exc
            log(f"lỗi TẠM THỜI lần {attempt + 1}: {exc}. Chờ {delay:.1f}s rồi thử lại")
            sleep(delay)
    raise AssertionError("không tới được đây")
