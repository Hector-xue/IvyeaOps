#!/usr/bin/env bash
# Android SDK 35 + OpenJDK 17. No Gradle, repository access or global configuration.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
platform=${ANDROID_JAR:-${ANDROID_HOME:-}/platforms/android-35/android.jar}
tools=${ANDROID_BUILD_TOOLS:-${ANDROID_HOME:-}/build-tools/35.0.0}
test -f "$platform" && test -x "$tools/aapt2" && test -x "$tools/zipalign" &&
  test -f "$tools/lib/d8.jar" && test -f "$tools/lib/apksigner.jar" ||
  { echo 'Android 35 platform and build-tools required (see README.md)' >&2; exit 1; }
out="${IVYEA_OUT:-$PWD/build}/android"
mkdir -p "$out"
work=$(mktemp -d "$out/work.XXXXXX")
mkdir -p "$work"/{classes,dex,generated,res/mipmap-xxxhdpi,res/drawable-nodpi}
cp -R res/. "$work/res/"
cp ../../client/public/pwa-192.png "$work/res/mipmap-xxxhdpi/ivyea.png"
cp ../../client/public/ivyea-logo.png "$work/res/drawable-nodpi/brand.png"
export LD_LIBRARY_PATH="$tools/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
"$tools/aapt2" compile --dir "$work/res" -o "$work/res.zip"
"$tools/aapt2" link -o "$work/app.apk" --manifest AndroidManifest.xml \
  -I "$platform" --java "$work/generated" "$work/res.zip"
javac --release 8 -encoding UTF-8 -classpath "$platform" -d "$work/classes" \
  "$work/generated/com/ivyea/ops/mobile/R.java" src/com/ivyea/ops/mobile/*.java
jar cf "$work/classes.jar" -C "$work/classes" .
java -Xmx512m -cp "$tools/lib/d8.jar" com.android.tools.r8.D8 --release \
  --min-api 26 --lib "$platform" --output "$work/dex" "$work/classes.jar"
python3 - "$work" <<'PY'
import pathlib, sys, zipfile
work = pathlib.Path(sys.argv[1])
assert (work / 'dex/classes.dex').is_file()
with zipfile.ZipFile(work / 'app.apk', 'a') as apk:
    for p in sorted((work / 'dex').glob('*.dex')):
        apk.write(p, p.name)
PY
"$tools/zipalign" -f 4 "$work/app.apk" "$out/IvyeaOps-unsigned.apk"
"$tools/aapt2" dump badging "$out/IvyeaOps-unsigned.apk" > "$out/manifest.txt"
grep -F "launchable-activity: name='com.ivyea.ops.mobile.MainActivity'" "$out/manifest.txt"
if [[ -n ${IVYEA_ANDROID_KEYSTORE:-} ]]; then
  : "${IVYEA_ANDROID_STORE_PASS:?Passphrase required}" "${IVYEA_ANDROID_ALIAS:?Signing alias required}"
  java -Xmx256m -jar "$tools/lib/apksigner.jar" sign --ks "$IVYEA_ANDROID_KEYSTORE" \
    --ks-key-alias "$IVYEA_ANDROID_ALIAS" --ks-pass env:IVYEA_ANDROID_STORE_PASS \
    --key-pass env:IVYEA_ANDROID_STORE_PASS --out "$out/IvyeaOps.apk" "$out/IvyeaOps-unsigned.apk"
  java -Xmx256m -jar "$tools/lib/apksigner.jar" verify --verbose --print-certs "$out/IvyeaOps.apk"
  "$tools/zipalign" -c 4 "$out/IvyeaOps.apk"
  sha256sum "$out/IvyeaOps.apk"
else
  echo "Unsigned package only: $out/IvyeaOps-unsigned.apk"
fi
