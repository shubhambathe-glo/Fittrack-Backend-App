# ==================== Goal Progress Service ====================
# File: app/services/goal_progress/__init__.py

from app.services.goal_progress.metric_registry import (  # noqa: F401
    DataPoint,
    MetricRule,
    extract_data_points,
    is_auto_tracked,
    list_metric_types,
    normalize_name,
    parse_metric_type,
    reached,
    resolve_rule,
)
from app.services.goal_progress.engine import (  # noqa: F401
    aggregate_current_value,
    initialize_goal_progress,
    recalculate_goal,
    recalculate_goals_for_user,
)
from app.services.goal_progress.triggers import (  # noqa: F401
    trigger_goal_progress_recalc,
)
