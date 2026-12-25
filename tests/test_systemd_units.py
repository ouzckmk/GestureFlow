"""Regression tests for systemd units and Linux package metadata."""
import os
import re
import subprocess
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
        guide = self._read("docs/GUIDE.md")

        self.assertIn("libc6 (>= 2.39)", build_script)
        self.assertIn("runs-on: ubuntu-24.04", release_workflow)
        self.assertIn(
            "package-smoke-test:\n    name: Package smoke tests\n    runs-on: ubuntu-24.04",
            ci_workflow,
        )
        self.assertIn("libc6 >= 2.39", guide)

    def test_source_installer_installs_udev_rule_and_quotes_unit_execstart(self):
        installer = self._read("install.sh")
        checked = subprocess.run(
            ["sh", "-n", os.path.join(ROOT, "install.sh")],
            check=False, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn('RULE_DST="/etc/udev/rules.d/99-gestureflow.rules"', installer)
        self.assertIn('MODULES_DST="/etc/modules-load.d/gestureflow.conf"', installer)
        self.assertIn("udevadm control --reload-rules", installer)
        self.assertIn("modprobe uinput", installer)
        self.assertIn("udevadm trigger", installer)
        self.assertIn("usermod -aG input", installer)
        self.assertIn(
            r'ExecStart=\"$BIN_DIR/gestureflow-daemon\"', installer)
        self.assertNotIn("REENABLE_LEGACY", installer)

    def test_source_uninstaller_removes_files_the_installer_writes_to_etc(self):
        installer = self._read("install.sh")
        uninstaller = self._read("uninstall.sh")
        checked = subprocess.run(
            ["sh", "-n", os.path.join(ROOT, "uninstall.sh")],
            check=False, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        written = re.findall(r'_DST="(/etc/[^"]+)"', installer)
        self.assertEqual(len(written), 2)
        for path in written:
            self.assertIn(path, uninstaller)

    def test_packages_install_udev_rule_and_uinput_autoload(self):
        build_script = self._read("scripts/build-deb.sh")
        nfpm = self._read("packaging/nfpm.yaml")
        postinstall = self._read("packaging/postinstall.sh")
        modules = self._read("data/gestureflow-modules.conf")

        self.assertEqual(modules.strip(), "uinput")
        self.assertIn("/usr/lib/modules-load.d/gestureflow.conf", build_script)
        self.assertIn("data/gestureflow-modules.conf", build_script)
        self.assertIn("modprobe uinput", build_script)
        self.assertIn("/usr/lib/modules-load.d/gestureflow.conf", nfpm)
        self.assertIn("postinstall: packaging/postinstall.sh", nfpm)
        self.assertIn("modprobe uinput", postinstall)

    def test_pactl_provider_is_required_by_binary_packages(self):
        build_script = self._read("scripts/build-deb.sh")
        nfpm = self._read("packaging/nfpm.yaml")
        depends = nfpm.split("depends:\n", 1)[1].split("recommends:\n", 1)[0]
        recommends = nfpm.split("recommends:\n", 1)[1].split("contents:\n", 1)[0]

        self.assertIn("pulseaudio-utils", build_script)
        self.assertNotIn("pulseaudio-utils | pipewire-pulse", build_script)
        self.assertIn("- pulseaudio-utils", depends)
        self.assertNotIn("pulseaudio-utils", recommends)

    def test_release_reuses_ci_and_checks_tag_version(self):
        release = self._read(".github/workflows/release.yml")
        ci = self._read(".github/workflows/ci.yml")

        self.assertIn("workflow_call:", ci)
        self.assertIn("cargo fmt --check", ci)
        self.assertIn("cargo check --release --locked", ci)
        self.assertIn("cargo build --release --locked", ci)
        self.assertIn("cargo test --release --locked", ci)
        self.assertIn("cargo clippy --release --locked -- -D warnings", ci)
        self.assertIn("ruff check gestureflow tests", ci)
        self.assertIn("tests.test_systemd_units", ci)
        self.assertIn("uses: ./.github/workflows/ci.yml", release)
        self.assertIn("needs: ci", release)
        self.assertIn(
            'sh ./scripts/check-release-version.sh "$GITHUB_REF_NAME"',
            release,
        )

    def test_release_version_checker_matches_cargo_and_rejects_mismatch(self):
        cargo_toml = self._read("rust-daemon/Cargo.toml")
        match = re.search(r'^version = "([^"]+)"$', cargo_toml, re.MULTILINE)
        self.assertIsNotNone(match)
        cargo_version = match.group(1)
        checker = os.path.join(ROOT, "scripts", "check-release-version.sh")

        valid = subprocess.run(
            ["sh", checker, f"v{cargo_version}"],
            check=False,
            capture_output=True,
            text=True,
        )
        invalid = subprocess.run(
            ["sh", checker, f"v{cargo_version}-mismatch"],
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertNotEqual(invalid.returncode, 0)


if __name__ == "__main__":
    unittest.main()
