# ==================== Pytest Fixtures ====================
# File: tests/conftest.py
#
# Test harness for the Goals API.
# - Uses an in-memory SQLite database (isolated per test session, shared via
#   StaticPool so the TestClient and fixtures see the same connection).
# - Overrides the get_db dependency so no file-based DB is touched.
# - Provides JWT auth helpers mirroring app.core.security.create_access_token.

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.db.base import Base
from app.db.session import get_db
from app.models import User, Tenant, Goal, GoalMilestone  # noqa: F401
from app.core.security import create_access_token


# ==================== Database Fixtures ====================

@pytest.fixture()
def db_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(db_engine):
    TestingSessionLocal = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False
    )
    session = TestingSessionLocal()
    yield session
    session.close()


@pytest.fixture()
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# ==================== Data Fixtures ====================

@pytest.fixture()
def tenants(db_session):
    """Two tenants to verify multi-tenant/user isolation."""
    tenant_a = Tenant(name="Tenant A", type="Public")
    tenant_b = Tenant(name="Tenant B", type="Corporate")
    db_session.add_all([tenant_a, tenant_b])
    db_session.commit()
    return tenant_a, tenant_b


@pytest.fixture()
def users(db_session, tenants):
    """owner: the user under test. other: same tenant, different user.
    foreign: different tenant (isolation checks)."""
    tenant_a, tenant_b = tenants
    owner = User(
        email="owner@test.local",
        hashed_password="test-hash",
        is_admin=False,
        tenant_id=tenant_a.id,
        is_active=True,
    )
    other = User(
        email="other@test.local",
        hashed_password="test-hash",
        is_admin=False,
        tenant_id=tenant_a.id,
        is_active=True,
    )
    foreign = User(
        email="foreign@test.local",
        hashed_password="test-hash",
        is_admin=False,
        tenant_id=tenant_b.id,
        is_active=True,
    )
    db_session.add_all([owner, other, foreign])
    db_session.commit()
    return {"owner": owner, "other": other, "foreign": foreign}


# ==================== Auth Helpers ====================

def auth_headers(user_id: int) -> dict:
    """Build an Authorization header for a given user id.

    NOTE: the `sub` claim must be a string (python-jose enforces this at
    decode time). The production auth router uses str(user.id) as well.
    """
    token = create_access_token(data={"sub": str(user_id)})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def owner_headers(users):
    return auth_headers(users["owner"].id)


@pytest.fixture()
def other_headers(users):
    return auth_headers(users["other"].id)


@pytest.fixture()
def foreign_headers(users):
    return auth_headers(users["foreign"].id)


# ==================== Goal Helpers ====================

def goal_payload(user_id: int, **overrides) -> dict:
    """Valid GoalCreate payload with optional overrides."""
    payload = {
        "user_id": user_id,
        "goal_name": "Lose 5kg",
        "metric_type": "weight",
        "target_value": 75.0,
        "baseline_value": 80.0,
        "unit": "kg",
        "start_date": "2026-01-01",
        "end_date": "2026-03-01",
        "status": "active",
    }
    payload.update(overrides)
    return payload


@pytest.fixture()
def seed_goal(db_session, users):
    """Create one goal directly in the DB for the owner user."""
    def _seed_goal(**overrides):
        from datetime import date

        def _as_date(value):
            return date.fromisoformat(value) if isinstance(value, str) else value

        goal = Goal(
            user_id=users["owner"].id,
            goal_name=overrides.get("goal_name", "Existing goal"),
            metric_type=overrides.get("metric_type", "weight"),
            target_value=overrides.get("target_value", 70.0),
            baseline_value=overrides.get("baseline_value", 80.0),
            unit=overrides.get("unit", "kg"),
            start_date=_as_date(overrides.get("start_date", "2026-01-01")),
            end_date=_as_date(overrides.get("end_date", "2026-06-01")),
            status=overrides.get("status", "active"),
        )
        db_session.add(goal)
        db_session.commit()
        db_session.refresh(goal)
        return goal

    return _seed_goal
