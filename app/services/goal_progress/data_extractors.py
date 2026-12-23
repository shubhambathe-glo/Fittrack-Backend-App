# ==================== Goal Progress Data Extractors ====================
# File: app/services/goal_progress/data_extractors.py
#
# One extraction function per registered metric key. Each returns a
# chronological list of DataPoints derived from the user's own data
# (tenant isolation: every query is scoped by user_id via the workout join).
#
# Only workouts with status == "completed" count toward progress — planned or
# skipped workouts are not achievements.

from typing import List, Optional

from sqlalchemy.orm import Session

from app.models import (
    BodyMeasurement,
    CardioActivity,
    StrengthExercise,
    Workout,
)
from app.services.goal_progress.metric_registry import (
    DataPoint,
    MetricRule,
    normalize_name,
    register_rule,
)


# ==================== Strength extractors ====================

def extract_exercise_max_weight(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Max weight_kg per workout across sets of the matching exercise."""
    target = normalize_name(qualifier or "")
    rows = (
        db.query(StrengthExercise, Workout.workout_datetime, Workout.id)
        .join(Workout, StrengthExercise.workout_id == Workout.id)
        .filter(
            Workout.user_id == user_id,
            Workout.status == "completed",
            StrengthExercise.weight_kg.isnot(None),
        )
        .order_by(Workout.workout_datetime.asc())
        .all()
    )
    # Best value per workout (a workout may repeat the exercise across sets/blocks)
    best_per_workout: dict = {}
    for exercise, workout_datetime, workout_id in rows:
        if normalize_name(exercise.exercise_name) != target:
            continue
        current = best_per_workout.get(workout_id)
        if current is None or exercise.weight_kg > current.value:
            best_per_workout[workout_id] = DataPoint(
                recorded_at=workout_datetime,
                value=float(exercise.weight_kg),
                source_type="workout",
                source_id=workout_id,
            )
    return sorted(best_per_workout.values(), key=lambda dp: dp.recorded_at)


def extract_exercise_1rm(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Estimated 1RM (Epley: weight * (1 + reps/30)) per set, best per workout."""
    target = normalize_name(qualifier or "")
    rows = (
        db.query(StrengthExercise, Workout.workout_datetime, Workout.id)
        .join(Workout, StrengthExercise.workout_id == Workout.id)
        .filter(
            Workout.user_id == user_id,
            Workout.status == "completed",
            StrengthExercise.weight_kg.isnot(None),
            StrengthExercise.reps.isnot(None),
            StrengthExercise.reps > 0,
        )
        .order_by(Workout.workout_datetime.asc())
        .all()
    )
    best_per_workout: dict = {}
    for exercise, workout_datetime, workout_id in rows:
        if normalize_name(exercise.exercise_name) != target:
            continue
        estimated_1rm = float(exercise.weight_kg) * (1 + exercise.reps / 30.0)
        current = best_per_workout.get(workout_id)
        if current is None or estimated_1rm > current.value:
            best_per_workout[workout_id] = DataPoint(
                recorded_at=workout_datetime,
                value=estimated_1rm,
                source_type="workout",
                source_id=workout_id,
            )
    return sorted(best_per_workout.values(), key=lambda dp: dp.recorded_at)


def extract_exercise_volume(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Cumulative volume (sets x reps x weight) per workout for one exercise.

    Aggregation is "sum": each workout contributes its volume as a data point
    and the engine accumulates chronologically.
    """
    target = normalize_name(qualifier or "")
    rows = (
        db.query(StrengthExercise, Workout.workout_datetime, Workout.id)
        .join(Workout, StrengthExercise.workout_id == Workout.id)
        .filter(
            Workout.user_id == user_id,
            Workout.status == "completed",
            StrengthExercise.weight_kg.isnot(None),
            StrengthExercise.reps.isnot(None),
        )
        .order_by(Workout.workout_datetime.asc())
        .all()
    )
    volume_per_workout: dict = {}  # workout_id -> (workout_datetime, volume)
    for exercise, workout_datetime, workout_id in rows:
        if normalize_name(exercise.exercise_name) != target:
            continue
        sets = exercise.sets or 1
        volume = sets * exercise.reps * exercise.weight_kg
        existing = volume_per_workout.get(workout_id)
        if existing is None:
            volume_per_workout[workout_id] = (workout_datetime, volume)
        else:
            volume_per_workout[workout_id] = (existing[0], existing[1] + volume)
    return [
        DataPoint(
            recorded_at=workout_datetime,
            value=volume,
            source_type="workout",
            source_id=workout_id,
        )
        for workout_id, (workout_datetime, volume) in sorted(
            volume_per_workout.items(), key=lambda item: item[1][0]
        )
    ]


# ==================== Cardio extractors ====================

def extract_cardio_distance(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Max distance_km per workout for the given activity type (single-activity PRs)."""
    return _extract_cardio_field(
        db, user_id, qualifier, field="distance_km", aggregation="max"
    )


def extract_cardio_total_distance(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Cumulative distance_km for the given activity type."""
    return _extract_cardio_field(
        db, user_id, qualifier, field="distance_km", aggregation="sum"
    )


def extract_cardio_pace(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Best (minimum) avg_pace_min_per_km per workout — lower is better."""
    return _extract_cardio_field(
        db, user_id, qualifier, field="avg_pace_min_per_km", aggregation="min"
    )


def extract_cardio_duration(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Max duration_minutes per workout for the given activity type."""
    return _extract_cardio_field(
        db, user_id, qualifier, field="duration_minutes", aggregation="max"
    )


def _extract_cardio_field(
    db: Session,
    user_id: int,
    qualifier: Optional[str],
    field: str,
    aggregation: str,
) -> List[DataPoint]:
    target = normalize_name(qualifier or "")
    rows = (
        db.query(CardioActivity, Workout.workout_datetime, Workout.id)
        .join(Workout, CardioActivity.workout_id == Workout.id)
        .filter(
            Workout.user_id == user_id,
            Workout.status == "completed",
            getattr(CardioActivity, field).isnot(None),
        )
        .order_by(Workout.workout_datetime.asc())
        .all()
    )
    per_workout: dict = {}
    for activity, workout_datetime, workout_id in rows:
        if target and normalize_name(activity.activity_type) != target:
            continue
        value = float(getattr(activity, field))
        existing = per_workout.get(workout_id)
        if existing is None:
            per_workout[workout_id] = (workout_datetime, value)
        elif aggregation == "max" and value > existing[1]:
            per_workout[workout_id] = (workout_datetime, value)
        elif aggregation == "min" and value < existing[1]:
            per_workout[workout_id] = (workout_datetime, value)
        elif aggregation == "sum":
            per_workout[workout_id] = (existing[0], existing[1] + value)
    return [
        DataPoint(
            recorded_at=workout_datetime,
            value=value,
            source_type="workout",
            source_id=workout_id,
        )
        for workout_id, (workout_datetime, value) in sorted(
            per_workout.items(), key=lambda item: item[1][0]
        )
    ]


# ==================== Workout count extractor ====================

def extract_workout_count(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """Cumulative count of completed workouts — one data point per workout."""
    rows = (
        db.query(Workout.id, Workout.workout_datetime)
        .filter(Workout.user_id == user_id, Workout.status == "completed")
        .order_by(Workout.workout_datetime.asc())
        .all()
    )
    return [
        DataPoint(
            recorded_at=workout_datetime,
            value=1.0,
            source_type="workout",
            source_id=workout_id,
        )
        for workout_id, workout_datetime in rows
    ]


# ==================== Body measurement extractor ====================

def extract_body_measurement(
    db: Session, user_id: int, qualifier: Optional[str]
) -> List[DataPoint]:
    """BodyMeasurement values for the given metric (e.g. weight, body_fat_pct)."""
    target = normalize_name(qualifier or "")
    rows = (
        db.query(BodyMeasurement)
        .filter(
            BodyMeasurement.user_id == user_id,
            BodyMeasurement.value.isnot(None),
        )
        .order_by(BodyMeasurement.measured_at.asc())
        .all()
    )
    return [
        DataPoint(
            recorded_at=m.measured_at,
            value=float(m.value),
            source_type="body_measurement",
            source_id=m.id,
        )
        for m in rows
        if normalize_name(m.metric_type) == target
    ]


# ==================== Rule Registration ====================

register_rule(MetricRule(
    key="exercise_max_weight",
    label="Max weight for an exercise",
    direction="higher",
    aggregation="max",
    requires_qualifier=True,
    unit_hint="kg",
    extract=extract_exercise_max_weight,
    qualifier_label="exercise_name",
))

register_rule(MetricRule(
    key="exercise_1rm",
    label="Estimated 1RM for an exercise (Epley formula)",
    direction="higher",
    aggregation="max",
    requires_qualifier=True,
    unit_hint="kg",
    extract=extract_exercise_1rm,
    qualifier_label="exercise_name",
))

register_rule(MetricRule(
    key="exercise_volume",
    label="Total volume (sets x reps x weight) for an exercise",
    direction="higher",
    aggregation="sum",
    requires_qualifier=True,
    unit_hint="kg",
    extract=extract_exercise_volume,
    qualifier_label="exercise_name",
))

register_rule(MetricRule(
    key="workout_count",
    label="Number of completed workouts",
    direction="higher",
    aggregation="count",
    requires_qualifier=False,
    unit_hint="count",
    extract=extract_workout_count,
))

register_rule(MetricRule(
    key="cardio_distance",
    label="Longest single distance for an activity type",
    direction="higher",
    aggregation="max",
    requires_qualifier=True,
    unit_hint="km",
    extract=extract_cardio_distance,
    qualifier_label="activity_type",
))

register_rule(MetricRule(
    key="cardio_total_distance",
    label="Cumulative distance for an activity type",
    direction="higher",
    aggregation="sum",
    requires_qualifier=True,
    unit_hint="km",
    extract=extract_cardio_total_distance,
    qualifier_label="activity_type",
))

register_rule(MetricRule(
    key="cardio_pace",
    label="Best average pace for an activity type (lower is better)",
    direction="lower",
    aggregation="min",
    requires_qualifier=True,
    unit_hint="min/km",
    extract=extract_cardio_pace,
    qualifier_label="activity_type",
))

register_rule(MetricRule(
    key="cardio_duration",
    label="Longest duration for an activity type",
    direction="higher",
    aggregation="max",
    requires_qualifier=True,
    unit_hint="minutes",
    extract=extract_cardio_duration,
    qualifier_label="activity_type",
))

register_rule(MetricRule(
    key="body_measurement",
    label="Latest value of a body measurement metric",
    direction="higher",
    aggregation="latest",
    requires_qualifier=True,
    unit_hint=None,
    extract=extract_body_measurement,
    qualifier_label="metric",
))
