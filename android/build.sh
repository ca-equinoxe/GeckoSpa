#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
export JAVA_HOME="${JAVA_HOME:-${HOME}/android-toolchain/jdk-17.0.21.1+2}"
export ANDROID_HOME="${ANDROID_HOME:-${HOME}/Android/Sdk}"
export CHAQUOPY_PYTHON="${CHAQUOPY_PYTHON:-${HOME}/.local/bin/python3.13}"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/platform-tools:$PATH"

cd "$ROOT"
if [[ ! -x ./gradlew ]]; then
  gradle_bin="${GRADLE_BIN:-${HOME}/android-toolchain/gradle-8.14.9/bin/gradle}"
  "$gradle_bin" wrapper --gradle-version 8.14.9
fi

./gradlew --no-daemon assembleDebug bundleRelease
echo
echo "Debug APK: $ROOT/app/build/outputs/apk/debug/app-debug.apk"
echo "Release AAB: $ROOT/app/build/outputs/bundle/release/app-release.aab"
