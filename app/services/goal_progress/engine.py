# ==================== Goal Progress Engine ====================
# File: app/services/goal_progress/engine.py
#
# Idempotent, order-independent recalculation of goal progress from
# workout/measurement data.
#
# Core invariant: the engine never applies deltas. It recomputes each goal's
# current_value from the FULL set of remaining source rows on every run, so
# insertion order, backdating, updates and deletions all converge to the same
# deterministic state (satisfies the "two workouts in any order" and
# "no stale progress" acceptance criteria).
#
# Trigger model: synchronous in-request, after the main entity commit.
# Engine errors are failure-isolated — they must never fail the user's write
# (see trigger_goal_progress_recalc in triggers.py).

import logging
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models import Goal, GoalProgressPoint
from app.services.goal_progress.metric_registry import (
    DataPoint,
    extract_data_points,
    is_auto_tracked,
    resolve_rule,
)
from app.services.goal_progress.milestones import apply_transitions

logger = logging.getLogger(__name__)


# ==================== Aggregation ====================

def aggregate_current_value(
    data_points: List[DataPoint],
    rule_aggregation: str,
    baseline_value: Optional[float],
) -> float:
    """Aggregate data points into the goal's current value.

    - max:    best single data point (floored by baseline if higher)
    - min:    best single data point (ceiled by baseline if lower)
    - latest: value of the last chronological data point
    - sum/count: baseline + running total (cumulative metrics start at baseline)
    """
    baseline = float(baseline_value) if baseline_value is not None else None

    if not data_points:
        return baseline if baseline is not None else 0.0

    if rule_aggregation in ("sum", "count"):
        total = sum(dp.value for dp in data_points)
        return (baseline or 0.0) + total
    if rule_aggregation == "max":
        best = max(dp.value for dp in data_points)
        return max(best, baseline) if baseline is not None else best
    if rule_aggregation == "min":
        best = min(dp.value for dp in data_points)
        return min(best, baseline) if baseline is not None else best
    if rule_aggregation == "latest":
        return data_points[-1].value
    raise ValueError(f"Unknown aggregation: {rule_aggregation}")


def _last_data_point(
    data_points: List[DataPoint], rule_aggregation: str
) -> Optional[DataPoint]:
    """The data point that produced the current value (for last_data_point_*)."""
    if not data_points:
        return None
    if rule_aggregation in ("sum", "count", "latest"):
        return data_points[-1]
    if rule_aggregation == "max":
        return max(data_points, key=lambda dp: dp.value)
    if rule_aggregation == "min":
        return min(data_points, key=lambda dp: dp.value)
    return data_points[-1]


# ==================== Per-Goal Recalculation ====================

def recalculate_goal(db: Session, goal: Goal) -> None:
    """Recompute one goal's progress from its data source. Idempotent.

    Extracts all chronological data points, aggregates them per the registry
    rule, persists the derived state, rebuilds progress history, and applies
    milestone/goal transitions (diff-based, notification-safe).
    """
    rule = resolve_rule(goal.metric_type)
    if rule is None:
        # Manual mode — engine never touches unmapped metric types
        return

    data_points = extract_data_points(db, goal.user_id, goal.metric_type)

    # Per-goal direction overrides the registry default (e.g. a weight-loss
    # goal on body_measurement:weight is lower-is-better)
    direction = goal.direction or rule.direction

    current_value = aggregate_current_value(
        data_points, rule.aggregation, goal.baseline_value
    )

    goal.current_value = current_value
    goal.progress_source = "auto"

    last_dp = _last_data_point(data_points, rule.aggregation)
    if last_dp is not None:
        goal.last_data_point_at = last_dp.recorded_at
        goal.last_data_point_id = last_dp.source_id
        goal.last_data_point_type = last_dp.source_type
        goal.last_data_point_value = last_dp.value
    else:
        goal.last_data_point_at = None
        goal.last_data_point_id = None
        goal.last_data_point_type = None
        goal.last_data_point_value = None

    _rebuild_progress_points(db, goal, data_points)

    apply_transitions(
        db,
        goal,
        current_value,
        data_points,
        direction=direction,
        aggregation=rule.aggregation,
    )


def initialize_goal_progress(db: Session, goal: Goal) -> None:
    """Set progress fields on a freshly created goal.

    Auto-tracked goals start at baseline with an empty history; the next
    matching workout/measurement (or a backfill run) populates it.
    """
    rule = resolve_rule(goal.metric_type)
    if rule is not None and is_auto_tracked(goal.metric_type):
        goal.progress_source = "auto"
        if goal.direction is None:
            goal.direction = rule.direction
        if goal.current_value is None:
            goal.current_value = goal.baseline_value
    else:
        goal.progress_source = "manual"


# ==================== Progress History ====================

def _rebuild_progress_points(db: Session, goal: Goal, data_points) -> None:
    """Rebuild the goal's progress history deterministically.

    Delete-and-reinsert keeps history consistent with idempotent recalc:
    backdated inserts, updates and deletions all produce the same rows.
    """
    db.query(GoalProgressPoint).filter(
        GoalProgressPoint.goal_id == goal.id
    ).delete(synchronize_session=False)

    points = []
    if goal.baseline_value is not None:
        points.append(GoalProgressPoint(
            goal_id=goal.id,
            value=float(goal.baseline_value),
            recorded_at=_date_to_datetime(goal.start_date),
            source_type="baseline",
            source_id=None,
        ))
    for dp in data_points:
        points.append(GoalProgressPoint(
            goal_id=goal.id,
            value=dp.value,
            recorded_at=dp.recorded_at,
            source_type=dp.source_type,
            source_id=dp.source_id,
        ))
    db.add_all(points)


def _date_to_datetime(date_value):
    """Convert a Date column value to datetime (midnight) for consistency."""
    if date_value is None:
        return None
    from datetime import datetime, date as date_cls
    if isinstance(date_value, datetime):
        return date_value
    if isinstance(date_value, date_cls):
        return datetime(date_value.year, date_value.month, date_value.day)
    return date_value


# ==================== User-Level Recalculation ====================

def recalculate_goals_for_user(
    db: Session,
    user_id: int,
    metric_types: Optional[List[str]] = None,
) -> None:
    """Recalculate all engine-managed active goals for a user.

    Called after workout/measurement writes and goal changes. Abandoned goals
    are skipped; completed goals are still recalculated so the engine can
    reactivate them if data no longer supports completion (auto-revert).
    """
    query = db.query(Goal).filter(
        Goal.user_id == user_id,
        Goal.status != "abandoned",
    )
    if metric_types:
        query = query.filter(Goal.metric_type.in_(metric_types))

    goals = query.all()
    for goal in goals:
        if not is_auto_tracked(goal.metric_type):
            continue
        try:
            recalculate_goal(db, goal)
        except Exception:
            # Failure isolation: one bad goal must not block the others
            logger.exception(
                "Goal progress recalculation failed for goal_id=%s", goal.id
            )
    db.commit()
