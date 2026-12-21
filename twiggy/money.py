"""Money as integer paise. No floats ever touch a price (invariant I9)."""


def rupees_to_paise(rupees: int) -> int:
    return int(rupees) * 100


def fmt(paise: int) -> str:
    rupees, p = divmod(paise, 100)
    return f"₹{rupees}" if p == 0 else f"₹{rupees}.{p:02d}"
