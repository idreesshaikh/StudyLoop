#!/bin/sh
set -eu

cd "$(dirname "$0")"
idea_app=${1:-"/Applications/IntelliJ IDEA.app"}
lib="$idea_app/Contents/lib"
if [ ! -d "$lib" ]; then
    echo "IntelliJ libraries not found: $lib" >&2
    exit 1
fi
command -v javac >/dev/null 2>&1 || { echo "A JDK with javac is required." >&2; exit 1; }
work=$(mktemp -d "${TMPDIR:-/tmp}/studytrace-bridge.XXXXXX")
trap 'rm -rf "$work"' EXIT HUP INT TERM
mkdir -p "$work/classes" "$work/StudyTraceBridge/lib" ../dist
javac --release 21 -cp "$lib/*" -d "$work/classes" src/studytrace/bridge/BridgeStartup.java
cp -R resources/META-INF "$work/classes/"
cp ../assets/icon.svg "$work/classes/META-INF/pluginIcon.svg"
jar --create --file "$work/StudyTraceBridge/lib/studytrace-bridge.jar" -C "$work/classes" .
(cd "$work" && zip -qr "$OLDPWD/../dist/studytrace-intellij-bridge.zip" StudyTraceBridge)
echo "Built dist/studytrace-intellij-bridge.zip"
