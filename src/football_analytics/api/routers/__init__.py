"""Domain router registry for the Football Engine Lab API v1."""

from . import auth, billing, evaluations, explorer, feedback, predictions, sync, system

ALL_ROUTERS = (
    system.router,
    explorer.router,
    predictions.router,
    evaluations.router,
    sync.router,
    feedback.router,
    auth.router,
    billing.router,
)

__all__ = [
    "ALL_ROUTERS",
    "auth",
    "billing",
    "evaluations",
    "explorer",
    "feedback",
    "predictions",
    "sync",
    "system",
]
