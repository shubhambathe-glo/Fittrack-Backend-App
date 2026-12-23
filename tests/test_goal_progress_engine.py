# ==================== Goal Progress Engine Unit Tests ====================
# File: tests/test_goal_progress_engine.py
#
# Unit tests for the metric registry, data extractors, aggregation and
# transition logic. Uses an in-memory SQLite DB (same harness as conftest).

from datetime import datetime, date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import (
    BodyMeasurement,
    CardioActivity,
    Goal,
    GoalMilestone,
    Notification,
    StrengthExercise,
    Tenant,
    User,
    Workout,
)
from app.services.goal_progress.engine import (
    aggregate_current_value,
    recalculate_goal,
)
from app.services.goal_progress.metric_registry import (
    DataPoint,
    extract_data_points,
    is_auto_tracked,
    normalize_name,
    parse_metric_type,
    reached,
)
from app.services.goal_progress.milestones import (
    _data_point_crossing_milestone,
    apply_transitions,
)


# ==================== Fixtures ====================

@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def user(db):
    db.add(Tenant(name="T", type="Public"))
    db.commit()
    u = User(email="u@test.local", hashed_password="x", tenant_id=1)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def make_goal(db, user, **overrides):
    goal = Goal(
        user_id=user.id,
        goal_name=overrides.get("goal_name", "Test goal"),
        metric_type=overrides.get("metric_type", "exercise_max_weight:Bench Press"),
        target_value=overrides.get("target_value", 100.0),
        baseline_value=overrides.get("baseline_value", None),
        unit=overrides.get("unit", "kg"),
        start_date=overrides.get("start_date", date(2026, 1, 1)),
        status=overrides.get("status", "active"),
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)
    return goal


def make_strength_workout(db, user, exercise_name, weight_kg, when, reps=5, sets=1, status="completed"):
    workout = Workout(
        user_id=user.id,
        workout_datetime=when,
        workout_type="strength",
        status=status,
    )
    workout.strength_exercises.append(
        StrengthExercise(
            exercise_name=exercise_name, sets=sets, reps=reps, weight_kg=weight_kg
        )
    )
    db.add(workout)
    db.commit()
    return workout


# ==================== Registry ====================

class TestMetricRegistry:
    def test_parse_metric_type_with_qualifier(self):
        assert parse_metric_type("cardio_distance:run") == ("cardio_distance", "run")

    def test_parse_metric_type_without_qualifier(self):
        assert parse_metric_type("workout_count") == ("workout_count", None)

    def test_is_auto_tracked_mapped(self):
        assert is_auto_tracked("exercise_max_weight:Bench Press")

    def test_is_auto_tracked_unmapped(self):
        assert not is_auto_tracked("custom_metric")

    def test_is_auto_tracked_missing_qualifier_is_manual(self):
        assert not is_auto_tracked("exercise_max_weight")

    def test_normalize_name(self):
        assert normalize_name("  Bench   PRESS ") == "bench press"

    def test_reached_higher(self):
        assert reached(100.0, 100.0, "higher")
        assert not reached(99.9, 100.0, "higher")

    def test_reached_lower(self):
        assert reached(5.0, 5.5, "lower")
        assert not reached(6.0, 5.5, "lower")

    def test_extract_unmapped_returns_empty(self, db, user):
        assert extract_data_points(db, user.id, "custom_metric") == []


# ==================== Extractors ====================

class TestExtractors:
    def test_max_weight_matches_case_insensitively(self, db, user):
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        make_strength_workout(db, user, "bench press", 90.0, datetime(2026, 1, 11))
        points = extract_data_points(db, user.id, "exercise_max_weight:Bench Press")
        assert len(points) == 2
        assert max(p.value for p in points) == 90.0

    def test_max_weight_ignores_other_exercises(self, db, user):
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        make_strength_workout(db, user, "Squat", 200.0, datetime(2026, 1, 11))
        points = extract_data_points(db, user.id, "exercise_max_weight:Bench Press")
        assert len(points) == 1 and points[0].value == 80.0

    def test_max_weight_ignores_planned_workouts(self, db, user):
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10), status="planned")
        assert extract_data_points(db, user.id, "exercise_max_weight:Bench Press") == []

    def test_max_weight_best_per_workout(self, db, user):
        # Two sets in the same workout: one data point with the best weight
        workout = Workout(
            user_id=user.id, workout_datetime=datetime(2026, 1, 10),
            workout_type="strength", status="completed",
        )
        workout.strength_exercises.append(StrengthExercise(exercise_name="Bench Press", sets=1, reps=1, weight_kg=60))
        workout.strength_exercises.append(StrengthExercise(exercise_name="Bench Press", sets=1, reps=1, weight_kg=85))
        db.add(workout); db.commit()
        points = extract_data_points(db, user.id, "exercise_max_weight:Bench Press")
        assert len(points) == 1 and points[0].value == 85.0

    def test_cardio_distance_filters_by_activity_type(self, db, user):
        w1 = Workout(user_id=user.id, workout_datetime=datetime(2026, 1, 10), workout_type="cardio", status="completed")
        w1.cardio_activities.append(CardioActivity(activity_type="run", distance_km=10.0))
        w2 = Workout(user_id=user.id, workout_datetime=datetime(2026, 1, 11), workout_type="cardio", status="completed")
        w2.cardio_activities.append(CardioActivity(activity_type="cycle", distance_km=50.0))
        db.add_all([w1, w2]); db.commit()
        points = extract_data_points(db, user.id, "cardio_distance:run")
        assert len(points) == 1 and points[0].value == 10.0

    def test_body_measurement_latest(self, db, user):
        db.add_all([
            BodyMeasurement(user_id=user.id, metric_type="weight", value=82.0, unit="kg", measured_at=datetime(2026, 1, 1)),
            BodyMeasurement(user_id=user.id, metric_type="weight", value=80.5, unit="kg", measured_at=datetime(2026, 1, 15)),
        ])
        db.commit()
        points = extract_data_points(db, user.id, "body_measurement:weight")
        assert len(points) == 2
        assert points[-1].value == 80.5

    def test_workout_count_counts_completed_only(self, db, user):
        db.add_all([
            Workout(user_id=user.id, workout_datetime=datetime(2026, 1, 1), workout_type="strength", status="completed"),
            Workout(user_id=user.id, workout_datetime=datetime(2026, 1, 2), workout_type="cardio", status="completed"),
            Workout(user_id=user.id, workout_datetime=datetime(2026, 1, 3), workout_type="cardio", status="skipped"),
        ])
        db.commit()
        points = extract_data_points(db, user.id, "workout_count")
        assert len(points) == 2


# ==================== Aggregation ====================

class TestAggregation:
    def test_max(self):
        points = [DataPoint(datetime(2026, 1, 1), 50, "workout", 1),
                  DataPoint(datetime(2026, 1, 2), 90, "workout", 2)]
        assert aggregate_current_value(points, "max", None) == 90.0

    def test_max_with_baseline(self):
        points = [DataPoint(datetime(2026, 1, 1), 50, "workout", 1)]
        # baseline higher than best data point wins
        assert aggregate_current_value(points, "max", 60.0) == 60.0

    def test_min(self):
        points = [DataPoint(datetime(2026, 1, 1), 6.0, "workout", 1),
                  DataPoint(datetime(2026, 1, 2), 5.2, "workout", 2)]
        assert aggregate_current_value(points, "min", None) == 5.2

    def test_latest(self):
        points = [DataPoint(datetime(2026, 1, 1), 82.0, "body_measurement", 1),
                  DataPoint(datetime(2026, 1, 2), 80.5, "body_measurement", 2)]
        assert aggregate_current_value(points, "latest", None) == 80.5

    def test_sum_includes_baseline(self):
        points = [DataPoint(datetime(2026, 1, 1), 5.0, "workout", 1),
                  DataPoint(datetime(2026, 1, 2), 7.0, "workout", 2)]
        assert aggregate_current_value(points, "sum", 10.0) == 22.0

    def test_empty_returns_baseline_or_zero(self):
        assert aggregate_current_value([], "max", 40.0) == 40.0
        assert aggregate_current_value([], "max", None) == 0.0


# ==================== Milestone Crossing ====================

class TestMilestoneCrossing:
    def test_max_crossing(self):
        points = [DataPoint(datetime(2026, 1, 1), 50, "workout", 1),
                  DataPoint(datetime(2026, 1, 5), 75, "workout", 2)]
        crossing = _data_point_crossing_milestone(points, 70.0, "higher", "max")
        assert crossing is not None and crossing.value == 75

    def test_sum_crossing_uses_running_total(self):
        # 40 + 40 = 80 crosses 70 even though no single point does
        points = [DataPoint(datetime(2026, 1, 1), 40, "workout", 1),
                  DataPoint(datetime(2026, 1, 2), 40, "workout", 2)]
        crossing = _data_point_crossing_milestone(points, 70.0, "higher", "sum")
        assert crossing is not None and crossing.value == 40

    def test_lower_crossing(self):
        points = [DataPoint(datetime(2026, 1, 1), 6.5, "workout", 1),
                  DataPoint(datetime(2026, 1, 2), 5.4, "workout", 2)]
        crossing = _data_point_crossing_milestone(points, 5.5, "lower", "min")
        assert crossing is not None and crossing.value == 5.4

    def test_no_crossing(self):
        points = [DataPoint(datetime(2026, 1, 1), 50, "workout", 1)]
        assert _data_point_crossing_milestone(points, 70.0, "higher", "max") is None


# ==================== Engine Integration (unit-level) ====================

class TestEngineRecalculation:
    def test_recalc_updates_current_value_and_source(self, db, user):
        goal = make_goal(db, user)
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        recalculate_goal(db, goal)
        assert goal.current_value == 80.0
        assert goal.progress_source == "auto"
        assert goal.last_data_point_type == "workout"
        assert goal.last_data_point_value == 80.0

    def test_recalc_is_idempotent(self, db, user):
        goal = make_goal(db, user)
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        recalculate_goal(db, goal)
        first = (goal.current_value, goal.status,
                 db.query(Notification).count())
        recalculate_goal(db, goal)
        second = (goal.current_value, goal.status,
                  db.query(Notification).count())
        assert first == second

    def test_manual_goal_untouched_by_engine(self, db, user):
        goal = make_goal(db, user, metric_type="custom_metric")
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        recalculate_goal(db, goal)
        assert goal.progress_source == "manual"
        assert goal.current_value is None

    def test_lower_is_better_goal_completes_on_pace(self, db, user):
        goal = make_goal(
            db, user,
            metric_type="cardio_pace:run",
            target_value=5.5,
            baseline_value=6.5,
            unit="min/km",
        )
        workout = Workout(user_id=user.id, workout_datetime=datetime(2026, 1, 10), workout_type="cardio", status="completed")
        workout.cardio_activities.append(CardioActivity(activity_type="run", avg_pace_min_per_km=5.3))
        db.add(workout); db.commit()
        recalculate_goal(db, goal)
        assert goal.current_value == 5.3
        assert goal.status == "completed"

    def test_transitions_emit_notifications_on_crossing(self, db, user):
        goal = make_goal(db, user)
        db.add(GoalMilestone(goal_id=goal.id, milestone_name="60kg", milestone_value=60.0))
        db.commit()
        db.expire(goal, ["milestones"])  # relationship was cached empty
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        recalculate_goal(db, goal)
        db.flush()  # recalculate_goal does not commit; flush pending notifications
        notifications = db.query(Notification).all()
        assert len(notifications) == 1
        assert notifications[0].type == "milestone_achieved"
        assert notifications[0].related_goal_id == goal.id

    def test_notification_preference_disabled_suppresses_notifications(self, db, user):
        from app.models import NotificationPreference
        db.add(NotificationPreference(user_id=user.id, goal_milestones=False))
        db.commit()
        goal = make_goal(db, user)
        db.add(GoalMilestone(goal_id=goal.id, milestone_name="60kg", milestone_value=60.0))
        db.commit()
        db.expire(goal, ["milestones"])  # relationship was cached empty
        make_strength_workout(db, user, "Bench Press", 80.0, datetime(2026, 1, 10))
        recalculate_goal(db, goal)
        assert db.query(Notification).count() == 0
