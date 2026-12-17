import json
import unittest
from pathlib import Path

from agentviewer.ir import load_json
from agentviewer.registry import Registry
from agentviewer.validate import validate

ROOT = Path(__file__).resolve().parent.parent


class ValidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = Registry.load()

    def test_examples_are_valid(self) -> None:
        for example in sorted((ROOT / "ir" / "examples").glob("*.json")):
            project = load_json(example)
            errors = [d for d in validate(project, self.registry) if d["severity"] == "error"]
            self.assertEqual(errors, [], f"{example.name}: {errors}")

    def test_unknown_node_is_rejected(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        project["graphs"][0]["nodes"].append(
            {"id": "n-bad", "type": "does.not.exist", "pos": {"x": 0, "y": 0}, "args": {}}
        )
        codes = {d["code"] for d in validate(project, self.registry)}
        self.assertIn("E_UNKNOWN_NODE", codes)

    def test_exec_cycle_is_rejected(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        graph = project["graphs"][0]
        graph["edges"].append(
            {"id": "e-cycle", "from": {"node": "n-print", "pin": "exec"}, "to": {"node": "n-set", "pin": "exec"}}
        )
        codes = {d["code"] for d in validate(project, self.registry)}
        self.assertIn("E_EXEC_CYCLE", codes)

    def test_type_mismatch_is_rejected(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        graph = project["graphs"][0]
        graph["nodes"].append(
            {"id": "n-str", "type": "literal.string", "pos": {"x": 0, "y": 0}, "args": {"value": "x"}}
        )
        graph["edges"].append(
            {"id": "e-bad", "from": {"node": "n-str", "pin": "value"}, "to": {"node": "n-sub", "pin": "b"}}
        )
        codes = {d["code"] for d in validate(project, self.registry)}
        self.assertIn("E_TYPE_MISMATCH", codes)

    def test_missing_required_property(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        project["graphs"][0]["nodes"].append(
            {"id": "n-spawn", "type": "scene.spawn_prim", "pos": {"x": 0, "y": 0}, "args": {}}
        )
        codes = {d["code"] for d in validate(project, self.registry)}
        self.assertIn("E_MISSING_PROP", codes)


if __name__ == "__main__":
    unittest.main()
