from backend.app.models import Dish
from backend.app.profiles import normalize_allergen

CATALOGUE_ALLERGENS = frozenset({"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"})


def allergen_labels(values: list[str]) -> set[str]:
    return {label for value in values for label in normalize_allergen(value)}


def meets_diet(dish: Dish, diet: str) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return dish.veg_type in {"veg", "egg"}
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    return diet == "veg" and dish.veg_type == "veg"


def avoids_allergens(dish: Dish, allergens: set[str]) -> bool:
    return allergens <= CATALOGUE_ALLERGENS and allergens.isdisjoint(dish.allergens)
