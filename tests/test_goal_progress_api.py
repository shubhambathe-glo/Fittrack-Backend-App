# ==================== Goal Progress API Integration Tests ====================
# File: tests/test_goal_progress_api.py
#
# End-to-end tests through the FastAPI TestClient: workout/measurement writes
# must update goals in the same request, deletions must revert progress, and
# the new endpoints (progress-history, metric-types, notifications) must work.

from datetime import datetime, date

import pytest

from app.models import (
    GoalMilestone,
    GoalProgressPoint,
    Notification,
    StrengthExercise,
    Workout,
)
from tests.conftest import auth_headers


# ==================== Helpers ====================

def make_goal_payload(user_id, **overrides):
    payload = {
        "user_id": user_id,
        "goal_name": "Bench 100kg",
        "metric_type": "exercise_max_weight:Bench Press",
        "target_value": 100.0,
        "baseline_value": 40.0,
        "unit": "kg",
        "start_date": "2026-01-01",
        "status": "active",
    }
    payload.update(overrides)
    return payload


def create_workout_payload(when, exercise_name="Bench Press", weight_kg=80.0, status="completed"):
    return {
        "user_id": None,  # filled by caller
        "workout_datetime": when.isoformat(),
        "workout_type": "strength",
        "status": status,
        "strength_exercises": [
            {"exercise_name": exercise_name, "sets": 3, "reps": 5, "weight_kg": weight_kg}
        ],
        "cardio_activities": [],
    }


# ==================== Workout -> Goal (same request) ====================

class TestWorkoutToGoalFlow:
    def test_creating_workout_updates_goal_in_same_request(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        # Create goal via API
        resp = client.post(
            "/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers
        )
        assert resp.status_code == 200
        goal_id = resp.json()["data"]["id"]
        # Auto-tracked goal starts at baseline
        assert resp.json()["data"]["progress_source"] == "auto"
        assert resp.json()["data"]["current_value"] == 40.0

        # Log a workout with bench 80
        payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=80.0)
        payload["user_id"] = owner.id
        resp = client.post("/api/v1/workouts", json=payload, headers=owner_headers)
        assert resp.status_code == 200

        # Goal must be updated in the same request cycle
        resp = client.get(f"/api/v1/goals/{goal_id}", headers=owner_headers)
        data = resp.json()["data"]
        assert data["current_value"] == 80.0
        assert data["progress_source"] == "auto"
        assert data["last_data_point"]["type"] == "workout"
        assert data["last_data_point"]["value"] == 80.0

    def test_milestone_auto_achieved_with_workout_datetime(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]

        # Add milestone 60kg via API
        resp = client.post(
            f"/api/v1/goals/{goal_id}/milestones",
            json={"goal_id": goal_id, "milestone_name": "60kg", "milestone_value": 60.0},
            headers=owner_headers,
        )
        assert resp.status_code == 200

        # Workout crossing the milestone
        payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=70.0)
        payload["user_id"] = owner.id
        client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        milestone = db_session.query(GoalMilestone).filter_by(goal_id=goal_id).first()
        assert milestone.achieved is True
        assert milestone.achieved_by == "auto"
        assert milestone.achieved_at == datetime(2026, 1, 10, 10, 0)

    def test_goal_auto_completed_and_notification_created(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]

        payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=100.0)
        payload["user_id"] = owner.id
        client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        resp = client.get(f"/api/v1/goals/{goal_id}", headers=owner_headers)
        assert resp.json()["data"]["status"] == "completed"

        # Achievement notification exists and is listable
        resp = client.get("/api/v1/notifications", headers=owner_headers)
        notifications = resp.json()["data"]
        assert any(n["type"] == "goal_completed" and n["related_goal_id"] == goal_id
                   for n in notifications)

    def test_workout_delete_reverts_goal_and_milestone(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]
        client.post(
            f"/api/v1/goals/{goal_id}/milestones",
            json={"goal_id": goal_id, "milestone_name": "60kg", "milestone_value": 60.0},
            headers=owner_headers,
        )

        payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=70.0)
        payload["user_id"] = owner.id
        resp = client.post("/api/v1/workouts", json=payload, headers=owner_headers)
        workout_id = resp.json()["data"]["id"]

        # Milestone achieved by the workout
        milestone = db_session.query(GoalMilestone).filter_by(goal_id=goal_id).first()
        assert milestone.achieved is True

        # Delete the workout -> progress reverts
        resp = client.delete(f"/api/v1/workouts/{workout_id}", headers=owner_headers)
        assert resp.status_code == 200

        db_session.expire_all()
        milestone = db_session.query(GoalMilestone).filter_by(goal_id=goal_id).first()
        goal = client.get(f"/api/v1/goals/{goal_id}", headers=owner_headers).json()["data"]
        assert milestone.achieved is False
        assert milestone.achieved_by is None
        assert milestone.achieved_at is None
        assert goal["current_value"] == 40.0  # back to baseline

    def test_backdated_workouts_order_independent(
        self, client, db_session, users, owner_headers
    ):
        """Two workouts logged in either order must produce the same state."""
        owner = users["owner"]

        def run_scenario(log_first_earlier):
            # Fresh DB state per scenario is provided by function-scoped fixtures
            resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
            goal_id = resp.json()["data"]["id"]

            earlier = create_workout_payload(datetime(2026, 1, 5, 10, 0), weight_kg=60.0)
            later = create_workout_payload(datetime(2026, 1, 20, 10, 0), weight_kg=90.0)
            payloads = [earlier, later] if log_first_earlier else [later, earlier]
            for p in payloads:
                p["user_id"] = owner.id
                client.post("/api/v1/workouts", json=p, headers=owner_headers)

            goal = client.get(f"/api/v1/goals/{goal_id}", headers=owner_headers).json()["data"]
            return goal["current_value"], goal["last_data_point"]["value"]

        # Both orders must converge (max aggregation: 90 wins either way)
        assert run_scenario(True) == run_scenario(False) == (90.0, 90.0)

    def test_measurement_updates_body_weight_goal(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(
            owner.id,
            goal_name="Lose weight",
            metric_type="body_measurement:weight",
            target_value=75.0,
            baseline_value=82.0,
            unit="kg",
            direction="lower",  # weight-loss: lower is better
        ), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]

        resp = client.post("/api/v1/measurements", json={
            "user_id": owner.id,
            "metric_type": "weight",
            "value": 74.5,
            "unit": "kg",
            "measured_at": datetime(2026, 1, 15, 8, 0).isoformat(),
        }, headers=owner_headers)
        assert resp.status_code == 200

        goal = client.get(f"/api/v1/goals/{goal_id}", headers=owner_headers).json()["data"]
        assert goal["current_value"] == 74.5
        assert goal["status"] == "completed"  # 74.5 <= 75 target
        assert goal["last_data_point"]["type"] == "body_measurement"

    def test_manual_goal_untouched_by_workout_writes(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(
            owner.id, goal_name="Custom", metric_type="custom_metric"
        ), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]
        assert resp.json()["data"]["progress_source"] == "manual"

        payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=90.0)
        payload["user_id"] = owner.id
        client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        goal = client.get(f"/api/v1/goals/{goal_id}", headers=owner_headers).json()["data"]
        assert goal["progress_source"] == "manual"
        assert goal["current_value"] is None


# ==================== New Endpoints ====================

class TestProgressHistoryEndpoint:
    def test_progress_history_returns_chronological_points(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]

        for when, weight in [
            (datetime(2026, 1, 10, 10, 0), 60.0),
            (datetime(2026, 1, 20, 10, 0), 80.0),
        ]:
            payload = create_workout_payload(when, weight_kg=weight)
            payload["user_id"] = owner.id
            client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        resp = client.get(f"/api/v1/goals/{goal_id}/progress-history", headers=owner_headers)
        assert resp.status_code == 200
        points = resp.json()["data"]
        assert len(points) == 3  # baseline + 2 workouts
        assert points[0]["source_type"] == "baseline"
        assert [p["value"] for p in points] == [40.0, 60.0, 80.0]
        recorded = [p["recorded_at"] for p in points]
        assert recorded == sorted(recorded)

    def test_progress_history_pagination(
        self, client, db_session, users, owner_headers
    ):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]

        for i in range(5):
            payload = create_workout_payload(datetime(2026, 1, 10 + i, 10, 0), weight_kg=50.0 + i)
            payload["user_id"] = owner.id
            client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        resp = client.get(
            f"/api/v1/goals/{goal_id}/progress-history?page=1&page_size=2",
            headers=owner_headers,
        )
        body = resp.json()
        assert len(body["data"]) == 2
        assert body["total_items"] == 6  # baseline + 5 workouts
        assert body["total_pages"] == 3

    def test_progress_history_of_other_user_forbidden(
        self, client, users, owner_headers, seed_goal
    ):
        goal = seed_goal()
        resp = client.get(
            f"/api/v1/goals/{goal.id}/progress-history", headers=owner_headers
        )
        # owner owns it — sanity check, then check other user is forbidden
        assert resp.status_code == 200
        other = users["other"]
        other_headers = auth_headers(other.id)
        resp = client.get(
            f"/api/v1/goals/{goal.id}/progress-history", headers=other_headers
        )
        assert resp.status_code == 403


class TestMetricTypesEndpoint:
    def test_metric_types_lists_auto_trackable_rules(self, client, owner_headers):
        resp = client.get("/api/v1/goals/metric-types", headers=owner_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        keys = {m["key"] for m in data}
        assert "exercise_max_weight:<exercise_name>" in keys
        assert "workout_count" in keys
        assert "body_measurement:<metric>" in keys
        # direction info present for lower-is-better metrics
        pace = next(m for m in data if m["key"] == "cardio_pace:<activity_type>")
        assert pace["direction"] == "lower"


class TestNotificationsEndpoints:
    def test_mark_notification_read(self, client, db_session, users, owner_headers):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]
        payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=100.0)
        payload["user_id"] = owner.id
        client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        resp = client.get("/api/v1/notifications", headers=owner_headers)
        notifications = resp.json()["data"]
        assert notifications
        notification_id = notifications[0]["id"]
        assert notifications[0]["read"] is False

        resp = client.put(f"/api/v1/notifications/{notification_id}/read", headers=owner_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["read"] is True

    def test_read_all(self, client, db_session, users, owner_headers):
        owner = users["owner"]
        resp = client.post("/api/v1/goals", json=make_goal_payload(owner.id), headers=owner_headers)
        goal_id = resp.json()["data"]["id"]
        for weight in (100.0, 105.0):
            payload = create_workout_payload(datetime(2026, 1, 10, 10, 0), weight_kg=weight)
            payload["user_id"] = owner.id
            client.post("/api/v1/workouts", json=payload, headers=owner_headers)

        resp = client.put("/api/v1/notifications/read-all", headers=owner_headers)
        assert resp.status_code == 200
        resp = client.get("/api/v1/notifications", headers=owner_headers)
        assert all(n["read"] for n in resp.json()["data"])

    def test_notifications_require_auth(self, client):
        resp = client.get("/api/v1/notifications")
        assert resp.status_code in (401, 403)
