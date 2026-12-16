"""Dorm Duty Scheduler - fair duty rosters for a shared dormitory.

Public API::

    from dorm_duty import build_schedule, DutyService

    result = build_schedule(members, days, is_available, base_loads, mode="equal")
    service = DutyService.create("dorm_data.json", ["A", "B", "C", "D"])
"""

from __future__ import annotations

from .errors import DataError, DormDutyError, ValidationError
from .scheduler import (
    EXACT_DEFAULT_MAX_DAYS,
    MODES,
    Objective,
    ScheduleResult,
    build_schedule,
    fairness_metrics,
)
from .service import (
    AbsenceResult,
    DutyService,
    GenerationReport,
    MemberStats,
    StatsReport,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "build_schedule",
    "fairness_metrics",
    "Objective",
    "ScheduleResult",
    "DutyService",
    "AbsenceResult",
    "GenerationReport",
    "MemberStats",
    "StatsReport",
    "DormDutyError",
    "ValidationError",
    "DataError",
    "MODES",
    "EXACT_DEFAULT_MAX_DAYS",
]
