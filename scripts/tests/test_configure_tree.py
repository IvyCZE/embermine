"""Tests for scripts/configure-tree.sh toolchain detection."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.tests.helpers import TempDirTestCase


def _make_fake_jdk(jdk_dir: Path, *, with_javac: bool = True) -> Path:
    bin_dir = jdk_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in ("java", "javac") if with_javac else ("java",):
        exe = bin_dir / name
        exe.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
        exe.chmod(0o755)
    return jdk_dir


class ConfigureTreeTests(TempDirTestCase):
    def _setup_tree(self, status_name: str, status_content: str) -> tuple[Path, Path, dict[str, str]]:
        tree = self.tmp / "fx"
        tree.mkdir()
        (self.home / ".mozbuild" / "android-sdk-linux").mkdir(parents=True)
        staged = self.tmp / f"staged-{status_name}"
        staged.write_text(status_content, encoding="utf-8")
        mach = tree / "mach"
        mach.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'if [ "${1:-}" = "--no-interactive" ]; then shift; fi\n'
            'if [ "${1:-}" = "configure" ]; then\n'
            "  mkdir -p obj-embermine\n"
            '  cp "$STUB_STATUS_SRC" "obj-embermine/$STUB_STATUS_NAME"\n'
            "fi\n",
            encoding="utf-8",
        )
        mach.chmod(0o755)
        gh_env = self.tmp / "github_env.txt"
        gh_env.write_text("", encoding="utf-8")
        env = {
            "GITHUB_ENV": str(gh_env),
            "STUB_STATUS_SRC": str(staged),
            "STUB_STATUS_NAME": status_name,
        }
        return tree, gh_env, env

    def test_exports_configured_jdk_even_when_stale_jdk17_cached(self) -> None:
        _make_fake_jdk(self.home / ".mozbuild" / "jdk" / "jdk-17.0.20.1+1")
        jdk25 = _make_fake_jdk(self.home / ".mozbuild" / "jdk" / "jdk-25.0.5+8")
        payload = json.dumps({"substs": {"JAVA": str(jdk25 / "bin" / "java")}})
        tree, gh_env, env = self._setup_tree("config.status.json", payload)

        proc = self.run_script("configure-tree.sh", str(tree), "20261204170453", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        exported = dict(line.split("=", 1) for line in gh_env.read_text(encoding="utf-8").splitlines() if "=" in line)
        self.assertEqual(exported["JAVA_HOME"], str(jdk25))
        self.assertEqual(exported["ANDROID_HOME"], str(self.home / ".mozbuild" / "android-sdk-linux"))
        self.assertEqual(exported["MOZ_BUILD_DATE"], "20261204170453")

    def test_falls_back_to_python_config_status(self) -> None:
        jdk21 = _make_fake_jdk(self.home / ".mozbuild" / "jdk" / "jdk-21.0.1+12")
        java_bin = str(jdk21 / "bin" / "java")
        tree, gh_env, env = self._setup_tree("config.status", f"substs = [('JAVA', {java_bin!r})]\n")

        proc = self.run_script("configure-tree.sh", str(tree), "20261204170453", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        exported = dict(line.split("=", 1) for line in gh_env.read_text(encoding="utf-8").splitlines() if "=" in line)
        self.assertEqual(exported["JAVA_HOME"], str(jdk21))

    def test_resolves_symlinked_java_binary(self) -> None:
        jdk25 = _make_fake_jdk(self.home / ".mozbuild" / "jdk" / "jdk-25.0.5+8")
        usr_bin = self.tmp / "usr_bin"
        usr_bin.mkdir()
        java_link = usr_bin / "java"
        java_link.symlink_to(jdk25 / "bin" / "java")
        payload = json.dumps({"substs": {"JAVA": str(java_link)}})
        tree, gh_env, env = self._setup_tree("config.status.json", payload)

        proc = self.run_script("configure-tree.sh", str(tree), "20261204170453", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        exported = dict(line.split("=", 1) for line in gh_env.read_text(encoding="utf-8").splitlines() if "=" in line)
        self.assertEqual(exported["JAVA_HOME"], str(jdk25.resolve()))

    def test_fails_if_configured_java_has_no_javac(self) -> None:
        jre = _make_fake_jdk(self.home / ".mozbuild" / "jdk" / "jre-25", with_javac=False)
        payload = json.dumps({"substs": {"JAVA": str(jre / "bin" / "java")}})
        tree, _, env = self._setup_tree("config.status.json", payload)

        proc = self.run_script("configure-tree.sh", str(tree), "20261204170453", env=env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("javac", proc.stderr)
