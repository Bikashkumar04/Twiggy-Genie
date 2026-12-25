from unittest import TestCase

from backend.app.genie.discovery import apply_user_constraints, single_order_choice


class GenieDiscoveryTests(TestCase):
    def test_search_includes_delivery_in_budget_and_keeps_requested_spice_and_eta(self) -> None:
        arguments = {"max_price": 300, "min_spice": 0, "max_eta_minutes": 45}
        apply_user_constraints("search_restaurants", arguments, "order something spicy under ₹300 in 30 minutes")
        self.assertEqual(arguments, {"max_price": 270, "min_spice": 3, "max_eta_minutes": 30})

    def test_preserves_tighter_filters(self) -> None:
        arguments = {"max_price": 100, "min_spice": 4, "max_eta_minutes": 20}
        apply_user_constraints("get_menu", arguments, "spicy food under 300 within 30 mins")
        self.assertEqual(arguments, {"max_price": 100, "min_spice": 4, "max_eta_minutes": 20})

    def test_preserves_order_total_separately_from_dish_price(self) -> None:
        arguments = {"operation": "add", "dish_id": "D2707"}
        apply_user_constraints("add_to_cart", arguments, "find something under 300")
        self.assertEqual(arguments["max_total"], 300)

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
