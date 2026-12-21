"""Order status simulator (D11): status is DERIVED from elapsed time, not driven by timers.

Why: serverless functions can't run background timers. Deriving from placed_at makes status
correct no matter which instance answers, and is trivially testable by passing `now`.
Only CANCELLED is stored. Simulated minutes are compressed: 1 sim-minute = SIM_SECONDS_PER_MIN
real seconds, so a 30-min ETA completes in ~5 real minutes (demo/eval friendly).
"""
from datetime import datetime

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = {"PLACED", "ACCEPTED", "PREPARING"}


def derive_status(placed_at: datetime, now: datetime, eta_minutes: int, prep_minutes: int,
                  cancelled: bool, sim_seconds_per_min: float) -> str:
    if cancelled:
        return "CANCELLED"
    elapsed_sim_min = (now - placed_at).total_seconds() / sim_seconds_per_min
    t = elapsed_sim_min / max(eta_minutes, 1)           # 0..1+ of the promised ETA
    prep_end = min(max(prep_minutes / max(eta_minutes, 1), 0.3), 0.85)
    if t < 0.05:
        return "PLACED"
    if t < 0.15:
        return "ACCEPTED"
    if t < prep_end:
        return "PREPARING"
    if t < 1.0:
        return "OUT_FOR_DELIVERY"
    return "DELIVERED"


def can_cancel(status: str) -> bool:
    return status in CANCELLABLE
