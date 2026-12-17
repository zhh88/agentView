import unittest
from pathlib import Path

from agentviewer.ir import load_json
from agentviewer.ue_export import build_manifest, build_scene_script

ROOT = Path(__file__).resolve().parent.parent


class ExportTests(unittest.TestCase):
    def test_scene_script_contains_prims(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        script = build_scene_script(project)
        self.assertIn("import unreal", script)
        self.assertIn("Engine/BasicShapes/Plane", script)
        self.assertIn("Engine/BasicShapes/Sphere", script)
        self.assertIn("EditorActorSubsystem", script)

    def test_manifest_keeps_graphs(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        manifest = build_manifest(project)
        self.assertEqual(manifest["format"], "agentviewer.ue.manifest")
        self.assertEqual(len(manifest["graphs"]), 1)
        self.assertEqual(manifest["projectId"], "demo-slope")


if __name__ == "__main__":
    unittest.main()
