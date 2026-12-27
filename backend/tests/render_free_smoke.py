"""Test the deployment image using Docker and an isolated PostgreSQL 16 container."""

import secrets
import subprocess
from time import sleep
from uuid import UUID, uuid4

import httpx

IMAGE = "twiggy-genie:render-free-local"
RENDER_HOST = "twiggy-test.onrender.com"


def docker(*args, check=True):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if check and result.returncode:
        raise RuntimeError(f"docker {args[0]} failed: {result.stderr}")
    return result.stdout.strip()


def wait_for(description, check):
    for _ in range(100):
        try:
            value = check()
            if value:
                return value
        except (httpx.TransportError, RuntimeError):
            pass
        sleep(0.5)
    raise AssertionError(f"Timed out waiting for {description}")


def response_json(response):
    assert response.is_success, response.text
    return response.json()


def main():
    suffix = uuid4().hex[:12]
    network = f"twiggy-free-test-{suffix}"
    database = f"{network}-pg"
    web = f"{network}-web"
    password = secrets.token_hex(20)

    def sql(statement):
        return docker("exec", database, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "twiggy", "-d", "twiggy", "-c", statement)

    def public_url():
        port = docker("port", web, "10000/tcp").rsplit(":", 1)[1]
        return f"http://127.0.0.1:{port}"

    docker("network", "create", network)
    try:
        docker("run", "-d", "--pull=never", "--name", database, "--network", network, "-e", f"POSTGRES_PASSWORD={password}",
               "-e", "POSTGRES_USER=twiggy", "-e", "POSTGRES_DB=twiggy", "postgres:16")
        wait_for("PostgreSQL", lambda: "accepting connections" in docker(
            "exec", database, "pg_isready", "-h", "127.0.0.1", "-U", "twiggy", "-d", "twiggy",
        ))
        docker(
            "run", "-d", "--pull=never", "--name", web, "--network", network, "-p", "127.0.0.1::10000",
            "-e", "PORT=10000", "-e", "ORDER_SIMULATOR_IN_API=true", "-e", f"RENDER_EXTERNAL_HOSTNAME={RENDER_HOST}",
            "-e", f"AUTH_SECRET={secrets.token_hex(32)}", "-e", f"DATABASE_URL=postgresql://twiggy:{password}@{database}:5432/twiggy",
            IMAGE,
        )
        with httpx.Client(base_url=public_url(), trust_env=False, timeout=5) as client:
            def healthy():
                response = client.get("/health")
                return response.is_success and response.json() == {"status": "ok"}

            wait_for("container health", healthy)
            assert sql("select version_num from alembic_version") == "0011"
            assert sql("select (select count(*) from restaurants), (select count(*) from dishes)") == "120|3000"
            assert 'id="root"' in client.get("/").raise_for_status().text
            print("PASS container serves React on PORT=10000 and seeds 120 restaurants and 3000 dishes")

            profile = {"city": "Bengaluru", "address": "1, MG Road, Ashok Nagar, 560001",
                       "diet": "veg", "allergens": [], "budget": 1500}
            signup = response_json(client.post("/api/auth/signup", json={
                "email": f"render-test-{suffix}@example.com", "password": secrets.token_hex(16), "profile": profile,
            }))
            client.headers["Authorization"] = f"Bearer {signup['token']}"
            headers = {"Host": RENDER_HOST, "Origin": f"https://{RENDER_HOST}", "Accept": "application/json, text/event-stream"}
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            tools = response_json(client.post("/mcp", headers=headers, json=request))
            assert any(tool["name"] == "search_restaurants" for tool in tools["result"]["tools"])
            assert client.post("/mcp", headers=headers | {"Authorization": "Bearer invalid"}, json=request).status_code == 401
            # Read PID 1's environment to verify the entrypoint generates a matching internal MCP URL.
            assert docker("exec", web, "sh", "-c", "tr '\\0' '\\n' </proc/1/environ | grep '^GENIE_MCP_URL='") == (
                "GENIE_MCP_URL=http://127.0.0.1:10000/mcp"
            )
            dish = response_json(client.get("/api/restaurants?limit=1"))[0]["matching_dish"]
            response_json(client.post("/api/cart/items", json={"dish_id": dish["id"], "quantity": 1}))
            preview = response_json(client.post("/api/orders/preview"))
            order = response_json(client.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}))
            assert order["status"] == "PLACED"
            print("PASS authenticated MCP with the Render hostname and HTTPS origin, cart, and confirmed checkout")

            docker("stop", web)
            order_id = UUID(order["order_id"])
            sql(f"""
                update orders set placed_at = now() - interval '1 hour',
                    next_transition_at = now() - interval '1 hour' + interval '8 seconds'
                where id = '{order_id}';
                update order_status_history set occurred_at = (select placed_at from orders where id = '{order_id}')
                where order_id = '{order_id}' and status = 'PLACED';
            """)
            sql("update restaurants set description = 'Preserved across restart' where id = 'R001'")
            docker("start", web)
            client.base_url = httpx.URL(public_url())
            wait_for("container health after restart", healthy)

            def delivered():
                order = response_json(client.get(f"/api/orders/{order_id}"))
                return order if order["status"] == "DELIVERED" else None

            order = wait_for("persisted order catch-up", delivered)
            assert [item["status"] for item in order["history"]] == [
                "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED",
            ]
            assert sql("select description from restaurants where id = 'R001'") == "Preserved across restart"
            assert sql("select (select count(*) from restaurants), (select count(*) from dishes)") == "120|3000"
            print("PASS restart keeps catalogue rows and order history and recovers overdue order transitions")
    except Exception:
        print(docker("logs", "--tail", "25", web, check=False))
        raise
    finally:
        docker("rm", "-f", web, database, check=False)
        docker("network", "rm", network, check=False)


if __name__ == "__main__":
    main()
