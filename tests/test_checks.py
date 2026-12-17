import tempfile
import unittest
from pathlib import Path

from agentviewer.checks import run_checks


class ArtifactCheckTests(unittest.TestCase):
    def test_motion_is_skipped_without_simulation(self) -> None:
        tests = [{"id": "t", "steps": [{"kind": "assert_motion", "name": "Ball", "min": 10}]}]
        checks = run_checks(tests, {}, [], [], motions=None)
        self.assertTrue(checks[0]["passed"])
        self.assertTrue(checks[0]["skipped"])

    def test_motion_passes_when_displacement_reached(self) -> None:
        tests = [{"id": "t", "steps": [{"kind": "assert_motion", "name": "Ball", "min": 100}]}]
        checks = run_checks(tests, {}, [], [], motions={"Ball": 320.5})
        self.assertTrue(checks[0]["passed"])
        self.assertFalse(checks[0]["skipped"])

    def test_motion_fails_when_too_small(self) -> None:
        tests = [{"id": "t", "steps": [{"kind": "assert_motion", "name": "Ball", "min": 100}]}]
        checks = run_checks(tests, {}, [], [], motions={"Ball": 3.0})
        self.assertFalse(checks[0]["passed"])

    def test_artifact_skipped_when_backend_has_no_artifacts(self) -> None:
        tests = [{"id": "t", "steps": [{"kind": "assert_artifact", "name": "screenshot"}]}]
        checks = run_checks(tests, {}, [], [], artifacts=None)
        self.assertEqual(len(checks), 1)
        self.assertTrue(checks[0]["passed"])
        self.assertTrue(checks[0]["skipped"])

    def test_artifact_fails_when_missing(self) -> None:
        tests = [{"id": "t", "steps": [{"kind": "assert_artifact", "name": "screenshot"}]}]
        checks = run_checks(tests, {}, [], [], artifacts={})
        self.assertFalse(checks[0]["passed"])
        self.assertFalse(checks[0]["skipped"])

    def test_artifact_passes_when_file_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "screenshot.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
            tests = [{"id": "t", "steps": [{"kind": "assert_artifact", "name": "screenshot"}]}]
            checks = run_checks(tests, {}, [], [], artifacts={"screenshot": str(shot)})
            self.assertTrue(checks[0]["passed"])
            self.assertFalse(checks[0]["skipped"])


if __name__ == "__main__":
    unittest.main()
