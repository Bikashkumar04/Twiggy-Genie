import re

from backend.app.commerce.cart import DELIVERY_FEE_PAISE

BUDGET = re.compile(
    r"\b(?:under|below|up to|at most|budget(?: of)?)\s*(?:₹|rs\.?\s*)?\s*"
    r"(\d[\d,]{0,8})(?![\d,]|\.\d|\s*(?:minutes?|mins?|hours?|hrs?)\b)",
    re.I,
)
DEADLINE = re.compile(r"\b(?:in|within|under)\s+(\d{1,3})\s*(?:minutes?|mins?)\b", re.I)
SPICY = re.compile(r"\bspicy\b", re.I)
SOFTENED_SPICE = re.compile(r"\b(?:not(?: too)?|less|mildly|slightly|a little) spicy\b", re.I)
FLEXIBLE_ORDER = re.compile(r"^(?:please\s+)?(?:order(?: me)?|get me)\s+something\b", re.I)
ORDER_OPT_OUT = re.compile(r"\b(?:don't|do not|without ordering|just browsing)\b", re.I)
UNVERIFIED_CART_CLAIM = re.compile(
    r"\b(?:cart preview|added .{1,100} to your cart|adding .{1,100} to your cart)\b", re.I
)


def limit_argument(arguments: dict, key: str, ceiling: int) -> None:
    value = arguments.get(key)
    arguments[key] = min(value, ceiling) if type(value) is int else ceiling


def apply_user_constraints(name: str, arguments: dict, message: str) -> None:
    budget = BUDGET.search(message)
    max_total = int(budget[1].replace(",", "")) if budget else None
    if max_total is not None and max_total > 21_474_836:
        max_total = None

    if name == "add_to_cart" and max_total is not None and arguments.get("operation") != "remove":
        limit_argument(arguments, "max_total", max_total)
    if name not in ("search_restaurants", "get_menu"):
        return

    if max_total is not None:
        max_price = max(0, max_total - DELIVERY_FEE_PAISE // 100)
        limit_argument(arguments, "max_price", max_price)
    deadline = DEADLINE.search(message)
    if deadline:
        limit_argument(arguments, "max_eta_minutes", int(deadline[1]))
    if SPICY.search(message) and not SOFTENED_SPICE.search(message):
        min_spice = arguments.get("min_spice", 0)
        arguments["min_spice"] = max(min_spice, 3) if type(min_spice) is int else 3


def catalogue_dish_ids(name: str, payload: dict) -> set[str]:
    if name == "search_restaurants":
        return {match["matching_dish"]["id"] for match in payload["restaurants"]}
    if name == "get_menu":
        return {dish["id"] for dish in payload["dishes"]}
    return set()


def single_order_choice(message: str, matches: list[str]) -> str | None:
    if len(matches) == 1 and FLEXIBLE_ORDER.search(message) and not ORDER_OPT_OUT.search(message.replace("’", "'")):
        return matches[0]
    return None
