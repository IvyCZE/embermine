#!/usr/bin/env bash
# Prepare a patched Firefox tree for a Gradle build against Mozilla's prebuilt GeckoView:
# no-compile mozconfig, mach bootstrap, configure and the pre-export/export steps.
#   usage: scripts/configure-tree.sh <tree> <geckoview-buildid>
# On GitHub Actions the variables the Gradle and signing steps need are written to $GITHUB_ENV.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -eq 2 ] || { echo "usage: $0 <tree> <geckoview-buildid>" >&2; exit 2; }
tree="$(cd "$1" && pwd)"
buildid="$2"
[[ "$buildid" =~ ^[0-9]{14}$ ]] || { echo "error: bad GeckoView buildid '$buildid'" >&2; exit 1; }

mozconfig="$tree/mozconfig-embermine"
cat >"$mozconfig" <<'MOZ'
ac_add_options --enable-project=mobile/android
ac_add_options --target=aarch64-linux-android
ac_add_options --disable-compile-environment
ac_add_options --enable-update-channel=release
ac_add_options --without-google-safebrowsing-api-keyfile
ac_add_options --without-mozilla-api-keyfile
ac_add_options --disable-nodejs
export MOZILLA_OFFICIAL=1
export MOZ_ANDROID_FAT_AAR_ARCHITECTURES=arm64-v8a,x86_64
mk_add_options MOZ_OBJDIR=@TOPSRCDIR@/obj-embermine
MOZ

# MOZ_BUILD_DATE must equal the buildid in the geckoview-omni Maven version.
export MOZCONFIG="$mozconfig"
export MOZ_BUILD_DATE="$buildid"

cd "$tree"
t0=$(date +%s)
echo "::group::mach bootstrap"
# mach bootstrap downloads bundletool, the Android SDK and the NDK from the internet, and GitHub
# sometimes answers those downloads with HTTP 504. A bounded retry turns that into a short delay.
bootstrap_log="${RUNNER_TEMP:-/tmp}/bootstrap.log"
bash "$script_dir/retry.sh" --attempts 3 --backoff 60 --log "$bootstrap_log" -- \
  ./mach --no-interactive bootstrap --application-choice=mobile_android_artifact_mode || {
  tail -n 80 "$bootstrap_log"
  exit 1
}
tail -n 20 "$bootstrap_log"
du -sh ~/.mozbuild
echo "::endgroup::"
echo "bootstrap took $(($(date +%s) - t0))s"

t0=$(date +%s)
./mach configure
./mach build pre-export export
echo "configure+export took $(($(date +%s) - t0))s"

# Use the exact JDK that `./mach configure` selected in config.status(.json):
# `~/.mozbuild` is cached across runner builds, so obsolete JDKs (e.g. JDK 17)
# can coexist with the current version (e.g. JDK 25 for Firefox 162+).
java_home="$(
  python3 - obj-embermine <<'PY'
import ast
import json
import pathlib
import sys

objdir = pathlib.Path(sys.argv[1])
java_bin = None

status_json = objdir / "config.status.json"
if status_json.is_file():
    data = json.loads(status_json.read_text(encoding="utf-8"))
    java_bin = data.get("substs", {}).get("JAVA")

if not java_bin:
    status_py = objdir / "config.status"
    if status_py.is_file():
        tree = ast.parse(status_py.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "substs" for t in node.targets
            ):
                java_bin = dict(ast.literal_eval(node.value)).get("JAVA")
                break

if not java_bin:
    raise SystemExit(f"error: JAVA not found in {objdir}/config.status(.json)")

p = pathlib.Path(java_bin)
if not (p.parent.name == "bin" and (p.parent / "javac").exists()):
    p = p.resolve()
if p.parent.name != "bin" or not (p.parent / "javac").exists():
    raise SystemExit(f"error: configured JAVA {java_bin!r} is not inside a JDK bin/ with javac")
print(p.parent.parent)
PY
)"
[ -d "$java_home" ] || { echo "error: resolved JAVA_HOME is not a directory: $java_home" >&2; exit 1; }
android_home="$HOME/.mozbuild/android-sdk-linux"
[ -d "$android_home" ] || { echo "error: no Android SDK at $android_home" >&2; exit 1; }

if [ -n "${GITHUB_ENV:-}" ]; then
  {
    echo "MOZCONFIG=$mozconfig"
    echo "MOZ_BUILD_DATE=$buildid"
    echo "JAVA_HOME=$java_home"
    echo "ANDROID_HOME=$android_home"
    echo "ANDROID_SDK_ROOT=$android_home"
  } >>"$GITHUB_ENV"
fi
