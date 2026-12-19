import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentviewer import persistent_ue


class PersistentUETests(unittest.TestCase):
    def test_offline_returns_none(self):
        with mock.patch.object(persistent_ue.app_hub, "list_apps", return_value=[]):
            self.assertIsNone(persistent_ue.run_scenario_persistent({"meta": {"id": "p"}}, mode="play"))

    def test_runs_through_app_driver_and_reads_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = {"meta": {"id": "p1", "name": "test"}, "scene": {"prims": []}, "tests": []}
            captured = {}

            def fake_invoke(app_id, action, arguments, timeout=60.0):
                captured.update({"app_id": app_id, "action": action, "arguments": arguments})
                report_path = Path(arguments["reportPath"])
                report_path.write_text(
                    json.dumps(
                        {
                            "ok": True,
                            "backend": "ue",
                            "mode": "play",
                            "diagnostics": [],
                            "trace": [],
                            "variables": {},
                            "sceneActions": [],
                            "checks": [],
                            "artifacts": {"frames": []},
                        }
                    ),
                    encoding="utf-8",
                )
                return {"started": True}

            apps = [{"id": "ue", "enabled": True, "online": True, "capabilities": ["render.start"]}]
            with mock.patch.object(persistent_ue.app_hub, "list_apps", return_value=apps), mock.patch.object(
                persistent_ue.app_hub, "invoke", side_effect=fake_invoke
            ), mock.patch.object(persistent_ue, "base_dir", return_value=root):
                report = persistent_ue.run_scenario_persistent(
                    project, mode="play", duration=1.0, video=False, timeout=20.0
                )
            self.assertIsNotNone(report)
            self.assertTrue(report["persistent"])
            self.assertEqual(captured["action"], "render.start")
            self.assertEqual(captured["app_id"], "ue")
            run_dir = Path(captured["arguments"]["runDir"])
            self.assertTrue((run_dir / "request.json").is_file())
            self.assertTrue(captured["arguments"]["requestPath"].endswith("request.json"))
            self.assertEqual(report["artifacts"]["runDir"], str(run_dir))
            request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
            self.assertTrue(request["keepEditorOpen"])
            self.assertEqual(request["duration"], 1.0)


if __name__ == "__main__":
    unittest.main()
