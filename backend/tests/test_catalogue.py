from unittest import TestCase

from backend.app.commerce.catalogue import MenuFilters, matching_dishes
from backend.app.commerce.eta import delivery_destination, travel_minutes
from backend.app.models import Dish, Restaurant, UserProfile


class CatalogueTests(TestCase):
    def setUp(self) -> None:
        self.restaurant = Restaurant(name="Twiggy Kitchen", cuisine="North Indian")
        self.profile = UserProfile(diet="veg", allergens=["peanut"], budget_paise=30_000)

    def dish(self, dish_id: str, **overrides) -> Dish:
        fields = {
            "id": dish_id,
            "name": "Paneer bowl",
            "veg_type": "veg",
            "jain_friendly": False,
            "allergens": [],
            "price_paise": 25_000,
            "prep_minutes": 15,
            "spice_level": 3,
            "rating": 4.5,
        }
        return Dish(**(fields | overrides))

    def test_all_constraints_apply_to_each_dish(self) -> None:
        dishes = [
            self.dish("safe"),
            self.dish("egg", veg_type="egg"),
            self.dish("peanut", allergens=["peanut"]),
            self.dish("expensive", price_paise=30_001),
            self.dish("slow", prep_minutes=16),
            self.dish("mild", spice_level=2),
            self.dish("different", name="Rice bowl"),
        ]
        filters = MenuFilters(
            query="Paneer", diet="eggetarian", max_price=500, max_eta_minutes=25, min_spice=3
        )
        matches = matching_dishes(self.restaurant, dishes, 10, self.profile, filters)
        self.assertEqual([dish.id for dish in matches], ["safe"])
        self.assertEqual(matches[0].eta_minutes, 25)

    def test_unknown_allergen_produces_no_matches(self) -> None:
        self.profile.allergens = ["sesame"]
        dishes = [self.dish("unclassified")]
        self.assertEqual(
            matching_dishes(self.restaurant, dishes, 10, self.profile, MenuFilters()), []
        )

    def test_jain_flag_requires_a_vegetarian_dish(self) -> None:
        self.profile.diet = "jain"
        dishes = [
            self.dish("veg-jain", jain_friendly=True),
            self.dish("veg"),
            self.dish("egg-jain", veg_type="egg", jain_friendly=True),
        ]
        matches = matching_dishes(self.restaurant, dishes, 10, self.profile, MenuFilters())
        self.assertEqual([dish.id for dish in matches], ["veg-jain"])

    def test_eta_uses_address_coordinates_or_city_median(self) -> None:
        restaurants = [Restaurant(latitude=0, longitude=longitude) for longitude in (-0.1, 0, 0.1)]
        destination = delivery_destination(self.profile, restaurants)
        self.assertEqual(destination, (0, 0))
        self.assertEqual(travel_minutes(restaurants[1], (0, 0)), 5)
        self.assertEqual(travel_minutes(restaurants[1], (0, 0.1)), 32)

        self.profile.latitude = 0
        self.profile.longitude = 0.2
        self.assertEqual(delivery_destination(self.profile, restaurants), (0, 0.2))
