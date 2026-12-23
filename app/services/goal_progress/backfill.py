# ==================== Goal Progress Backfill ====================
# File: app/services/goal_progress/backfill.py
#
# Backfills current_value / progress_source / progress history for existing
# goals from historical workout & measurement data where a source mapping
# exists in the metric registry.
#
# Idempotency: the backfill simply runs the deterministic recalculation engine
# per user. Because recalculation recomputes state from the full data set and
# notifications are emitted only on state TRANSITIONS (not on unchanged
# recalcs), re-running the backfill produces no duplicate milestones or
# notifications.

import logging

from sqlalchemy.orm import Session

from app.models import User
from app.services.goal_progress.engine import recalculate_goals_for_user

logger = logging.getLogger(__name__)


def backfill_goal_progress(db: Session) -> int:
    """
    Backfill engine-managed goal progress for all users.

    Returns the number of users processed. Safe to re-run: recalculation is
    deterministic and notification emission is diff-based.
    """
    user_ids = [row[0] for row in db.query(User.id).all()]
    for user_id in user_ids:
        try:
            recalculate_goals_for_user(db, user_id)
        except Exception:
            # One failing user must not block the rest of the backfill
            logger.exception(
                "Goal progress backfill failed for user_id=%s", user_id
            )
    return len(user_ids)
