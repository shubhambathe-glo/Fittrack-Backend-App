# ==================== Goal Metric Source Registry ====================
# File: app/services/goal_progress/metric_registry.py
#
# Maps goal metric_type values to workout/measurement data sources.
# A metric_type is either "<key>" or "<key>:<qualifier>", e.g.:
#   - exercise_max_weight:Bench Press
#   - cardio_distance:run
#   - body_measurement:weight
#
# Any metric_type not present in this registry falls back to MANUAL mode:
# the progress engine never touches such goals (no regression for existing flows).

from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from sqlalchemy.orm import Session


# ==================== Data Types ====================

@dataclass(frozen=True)
class DataPoint:
    """A single chronological data point extracted from source tables."""
    recorded_at: object        # datetime of the underlying workout/measurement
    value: float
    source_type: str           # "workout" | "body_measurement"
    source_id: int             # workout id / measurement id


@dataclass(frozen=True)
class MetricRule:
    """Extraction rule for one metric_type key."""
    key: str                       # metric key, e.g. "exercise_max_weight"
    label: str                     # human-readable label for the UI
    direction: str                 # "higher" | "lower" — which way is progress
    aggregation: str               # "max" | "sum" | "min" | "latest" | "count"
    requires_qualifier: bool       # True if metric_type must be "<key>:<qualifier>"
    unit_hint: Optional[str]       # suggested unit for the goal-creation UI
    extract: Callable              # (db, user_id, qualifier) -> List[DataPoint]
    qualifier_label: str = "qualifier"  # what the qualifier means, for the UI


# ==================== Name Normalization ====================

def normalize_name(name: str) -> str:
    """Normalize user-entered exercise/activity names for matching.

    Case-insensitive with collapsed whitespace so "Bench  Press" matches
    "bench press".
    """
    return " ".join(name.strip().lower().split())


# ==================== Registry ====================

# Populated by data_extractors at import time to avoid circular imports.
_RULES: dict = {}


def register_rule(rule: MetricRule) -> None:
    _RULES[rule.key] = rule


def parse_metric_type(metric_type: str) -> Tuple[str, Optional[str]]:
    """Split a metric_type into (key, qualifier)."""
    if ":" in metric_type:
        key, qualifier = metric_type.split(":", 1)
        return key.strip(), qualifier.strip()
    return metric_type.strip(), None


def resolve_rule(metric_type: str) -> Optional[MetricRule]:
    """Return the registry rule for a metric_type, or None if unmapped (manual)."""
    key, _ = parse_metric_type(metric_type)
    return _RULES.get(key)


def is_auto_tracked(metric_type: str) -> bool:
    """True if the metric_type has an automatic data source.

    A mapped key with a missing required qualifier is NOT auto-trackable —
    the engine could never extract data for it, so it stays manual.
    """
    rule = resolve_rule(metric_type)
    if rule is None:
        return False
    if rule.requires_qualifier:
        _, qualifier = parse_metric_type(metric_type)
        return bool(qualifier)
    return True


def extract_data_points(
    db: Session, user_id: int, metric_type: str
) -> List[DataPoint]:
    """Extract chronological data points for a goal's metric_type.

    Returns [] for unmapped metric types (manual mode).
    """
    rule = resolve_rule(metric_type)
    if rule is None:
        return []
    _, qualifier = parse_metric_type(metric_type)
    if rule.requires_qualifier and not qualifier:
        return []
    return rule.extract(db, user_id, qualifier)


def list_metric_types() -> list:
    """Registry metadata for GET /goals/metric-types."""
    return [
        {
            "key": f"{rule.key}:<{rule.qualifier_label}>" if rule.requires_qualifier else rule.key,
            "label": rule.label,
            "requires_qualifier": rule.requires_qualifier,
            "unit_hint": rule.unit_hint,
            "direction": rule.direction,
        }
        for rule in _RULES.values()
    ]


def reached(current: float, target: float, direction: str) -> bool:
    """Whether `current` has reached `target` given the metric direction."""
    if direction == "lower":
        return current <= target
    return current >= target


# Import extractors last so they can register rules via register_rule.
# (data_extractors imports metric_registry — this deferred import avoids a cycle.)
from app.services.goal_progress import data_extractors  # noqa: E402,F401
