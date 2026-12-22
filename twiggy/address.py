"""Delivery address text. The 25 km rule uses coordinates (the city centre), but the courier follows the text,
so the text must never point to a different city than the profile."""
import re

# old and alternative names people still write (lower case)
_CITY_NAMES = {"Bengaluru": ("bengaluru", "bangalore", "bangaluru", "bengalooru"), "Mumbai": ("mumbai", "bombay"),
               "Delhi": ("delhi", "new delhi"),
               "Hyderabad": ("hyderabad",), "Chennai": ("chennai", "madras"), "Pune": ("pune", "poona")}


def city_name(text: str) -> str:
    """'BOMBAY' -> 'Mumbai'. A name we do not know comes back unchanged (the caller then says it is not supported)."""
    clean = " ".join(text.split())
    return next((c for c, names in _CITY_NAMES.items() if clean.casefold() in names), clean)


def _names(text: str, city: str) -> bool:
    return any(re.search(rf"\b{n}\b", text.lower()) for n in _CITY_NAMES.get(city, (city.lower(),)))


def default_address(city: str) -> str:
    return f"Central {city}"


def address_problem(text: str, city: str) -> str | None:
    """Why this address does not fit the city, or None. 'Old Mumbai Highway, Hyderabad' is fine for Hyderabad."""
    if _names(text, city):
        return None
    other = next((c for c in _CITY_NAMES if c != city and _names(text, c)), None)
    return (f"The address '{text}' names {other}, but the profile city is {city}. Change the city too, or "
            f"write {city} in the address." if other else None)


def delivery_address(user: dict) -> str:
    """What the user sees in the preview and what is stored on the order: always names the city."""
    text, city = user["address_text"].strip(), user["city"]
    return text if _names(text, city) else f"{text}, {city}" if text else default_address(city)
