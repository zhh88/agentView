import unittest
from unittest import mock

from agentviewer.generator import _normalize_llm, generate_project
from agentviewer.registry import Registry
from agentviewer.validate import validate


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self._no_llm = mock.patch("agentviewer.generator.detect_llm", return_value=None)
        self._no_llm.start()
        self.addCleanup(self._no_llm.stop)

    def test_chinese_slope_description(self):
        description = "一个球下落到斜面，然后在斜面上滚动，最后滚到地面。"
        project, info = generate_project(description)
        self.assertEqual(info["generator"], "rules")
        errors = [d for d in validate(project, Registry.load()) if d["severity"] == "error"]
        self.assertEqual(errors, [])
        names = {p["name"] for p in project["scene"]["prims"]}
        self.assertEqual(names, {"Ground", "Slope", "Ball"})
        ball = [p for p in project["scene"]["prims"] if p["name"] == "Ball"][0]
        self.assertEqual(ball["physics"]["body"], "dynamic")
        kinds = {step["kind"] for step in project["tests"][0]["steps"]}
        self.assertIn("assert_motion", kinds)
        self.assertIn("assert_artifact", kinds)
        self.assertEqual(project["meta"]["description"], description)
        self.assertTrue(project["meta"]["name"])
        flow = project["flow"]
        self.assertEqual(flow["format"], "agentviewer.flow")
        self.assertEqual([stage["id"] for stage in flow["stages"]], ["drop", "roll", "land", "verify"])
        roll = flow["stages"][1]
        angle = [p for p in roll["parameters"] if p["label"] == "倾斜角"][0]
        self.assertEqual(angle["value"], -20.0)
        self.assertEqual(angle["ref"]["scope"], "scene")
        self.assertEqual(angle["ref"]["field"], "rotation")

    def test_angle_and_chinese_text(self):
        project, _ = generate_project("30度斜坡，一个球从斜坡滚到地面，红色小球。")
        slope = [p for p in project["scene"]["prims"] if p["name"] == "Slope"][0]
        self.assertEqual(slope["transform"]["rotation"], [0, 0, -30])
        nodes = project["graphs"][0]["nodes"]
        objects = [n for n in nodes if n["type"] == "scene.object"]
        actions = [n for n in nodes if n["type"] == "action.verb"]
        self.assertEqual(len(objects), 3)
        self.assertEqual(len(actions), 4)
        self.assertEqual({n["args"]["prim"] for n in objects}, {"Ground", "Slope", "Ball"})
        self.assertTrue(any("斜坡" in n["args"].get("description", "") or "滚" in n["args"].get("description", "") for n in actions))
        self.assertEqual(actions[0]["args"]["verb"], "rigidbody.drop")
        self.assertTrue(any(n["type"] == "scene.camera" for n in nodes))
        self.assertTrue(any(n["type"] == "assert.motion" for n in nodes))
        self.assertTrue(any(n["type"] == "assert.artifact" for n in nodes))
        self.assertEqual(project["camera"]["mode"], "follow")

    def test_empty_description_rejected(self):
        from agentviewer.generator import GenerationError

        with self.assertRaises(GenerationError):
            generate_project("   ")

    def test_builtin_templates(self):
        project, info = generate_project("", template="domino")
        self.assertEqual(info["generator"], "template:domino")
        names = {p["name"] for p in project["scene"]["prims"]}
        self.assertIn("Ball", names)
        self.assertTrue(any(name.startswith("Domino") for name in names))
        errors = [d for d in validate(project, Registry.load()) if d["severity"] == "error"]
        self.assertEqual(errors, [])
        stack, stack_info = generate_project("", template="stack")
        self.assertEqual(stack_info["generator"], "template:stack")
        self.assertIn("Box3", {p["name"] for p in stack["scene"]["prims"]})

    def test_sanitize_llm_drop_geometry(self):
        raw = {
            "meta": {},
            "scene": {
                "prims": [
                    {
                        "id": "ground",
                        "name": "地面",
                        "kind": "mesh",
                        "source": "engine:/Engine/BasicShapes/Plane",
                        "transform": {"location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [100, 100, 1]},
                    },
                    {
                        "id": "slope",
                        "name": "斜面",
                        "kind": "mesh",
                        "source": "engine:/Engine/BasicShapes/Plane",
                        "transform": {"location": [0, 0, 50], "rotation": [0, 0, -30], "scale": [100, 100, 1]},
                    },
                    {
                        "id": "ball",
                        "name": "红球",
                        "kind": "mesh",
                        "source": "engine:/Engine/BasicShapes/Sphere",
                        "transform": {"location": [0, 0, 150], "rotation": [0, 0, 0], "scale": [10, 10, 10]},
                        "physics": {"body": "dynamic", "mass": 1},
                        "material": {"preset": "red"},
                    },
                ]
            },
            "graphs": [
                {
                    "id": "g1",
                    "nodes": [
                        {"id": "n1", "type": "event.begin_play", "pos": {"x": 0, "y": 0}, "args": {}},
                        {"id": "n2", "type": "scene.spawn_prim", "pos": {"x": 200, "y": 0}, "args": {"prim": "红球"}},
                    ],
                    "edges": [{"id": "e1", "from": {"node": "n1", "pin": "exec"}, "to": {"node": "n2", "pin": "exec"}}],
                }
            ],
            "tests": [
                {
                    "id": "t1",
                    "name": "t",
                    "steps": [
                        {"kind": "assert_motion", "name": "红球", "min": 20},
                        {"kind": "assert_artifact", "name": "screenshot"},
                    ],
                }
            ],
            "camera": {"mode": "follow", "target": "红球", "fov": 60},
        }
        project = _normalize_llm(raw, "一个红球从空中自由下落，落到斜面，然后在斜面上滚动一段距离，最后到地面停止")
        prims = {p["name"]: p for p in project["scene"]["prims"]}
        slope = prims["斜面"]
        ball = prims["红球"]
        self.assertEqual(slope["transform"]["scale"][0], 12.0)
        self.assertAlmostEqual(ball["transform"]["scale"][0], 1.0)
        half_length = slope["transform"]["scale"][1] * 50.0
        low_z = slope["transform"]["location"][2] - half_length * 0.5
        self.assertGreaterEqual(low_z, 79.9)
        self.assertGreater(ball["transform"]["location"][2], slope["transform"]["location"][2] + 100)
        self.assertEqual(project["camera"]["target"], "红球")

    def test_normalize_llm_shapes(self):
        raw = {
            "scene": {
                "prims": [
                    {"id": "ground", "name": "地面", "kind": "mesh", "source": "engine:/Engine/BasicShapes/Plane"},
                    {
                        "id": "slope",
                        "name": "斜面",
                        "kind": "mesh",
                        "source": "engine:/Engine/BasicShapes/Plane",
                        "transform": {"location": [0, 0, 200], "rotation": [0, 0, -20], "scale": [10, 10, 1]},
                    },
                    {
                        "id": "ball",
                        "name": "球",
                        "kind": "mesh",
                        "source": "engine:/Engine/BasicShapes/Sphere",
                        "physics": {"body": "dynamic"},
                    },
                ]
            },
            "graphs": {
                "default": {
                    "nodes": [
                        {"id": "n1", "kind": "event.begin_play"},
                        {"id": "n2", "kind": "scene.spawn_prim", "args": {"prim": "ball"}},
                        {"id": "n3", "kind": "flow.print", "args": {"value": "你好"}},
                    ],
                    "edges": [
                        {"from": {"node": "n1", "pin": "output"}, "to": {"node": "n2", "pin": "input"}},
                        {"from": {"node": "n2", "pin": "output"}, "to": {"node": "n3", "pin": "input"}},
                    ],
                }
            },
            "tests": [{"steps": [{"kind": "assert_motion", "name": "ball", "min": 0.1}, {"kind": "assert_artifact", "name": "screenshot"}]}],
        }
        project = _normalize_llm(raw, "球从斜面滚到地面")
        errors = [d for d in validate(project, Registry.load()) if d["severity"] == "error"]
        self.assertEqual(errors, [])
        self.assertEqual(project["graphs"][0]["nodes"][1]["args"]["prim"], "球")
        objects = [n for n in project["graphs"][0]["nodes"] if n["type"] == "scene.object"]
        self.assertIn("球", [n["args"]["prim"] for n in objects])
        actions = [n for n in project["graphs"][0]["nodes"] if n["type"] == "action.verb"]
        self.assertEqual(len(actions), 4)
        motion = [s for s in project["tests"][0]["steps"] if s["kind"] == "assert_motion"][0]
        self.assertEqual(motion["name"], "球")
        self.assertGreaterEqual(motion["min"], 20.0)


if __name__ == "__main__":
    unittest.main()
