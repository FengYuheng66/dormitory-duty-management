"""Exception types used across the Dorm Duty Scheduler."""

class DormDutyError(Exception):
    """Base class for all errors raised by this package."""


class ValidationError(DormDutyError):
    """Raised when user input is invalid (bad dates, unknown member, ...)."""


class DataError(DormDutyError):
    """Raised when the data file is missing, unreadable or corrupt."""
