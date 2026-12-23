from sqlalchemy import (
    Column, Integer, String, ForeignKey, DateTime, Float
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.base import Base

class GoalProgressPoint(Base):
    __tablename__ = "goal_progress_points"

    id = Column(Integer, primary_key=True, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False, index=True)
    value = Column(Float, nullable=False)
    # Datetime of the underlying data point (workout_datetime / measured_at),
    # not the row creation time — keeps history correct for backdated data.
    recorded_at = Column(DateTime(timezone=True), nullable=False, index=True)
    source_type = Column(String, nullable=False)  # "workout" | "body_measurement" | "baseline"
    source_id = Column(Integer)                   # workout id / measurement id (NULL for baseline)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    goal = relationship("Goal", back_populates="progress_points")
