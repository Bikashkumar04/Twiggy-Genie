from backend.app.models import Dish

CATALOGUE_ALLERGENS = frozenset({"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"})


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
