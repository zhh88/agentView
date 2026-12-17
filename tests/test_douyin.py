import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from agentviewer import douyin
from agentviewer.video import find_ffmpeg


class DouyinTests(unittest.TestCase):
    def test_copy_contains_titles_hashtags_and_share_url(self):
        project = {"meta": {"id": "p1", "name": "红球下落", "description": "红球落到斜面再滚到地面"}}
        work = {"id": "work-abc", "title": "红球下落", "description": "红球落到斜面再滚到地面"}
        copy = douyin.build_douyin_copy(project, work, "http://127.0.0.1:7777/")
        self.assertEqual(copy["shareUrl"], "http://127.0.0.1:7777/s/work-abc")
        self.assertGreaterEqual(len(copy["titles"]), 3)
        self.assertIn("#UE5", copy["hashtags"])
        self.assertIn("节点", copy["caption"])
        self.assertIn("作品页", copy["fullText"])

    def test_package_requires_source(self):
        with tempfile.TemporaryDirectory() as temp:
            project = {"meta": {"id": "p1", "name": "测试", "description": "测试描述"}}
            report = {"artifacts": {"video": str(Path(temp) / "missing.mp4")}}
            work = {"id": "work-" + "a" * 12, "title": "测试"}
            with self.assertRaises(RuntimeError):
                douyin.build_douyin_package(project, report, work, root=Path(temp) / "out")

    @unittest.skipUnless(find_ffmpeg() and douyin.Image is not None, "ffmpeg and Pillow are required")
    def test_build_package_with_real_ffmpeg(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src.mp4"
            subprocess.run(
                [
                    str(find_ffmpeg()), "-y", "-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30",
                    "-t", "1", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
                ],
                check=True,
                capture_output=True,
            )
            project = {"meta": {"id": "p1", "name": "红球下落", "description": "红球落到斜面再滚到地面"}}
            report = {"artifacts": {"video": str(source)}, "videoSeconds": 1.0}
            work = {"id": "work-" + "b" * 12, "title": "红球下落", "description": "红球落到斜面再滚到地面"}
            info = douyin.build_douyin_package(
                project, report, work, base_url="http://127.0.0.1:8777", root=root / "shares"
            )
            package_dir = root / "shares" / work["id"]
            for name in ("video_douyin.mp4", "cover.png", "copy.md", "douyin_share.zip"):
                self.assertTrue((package_dir / name).is_file(), name)
            self.assertEqual((info["width"], info["height"], info["fps"]), (1080, 1920, 30))
            self.assertEqual(info["urls"]["video"], f"/api/douyin/artifact?id={work['id']}&file=video_douyin.mp4")
            with zipfile.ZipFile(package_dir / "douyin_share.zip") as archive:
                names = set(archive.namelist())
            self.assertTrue({"video_douyin.mp4", "cover.png", "copy.md", "README.txt", "project.json"} <= names)
            self.assertIsNotNone(douyin.douyin_file(work["id"], "cover.png", root=root / "shares"))
            self.assertIsNone(douyin.douyin_file(work["id"], "../manifest.json", root=root / "shares"))


if __name__ == "__main__":
    unittest.main()
