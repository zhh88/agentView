import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from io import BytesIO

from agentviewer import works


class WorksTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        root = Path(self._temp.name)
        self.projects_dir = root / "projects"
        self.works_dir = root / "works"
        self.run_dir = self.projects_dir / "export" / "proj-1" / "runs" / "run-1"
        (self.run_dir / "frames").mkdir(parents=True)
        project = {
            "format": "agentviewer.project",
            "version": 1,
            "meta": {"id": "proj-1", "name": "原始项目", "description": "项目描述"},
            "flow": {"stages": [{"title": "小球下落"}, {"title": "撞击方块"}]},
        }
        (self.run_dir / "request.json").write_text(
            json.dumps(
                {
                    "project": project,
                    "mode": "mrq",
                    "quality": "high",
                    "fps": 30,
                    "aspect": "16:9",
                    "duration": 3.0,
                    "watermark": "demo",
                    "audio": "tone",
                    "webm": True,
                }
            ),
            encoding="utf-8",
        )
        for name in ("playback.mp4", "playback.webm", "playback.gif"):
            (self.run_dir / name).write_bytes(b"-" + name.encode())
        for index in range(3):
            (self.run_dir / "frames" / f"frame_{index:03d}.png").write_bytes(b"png" + bytes([index]))
        report = {
            "ok": True,
            "mode": "mrq",
            "fps": 30,
            "aspect": "16:9",
            "videoSeconds": 3.0,
            "recordSeconds": 3.0,
            "engine": {"name": "Unreal Engine", "version": "5.4"},
            "motions": {"Ball": 12.5},
            "checks": [{"kind": "assert_motion", "passed": True, "detail": "ok"}],
            "artifacts": {
                "video": str(self.run_dir / "playback.mp4"),
                "webm": str(self.run_dir / "playback.webm"),
                "gif": str(self.run_dir / "playback.gif"),
                "frames": [str(self.run_dir / "frames" / f"frame_{i:03d}.png") for i in range(3)],
                "frameCount": 3,
            },
        }
        (self.run_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
        self.project = project

    def tearDown(self):
        self._temp.cleanup()

    def test_publish_list_share_zip_delete(self):
        manifest = works.publish_work(
            self.project,
            self.run_dir,
            title="测试作品",
            description="中文描述",
            template="stack",
            works_dir=self.works_dir,
            projects_dir=self.projects_dir,
        )
        work_id = manifest["id"]
        self.assertEqual(manifest["title"], "测试作品")
        self.assertEqual(manifest["render"]["mode"], "mrq")
        self.assertEqual(manifest["render"]["quality"], "high")
        self.assertEqual(manifest["render"]["watermark"], "demo")
        self.assertEqual(manifest["stages"], ["小球下落", "撞击方块"])
        work_path = self.works_dir / work_id
        for name in ("manifest.json", "project.json", "report.json", "playback.mp4", "playback.webm", "playback.gif", "poster.png"):
            self.assertTrue((work_path / name).is_file(), name)
        listed = works.list_works(self.works_dir)
        self.assertEqual([item["id"] for item in listed], [work_id])
        self.assertEqual(works.get_work(work_id, self.works_dir)["title"], "测试作品")
        self.assertIsNotNone(works.work_file(work_id, "playback.mp4", self.works_dir))
        self.assertIsNone(works.work_file(work_id, "../manifest.json", self.works_dir))
        page = works.render_share_html(manifest, media_base="/api/work-artifact?work=x&file=", zip_url="/api/work/share?id=x")
        self.assertIn("测试作品", page)
        self.assertIn("中文描述", page)
        self.assertIn("playback.mp4", page)
        self.assertIn("小球下落", page)
        archive = zipfile.ZipFile(BytesIO(works.build_share_zip(work_id, self.works_dir)))
        names = set(archive.namelist())
        self.assertTrue({"index.html", "manifest.json", "project.json", "playback.mp4", "poster.png"} <= names)
        self.assertTrue(works.delete_work(work_id, self.works_dir))
        self.assertFalse(work_path.exists())


if __name__ == "__main__":
    unittest.main()
