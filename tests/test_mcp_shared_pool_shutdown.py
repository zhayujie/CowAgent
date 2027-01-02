"""McpClientRegistry.shutdown_all() and liveness checks must cover _shared_pool.

Previously:
- shutdown_all() only cleared _clients, leaving pooled clients in _shared_pool.
  When two agents used different mcp.json configs with the same server name,
  the overwritten client in _shared_pool was never shut down (leaking its
  subprocess or connection).
- _shared_client_alive() only checked proc.poll() when _proc was not None.
  Because shutdown() clears _proc to None and sets _initialized = False,
  get_shared_client() / get_or_boot_shared() could hand back a closed client
  whose next request failed with "Client not initialized".
"""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.mcp.mcp_client import McpClient, McpClientRegistry


class _TrackingClient(McpClient):
    def __init__(self, config):
        super().__init__(config)
        self._initialized = True
        self.shutdown_calls = 0

    def shutdown(self):
        self.shutdown_calls += 1
        super().shutdown()


class McpSharedPoolShutdownTest(unittest.TestCase):
    def setUp(self):
        self._orig_instance = McpClientRegistry._instance
        McpClientRegistry._instance = None
        self.registry = McpClientRegistry()

    def tearDown(self):
        McpClientRegistry._instance = self._orig_instance

    def test_shutdown_all_clears_shared_pool_and_reboots_remote_client(self):
        cfg = {"name": "remote", "type": "streamable-http", "url": "https://mcp.example/mcp"}
        key = self.registry.shared_key("/ws/mcp.json", "remote", cfg)
        first = _TrackingClient(cfg)

        self.registry.put_shared_client(key, first)
        with self.registry._registry_lock:
            self.registry._clients["remote"] = first

        self.registry.shutdown_all()

        self.assertEqual(first.shutdown_calls, 1)
        self.assertEqual(self.registry._shared_pool, {})
        self.assertIsNone(self.registry.get_shared_client(key))

        fresh = _TrackingClient(cfg)
        client, reused = self.registry.get_or_boot_shared(key, lambda: fresh)
        self.assertIs(client, fresh)
        self.assertFalse(reused)

    def test_shutdown_all_closes_all_pooled_clients_on_server_name_collision(self):
        cfg_a = {"name": "filesystem", "type": "stdio", "command": "mcp-fs", "args": ["/ws-a"]}
        cfg_b = {"name": "filesystem", "type": "stdio", "command": "mcp-fs", "args": ["/ws-b"]}
        key_a = self.registry.shared_key("/ws-a/mcp.json", "filesystem", cfg_a)
        key_b = self.registry.shared_key("/ws-b/mcp.json", "filesystem", cfg_b)

        client_a = _TrackingClient(cfg_a)
        client_b = _TrackingClient(cfg_b)

        self.registry.put_shared_client(key_a, client_a)
        self.registry.put_shared_client(key_b, client_b)
        # _clients is keyed only by server name, so agent B overwrites agent A.
        with self.registry._registry_lock:
            self.registry._clients["filesystem"] = client_a
            self.registry._clients["filesystem"] = client_b

        self.registry.shutdown_all()

        self.assertEqual(client_a.shutdown_calls, 1)
        self.assertEqual(client_b.shutdown_calls, 1)
        self.assertEqual(self.registry._shared_pool, {})
        self.assertEqual(self.registry.all_clients(), {})

    def test_get_shared_client_evicts_closed_client(self):
        for cfg in (
            {"name": "remote", "type": "streamable-http", "url": "https://mcp.example/mcp"},
            {"name": "local", "type": "stdio", "command": "mcp-local"},
        ):
            key = self.registry.shared_key("/ws/mcp.json", cfg["name"], cfg)
            client = _TrackingClient(cfg)
            self.registry.put_shared_client(key, client)

            client.shutdown()

            self.assertIsNone(self.registry.get_shared_client(key))
            self.assertNotIn(key, self.registry._shared_pool)

    def test_get_shared_client_evicts_client_after_failed_handshake(self):
        cfg = {"name": "remote", "type": "streamable-http", "url": "https://mcp.example/mcp"}
        key = self.registry.shared_key("/ws/mcp.json", "remote", cfg)
        client = _TrackingClient(cfg)
        self.registry.put_shared_client(key, client)

        with patch.object(client, "_send_request", side_effect=RuntimeError("session expired")):
            self.assertFalse(client._handshake(log_failure=False))

        self.assertIsNone(self.registry.get_shared_client(key))
        self.assertNotIn(key, self.registry._shared_pool)


if __name__ == "__main__":
    unittest.main()
