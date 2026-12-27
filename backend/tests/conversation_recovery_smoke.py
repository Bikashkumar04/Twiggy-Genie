"""Check persisted chats and owner isolation against a local PostgreSQL catalogue."""
import socket
from uuid import uuid4

from backend.tests.order_recovery_smoke import api_server


def main():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    profile = {"city": "Bengaluru", "address": "12 MG Road, Ashok Nagar, 560001", "diet": "veg", "allergens": [], "budget": 500}
    credentials = {"email": f"chat-test-{uuid4()}@example.com", "password": str(uuid4())}
    with api_server(port, simulator=False) as client:
        token = client.post("/api/auth/signup", json=credentials | {"profile": profile}).raise_for_status().json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        reply = client.post("/api/genie/chat", json={"message": "Vegetarian food under ₹300"}).raise_for_status().json()
        thread = reply["conversation_id"]
        path = f"/api/genie/conversations/{thread}"
        candidate = reply["components"][0]["matches"][0]
        dish, restaurant = candidate["matching_dish"], candidate["restaurant"]
        client.put(path + "/selection", json={"dish_id": dish["id"], "restaurant_id": restaurant["id"], "quantity": 1}).raise_for_status()
        items = {"edit": {"operation": "add", "dish_id": dish["id"], "quantity": 1}, "conversation_id": thread}
        client.post("/api/genie/cart/items", json=items).raise_for_status()
        for _ in range(9):
            client.post("/api/genie/chat", json={"message": "Show more", "conversation_id": thread}).raise_for_status()
        second = client.post("/api/genie/chat", json={"message": "Show me restaurants"}).raise_for_status().json()["conversation_id"]
        assert second != thread
        client.patch(path, json={"title": "Dinner shortlist"}).raise_for_status()
    with api_server(port, simulator=False) as client:
        token = client.post("/api/auth/login", json=credentials).raise_for_status().json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        restored = client.get(path).raise_for_status().json()
        assert restored["title"] == "Dinner shortlist"
        assert len(restored["messages"]) == 20 and restored["messages"][0]["content"] == "Vegetarian food under ₹300"
        assert restored["messages"][1]["data"]["components"][0]["matches"][0]["matching_dish"]["id"] == dish["id"]
        assert restored["selection"]["dish_id"] == dish["id"]
        assert [item["id"] for item in client.get("/api/genie/conversations", params={"q": "vegetarian"}).raise_for_status().json()["conversations"]] == [thread]
        other = client.post("/api/eval/token", json={"city": "Bengaluru", "diet": "veg", "allergens": [], "budget": 500}).raise_for_status().json()["token"]
        headers = {"Authorization": f"Bearer {other}"}
        for method, data in (("GET", None), ("PATCH", {"title": "Other user"}), ("DELETE", None)):
            assert client.request(method, path, headers=headers, json=data).status_code == 404
        assert not client.get("/api/genie/conversations", headers=headers).raise_for_status().json()["conversations"]
        assert client.get("/api/cart").raise_for_status().json()["items"][0]["quantity"] == 1
        assert client.delete(path).status_code == 204 and client.get(path).status_code == 404
        assert client.get(f"/api/genie/conversations/{second}").status_code == 200
        assert client.get("/api/cart").raise_for_status().json()["items"][0]["quantity"] == 1
    print("PASS PostgreSQL restart, full transcript beyond eight turns, structured cards, selection, search, rename, delete, isolation and cart preservation")


if __name__ == "__main__":
    main()
