import json
import unittest
from pathlib import Path

from agentviewer.ir import load_json
from agentviewer.usd_export import build_usda, export_usd, validate_usda

ROOT = Path(__file__).resolve().parent.parent


class UsdExportTests(unittest.TestCase):
    def test_slope_scene_emits_geometry(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        usda = build_usda(project)
        self.assertEqual(validate_usda(usda), [])
        self.assertIn('def Mesh "Ground"', usda)
        self.assertIn('def Mesh "Ball"', usda)
        self.assertIn("PhysicsRigidBodyAPI", usda)
        self.assertIn('point3f[] points', usda)
        self.assertIn("xformOpOrder", usda)

    def test_pointcloud_is_referenced_not_inlined(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        project["scene"]["prims"].append(
            {
                "id": "p-scan",
                "name": "ScanA",
                "kind": "pointcloud",
                "source": "asset://scans/scanA.e57",
                "transform": {"location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "meta": {"crs": "EPSG:32650", "pointCount": 1200000, "lod": ["scanA_lod0.laz"]},
            }
        )
        usda = build_usda(project)
        self.assertEqual(validate_usda(usda), [])
        self.assertIn('def Points "ScanA"', usda)
        self.assertIn("agentviewer:source", usda)
        self.assertIn("EPSG:32650", usda)
        self.assertIn("agentviewer:pointCount = 1200000", usda)

    def test_export_writes_files(self) -> None:
        project = load_json(ROOT / "ir" / "examples" / "demo-slope.json")
        with self.subTest("temp export"):
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                paths = export_usd(project, tmp)
                usda = Path(paths["usda"]).read_text(encoding="utf-8")
                manifest = json.loads(Path(paths["manifest"]).read_text(encoding="utf-8"))
                self.assertTrue(usda.startswith("#usda 1.0"))
                self.assertEqual(manifest["format"], "agentviewer.usd.manifest")
                self.assertEqual(manifest["prims"], 2)


if __name__ == "__main__":
    unittest.main()
