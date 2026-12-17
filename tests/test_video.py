import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agentviewer import video


def make_frames(directory: Path, count: int = 3) -> list[str]:
    frames = []
    for index in range(count):
        path = directory / f"frame_{index:03d}.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(index))
        frames.append(str(path))
    return frames


class VideoTests(unittest.TestCase):
    def test_find_ffmpeg_honours_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "ffmpeg.exe"
            binary.write_bytes(b"stub")
            with mock.patch.dict(os.environ, {video.FFMPEG_ENV: str(binary)}):
                self.assertEqual(video.find_ffmpeg(), str(binary))

    def test_encode_mp4_command_and_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = make_frames(root)
            output = root / "playback.mp4"

            def runner(cmd, timeout):
                Path(cmd[-1]).write_bytes(b"mp4data")
                return SimpleNamespace(returncode=0, stderr="")

            result = video.encode_mp4(frames, str(output), fps=8, ffmpeg="ffmpeg", runner=runner)
            self.assertEqual(result["format"], "mp4")
            self.assertIn("frame_%03d.png", result["command"][result["command"].index("-i") + 1])
            self.assertEqual(result["frames"], 3)
            self.assertEqual(output.read_bytes(), b"mp4data")

    def test_encode_gif_uses_palette_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = make_frames(root)
            seen = {}

            def runner(cmd, timeout):
                seen["cmd"] = cmd
                Path(cmd[-1]).write_bytes(b"gifdata")
                return SimpleNamespace(returncode=0, stderr="")

            video.encode_gif(frames, str(root / "playback.gif"), fps=6, ffmpeg="ffmpeg", runner=runner)
            self.assertIn("palettegen", " ".join(seen["cmd"]))
            self.assertIn("6", seen["cmd"])

    def test_encode_all_reports_missing_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = make_frames(Path(tmp))
            with mock.patch("agentviewer.video.find_ffmpeg", return_value=None):
                result = video.encode_all(frames, tmp)
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "ffmpeg not found")

    def test_sequence_renumbers_non_contiguous_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = []
            for index in (5, 9):
                path = root / f"frame_{index:03d}.png"
                path.write_bytes(b"x")
                frames.append(str(path))
            pattern, temp = video._sequence(frames, root)
            self.assertTrue(pattern.endswith("frame_%03d.png"))
            self.assertIsNotNone(temp)
            self.assertEqual(len(list(temp.glob("*.png"))), 2)


if __name__ == "__main__":
    unittest.main()
