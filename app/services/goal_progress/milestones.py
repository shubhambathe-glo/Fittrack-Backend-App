# ==================== Goal Milestone & Completion Transitions ====================
# File: app/services/goal_progress/milestones.py
#
# Diff-based state transitions applied after a goal's current_value is
# recalculated:
#   - auto-achieve milestones crossed by the new current value
#   - auto-revert engine-achieved milestones no longer supported by data
#   - auto-complete goals that reached target_value
#   - auto-reactivate engine-completed goals that fell back below target
#   - emit in-app notifications on state transitions ONLY (dedup by design:
#     an unchanged recalculation emits nothing, so backfill re-runs are safe)
#
# Manual achievements (achieved_by == "manual") are never touched by the engine.

import logging
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models import Goal, Notification, NotificationPreference
from app.services.goal_progress.metric_registry import DataPoint, reached

logger = logging.getLogger(__name__)


# ==================== Notification Preference ====================

def _goal_milestone_notifications_enabled(db: Session, user_id: int) -> bool:
    pref = (
        db.query(NotificationPreference)
        .filter(NotificationPreference.user_id == user_id)
        .first()
    )
    if pref is None:
        return True  # default preference flags are True
    return bool(pref.goal_milestones)


def _emit_notification(
    db: Session,
    user_id: int,
    notification_type: str,
    title: str,
    message: str,
    goal_id: int,
    milestone_id: Optional[int] = None,
) -> None:
    if not _goal_milestone_notifications_enabled(db, user_id):
        return
    db.add(Notification(
        user_id=user_id,
        type=notification_type,
        title=title,
        message=message,
        related_goal_id=goal_id,
        related_milestone_id=milestone_id,
        read=False,
    ))


# ==================== Milestone Crossing ====================

def _data_point_crossing_milestone(
    data_points: List[DataPoint],
    milestone_value: float,
    direction: str,
    aggregation: str,
) -> Optional[DataPoint]:
    """First chronological data point at which the milestone was reached.

    Aggregation-aware:
      - max / latest: the first point whose value reaches the milestone
      - min: the first point whose value drops to/below it
      - sum / count: the point where the running total first reaches it
    Returns None if the milestone was never crossed by a single data point.
    """
    if aggregation in ("sum", "count"):
        running_total = 0.0
        for dp in data_points:
            running_total += dp.value
            if reached(running_total, milestone_value, direction):
                return dp
        return None

    for dp in data_points:
        if reached(dp.value, milestone_value, direction):
            return dp
    return None


# ==================== Milestone Transitions ====================

def apply_milestone_transitions(
    db: Session,
    goal: Goal,
    current_value: float,
    data_points: List[DataPoint],
    direction: str,
    aggregation: str,
) -> None:
    """Auto-achieve / auto-revert engine-managed milestones for one goal."""
    for milestone in goal.milestones:
        # Engine never touches manual achievements
        if milestone.achieved and milestone.achieved_by == "manual":
            continue

        is_reached = reached(current_value, milestone.milestone_value, direction)

        if is_reached and not milestone.achieved:
            crossing = _data_point_crossing_milestone(
                data_points, milestone.milestone_value, direction, aggregation
            )
            milestone.achieved = True
            milestone.achieved_by = "auto"
            milestone.achieved_at = (
                crossing.recorded_at if crossing else goal.last_data_point_at
            )
            _emit_notification(
                db,
                goal.user_id,
                "milestone_achieved",
                f"Milestone achieved: {milestone.milestone_name}",
                f"You reached '{milestone.milestone_name}' on your goal "
                f"'{goal.goal_name}' — current value {current_value:g}.",
                goal_id=goal.id,
                milestone_id=milestone.id,
            )
        elif milestone.achieved and milestone.achieved_by == "auto" and not is_reached:
            # Auto-revert: data no longer supports this achievement
            milestone.achieved = False
            milestone.achieved_by = None
            milestone.achieved_at = None


# ==================== Goal Completion ====================

def apply_goal_completion(
    db: Session,
    goal: Goal,
    current_value: float,
    direction: str,
) -> None:
    """Auto-complete / auto-reactivate goal status after recalculation.

    Only engine-completed goals (progress_source == "auto") are reverted;
    a goal completed manually via the API is never touched.
    """
    is_target_reached = reached(current_value, goal.target_value, direction)

    if is_target_reached and goal.status == "active":
        goal.status = "completed"
        _emit_notification(
            db,
            goal.user_id,
            "goal_completed",
            f"Goal completed: {goal.goal_name}",
            f"Congratulations! You reached your goal '{goal.goal_name}' "
            f"— final value {current_value:g}.",
            goal_id=goal.id,
        )
    elif (
        not is_target_reached
        and goal.status == "completed"
        and goal.progress_source == "auto"
    ):
        # Engine-completed goal fell back below target (e.g. source workout
        # deleted) — reactivate. Manually completed goals keep their status.
        goal.status = "active"


# ==================== Entry Point ====================

def apply_transitions(
    db: Session,
    goal: Goal,
    current_value: float,
    data_points: List[DataPoint],
    direction: str,
    aggregation: str,
) -> None:
    """Apply all milestone + goal transitions after a recalculation."""
    apply_milestone_transitions(
        db, goal, current_value, data_points, direction, aggregation
    )
    apply_goal_completion(db, goal, current_value, direction)
