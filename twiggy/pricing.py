"""Totals, fees, thresholds and ETA (invariant I9: integer paise, no floats in money)."""
import math
from dataclasses import dataclass

DELIVERY_FEE_PAISE = 3000          # flat Rs 30
HIGH_VALUE_PAISE = 200_000         # orders ABOVE Rs 2,000 need an extra explicit confirmation
MAX_DELIVERY_KM = 25               # farthest restaurant we deliver from. In the dataset every restaurant is
                                   # <= 12.2 km from its city centre; the nearest two cities are 121 km apart
SPEED_KMH = 20                     # assumed average city delivery speed
EARTH_KM = 6371.0088


@dataclass(frozen=True)
class Totals:
    subtotal_paise: int
    fees_paise: int
    total_paise: int


def compute_totals(lines: list[tuple[int, int]]) -> Totals:
    """lines = [(unit_price_paise, qty)]. Empty cart has no fee."""
    subtotal = sum(unit * qty for unit, qty in lines)
    fees = DELIVERY_FEE_PAISE if subtotal > 0 else 0
    return Totals(subtotal, fees, subtotal + fees)


def is_high_value(total_paise: int) -> bool:
    return total_paise > HIGH_VALUE_PAISE


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_KM * math.asin(math.sqrt(a))


def is_deliverable(km: float) -> bool:
    return km <= MAX_DELIVERY_KM


def travel_minutes(km: float) -> int:
    return max(1, math.ceil(km / SPEED_KMH * 60))


def eta_minutes(prep_minutes: int, km: float) -> int:
    """Delivery ETA = prep time + distance-based travel time."""
    return prep_minutes + travel_minutes(km)
