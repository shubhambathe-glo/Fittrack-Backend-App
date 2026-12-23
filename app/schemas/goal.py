from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import datetime, date
from pydantic import model_validator
from app.schemas.enums import GoalStatus

# ==================== Goal Schemas ====================

class GoalBase(BaseModel):
    goal_name: str
    metric_type: str
    target_value: float
    baseline_value: Optional[float] = None
    unit: Optional[str] = None
    start_date: date
    end_date: Optional[date] = None
    status: GoalStatus = GoalStatus.ACTIVE
    # "higher" | "lower" — optional per-goal override of the registry default
    # (e.g. body_measurement:weight for a weight-loss goal is lower-is-better)
    direction: Optional[str] = None


class GoalCreate(GoalBase):
    user_id: int


class GoalUpdate(BaseModel):
    goal_name: Optional[str] = None
    metric_type: Optional[str] = None
    target_value: Optional[float] = None
    baseline_value: Optional[float] = None
    unit: Optional[str] = None
    end_date: Optional[date] = None
    status: Optional[GoalStatus] = None
    direction: Optional[str] = None


class LastDataPoint(BaseModel):
    """Most recent data point that drove the goal's current_value."""
    type: str                 # "workout" | "body_measurement"
    id: Optional[int] = None
    recorded_at: Optional[datetime] = None
    value: Optional[float] = None

    model_config = ConfigDict(from_attributes=True)


class GoalResponse(GoalBase):
    id: int
    user_id: int
    created_at: datetime
    updated_at: Optional[datetime] = None

    # Automated progress tracking (additive, backward-compatible)
    current_value: Optional[float] = None
    progress_source: str = "manual"  # "auto" | "manual"
    last_data_point: Optional[LastDataPoint] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def build_last_data_point(cls, data):
        """Assemble last_data_point from the flattened Goal columns."""
        # from_attributes path: the input is the ORM object
        if hasattr(data, "last_data_point_type"):
            if data.last_data_point_type is not None:
                return {
                    **{
                        f: getattr(data, f)
                        for f in (
                            "id", "user_id", "goal_name", "metric_type",
                            "target_value", "baseline_value", "unit",
                            "start_date", "end_date", "status", "direction",
                            "current_value", "progress_source",
                            "created_at", "updated_at",
                        )
                    },
                    "last_data_point": {
                        "type": data.last_data_point_type,
                        "id": data.last_data_point_id,
                        "recorded_at": data.last_data_point_at,
                        "value": data.last_data_point_value,
                    },
                }
        # dict path (e.g. re-validation): pass through unchanged
        return data

# ==================== Goal Milestone Schemas ====================

class GoalMilestoneBase(BaseModel):
    milestone_name: str
    milestone_value: float
    target_date: Optional[date] = None

class GoalMilestoneCreate(GoalMilestoneBase):
    goal_id: int

class GoalMilestoneUpdate(BaseModel):
    milestone_name: Optional[str] = None
    milestone_value: Optional[float] = None
    target_date: Optional[date] = None
    achieved: Optional[bool] = None

class GoalMilestoneResponse(GoalMilestoneBase):
    id: int
    goal_id: int
    achieved: bool
    achieved_at: Optional[datetime] = None
    achieved_by: Optional[str] = None  # "manual" | "auto" | NULL
    created_at: datetime

    # ✅ Pydantic v2 config
    model_config = ConfigDict(from_attributes=True)

# ==================== Progress History Schemas ====================

class GoalProgressPointResponse(BaseModel):
    id: int
    goal_id: int
    value: float
    recorded_at: datetime
    source_type: str  # "workout" | "body_measurement" | "baseline"
    source_id: Optional[int] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

# ==================== Metric Type Discovery Schemas ====================

class MetricTypeInfo(BaseModel):
    """Describes an auto-trackable metric_type for the goal-creation UI."""
    key: str                       # full metric_type pattern, e.g. "exercise_max_weight:<exercise_name>"
    label: str
    requires_qualifier: bool
    unit_hint: Optional[str] = None
    direction: str                 # "higher" | "lower"

# ==================== Composite/Nested Schemas ====================

class GoalWithMilestonesResponse(GoalResponse):
    milestones: List[GoalMilestoneResponse] = []
