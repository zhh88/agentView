import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

from agentviewer.backends.ue_adapter import UEConfig, run_scenario
from agentviewer.pngutil import encode_png

ROOT = Path(__file__).resolve().parent.parent


def _fake_config(tmp: Path) -> UEConfig:
    editor = tmp / "UnrealEditor-Cmd.exe"
    project = tmp / "Fake.uproject"
    bridge = tmp / "bridge.py"
    for path in (editor, project, bridge):
        path.write_text("stub", encoding="utf-8")
    return UEConfig(engine_root=tmp, project=project, editor_cmd=editor, bridge=bridge, timeout=5)


class UEAdapterTests(unittest.TestCase):
    def test_capture_toggles_rendering_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _fake_config(Path(tmp))
            seen = {}

            def launcher(args, env, cwd, timeout):
                seen["args"] = args
                Path(env["AGENTVIEWER_REPORT"]).write_text('{"ok": true}', encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            project = {"meta": {"id": "cap"}, "scene": {"prims": []}, "graphs": [], "tests": []}
            run_scenario(project, capture=True, config=config, launcher=launcher)
            self.assertIn("-windowed", seen["args"])
            self.assertNotIn("-nullrhi", seen["args"])

            run_scenario(project, capture=False, config=config, launcher=launcher)
            self.assertIn("-nullrhi", seen["args"])
            self.assertNotIn("-windowed", seen["args"])

    def test_play_mode_uses_execcmds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _fake_config(Path(tmp))
            seen = {}

            def launcher(args, env, cwd, timeout):
                seen["args"] = args
                Path(env["AGENTVIEWER_REPORT"]).write_text('{"ok": true}', encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            project = {"meta": {"id": "play"}, "scene": {"prims": []}, "graphs": [], "tests": []}
            run_scenario(project, mode="play", config=config, launcher=launcher)
            joined = " ".join(seen["args"])
            self.assertIn("-ExecCmds=py", joined)
            self.assertNotIn("-ExecutePythonScript", joined)
            self.assertNotIn("-nullrhi", seen["args"])
            self.assertIn("-windowed", seen["args"])

    def test_visual_baseline_is_created_then_matched(self) -> None:
        project_id = "tmp-visual-" + uuid.uuid4().hex[:8]
        baseline_dir = ROOT / "projects" / "baselines" / project_id
        self.addCleanup(lambda: __import__("shutil").rmtree(baseline_dir, ignore_errors=True))
        with tempfile.TemporaryDirectory() as tmp:
            config = _fake_config(Path(tmp))
            project = {
                "meta": {"id": project_id},
                "scene": {"prims": []},
                "graphs": [],
                "tests": [
                    {
                        "id": "t",
                        "steps": [
                            {"kind": "assert_visual", "name": "screenshot", "baseline": "v", "tolerance": 0.01}
                        ],
                    }
                ],
            }

            def launcher(args, env, cwd, timeout):
                run_dir = Path(env["AGENTVIEWER_RUN_DIR"])
                shot = run_dir / "shot.png"
                shot.write_bytes(encode_png(4, 4, bytes((9, 9, 9, 255)) * 16))
                Path(env["AGENTVIEWER_REPORT"]).write_text(
                    json.dumps({"ok": True, "checks": [], "artifacts": {"screenshot": str(shot)}}),
                    encoding="utf-8",
                )
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            first = run_scenario(project, config=config, launcher=launcher)
            visual = [c for c in first["checks"] if c["kind"] == "assert_visual"]
            self.assertEqual(len(visual), 1)
            self.assertTrue(visual[0]["skipped"])
            self.assertTrue(first["ok"])

            second = run_scenario(project, config=config, launcher=launcher)
            visual = [c for c in second["checks"] if c["kind"] == "assert_visual"]
            self.assertEqual(len(visual), 1)
            self.assertFalse(visual[0]["skipped"])
            self.assertTrue(visual[0]["passed"])

    def test_success_reads_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = _fake_config(tmp_path)

            def launcher(args, env, cwd, timeout):
                request = json.loads(Path(env["AGENTVIEWER_REQUEST"]).read_text(encoding="utf-8"))
                report = {
                    "ok": True,
                    "backend": "ue",
                    "seed": request["seed"],
                    "trace": [{"message": "BeginPlay"}],
                    "variables": {},
                    "sceneActions": [],
                    "checks": [],
                    "diagnostics": [],
                }
                Path(env["AGENTVIEWER_REPORT"]).write_text(json.dumps(report), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            project = {"meta": {"id": "fake"}, "scene": {"prims": []}, "graphs": [], "tests": []}
            report = run_scenario(project, config=config, launcher=launcher)
            self.assertTrue(report["ok"])
            self.assertEqual(report["backend"], "ue")
            self.assertTrue(report["artifacts"]["log"].endswith("ue.log"))

    def test_timeout_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _fake_config(Path(tmp))

            def launcher(args, env, cwd, timeout):
                raise subprocess.TimeoutExpired(cmd=args, timeout=timeout)

            report = run_scenario({"meta": {"id": "t"}}, config=config, launcher=launcher)
            self.assertFalse(report["ok"])
            self.assertEqual(report["diagnostics"][0]["code"], "E_UE_TIMEOUT")

    def test_missing_report_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _fake_config(Path(tmp))

            def launcher(args, env, cwd, timeout):
                return SimpleNamespace(returncode=3, stdout="boom", stderr="engine crash")

            report = run_scenario({"meta": {"id": "t"}}, config=config, launcher=launcher)
            self.assertFalse(report["ok"])
            self.assertEqual(report["diagnostics"][0]["code"], "E_UE_NO_REPORT")
            self.assertIn("engine crash", report["diagnostics"][0]["message"])

    def test_unavailable_config(self) -> None:
        config = UEConfig(
            engine_root=Path("Z:/missing"),
            project=Path("Z:/missing.uproject"),
            editor_cmd=Path("Z:/missing.exe"),
            bridge=Path("Z:/missing_bridge.py"),
        )
        report = run_scenario({"meta": {"id": "t"}}, config=config, launcher=lambda *a: None)
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], "E_UE_CONFIG")

    def test_ddc_path_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _fake_config(Path(tmp))
            long_root = "C:/" + "x" * 140
            with mock.patch("agentviewer.backends.ue_adapter.tempfile.gettempdir", return_value=long_root):
                report = run_scenario({"meta": {"id": "t"}}, config=config, launcher=lambda *a: None)
            self.assertFalse(report["ok"])
            self.assertEqual(report["diagnostics"][0]["code"], "E_UE_DDC")

    def test_bridge_parses(self) -> None:
        bridge = ROOT / "agentviewer" / "backends" / "ue" / "bridge.py"
        compile(bridge.read_text(encoding="utf-8"), str(bridge), "exec")


if __name__ == "__main__":
    unittest.main()
