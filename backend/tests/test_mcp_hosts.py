from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.auth import issue_token
from backend.app.main import app


class MCPHostTests(TestCase):
    def test_configured_hosts_keep_genies_loopback_connection(self) -> None:
        settings = {
            "AUTH_SECRET": "a-test-only-secret-for-mcp-host-checks",
            "POSTGRES_DB": "twiggy",
            "POSTGRES_USER": "twiggy",
            "POSTGRES_PASSWORD": "test-only",
            "MCP_ALLOWED_HOSTS": "twiggy.example.com",
            "RENDER_EXTERNAL_HOSTNAME": "twiggy.onrender.com",
            "MCP_ALLOWED_ORIGINS": "",
        }
        with patch.dict("os.environ", settings), patch(
            "backend.app.mcp.transport.profile_exists", return_value=True
        ), TestClient(app, base_url="http://127.0.0.1:8000") as client:
            token = issue_token(uuid4(), client.app.state.auth_settings)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            }
            initialize = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            }
            for host in (
                "127.0.0.1:10000", "localhost:10000", "[::1]:10000", "twiggy.example.com", "twiggy.onrender.com"
            ):
                with self.subTest(host=host):
                    response = client.post("/mcp", json=initialize, headers=headers | {"Host": host})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("serverInfo", response.json()["result"])

            self.assertEqual(client.post("/mcp", json=initialize, headers=headers | {
                "Host": "twiggy.onrender.com", "Origin": "https://twiggy.onrender.com",
            }).status_code, 200)
            self.assertEqual(client.post(
                "/mcp", json=initialize, headers=headers | {"Host": "unknown.example.com"}
            ).status_code, 421)
            self.assertEqual(client.post(
                "/mcp", json=initialize, headers=headers | {"Origin": "https://unknown.example.com"}
            ).status_code, 403)
