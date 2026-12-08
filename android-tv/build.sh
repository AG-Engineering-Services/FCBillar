#!/usr/bin/env bash
# Construeix l'APK sense Gradle: aapt2 + javac + d8 + apksigner.
# Requereix ANDROID_HOME amb platforms;android-34 i build-tools;34.0.0.
# La clau de signatura (KEYSTORE) ha de ser sempre la mateixa: si canvia,
# Android no deixa instal·lar l'actualització per sobre de la versió anterior.
set -euo pipefail
cd "$(dirname "$0")"
: "${ANDROID_HOME:?Cal ANDROID_HOME}"
BT="$ANDROID_HOME/build-tools/34.0.0"
JAR="$ANDROID_HOME/platforms/android-34/android.jar"
KEYSTORE="${KEYSTORE:-$HOME/.android/cbmonforte-tv.jks}"
OUT=build
rm -rf "$OUT" && mkdir -p "$OUT/res" "$OUT/classes" "$OUT/dex"

"$BT/aapt2" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2" link -o "$OUT/unsigned.apk" -I "$JAR" --manifest AndroidManifest.xml -A assets \
    --java "$OUT/gen" "$OUT/res.zip" --auto-add-overlay
javac -source 8 -target 8 -bootclasspath "$JAR" -classpath "$JAR" -d "$OUT/classes" \
    $(find src "$OUT/gen" -name '*.java') 2>&1 | grep -v "bootstrap classpath\|obsolete\|warning" || true
(cd "$OUT/classes" && jar cf ../classes.jar .)
"$BT/d8" --min-api 21 --lib "$JAR" --output "$OUT/dex" "$OUT/classes.jar"
(cd "$OUT/dex" && zip -qj ../unsigned.apk classes.dex)
"$BT/zipalign" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

if [ ! -f "$KEYSTORE" ]; then
    mkdir -p "$(dirname "$KEYSTORE")"
    keytool -genkeypair -keystore "$KEYSTORE" -alias cbmonforte -keyalg RSA -keysize 2048 \
        -validity 10000 -storepass android -keypass android -dname "CN=CB Monforte TV"
fi
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
    --out "$OUT/cbmonforte-tv.apk" "$OUT/aligned.apk"
"$BT/apksigner" verify "$OUT/cbmonforte-tv.apk"
echo "APK: $(pwd)/$OUT/cbmonforte-tv.apk"
