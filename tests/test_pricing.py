from twiggy.pricing import (
    DELIVERY_FEE_PAISE,
    compute_totals,
    eta_minutes,
    haversine_km,
    is_high_value,
)


def test_totals_integer_math_and_fee():
    t = compute_totals([(34300, 1), (28600, 2)])
    assert (t.subtotal_paise, t.fees_paise, t.total_paise) == (91500, DELIVERY_FEE_PAISE, 94500)
    assert isinstance(t.total_paise, int)


def test_empty_cart_has_no_fee():
    assert compute_totals([]).total_paise == 0


def test_high_value_boundary_is_strictly_above_2000():
    assert not is_high_value(200_000)
    assert is_high_value(200_001)


def test_haversine_known_distance():
    # Bengaluru centre to Mysuru is ~126 km as the crow flies
    assert 120 < haversine_km(12.9716, 77.5946, 12.2958, 76.6394) < 135
    assert haversine_km(1, 1, 1, 1) == 0


def test_eta_is_prep_plus_travel():
    assert eta_minutes(20, 0) == 21          # at least 1 minute of travel
    assert eta_minutes(20, 5) == 20 + 15     # 5 km at 20 km/h = 15 min
