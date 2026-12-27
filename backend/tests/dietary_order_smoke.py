"""Exercise dietary ordering over FastAPI, PostgreSQL, and MCP with controlled Groq responses."""

import json
import os
import socket
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.commerce.checkout import HIGH_VALUE_THRESHOLD_PAISE
from backend.app.commerce.eligibility import CATALOGUE_ALLERGENS
from backend.app.genie.routing import Intent, ScopeDecision
from backend.app.main import app
from backend.tests.order_recovery_smoke import api_server


def decision(intent, **dietary):
    return ScopeDecision(intent=intent, scope="in_scope", dietary=dietary or None)


def target(diet, *, recipient="self", evidence="", query=""):
    return {"recipient": recipient, "diet": diet, "evidence": evidence, "query": query}


def main():
    sys.stdout.reconfigure(errors="backslashreplace")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    discovery = Intent.FOOD_DISCOVERY
    decisions = {
        "Recommended for me": decision(discovery),
        "Non veg": decision(Intent.USER_PREFERENCES, targets=[target("nonveg")]),
        "Order chicken for my guest": decision(
            discovery, targets=[target("nonveg", recipient="guest", evidence="my guest", query="chicken")],
        ),
        "Show me more": decision(Intent.CONTEXTUAL_FOLLOW_UP, action="browse"),
        "Something cheaper": decision(Intent.CONTEXTUAL_FOLLOW_UP, action="browse", sort="price"),
        "Which arrives faster?": decision(Intent.DELIVERY_INFORMATION, action="browse", sort="quick"),
        "Non-veg under ₹300": decision(discovery, targets=[target("nonveg")]),
        "Preview order": decision(Intent.ORDER_MANAGEMENT),
        "Make it two": decision(Intent.CART_MANAGEMENT),
        "Add the first one": decision(Intent.CART_MANAGEMENT),
        "Switch back to vegetarian": decision(Intent.USER_PREFERENCES, action="personal"),
        "Veg for me and chicken for my friend under ₹800": decision(
            discovery, targets=[target("veg"), target("nonveg", recipient="guest", evidence="my friend", query="chicken")],
        ),
        "Chicken for my guest": decision(discovery, targets=[target("nonveg", recipient="guest", evidence="my guest", query="chicken")]),
    }

    def provider(*, messages, **kwargs):
        message = json.loads(messages[-1]["content"])["current_message"]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=decisions[message].model_dump_json()))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
        )

    mock = MagicMock()
    mock.__aenter__.return_value = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(side_effect=provider))),
    )
    environment = {"GENIE_MCP_URL": f"http://127.0.0.1:{port}/mcp", "ORDER_SIMULATOR_IN_API": "false"}
    language_service = nullcontext() if "--live" in sys.argv else patch("backend.app.genie.routing.AsyncGroq", return_value=mock)
    with (
        api_server(port, simulator=False), patch.dict(os.environ, environment),
        language_service, TestClient(app) as client,
    ):
        def ok(response):
            assert response.is_success, response.text
            return response.json()

        def signup(allergens=None, budget=1500):
            result = ok(client.post("/api/auth/signup", json={
                "email": f"dietary-test-{uuid4()}@example.com", "password": str(uuid4()),
                "profile": {"city": "Bengaluru", "address": "1, MG Road, Ashok Nagar, 560001",
                            "diet": "veg", "allergens": allergens or [], "budget": budget},
            }))
            client.headers["Authorization"] = f"Bearer {result['token']}"

        def turn(message, thread=None, **extra):
            return ok(client.post("/api/genie/chat", json={"message": message, "conversation_id": thread, **extra}))

        def cards(reply):
            return [part for part in reply["components"] if "matches" in part]

        def matches(reply):
            return [item for part in cards(reply) for item in part["matches"]]

        def verify_diet(reply, diet):
            assert matches(reply) and all(item["matching_dish"]["veg_type"] == diet for item in matches(reply)), reply["message"]

        def edit(group, thread, dish, operation="add", quantity=1):
            return client.post("/api/genie/cart/items", json={
                "conversation_id": thread, "order_scope_id": group["order_scope_id"], "recipient": group["recipient"],
                "edit": {"dish_id": dish["id"], "operation": operation, **({"quantity": quantity} if operation != "remove" else {})},
            })

        signup()
        original = turn("Recommended for me")
        verify_diet(original, "veg")
        thread = original["conversation_id"]
        conflict = turn("Non veg", thread)
        assert not conflict["tools"] and len(conflict["components"][0]["diet_choices"]) == 4
        assert conflict["components"][0]["custom_label"] == "Custom response"

        temporary = turn("Switch to non-veg for this order", thread, diet_choice="this_order")
        verify_diet(temporary, "nonveg")
        assert temporary["dietary_order"]["recipient"] == "self"
        unsafe = matches(temporary)[0]["matching_dish"]
        response = client.post("/api/cart/items", json={"dish_id": unsafe["id"], "quantity": 1})
        assert response.is_client_error and response.json()["detail"]["code"] == "diet_conflict", response.text
        print("PASS saved vegetarian default, dietary clarification, confirmed temporary diet and unconfirmed cart rejection")

        guest = turn("Order chicken for my guest")
        verify_diet(guest, "nonveg")
        thread = guest["conversation_id"]
        assert guest["dietary_order"]["recipient"] == "guest"
        page = turn("Show me more", thread)
        assert page["dietary_order"] == guest["dietary_order"] and any(tool["ok"] for tool in page["tools"])
        if matches(page):
            verify_diet(page, "nonveg")
            assert {item["restaurant"]["id"] for item in matches(page)}.isdisjoint(item["restaurant"]["id"] for item in matches(guest))
        detail = ok(client.get(f"/api/genie/conversations/{thread}"))
        assert detail["dietary_order"] == guest["dietary_order"]
        for message, key in [("Something cheaper", "price_paise"), ("Which arrives faster?", "eta_minutes")]:
            ordered = turn(message, thread)
            verify_diet(ordered, "nonveg")
            values = [item["matching_dish"][key] for item in matches(ordered)]
            assert values == sorted(values)

        limited = turn("Non-veg under ₹300", thread)
        verify_diet(limited, "nonveg")
        assert all(item["matching_dish"]["price_paise"] + cards(limited)[0]["delivery_fee_paise"] <= 30000 for item in matches(limited))
        group = cards(limited)[0]
        match = min(matches(limited), key=lambda row: row["matching_dish"]["price_paise"])
        dish = match["matching_dish"]
        rest = match["restaurant"]["id"]
        menu = ok(client.get(f"/api/genie/restaurants/{rest}/menu", params={
            "conversation_id": thread, "order_scope_id": group["order_scope_id"], "recipient": "guest",
        }))
        assert menu["dishes"] and all(item["veg_type"] == "nonveg" for item in menu["dishes"])
        cart = ok(edit(group, thread, dish))
        assert cart["dietary_order"]["recipient"] == "guest" and cart["total_paise"] <= 30000
        direct = client.post("/api/orders/preview")
        assert direct.is_client_error and direct.json()["detail"]["code"] == "separate_dietary_order", direct.text
        preview = turn("Preview order", thread)
        assert preview["preview"] and preview["order_id"] is None
        assert ok(client.get("/api/orders"))["orders"] == []
        placed = turn("Confirm order", thread, confirmation_id=preview["preview"]["confirmation_id"], approval_stage="preview")
        assert placed["order_id"] and placed["dietary_order"] is None, placed["message"]
        print("PASS explicit guest, pagination, refresh, ₹300 budget, scoped menu/cart and confirmed checkout")

        guest = turn("Order chicken for my guest")
        guest_thread = guest["conversation_id"]
        added = turn("Add the first one", guest_thread)
        assert added["cart"]["items"][0]["dish_id"] == matches(guest)[0]["matching_dish"]["id"]
        doubled = turn("Make it two", guest_thread)
        assert doubled["cart"]["items"][0]["quantity"] == 2
        ok(edit(cards(guest)[0], guest_thread, matches(guest)[0]["matching_dish"], operation="remove"))
        personal = turn("Switch back to vegetarian", guest_thread)
        verify_diet(personal, "veg")
        assert personal["dietary_order"] is None
        verify_diet(turn("Recommended for me"), "veg")
        assert ok(client.get("/api/profile"))["diet"] == "veg"
        print("PASS contextual add and quantity change, switch back, new chat isolation and saved profile unchanged")

        mixed = turn("Veg for me and chicken for my friend under ₹800")
        mixed_thread = mixed["conversation_id"]
        personal_group, guest_group = cards(mixed)
        assert [personal_group["recipient"], guest_group["recipient"]] == ["self", "guest"]
        for part, diet in [(personal_group, "veg"), (guest_group, "nonveg")]:
            assert all(item["matching_dish"]["veg_type"] == diet and
                       item["matching_dish"]["price_paise"] + part["delivery_fee_paise"] <= 40000 for item in part["matches"])
        veg = personal_group["matches"][0]["matching_dish"]
        meat = guest_group["matches"][0]["matching_dish"]
        assert edit(personal_group, mixed_thread, meat).json()["detail"]["code"] == "diet_conflict"
        assert ok(edit(personal_group, mixed_thread, veg))["dietary_order"]["recipient"] == "self"
        assert edit(guest_group, mixed_thread, meat).json()["detail"]["code"] == "separate_dietary_order"
        preview = turn("Preview order", mixed_thread)
        placed = turn("Confirm order", mixed_thread, confirmation_id=preview["preview"]["confirmation_id"], approval_stage="preview")
        assert placed["order_id"] and placed["dietary_order"]["recipient"] == "guest"
        assert ok(edit(guest_group, mixed_thread, meat))["dietary_order"]["recipient"] == "guest"
        print("PASS separate recipient and diet validation, combined budget allocation and sequential checkout")

        allergenic = next(
            (item["matching_dish"], allergen)
            for item in matches(guest)
            for allergen in item["matching_dish"]["allergens"] if allergen in CATALOGUE_ALLERGENS
        )
        unsafe, allergen = allergenic
        signup([allergen])
        guarded = turn("Chicken for my guest")
        assert guarded["dietary_order"]["recipient"] == "guest"
        assert all(allergen not in item["matching_dish"]["allergens"] for item in matches(guarded))
        scope = guarded["dietary_order"]["scope_id"]
        response = edit({"order_scope_id": scope, "recipient": "guest"}, guarded["conversation_id"], unsafe)
        assert response.is_client_error and response.json()["detail"]["code"] == "allergen_conflict", response.text
        print("PASS saved allergens filter guest search and reject unsafe cart additions")

        signup(budget=4000)
        guest = turn("Chicken for my guest")
        thread = guest["conversation_id"]
        dish = matches(guest)[0]["matching_dish"]
        quantity = HIGH_VALUE_THRESHOLD_PAISE // dish["price_paise"] + 1
        assert ok(edit(cards(guest)[0], thread, dish, quantity=quantity))["total_paise"] > HIGH_VALUE_THRESHOLD_PAISE
        preview = turn("Preview order", thread)
        confirmation_id = preview["preview"]["confirmation_id"]
        challenged = turn("Confirm order", thread, confirmation_id=confirmation_id, approval_stage="preview")
        assert challenged["order_id"] is None and challenged["approval_stage"] == "high_value"
        placed = turn("Confirm high-value order", thread, confirmation_id=confirmation_id, approval_stage="high_value")
        assert placed["order_id"] and placed["dietary_order"] is None
        print("PASS high-value guest checkout requires a second explicit confirmation")


if __name__ == "__main__":
    main()
