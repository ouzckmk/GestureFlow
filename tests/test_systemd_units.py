"""Regression tests for systemd units and Linux package metadata."""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
UNIT_FILES = (
    "systemd/gestureflow.service",
    "packaging/gestureflow.service",
)


class SystemdUnitTest(unittest.TestCase):
    def _read(self, relpath):
        with open(os.path.join(ROOT, relpath), encoding="utf-8") as f:
            return f.read()

    def test_units_use_graphical_session_target_without_pulling_it_in(self):
        for relpath in UNIT_FILES:
            with self.subTest(unit=relpath):
                src = self._read(relpath)
                self.assertNotIn("Wants=graphical-session.target", src)
                self.assertNotIn("Requires=graphical-session.target", src)
                self.assertIn("PartOf=graphical-session.target", src)
                self.assertIn("After=graphical-session.target", src)
                self.assertIn("WantedBy=graphical-session.target", src)
                self.assertNotIn("WantedBy=default.target", src)

    def test_units_match_except_for_exec_start(self):
        def without_exec_start(relpath):
            lines = self._read(relpath).splitlines()
            return [line for line in lines if not line.startswith("ExecStart=")]

        self.assertEqual(
            without_exec_start(UNIT_FILES[0]),
            without_exec_start(UNIT_FILES[1]),
        )

    def test_deb_declares_glibc_floor_and_pins_build_runner(self):
        build_script = self._read("scripts/build-deb.sh")
        release_workflow = self._read(".github/workflows/release.yml")
        ci_workflow = self._read(".github/workflows/ci.yml")
        readme = self._read("README.md")

        self.assertIn("libc6 (>= 2.39)", build_script)
        self.assertIn("runs-on: ubuntu-24.04", release_workflow)
        self.assertIn(
            "package-smoke-test:\n    name: Package smoke tests\n    runs-on: ubuntu-24.04",
            ci_workflow,
        )
        self.assertIn("libc6 >= 2.39", readme)

    def test_pactl_provider_is_required_by_binary_packages(self):
        build_script = self._read("scripts/build-deb.sh")
        nfpm = self._read("packaging/nfpm.yaml")
        depends = nfpm.split("depends:\n", 1)[1].split("recommends:\n", 1)[0]
        recommends = nfpm.split("recommends:\n", 1)[1].split("contents:\n", 1)[0]

        self.assertIn("pulseaudio-utils", build_script)
        self.assertNotIn("pulseaudio-utils | pipewire-pulse", build_script)
        self.assertIn("- pulseaudio-utils", depends)
        self.assertNotIn("pulseaudio-utils", recommends)


if __name__ == "__main__":
    unittest.main()
