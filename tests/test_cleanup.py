import os
import tempfile
import unittest
from pathlib import Path

from agentviewer import env
from server import cleanup_runs


class CleanupTests(unittest.TestCase):
    def test_keep_latest_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runs = root / "proj-a" / "runs"
            for index in range(4):
                run = runs / f"20260101-00000{index}-aaaa"
                run.mkdir(parents=True)
                (run / "report.json").write_text("{}", encoding="utf-8")
                (run / "frame.png").write_bytes(b"x" * 100)
            result = cleanup_runs(keep=2, export_root=root)
            self.assertEqual(result["deleted"], 2)
            self.assertGreater(result["freedBytes"], 0)
            remaining = sorted(item.name for item in runs.iterdir())
            self.assertEqual(remaining, ["20260101-000002-aaaa", "20260101-000003-aaaa"])

    def test_env_loader_does_not_override(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ".env"
            path.write_text("# comment\nAV_TEST_ENV_KEY='hello world'\nexport AV_TEST_ENV_OTHER=42\n", encoding="utf-8")
            os.environ.pop("AV_TEST_ENV_KEY", None)
            os.environ.pop("AV_TEST_ENV_OTHER", None)
            try:
                env.load_dotenv(temp)
                self.assertEqual(os.environ.get("AV_TEST_ENV_KEY"), "hello world")
                self.assertEqual(os.environ.get("AV_TEST_ENV_OTHER"), "42")
            finally:
                os.environ.pop("AV_TEST_ENV_KEY", None)
                os.environ.pop("AV_TEST_ENV_OTHER", None)


if __name__ == "__main__":
    unittest.main()
