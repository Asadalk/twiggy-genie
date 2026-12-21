from datetime import UTC, datetime, timedelta

from twiggy.lifecycle import STAGES, can_cancel, derive_status

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def st(sec, eta=30, prep=15, cancelled=False):
    return derive_status(T0, T0 + timedelta(seconds=sec), eta, prep, cancelled, 10)


def test_progression_in_order_and_monotonic():
    seen = [st(s) for s in range(0, 400, 5)]
    idx = [STAGES.index(s) for s in seen]
    assert idx == sorted(idx)
    assert seen[0] == "PLACED" and seen[-1] == "DELIVERED"
    assert set(seen) == set(STAGES)


def test_cancelled_overrides():
    assert st(0, cancelled=True) == "CANCELLED"
    assert st(10_000, cancelled=True) == "CANCELLED"


def test_cancel_rules():
    assert all(can_cancel(s) for s in ("PLACED", "ACCEPTED", "PREPARING"))
    assert not any(can_cancel(s) for s in ("OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"))


def test_short_eta_still_hits_every_stage():
    seen = {st(s, eta=11, prep=10) for s in range(130)}
    assert seen == set(STAGES)
