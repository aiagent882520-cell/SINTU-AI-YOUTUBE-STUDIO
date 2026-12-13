"""Central guard for the zero-cost and revenue-first paid-upgrade rules."""
import os


def zero_cost_mode_enabled() -> bool:
    """Default to zero-cost mode; only an explicit Owner config change can disable it."""
    return os.getenv("SINTU_ZERO_COST_MODE", "true").strip().lower() == "true"


def paid_upgrades_allowed() -> bool:
    """Paid APIs/features are globally blocked while zero-cost mode is enabled."""
    if zero_cost_mode_enabled():
        return False
    return (os.getenv("SINTU_REVENUE_CONFIRMED", "false").strip().lower() == "true"
            and os.getenv("ALLOW_PAID_UPGRADES", "false").strip().lower() == "true")


def production_actions_allowed() -> bool:
    """Video/media production is opt-in and stays paused unless the owner enables it."""
    return os.getenv("SINTU_PRODUCTION_ENABLED", "false").strip().lower() == "true"


def external_publishing_allowed() -> bool:
    """External platform uploads/publishing are opt-in and default to disabled."""
    return os.getenv("SINTU_EXTERNAL_PUBLISHING_ENABLED", "false").strip().lower() == "true"
