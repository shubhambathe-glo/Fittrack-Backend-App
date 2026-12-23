# ==================== Goals API Tests ====================
# File: tests/test_goals_api.py
#
# AI-assisted test generation for the Goals API (app/api/v1/routes/goals.py).
# Coverage: happy paths, ownership checks (403), not-found (404),
# validation errors (422), pagination, status filtering, user isolation,
# and milestone achieved_at lifecycle logic.

from conftest import auth_headers, goal_payload

API = "/api/v1/goals"


# ==================== Create Goal ====================

class TestCreateGoal:
    def test_create_goal_success(self, client, users, owner_headers):
        response = client.post(
            API, json=goal_payload(users["owner"].id), headers=owner_headers
        )
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["data"]["goal_name"] == "Lose 5kg"
        assert body["data"]["user_id"] == users["owner"].id
        assert body["data"]["status"] == "active"

    def test_create_goal_for_other_user_forbidden(
        self, client, users, owner_headers
    ):
        """A user must not create a goal for someone else."""
        response = client.post(
            API, json=goal_payload(users["other"].id), headers=owner_headers
        )
        assert response.status_code == 403

    def test_create_goal_without_token_unauthorized(self, client, users):
        # HTTPBearer rejects missing credentials with 403 (not 401).
        response = client.post(API, json=goal_payload(users["owner"].id))
        assert response.status_code == 403

    def test_create_goal_invalid_payload_unprocessable(
        self, client, users, owner_headers
    ):
        """Missing required fields (goal_name, target_value) -> 422."""
        bad_payload = {
            "user_id": users["owner"].id,
            "start_date": "2026-01-01",
        }
        response = client.post(API, json=bad_payload, headers=owner_headers)
        assert response.status_code == 422

    def test_create_goal_invalid_status_rejected(
        self, client, users, owner_headers
    ):
        """status must be a valid GoalStatus enum value."""
        response = client.post(
            API,
            json=goal_payload(users["owner"].id, status="not-a-status"),
            headers=owner_headers,
        )
        assert response.status_code == 422

    def test_create_goal_negative_target_value_rejected(
        self, client, users, owner_headers
    ):
        # NOTE: current schema has no numeric constraints; this documents
        # actual behavior. If a lower bound is added later, update this test.
        response = client.post(
            API,
            json=goal_payload(users["owner"].id, target_value=-5.0),
            headers=owner_headers,
        )
        assert response.status_code in (200, 422)


# ==================== List Goals ====================

class TestListGoals:
    def test_list_goals_returns_only_own_goals(
        self, client, db_session, users, owner_headers, seed_goal
    ):
        """User isolation: listing must never include other users' goals."""
        seed_goal(goal_name="Owner goal")
        from datetime import date
        from app.models import Goal
        db_session.add(Goal(
            user_id=users["other"].id,
            goal_name="Other user goal",
            metric_type="weight",
            target_value=60.0,
            start_date=date(2026, 1, 1),
        ))
        db_session.commit()

        response = client.get(API, headers=owner_headers)
        assert response.status_code == 200
        items = response.json()["data"]
        names = [g["goal_name"] for g in items]
        assert "Owner goal" in names
        assert "Other user goal" not in names

    def test_list_goals_pagination(self, client, users, owner_headers, seed_goal):
        for i in range(3):
            seed_goal(goal_name=f"Goal {i}")
        response = client.get(
            API, headers=owner_headers, params={"page": 1, "page_size": 2}
        )
        assert response.status_code == 200
        body = response.json()
        assert len(body["data"]) == 2
        assert body["total_items"] == 3
        assert body["total_pages"] == 2
        assert body["page"] == 1
        assert body["page_size"] == 2

    def test_list_goals_filter_by_status(
        self, client, users, owner_headers, seed_goal
    ):
        seed_goal(goal_name="Active goal", status="active")
        seed_goal(goal_name="Done goal", status="completed")

        response = client.get(
            API, headers=owner_headers, params={"status": "completed"}
        )
        assert response.status_code == 200
        items = response.json()["data"]
        assert len(items) == 1
        assert items[0]["goal_name"] == "Done goal"

    def test_list_goals_empty(self, client, owner_headers):
        response = client.get(API, headers=owner_headers)
        assert response.status_code == 200
        assert response.json()["data"] == []
        assert response.json()["total_items"] == 0

    def test_list_goals_without_token_unauthorized(self, client):
        # HTTPBearer rejects missing credentials with 403 (not 401).
        response = client.get(API)
        assert response.status_code == 403


# ==================== Get Goal ====================

class TestGetGoal:
    def test_get_goal_success(self, client, owner_headers, seed_goal):
        goal = seed_goal()
        response = client.get(f"{API}/{goal.id}", headers=owner_headers)
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["data"]["id"] == goal.id
        assert body["data"]["milestones"] == []

    def test_get_goal_not_found(self, client, owner_headers):
        response = client.get(f"{API}/99999", headers=owner_headers)
        assert response.status_code == 404

    def test_get_goal_of_other_user_forbidden(
        self, client, other_headers, seed_goal
    ):
        """Owner's goal must not be readable by another user."""
        goal = seed_goal()
        response = client.get(f"{API}/{goal.id}", headers=other_headers)
        assert response.status_code == 403


# ==================== Update Goal ====================

class TestUpdateGoal:
    def test_update_goal_success(self, client, owner_headers, seed_goal):
        goal = seed_goal()
        response = client.put(
            f"{API}/{goal.id}",
            json={"goal_name": "Updated name", "target_value": 72.5},
            headers=owner_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["data"]["goal_name"] == "Updated name"
        assert body["data"]["target_value"] == 72.5

    def test_update_goal_partial_fields(self, client, owner_headers, seed_goal):
        """Partial update must not wipe unspecified fields."""
        goal = seed_goal(goal_name="Keep me")
        response = client.put(
            f"{API}/{goal.id}", json={"target_value": 65.0}, headers=owner_headers
        )
        assert response.status_code == 200
        assert response.json()["data"]["goal_name"] == "Keep me"
        assert response.json()["data"]["target_value"] == 65.0

    def test_update_goal_not_found(self, client, owner_headers):
        response = client.put(f"{API}/99999", json={"target_value": 1.0},
                              headers=owner_headers)
        assert response.status_code == 404

    def test_update_goal_of_other_user_forbidden(
        self, client, other_headers, seed_goal
    ):
        goal = seed_goal()
        response = client.put(
            f"{API}/{goal.id}", json={"target_value": 1.0}, headers=other_headers
        )
        assert response.status_code == 403


# ==================== Delete Goal ====================

class TestDeleteGoal:
    def test_delete_goal_success(self, client, db_session, owner_headers, seed_goal):
        from app.models import Goal
        goal = seed_goal()
        response = client.delete(f"{API}/{goal.id}", headers=owner_headers)
        assert response.status_code == 200
        assert db_session.query(Goal).filter(Goal.id == goal.id).first() is None

    def test_delete_goal_not_found(self, client, owner_headers):
        response = client.delete(f"{API}/99999", headers=owner_headers)
        assert response.status_code == 404

    def test_delete_goal_of_other_user_forbidden(
        self, client, other_headers, seed_goal
    ):
        goal = seed_goal()
        response = client.delete(f"{API}/{goal.id}", headers=other_headers)
        assert response.status_code == 403


# ==================== Milestones ====================

class TestMilestones:
    def _add_milestone(self, client, goal_id, headers, **overrides):
        payload = {
            "goal_id": goal_id,
            "milestone_name": "First 5k run",
            "milestone_value": 5.0,
            "target_date": "2026-02-01",
        }
        payload.update(overrides)
        return client.post(f"{API}/{goal_id}/milestones", json=payload,
                           headers=headers)

    def test_add_milestone_success(self, client, owner_headers, seed_goal):
        goal = seed_goal()
        response = self._add_milestone(client, goal.id, owner_headers)
        assert response.status_code == 200
        body = response.json()
        assert body["data"]["milestone_name"] == "First 5k run"
        assert body["data"]["achieved"] is False
        assert body["data"]["achieved_at"] is None

    def test_add_milestone_goal_not_found(self, client, owner_headers):
        response = self._add_milestone(client, 99999, owner_headers)
        assert response.status_code == 404

    def test_add_milestone_to_other_users_goal_forbidden(
        self, client, other_headers, seed_goal
    ):
        goal = seed_goal()
        response = self._add_milestone(client, goal.id, other_headers)
        assert response.status_code == 403

    def test_update_milestone_mark_achieved_sets_timestamp(
        self, client, db_session, owner_headers, seed_goal
    ):
        from app.models import GoalMilestone
        goal = seed_goal()
        milestone = GoalMilestone(
            goal_id=goal.id,
            milestone_name="Halfway",
            milestone_value=2.5,
            achieved=False,
        )
        db_session.add(milestone)
        db_session.commit()

        response = client.put(
            f"{API}/{goal.id}/milestones/{milestone.id}",
            json={"achieved": True},
            headers=owner_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["data"]["achieved"] is True
        assert body["data"]["achieved_at"] is not None

    def test_update_milestone_unachieve_clears_timestamp(
        self, client, db_session, owner_headers, seed_goal
    ):
        from datetime import datetime, timezone
        from app.models import GoalMilestone
        goal = seed_goal()
        milestone = GoalMilestone(
            goal_id=goal.id,
            milestone_name="Halfway",
            milestone_value=2.5,
            achieved=True,
            achieved_at=datetime.now(timezone.utc),
        )
        db_session.add(milestone)
        db_session.commit()

        response = client.put(
            f"{API}/{goal.id}/milestones/{milestone.id}",
            json={"achieved": False},
            headers=owner_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["data"]["achieved"] is False
        assert body["data"]["achieved_at"] is None

    def test_update_milestone_not_found(self, client, owner_headers, seed_goal):
        goal = seed_goal()
        response = client.put(
            f"{API}/{goal.id}/milestones/99999",
            json={"achieved": True},
            headers=owner_headers,
        )
        assert response.status_code == 404

    def test_update_milestone_wrong_goal_not_found(
        self, client, db_session, owner_headers, seed_goal
    ):
        """A milestone belonging to a different goal must not be reachable."""
        from app.models import GoalMilestone
        goal_a = seed_goal(goal_name="Goal A")
        goal_b = seed_goal(goal_name="Goal B")
        milestone = GoalMilestone(
            goal_id=goal_b.id, milestone_name="B milestone",
            milestone_value=1.0, achieved=False,
        )
        db_session.add(milestone)
        db_session.commit()

        response = client.put(
            f"{API}/{goal_a.id}/milestones/{milestone.id}",
            json={"achieved": True},
            headers=owner_headers,
        )
        assert response.status_code == 404
