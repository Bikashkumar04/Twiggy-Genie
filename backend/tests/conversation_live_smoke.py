"""Run focused conversation and ETA probes against a running Genie API with Groq configured."""
import argparse
import json
import sys
from time import sleep

import httpx


def main():
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    failures = []
    with httpx.Client(base_url=args.api, timeout=55, trust_env=False) as client:
        token = client.post("/api/eval/token", json={
            "city": "Bengaluru", "diet": "veg", "budget": 500, "allergens": [],
        }).raise_for_status().json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"

        def chat(message, conversation=None, *, streaming=False):
            data = {"message": message, "conversation_id": conversation}
            endpoint = "/api/genie/chat/stream" if streaming else "/api/genie/chat"
            for attempt in range(2):
                response = client.post(endpoint, json=data)
                if response.status_code == 429 and attempt == 0:
                    sleep(30)
                    continue
                response.raise_for_status()
                if not streaming:
                    return response.json()
                for frame in response.text.split("\n\n"):
                    event, _, payload = frame.partition("\ndata: ")
                    if event == "event: error":
                        raise ValueError(json.loads(payload)["code"])
                    if event == "event: done":
                        assert "event: delta" in response.text or "event: final_text" in response.text
                        return json.loads(payload)
                raise ValueError("The stream did not finish")

        def check(message, predicate, conversation=None, **options):
            try:
                reply = chat(message, conversation, **options)
                if not predicate(reply):
                    raise ValueError(f"Unexpected result with tools {[tool['name'] for tool in reply['tools']]}: {reply['message'][:220]}")
                print(f"PASS {message}", flush=True)
                return reply
            except (AssertionError, httpx.HTTPError, ValueError) as error:
                print(f"FAIL {message} ({error})", flush=True)
                failures.append(message)
                return None

        def catalogue(reply):
            return any(component.get("matches") for component in reply["components"])

        def direct(reply):
            return bool(reply["message"].strip()) and not reply["tools"]

        check("Hello", direct, streaming=True)
        check("What can you do?", direct)
        check("What is MCP?", lambda reply: direct(reply) and reply["intent"] == "OUT_OF_SCOPE")
        for text in ("Suggest some famous sweets", "What should I eat tonight?", "Something spicy and cheap", "Kuch meetha"):
            check(text, catalogue)
        check("Food delivered within 30 minutes", lambda reply: catalogue(reply) and all(
            match["matching_dish"]["eta_minutes"] <= 30
            for component in reply["components"] for match in component.get("matches", [])
        ))
        initial = check("Vegetarian food under ₹300", catalogue)
        if initial:
            thread = initial["conversation_id"]
            dish = initial["components"][0]["matches"][0]
            client.put(f"/api/genie/conversations/{thread}/selection", json={
                "dish_id": dish["matching_dish"]["id"], "restaurant_id": dish["restaurant"]["id"], "quantity": 1,
            }).raise_for_status()
            check("Is the first one spicy?", lambda reply: bool(reply["message"]) and (
                "spic" in reply["message"].casefold() or "heat" in reply["message"].casefold()
            ), thread)
            check("How long will my selected meal take?", lambda reply: bool(reply["message"]) and (
                str(dish["matching_dish"]["eta_minutes"]) in reply["message"]
            ), thread)
            check("Which dish arrives faster?", lambda reply: bool(reply["message"]) and (
                "min" in reply["message"].casefold() or catalogue(reply)
            ), thread)
            check("Add that to my cart", lambda reply: reply["cart"] is not None and any(
                item["dish_id"] == dish["matching_dish"]["id"] for item in reply["cart"]["items"]
            ) and reply["order_id"] is None, thread)
        check("Show my active orders", lambda reply: bool(reply["message"]) and any(
            tool["name"] == "list_orders" for tool in reply["tools"]
        ))
    if failures:
        raise SystemExit(f"{len(failures)} conversation probes failed")


if __name__ == "__main__":
    main()
