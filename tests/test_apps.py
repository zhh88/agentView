import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentviewer import apps


class FakeBridge(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send({"ok": True, "application": "fake", "engine": "1.0"})
        elif self.path == "/capabilities":
            self._send({"ok": True, "actions": ["scene.apply", "state.get"]})
        elif self.path == "/state":
            self._send({"ok": True, "state": {"application": "fake", "actors": [], "map": "DemoMap"}})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path != "/invoke":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self._send({"ok": True, "result": {"action": payload.get("action"), "arguments": payload.get("arguments")}})


class AppsTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBridge)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.temp = tempfile.TemporaryDirectory()
        config_path = Path(self.temp.name) / "apps.json"
        config_path.write_text(
            json.dumps(
                {
                    "apps": [
                        {
                            "id": "fake",
                            "label": "Fake App",
                            "kind": "test",
                            "url": f"http://127.0.0.1:{self.port}",
                            "enabled": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        self._old_config = os.environ.get("AGENTVIEWER_APPS_CONFIG")
        os.environ["AGENTVIEWER_APPS_CONFIG"] = str(config_path)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        if self._old_config is None:
            os.environ.pop("AGENTVIEWER_APPS_CONFIG", None)
        else:
            os.environ["AGENTVIEWER_APPS_CONFIG"] = self._old_config
        self.temp.cleanup()

    def test_list_state_and_invoke(self):
        listed = apps.list_apps()
        self.assertEqual(len(listed), 1)
        entry = listed[0]
        self.assertEqual(entry["id"], "fake")
        self.assertTrue(entry["online"])
        self.assertIn("scene.apply", entry["capabilities"])
        state = apps.get_state("fake")
        self.assertEqual(state["map"], "DemoMap")
        result = apps.invoke("fake", "scene.apply", {"project": {"meta": {"id": "p"}}})
        self.assertEqual(result["action"], "scene.apply")
        self.assertEqual(result["arguments"]["project"]["meta"]["id"], "p")
        with self.assertRaises(apps.AppError):
            apps.invoke("unknown", "state.get")

    def test_offline_bridge_marks_offline(self):
        config_path = Path(self.temp.name) / "offline.json"
        config_path.write_text(
            json.dumps(
                {
                    "apps": [
                        {
                            "id": "offline",
                            "label": "Offline",
                            "url": "http://127.0.0.1:9",
                            "enabled": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        os.environ["AGENTVIEWER_APPS_CONFIG"] = str(config_path)
        listed = apps.list_apps(timeout=0.2)
        self.assertEqual(listed[0]["status"], "offline")
        self.assertFalse(listed[0]["online"])


if __name__ == "__main__":
    unittest.main()
