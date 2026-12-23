"""Goal risk is arithmetic on dates and progress (0010 DS-2-6)."""

from datetime import UTC, date, datetime
from uuid import UUID

from mantle.daily.service import goal_risk
from mantle.substrate.daily_protocol import Goal, Milestone

UUID_ONE = UUID(int=1)
START = datetime(2026, 12, 1, tzinfo=UTC)


def goal(progress: float, due: date | None = date(2027, 1, 30)) -> Goal:
    stone = Milestone(UUID_ONE, UUID_ONE, "投稿", progress=progress, state="run")
    return Goal(UUID_ONE, "论文", due=due, created_at=START, milestones=(stone,))


def test_on_pace_ahead_and_behind() -> None:
    today = date(2026, 12, 31)  # 30 of 60 days gone
    on_pace = goal_risk(goal(0.5), today)
    assert on_pace.days_left == 30 and on_pace.expected == 0.5 and on_pace.late_days == 0
    behind = goal_risk(goal(0.25), today)
    assert behind.late_days == 60  # at this pace it takes 120 days
    ahead = goal_risk(goal(1.0), today)
    assert ahead.late_days is not None and ahead.late_days < 0


def test_no_deadline_or_no_progress_means_no_projection() -> None:
    assert goal_risk(goal(0.5, due=None), date(2026, 12, 31)).days_left is None
    assert goal_risk(goal(0.0), date(2026, 12, 31)).late_days is None
