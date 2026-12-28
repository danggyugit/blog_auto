import random
from datetime import datetime, time, timedelta

from .config import KST


def pick_time(day, start_hour, end_hour, taken, min_gap, not_before=None, rng=random):
    """day의 발행 시간대에서 기존 예약과 min_gap분 이상 떨어진 시각. 자리가 없으면 None."""
    base = datetime.combine(day, time(0), KST)
    slots = [base + timedelta(minutes=m) for m in range(start_hour * 60, end_hour * 60)]
    free = [s for s in slots if (not not_before or s > not_before)
            and all(abs((s - t).total_seconds()) >= min_gap * 60 for t in taken)]
    return rng.choice(free) if free else None
