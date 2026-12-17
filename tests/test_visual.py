import tempfile
import unittest
from pathlib import Path

from agentviewer.pngutil import decode_png, encode_png
from agentviewer.visualdiff import compare_with_baseline, diff_ratio


def solid(width, height, color):
    pixel = bytes(color)
    return encode_png(width, height, pixel * (width * height))


class PngUtilTests(unittest.TestCase):
    def test_round_trip(self):
        pixels = bytes((255, 0, 0, 255)) * 16 + bytes((0, 255, 0, 255)) * 16
        data = encode_png(8, 4, pixels)
        decoded = decode_png(data)
        self.assertEqual((decoded["width"], decoded["height"]), (8, 4))
        self.assertEqual(decoded["rgba"], pixels)


class VisualDiffTests(unittest.TestCase):
    def test_identical_images_have_zero_ratio(self):
        a = decode_png(solid(4, 4, (10, 20, 30, 255)))
        b = decode_png(solid(4, 4, (10, 20, 30, 255)))
        self.assertEqual(diff_ratio(a, b), 0.0)

    def test_one_changed_pixel(self):
        base = bytearray(bytes((0, 0, 0, 255)) * 16)
        a = {"width": 4, "height": 4, "rgba": bytes(base)}
        rgba = bytearray(base)
        rgba[0:4] = bytes((255, 255, 255, 255))
        b = {"width": 4, "height": 4, "rgba": bytes(rgba)}
        self.assertAlmostEqual(diff_ratio(a, b), 1 / 16)

    def test_baseline_created_then_compared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shot = root / "shot.png"
            shot.write_bytes(solid(6, 6, (50, 60, 70, 255)))
            baseline = root / "baseline.png"
            diff = root / "diff.png"
            first = compare_with_baseline(shot, baseline, diff, tolerance=0.01)
            self.assertEqual(first["status"], "created")
            self.assertTrue(first["skipped"])
            self.assertTrue(baseline.exists())
            second = compare_with_baseline(shot, baseline, diff, tolerance=0.01)
            self.assertEqual(second["status"], "compared")
            self.assertTrue(second["passed"])
            self.assertLessEqual(second["ratio"], 1e-6)


if __name__ == "__main__":
    unittest.main()
