import unittest
from pathlib import Path

from agentviewer.backends.mock import MockRuntime
from agentviewer.checks import run_checks
from agentviewer.execution import GraphExecutor
from agentviewer.ir import load_json
from agentviewer.runner import run

ROOT = Path(__file__).resolve().parent.parent


class ExecutionParityTests(unittest.TestCase):
    """The mock runner and the raw executor must produce the same semantics."""

    def _executor_result(self, project: dict) -> tuple[dict, list, list]:
        runtime = MockRuntime(project)
        trace: list = []
        variables: dict = {}
        for graph in project["graphs"]:
            executor = GraphExecutor(project, graph, runtime)
            executor.run()
            trace.extend(executor.trace)
            variables.update(executor.variables)
        return variables, trace, runtime.scene_actions

    def test_trace_variables_and_actions_match(self) -> None:
        for name in ("demo-health", "demo-slope"):
            project = load_json(ROOT / "ir" / "examples" / f"{name}.json")
            report = run(project)
            variables, trace, actions = self._executor_result(project)
            self.assertEqual(report["variables"], variables, name)
            self.assertEqual(report["sceneActions"], actions, name)
            self.assertEqual([item["message"] for item in report["trace"]], [item["message"] for item in trace], name)

    def test_checks_cover_every_step(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-health.json")
        report = run(project)
        steps = sum(len(test.get("steps", [])) for test in project["tests"])
        self.assertEqual(len(report["checks"]), steps)
        self.assertTrue(all(check["passed"] for check in report["checks"]))
        self.assertEqual(len(run_checks(project["tests"], report["variables"], report["trace"], report["sceneActions"])), steps)


if __name__ == "__main__":
    unittest.main()
