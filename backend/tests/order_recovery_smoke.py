"""Verify restart recovery and historical prices on an existing local PostgreSQL catalogue."""

import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.commerce.orders import ACCEPTANCE_DELAY, OrderStatus
from backend.app.config import Settings
from backend.app.db import create_database_engine
from backend.app.models import Order, OrderItem, OrderStatusEvent


@contextmanager
def api_server(port: int, *, simulator: bool):
    address = f"http://127.0.0.1:{port}"
    environment = os.environ | {
        "GENIE_MCP_URL": f"{address}/mcp", "ORDER_SIMULATOR_IN_API": str(simulator).lower(),
    }
    with subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        env=environment, stdout=subprocess.DEVNULL,
    ) as process:
        try:
            with httpx.Client(base_url=address, timeout=10, trust_env=False) as client:
                stop = monotonic() + 40
                while monotonic() < stop and process.poll() is None:
                    try:
                        if client.get("/health").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    sleep(0.2)
                else:
                    raise RuntimeError("The fixture API did not become healthy")
                yield client
        finally:
            process.terminate()
            process.wait(timeout=10)


def main() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    profile = {"city": "Bengaluru", "address": "1, MG Road, Ashok Nagar, 560001", "diet": "veg", "allergens": [], "budget": 1500}
    identity = {"email": f"recovery-test-{uuid4()}@example.com", "password": str(uuid4())}
    with api_server(port, simulator=False) as client:
        token = client.post("/api/auth/signup", json=identity | {"profile": profile}).raise_for_status().json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        dish = client.get("/api/restaurants?limit=1").raise_for_status().json()[0]["matching_dish"]
        client.post("/api/cart/items", json={"dish_id": dish["id"], "quantity": 1}).raise_for_status()
        preview = client.post("/api/orders/preview").raise_for_status().json()
        placed = client.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}).raise_for_status().json()
        assert placed["status"] == "PLACED"
    order_id = UUID(placed["order_id"])
    engine = create_database_engine(Settings())
    try:
        # Backdate only this test order to simulate downtime and seed an earlier price for the snapshot test.
        with Session(engine) as session, session.begin():
            order = session.get(Order, order_id, with_for_update=True)
            assert order is not None and order.status == OrderStatus.PLACED
            order.placed_at = datetime.now(timezone.utc) - timedelta(minutes=2)
            order.next_transition_at = order.placed_at + ACCEPTANCE_DELAY
            event = session.get(OrderStatusEvent, (order_id, OrderStatus.PLACED))
            event.occurred_at = order.placed_at
            item = session.scalar(select(OrderItem).where(OrderItem.order_id == order_id))
            item.unit_price_paise -= 100
            old_price = item.unit_price_paise
            order.subtotal_paise -= 100
            order.total_paise -= 100
    finally:
        engine.dispose()

    with api_server(port, simulator=True) as client:
        token = client.post("/api/auth/login", json=identity).raise_for_status().json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        stop = monotonic() + 10
        while monotonic() < stop:
            detail = client.get(f"/api/orders/{order_id}").raise_for_status().json()
            if detail["status"] == "DELIVERED":
                break
            sleep(0.25)
        else:
            raise AssertionError("Persisted order did not advance after restarting the API")
        assert [event["status"] for event in detail["history"]] == [
            "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED",
        ]
        assert detail["items"][0]["unit_price_paise"] == old_price
        client.put("/api/profile", json=profile | {"budget": 0}).raise_for_status()
        blocked = client.post(f"/api/orders/{order_id}/reorder", json={}).raise_for_status().json()
        assert blocked["lines"][0]["outcome"] == "skipped" and not blocked["cart"]["items"]
        client.put("/api/profile", json=profile).raise_for_status()
        changed = client.post("/api/genie/chat", json={"message": "Reorder my last meal"}).raise_for_status().json()
        line = changed["components"][0]["reorder_lines"][0]
        assert line["outcome"] == "added" and line["previous_price_paise"] == old_price
        assert line["current_price_paise"] == dish["price_paise"]
        assert changed["preview"] is None and changed["order_id"] is None
        assert len(client.get("/api/orders").raise_for_status().json()["orders"]) == 1
    print("PASS backend restart recovery, persisted unique transitions, budget revalidation, and historical versus current reorder prices")


if __name__ == "__main__":
    main()
