import unittest
from pathlib import Path

from agentviewer.ir import load_json
from agentviewer.runner import run

ROOT = Path(__file__).resolve().parent.parent


class RunnerTests(unittest.TestCase):
    def test_health_demo_passes(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        report = run(project)
        self.assertTrue(report["ok"], report["diagnostics"] + report["checks"])
        self.assertEqual(report["variables"]["Health"], 90)
        self.assertTrue(any("health updated" in item["message"] for item in report["trace"]))

    def test_slope_demo_passes(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        report = run(project)
        self.assertTrue(report["ok"], report["diagnostics"] + report["checks"])
        self.assertEqual(len(report["sceneActions"]), 2)

    def test_invalid_project_does_not_execute(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        project["graphs"][0]["nodes"].append(
            {"id": "n-bad", "type": "does.not.exist", "pos": {"x": 0, "y": 0}, "args": {}}
        )
        report = run(project)
        self.assertFalse(report["ok"])
        self.assertEqual(report["trace"], [])
        self.assertTrue(any(d["code"] == "E_UNKNOWN_NODE" for d in report["diagnostics"]))

    def test_unconnected_input_fails_at_runtime(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        graph = project["graphs"][0]
        graph["edges"] = [e for e in graph["edges"] if e["id"] != "e4"]
        report = run(project)
        self.assertFalse(report["ok"])
        self.assertTrue(any(d["code"] == "E_RUNTIME" for d in report["diagnostics"]))


if __name__ == "__main__":
    unittest.main()
