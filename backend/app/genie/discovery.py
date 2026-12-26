import re

from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.profiles import normalize_allergen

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
DIET = re.compile(r"\b(jain|eggetarian|non[- ]?vegetarian|nonveg|vegetarian|veg)\b", re.I)
DIETS = {"jain": "jain", "veg": "veg", "vegetarian": "veg", "eggetarian": "eggetarian"}
ALLERGY = re.compile(
    r"\b(?:allergic to|without|no)\s+(?!thanks\b|problem\b)"
    r"([a-z]+(?:[ -]nuts?)?(?:\s*(?:,|\band\b)\s*"
    r"(?!(?:i|we|it|this|that|a|the|under|within|vegetarian|jain|show|make|please)\b)[a-z]+(?:[ -]nuts?)?)*)",
    re.I,
)
ALLERGEN_FREE = re.compile(r"\b([a-z]+(?:[- ]nuts?)?)[- ]free\b", re.I)
MORE = re.compile(r"(?:please )?(?:show me |suggest |find )?(?:more(?: (?:options|restaurants|dishes))?|other (?:options|restaurants|dishes))[.!?]?", re.I)
SERVING_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
SERVINGS = re.compile(r"\bfor\s+(one|two|three|four|five|six|[1-9][0-9]?)\b(?:\s+(?:people|persons?|servings?))?(?!\s+(?:min(?:ute)?s?|hours?|rupees)\b)", re.I)
VAGUE = re.compile(r"(?:(?:i want|find me|suggest) )?something(?: (?:nice|good|to eat))?[.!?]?", re.I)
BROWSE = re.compile(
    r"(?:please )?(?:show(?: me)?|find(?: me)?|recommend|suggest|list)\b|"
    r"\b(?:restaurants?|dishes|foods?|meals?|lunch|dinner|desserts?)\b", re.I
)
NAMED_RECOMMENDATION = re.compile(r"(?:please )?order from (.{1,100}),\s*whatever they recommend[.!]?", re.I)
GENERIC_WORDS = re.compile(
    r"\b(?:please|show|find|recommend|suggest|list|me|some|something|restaurants?|dishes|foods?|"
    r"options|available|delivered|delivery|that|arrives?|my|near|in|within|with|under|for|the|a|and|"
    r"lunch|dinner|desserts?|best|top|most|authentic|rupees|₹)\b", re.I
)
DIET_RANK = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def limit_argument(arguments: dict, key: str, ceiling: int) -> None:
    value = arguments.get(key)
    arguments[key] = min(value, ceiling) if type(value) is int else ceiling


def requested_constraints(message: str) -> dict:
    constraints = {}
    budget = BUDGET.search(message)
    max_total = int(budget[1].replace(",", "")) if budget else None
    if max_total is not None and max_total <= 21_474_836:
        constraints["max_total"] = max_total
    deadline = DEADLINE.search(message)
    if deadline:
        constraints["max_eta_minutes"] = int(deadline[1])
    servings = SERVINGS.search(message)
    if servings:
        value = servings[1].casefold()
        constraints["servings"] = SERVING_WORDS[value] if value in SERVING_WORDS else int(value)
    diets = [DIETS.get(match[0].lower(), "nonveg") for match in DIET.finditer(message)]
    if diets:
        constraints["diet"] = max(diets, key=DIET_RANK.get)
    if SOFTENED_SPICE.search(message):
        constraints["min_spice"] = 0
    elif SPICY.search(message):
        constraints["min_spice"] = 3
    if re.search(r"\bdesserts?\b", message, re.I):
        constraints["cuisine"] = "Desserts"
    allergens = [value for match in ALLERGY.finditer(message) for value in re.split(r",|\band\b", match[1], flags=re.I)]
    allergens.extend(match[1] for match in ALLERGEN_FREE.finditer(message))
    if allergens:
        constraints["exclude_allergens"] = sorted({label for word in allergens for label in normalize_allergen(word)})
    return constraints


def merge_constraints(previous: dict, current: dict) -> dict:
    combined = previous | current
    if previous.get("diet") and current.get("diet"):
        combined["diet"] = max((previous["diet"], current["diet"]), key=DIET_RANK.get)
    if previous.get("exclude_allergens") or current.get("exclude_allergens"):
        combined["exclude_allergens"] = sorted(set(previous.get("exclude_allergens", [])) | set(current.get("exclude_allergens", [])))
    return combined


def is_simple_discovery(message: str) -> bool:
    if not BROWSE.search(message) or re.search(r"\b(order|add|buy|swap|replace|remove|checkout)\b", message, re.I):
        return False
    remainder = message
    for pattern in (BUDGET, DEADLINE, SERVINGS, ALLERGY, ALLERGEN_FREE, DIET, SPICY, GENERIC_WORDS):
        remainder = pattern.sub(" ", remainder)
    return not re.search(r"\w", remainder)


def apply_user_constraints(name: str, arguments: dict, message: str, *, previous: dict | None = None) -> None:
    current = requested_constraints(message)
    constraints = merge_constraints(previous or {}, current)
    max_total = constraints.get("max_total")

    if name not in ("search_restaurants", "get_menu", "add_to_cart") or arguments.get("operation") == "remove":
        return
    # The model may add search terms, but only an authenticated user turn can add food restrictions.
    for key in ("diet", "exclude_allergens"):
        arguments.pop(key, None)
        if key in constraints:
            arguments[key] = constraints[key]
    if "max_eta_minutes" in constraints:
        limit_argument(arguments, "max_eta_minutes", constraints["max_eta_minutes"])
    else:
        arguments.pop("max_eta_minutes", None)

    if name == "add_to_cart" and max_total is not None and arguments.get("operation") != "remove":
        limit_argument(arguments, "max_total", max_total)
    if name == "add_to_cart" and constraints.get("min_spice"):
        limit = constraints["min_spice"]
        arguments["min_spice"] = limit
    if name == "add_to_cart" and arguments.get("operation", "add") == "add" and "servings" in constraints:
        if "servings" in current or arguments.get("quantity") is None:
            arguments["quantity"] = constraints["servings"]
    if name not in ("search_restaurants", "get_menu"):
        return
    if name == "search_restaurants" and "cuisine" in constraints:
        arguments["cuisine"] = constraints["cuisine"]

    servings = constraints.get("servings", 1)
    arguments.pop("servings", None)
    if servings > 1:
        arguments["servings"] = servings
    if max_total is not None:
        max_price = max(0, max_total - DELIVERY_FEE_PAISE // 100) // servings
        limit_argument(arguments, "max_price", max_price)
    else:
        arguments.pop("max_price", None)
    if constraints.get("min_spice"):
        min_spice = arguments.get("min_spice", 0)
        arguments["min_spice"] = max(min_spice, constraints["min_spice"]) if type(min_spice) is int else constraints["min_spice"]
    else:
        arguments.pop("min_spice", None)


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
