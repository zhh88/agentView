"""Optional integration test against a real Unreal Engine installation.

Disabled by default: it launches UnrealEditor-Cmd and takes minutes.

    $env:AGENTVIEWER_UE_SMOKE="1"; python -m unittest tests.test_ue_smoke -v
"""

import os
import unittest
from pathlib import Path

from agentviewer.backends.ue_adapter import UEConfig, run_scenario
from agentviewer.ir import load_json

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.environ.get("AGENTVIEWER_UE_SMOKE") == "1", "set AGENTVIEWER_UE_SMOKE=1 to run the engine test")
class UESmokeTests(unittest.TestCase):
    def test_slope_runs_in_engine(self) -> None:
        config = UEConfig.from_env()
        self.assertIsNotNone(config, "no engine configured")
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        report = run_scenario(project, timeout=float(os.environ.get("AGENTVIEWER_UE_TIMEOUT") or 300), config=config)
        self.assertTrue(report["ok"], report.get("diagnostics"))
        self.assertEqual(report["backend"], "ue")
        self.assertTrue(report["engine"]["version"].startswith("5."))
        self.assertEqual(len(report["checks"]), 3)
        self.assertTrue(all(check["passed"] for check in report["checks"]))
        self.assertEqual(len(report["sceneActions"]), 2)


if __name__ == "__main__":
    unittest.main()
