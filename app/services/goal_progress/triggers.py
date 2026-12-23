# ==================== Goal Progress Triggers ====================
# File: app/services/goal_progress/triggers.py
#
# Failure-isolated entry points called from API routes after the main entity
# commit. The user's write must never fail because of a progress recalc
# problem — errors are logged and swallowed.

import logging

from sqlalchemy.orm import Session

from app.services.goal_progress.engine import recalculate_goals_for_user

logger = logging.getLogger(__name__)


def trigger_goal_progress_recalc(db: Session, user_id: int) -> None:
    """Recalculate goal progress for a user after a workout/measurement write.

    Call AFTER the main entity commit. Failure-isolated: any exception is
    logged, never propagated to the API response.
    """
    try:
        recalculate_goals_for_user(db, user_id)
    except Exception:
        logger.exception(
            "Goal progress recalculation failed for user_id=%s", user_id
        )
