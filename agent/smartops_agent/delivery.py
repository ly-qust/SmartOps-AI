"""One terminal result per sampled batch, independent of HTTP retry count."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta


def valid_receipt(response, batch_id: str) -> bool:
    """Only a matching API receipt can resolve a previously uncertain write."""
    if response.status_code not in (200, 201):
        return False
    try:
        body = response.json()
        return (
            isinstance(body, dict)
            and body.get("batch_id") == batch_id
            and body.get("duplicate") is (response.status_code == 200)
            and datetime.fromisoformat(body["received_at"]).utcoffset() == timedelta(0)
        )
    except (KeyError, ValueError, TypeError):
        return False


@dataclass
class Delivery:
    # 采样线程只写 sampled。其余结果由发送线程累积，线程退出后由主线程收尾。
    sampled: int = 0
    attempts: int = 0
    confirmed: int = 0
    duplicates: int = 0
    dropped: int = 0
    unknown: int = 0
    reasons: Counter = field(default_factory=Counter)

    def miss(self, reason: str, uncertain: bool, count: int = 1) -> None:
        if uncertain:
            self.unknown += count
        else:
            self.dropped += count
        self.reasons[reason] += count

    def exit_code(self, fatal: bool) -> int:
        if fatal or self.sampled != self.confirmed + self.dropped + self.unknown:
            return 1
        if not self.sampled or self.confirmed != self.sampled:
            return 3
        return 0
