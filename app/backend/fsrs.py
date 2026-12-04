"""Compact FSRS v4.5 scheduler with exam-date interval compression."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass(frozen=True)
class FSRSUpdate:
    state: str
    stability: float
    difficulty: float
    reps: int
    lapses: int
    scheduled_days: int
    due_at: str


_INIT_S = {1: 0.4, 2: 1.2, 3: 3.0, 4: 6.5}
_INIT_D = {1: 7.2, 2: 6.0, 3: 5.0, 4: 3.4}


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def schedule_fsrs_review(
    *,
    rating: int,
    prev_state: str,
    prev_stability: float,
    prev_difficulty: float,
    reps: int,
    lapses: int,
    last_reviewed_at: str | None,
    exam_date: str | None = None,
    now: datetime | None = None,
) -> FSRSUpdate:
    """Compute next FSRS state, stability, difficulty, and exam-capped due timestamp."""
    if rating not in (1, 2, 3, 4):
        raise ValueError("Rating must be 1 (Again), 2 (Hard), 3 (Good), or 4 (Easy).")

    ts_now = now or datetime.now(timezone.utc)

    if prev_state == "new" or prev_stability <= 0.0:
        new_s = _INIT_S[rating]
        new_d = _INIT_D[rating]
        new_reps = reps + 1
        # Again on a card never learned before is still the first lesson, not a lapse: a lapse is forgetting
        # something that had been learned.
        new_lapses = lapses
        new_state = "learning" if rating == 1 else "review"
    else:
        elapsed = 1.0
        if last_reviewed_at:
            try:
                prev_dt = datetime.fromisoformat(last_reviewed_at.replace("Z", "+00:00"))
                if prev_dt.tzinfo is None:
                    prev_dt = prev_dt.replace(tzinfo=timezone.utc)
                elapsed = max(0.1, (ts_now - prev_dt).total_seconds() / 86400.0)
            except ValueError:
                elapsed = 1.0

        retrievability = (1.0 + elapsed / (9.0 * max(0.1, prev_stability))) ** -1.0
        # Difficulty mean reversion
        delta_d = -0.6 * (rating - 3)
        new_d = _clamp(0.8 * (prev_difficulty + delta_d) + 0.2 * _INIT_D[3], 1.0, 10.0)

        new_reps = reps + 1
        if rating == 1:
            # Lapse: sharp stability drop, retain memory trace
            new_lapses = lapses + 1
            new_s = _clamp(0.35 * (prev_stability ** 0.5) * math.exp(0.15 * (1.0 - retrievability)), 0.25, prev_stability)
            new_state = "relearning"
        else:
            new_lapses = lapses
            hard_pen = 0.8 if rating == 2 else 1.0
            easy_bonus = 1.35 if rating == 4 else 1.0
            growth = 1.0 + (11.0 - new_d) * 0.14 * (prev_stability ** -0.22) * (math.exp(1.0 * (1.0 - retrievability)) - 0.1)
            new_s = _clamp(prev_stability * growth * hard_pen * easy_bonus, 0.5, 365.0)
            new_state = "review"

    raw_days = 0 if rating == 1 else max(1, round(new_s))

    # Exam-date compression: never push due interval past candidate's FCPS exam date
    if exam_date and raw_days > 1:
        try:
            ex = date.fromisoformat(exam_date[:10])
            days_left = (ex - ts_now.date()).days
            if days_left >= 2:
                cap = max(1, int(days_left * 0.45)) if days_left > 5 else max(1, days_left - 1)
                raw_days = min(raw_days, cap)
            elif days_left in (0, 1):
                raw_days = 1
        except ValueError:
            pass

    if rating == 1:
        due_dt = ts_now + timedelta(minutes=10)
    else:
        due_dt = ts_now + timedelta(days=raw_days)

    return FSRSUpdate(
        state=new_state,
        stability=round(new_s, 3),
        difficulty=round(new_d, 3),
        reps=new_reps,
        lapses=new_lapses,
        scheduled_days=raw_days,
        due_at=due_dt.isoformat(),
    )
