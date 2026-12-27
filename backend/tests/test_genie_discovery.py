from unittest import TestCase

from backend.app.genie.discovery import apply_user_constraints, named_serving_choice, single_order_choice


class GenieDiscoveryTests(TestCase):
    def test_search_includes_delivery_in_budget_and_keeps_requested_spice_and_eta(self) -> None:
        arguments = {"max_price": 300, "min_spice": 0, "max_eta_minutes": 45}
        apply_user_constraints("search_restaurants", arguments, "order something spicy under ₹300 in 30 minutes")
        self.assertEqual(arguments, {"max_price": 270, "min_spice": 3, "max_eta_minutes": 30, "use_saved_budget": False})

    def test_user_controls_spice_and_price(self) -> None:
        arguments = {"max_price": 100, "min_spice": 4, "max_eta_minutes": 20}
        apply_user_constraints("get_menu", arguments, "spicy food under 300 within 30 mins")
        self.assertEqual(arguments, {"max_price": 270, "min_spice": 3, "max_eta_minutes": 20, "use_saved_budget": False})

    def test_per_dish_and_per_person_budgets(self) -> None:
        arguments = {}
        apply_user_constraints("get_menu", arguments, "Dishes under ₹200 each")
        self.assertEqual(arguments, {"max_price": 200, "use_saved_budget": False})
        arguments = {}
        apply_user_constraints("get_menu", arguments, "A meal for two under ₹200 per person")
        self.assertEqual(arguments, {"max_price": 185, "servings": 2, "use_saved_budget": False})

    def test_preserves_order_total_separately_from_dish_price(self) -> None:
        arguments = {"operation": "add", "dish_id": "D2707"}
        apply_user_constraints("add_to_cart", arguments, "find something under 300")
        self.assertEqual(arguments["max_total"], 300)

    def test_named_serving_requests_require_an_exact_verified_dish(self) -> None:
        matches = [{"matching_dish": {"id": "D1", "name": "Chicken Biryani"}}]
        self.assertEqual(named_serving_choice("Chicken biryani for two", matches), "D1")
        self.assertIsNone(named_serving_choice("Show chicken biryani for two", matches))
        self.assertIsNone(named_serving_choice("Egg biryani for two", matches))

    def test_milder_request_does_not_force_spicy_food(self) -> None:
        arguments = {}
        apply_user_constraints("get_menu", arguments, "something less spicy")
        self.assertNotIn("min_spice", arguments)

    def test_an_eta_in_minutes_does_not_become_a_price_limit(self) -> None:
        arguments = {}
        apply_user_constraints("search_restaurants", arguments, "find lunch under 30 minutes")
        self.assertEqual(arguments, {"max_eta_minutes": 30})

    def test_only_one_verified_match_can_recover_an_explicit_order_request(self) -> None:
        self.assertEqual(single_order_choice("order something spicy", ["D2707"]), "D2707")
        self.assertIsNone(single_order_choice("order something spicy", ["D2707", "D2708"]))
        self.assertIsNone(single_order_choice("find something spicy", ["D2707"]))
        self.assertIsNone(single_order_choice("order something spicy, but don't add it yet", ["D2707"]))
