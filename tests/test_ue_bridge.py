import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path


UE_PYTHON = Path(__file__).resolve().parents[1] / "ue_plugin" / "AgentViewerUE" / "Content" / "Python"
if str(UE_PYTHON) not in sys.path:
    sys.path.insert(0, str(UE_PYTHON))

import av_ue_bridge  # noqa: E402


class FakeEngine:
    def __init__(self):
        self.calls = []

    def health(self):
        return {"ok": True, "application": "ue", "bridgeVersion": av_ue_bridge.BRIDGE_VERSION, "pid": 1, "actions": sorted(av_ue_bridge.ACTIONS)}

    def call(self, action, arguments):
        self.calls.append((action, arguments))
        if action == "state.get":
            return {"application": "ue", "map": "FakeMap", "actors": [], "actorCount": 0}
        if action == "scene.apply":
            return {"requested": 1, "spawned": 1, "warnings": [], "state": {"map": "FakeMap", "actors": []}}
        return {"action": action, "arguments": arguments}


class UEBridgeTests(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.server = av_ue_bridge.BridgeServer(self.engine, port=0, token="secret").start()
        self.port = self.server.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.stop()

    def _request(self, method, path, payload=None, token="secret"):
        headers = {"Accept": "application/json"}
        if token:
            headers["X-AgentViewer-Token"] = token
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_health_capabilities_state_and_invoke(self):
        status, health = self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["application"], "ue")
        _, capabilities = self._request("GET", "/capabilities")
        self.assertIn("scene.apply", capabilities["actions"])
        _, state = self._request("GET", "/state")
        self.assertEqual(state["state"]["map"], "FakeMap")
        _, invoked = self._request("POST", "/invoke", {"action": "scene.apply", "arguments": {"project": {}}})
        self.assertTrue(invoked["ok"])
        self.assertEqual(invoked["result"]["requested"], 1)

    def test_token_required(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            self._request("GET", "/health", token="")
        self.assertEqual(context.exception.code, 401)

    def test_unknown_action(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            self._request("POST", "/invoke", {"action": "unknown.action", "arguments": {}})
        self.assertEqual(context.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
