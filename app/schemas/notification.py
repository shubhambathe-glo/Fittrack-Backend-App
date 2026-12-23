from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import datetime, time

class NotificationPreferenceBase(BaseModel):
    email_enabled: bool = True
    push_enabled: bool = True
    workout_reminders: bool = True
    goal_milestones: bool = True
    streak_alerts: bool = True
    quiet_hours_start: Optional[time] = None
    quiet_hours_end: Optional[time] = None

class NotificationPreferenceCreate(NotificationPreferenceBase):
    user_id: int

class NotificationPreferenceUpdate(NotificationPreferenceBase):
    pass

class NotificationPreferenceResponse(NotificationPreferenceBase):
    id: int
    user_id: int
    created_at: datetime
    updated_at: Optional[datetime] = None

    # ✅ Pydantic v2 config
    model_config = ConfigDict(from_attributes=True)

# ==================== In-App Notification Schemas ====================

class NotificationResponse(BaseModel):
    id: int
    user_id: int
    type: str  # "milestone_achieved" | "goal_completed"
    title: str
    message: str
    related_goal_id: Optional[int] = None
    related_milestone_id: Optional[int] = None
    read: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
