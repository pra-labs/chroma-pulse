#!/usr/bin/env bash
# Builds <project>.apk into $OUT (default: <project>/build) without Gradle, using Android SDK build-tools 34.0.0 and platform android-34.
# Requires: JDK 17 (JAVA_HOME), ANDROID_HOME pointing at an SDK with platforms/android-34 and build-tools/34.0.0.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${OUT:-$HERE/build}"
APP_NAME="$(basename "$HERE")"
BT="$ANDROID_HOME/build-tools/34.0.0"
JAR="$ANDROID_HOME/platforms/android-34/android.jar"
rm -rf "$OUT" && mkdir -p "$OUT/gen" "$OUT/classes"

"$BT/aapt2" compile --dir "$HERE/res" -o "$OUT/res.zip"
"$BT/aapt2" link -I "$JAR" --manifest "$HERE/AndroidManifest.xml" \
  -R "$OUT/res.zip" --java "$OUT/gen" --min-sdk-version 26 --target-sdk-version 34 \
  -o "$OUT/base.apk"

javac -source 8 -target 8 -Xlint:-options -cp "$JAR" -d "$OUT/classes" \
  $(find "$HERE/src" "$OUT/gen" -name '*.java')

"$BT/d8" --lib "$JAR" --min-api 26 --output "$OUT" $(find "$OUT/classes" -name '*.class')
(cd "$OUT" && zip -q base.apk classes.dex)

# Persistent debug key outside the repo, so reinstalls keep the same signature.
KS="${KEYSTORE:-$HOME/.android/tvsync-debug.keystore}"
if [[ ! -f "$KS" ]]; then
  mkdir -p "$(dirname "$KS")"
  keytool -genkeypair -keystore "$KS" -storepass android -keypass android -alias debug \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Debug" >/dev/null 2>&1
fi
"$BT/zipalign" -f 4 "$OUT/base.apk" "$OUT/aligned.apk"
"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
  --out "$OUT/${APP_NAME}.apk" "$OUT/aligned.apk"
echo "Built: $OUT/${APP_NAME}.apk"
