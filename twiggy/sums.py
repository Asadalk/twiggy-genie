"""Genie must not state wrong sums ("₹272 fits your ₹300 limit including the ₹30 fee"). Checked by code, per sentence.

The AI may repeat a price that a tool returned. Everything that needs arithmetic (a total, "with delivery", "fits your
limit", "₹28 left") is not trusted, right or wrong: the sentence is replaced by one that code calculated, or left out.
Like grounding.py this is a word list, not understanding: a sum in words ("three hundred two") is not seen.
"""
import re
from dataclasses import dataclass, field

from twiggy.grounding import words
from twiggy.pricing import DELIVERY_FEE_PAISE

_NUM = r"(\d{1,3}(?:,\d{2,3})+|\d+)(\.\d{1,2})?"
_AMOUNT_RX = re.compile(rf"(?:₹|\brs\.?|\binr)\s*{_NUM}|(?<![\d.,]){_NUM}\s*(?:rupees?|rupaye|rupay|rs\b|inr\b|/-|bucks)"
                        rf"|\b(?:total|limit|budget|sum|price|cost)s?(?: is| of|:| comes to)? {_NUM}(?!\s*(?:items?|dish|min))", re.IGNORECASE)
_NOT_MONEY_RX = re.compile(r"\b(?:under|within|in|over|below|less than|about|only|just)?\s*~?\d+(?:\s*(?:-|–|to)\s*\d+)?\s*(?:min|hour|km|star|piece|item)\w*", re.IGNORECASE)
_COMPARE_RX = re.compile(r"\b(?:fit|fits|fitting|within|under|below|less than|above|over|exceed\w*|beyond|left|remaining|to spare|sav(?:e|es|ing)|afford\w*|enough"
                         r"|meets?|keeps?|stay\w*|inside|up to|more than|at most|match\w*|just right for|respect\w*|ke andar|se (?:kam|zyada|upar|neeche)|bach\w*)\b", re.IGNORECASE)
_LIMIT_WORD_RX = re.compile(r"\b(?:limit|budget|price range)\b", re.IGNORECASE)
_TOTAL_RX = re.compile(r"\b(?:total\w*|altogether|in all|sum|comes? to|pay|includ\w+|inclusive|all in|with (?:the )?(?:delivery|fees?)|after (?:the )?(?:delivery|fees?)|kul|mila ?kar|samet|ke saath)\b", re.IGNORECASE)
_NOT_FOUND_RX = re.compile(r"\b(?:nahi mil\w*|couldn.?t (?:find|see)|could not find|can.?t find|cannot find|unable to find|didn.?t find|did not find|nothing|there(?: is|.s| are) no"
                           r"|(?:don.?t|doesn.?t|do not) (?:have|see|offer)|(?:is|are)(?:n.?t| not) any"
                           r"|no (?!problem|worr|issue|extra)[a-z ]{0,40}(?:available|found|fits?|match\w*))\b", re.IGNORECASE)
_SAFE = frozenset({DELIVERY_FEE_PAISE, 200_000})         # our own fee and the second-confirmation line


def amounts(text: str) -> set[int]:
    """Every sum of money in the text, in paise."""
    out = set()
    for m in _AMOUNT_RX.finditer(text):
        g = [x for x in m.groups() if x]
        out.add(int(g[0].replace(",", "")) * 100 + (int(g[1][1:].ljust(2, "0")) if len(g) > 1 else 0))
    return out


def _inr(paise: int) -> str:
    r, p = divmod(paise, 100)
    return f"₹{r}" if p == 0 else f"₹{r}.{p:02d}"


@dataclass
class Money:
    limit_rupees: int | None = None
    budget_paise: int | None = None
    known: set[int] = field(default_factory=set)         # prices from tool results, and amounts already said in this chat
    asked: set[int] = field(default_factory=set)         # amounts the user wrote
    cart: dict = field(default_factory=dict)             # the newest cart or preview from the server
    order_totals: set[int] = field(default_factory=set)
    dishes: dict = field(default_factory=dict)           # id -> (dish, restaurant name) found in this turn
    card_shown: bool = False                             # a preview card with the real numbers follows
    replaced: bool = False
    said: set[str] = field(default_factory=set)

    def add_payload(self, obj, tool: str = "") -> None:
        if tool in ("add_to_cart", "view_cart", "preview_order") and isinstance(obj, dict) and "total_paise" in obj:
            self.cart = obj
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k.endswith("_paise") and isinstance(v, int):
                    self.known.add(v)
                    if k == "total_paise" and tool in ("place_order", "track_order", "cancel_order"):
                        self.order_totals.add(v)
                else:
                    self.add_payload(v, tool if k == "order" else "")
        elif isinstance(obj, list):
            for v in obj:
                self.add_payload(v)

    def _bounds(self) -> set[int]:
        return {b for b in (self.limit_rupees and self.limit_rupees * 100, self.budget_paise) if b}

    def _named(self, sentence: str) -> list[tuple[dict, str]]:
        """Found dishes that this sentence is about."""
        hits = self._all_named(sentence)
        # 'Mysore Masala Dosa' also contains 'Masala Dosa': the most specific name counts
        size = {d["id"]: len(words(re.sub(r"\(.*\)", "", d["name"]))) for d, _ in hits}
        hits = [h for h in hits if size[h[0]["id"]] == max(size.values())]
        ws, said = set(words(sentence)), amounts(sentence)
        for keep in (lambda d, r: d["price_paise"] in said, lambda d, r: set(words(r)) <= ws,
                     lambda d, r: (m := re.search(r"\((\w+)\)$", d["name"])) and m[1].lower() in ws):
            hits = [h for h in hits if keep(*h)] or hits
        return hits

    def wrong(self, sentence: str) -> bool:
        """Does this sentence need arithmetic, or name an amount nobody returned?"""
        text = _NOT_MONEY_RX.sub(" ", sentence)
        sums = amounts(text)
        if sums and "=" in text:                              # a calculation: ours is shown instead
            return True
        about_limit = bool(_LIMIT_WORD_RX.search(text))
        if _COMPARE_RX.search(text) and (sums or about_limit):
            # "I couldn't find a biryani under ₹300", "Shall I look above ₹300?" only repeat the user's number
            echo = sums <= self._bounds() | self.asked | _SAFE and (_NOT_FOUND_RX.search(text) or text.rstrip().endswith("?"))
            if not echo and not (sums and sums <= _SAFE):
                return True
        if _TOTAL_RX.search(text) and sums - _SAFE - self._bounds():
            totals = self.order_totals | ({self.cart["total_paise"]} if self.cart.get("total_paise") else set())
            if not (sums <= self.known | _SAFE and sums & totals):
                return True
        if sums - self.known - self.asked - self._bounds() - _SAFE:
            return True
        prices = {d["price_paise"] for d, _ in self._all_named(sentence)}
        cart = {ln[k] for ln in self.cart.get("lines") or [] for k in ("unit_price_paise", "line_total_paise")}
        cart |= {self.cart.get(k) for k in ("subtotal_paise", "total_paise")}
        return bool(prices) and bool(sums - prices - cart - self.order_totals - self._bounds() - _SAFE)      # the price of another dish

    def _all_named(self, sentence: str) -> list[tuple[dict, str]]:
        ws = set(words(sentence))
        return [(d, r) for d, r in self.dishes.values() if set(words(re.sub(r"\s*\(.*\)$", "", d["name"]))) <= ws]

    def verdict(self, total_paise: int) -> str:
        """', within your ₹300 limit' or ', ₹2 above your ₹300 limit'."""
        bound, name = (self.limit_rupees * 100, "limit") if self.limit_rupees else (self.budget_paise, "budget")
        if not bound:
            return ""
        over = total_paise - bound
        return f", {_inr(over)} above your {_inr(bound)} {name}" if over > 0 else f", within your {_inr(bound)} {name}"

    def dish_line(self, d: dict, restaurant: str) -> str:
        total = d["price_paise"] + DELIVERY_FEE_PAISE
        return f"{d['name']} from {restaurant}: {_inr(d['price_paise'])} + {_inr(DELIVERY_FEE_PAISE)} delivery = {_inr(total)}{self.verdict(total)}."

    def cart_line(self) -> str:
        c = self.cart
        if not c.get("lines"):
            return ""
        return (f"Your cart: {_inr(c['subtotal_paise'])} + {_inr(c['fees_paise'])} delivery = "
                f"{_inr(c['total_paise'])}{self.verdict(c['total_paise'])}.")

    def checked(self, sentence: str) -> str:
        """The sentence itself, or what code says instead ('' = nothing)."""
        if not self.wrong(sentence):
            return sentence
        self.replaced = True
        if self.card_shown:
            return ""
        bullet = re.match(r"\s*(?:[-*•]\s+|\d+[.)]\s+)?", sentence).group()
        tail = re.search(r"\s*$", sentence).group() or " "
        named = self._named(sentence)[:3]
        lines = [self.dish_line(d, r) for d, r in named] or [self.cart_line()]
        lines = [ln for ln in lines if ln and ln not in self.said]
        self.said |= set(lines)
        return bullet + " ".join(lines) + tail if lines else ""


NO_SUM = "I only give totals that the app has calculated. Tell me which dish you want, and I'll show you the exact order with delivery."
