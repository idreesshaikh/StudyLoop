#!/bin/sh
# Installs StudyLoop or StudyGaze for whoever runs it, or updates the one that is there. It needs no password.
#
#   macOS   curl -fsSL https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyGaze
#   Linux   wget -qO- https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyGaze
set -eu

stop() { echo "$1" >&2; exit 1; }

get() {
  if command -v curl >/dev/null; then curl -fL --progress-bar -o "$2" "$1"
  else wget -q --show-progress -O "$2" "$1"; fi || stop "The download failed. Check the connection and try again."
}

on_a_mac() {
  pgrep -xq "$app" && stop "$app is open. Quit it, then run this again."
  get "$from/$app.dmg" "$work/$app.dmg"
  mkdir "$work/disk"
  hdiutil attach -quiet -nobrowse -readonly -mountpoint "$work/disk" "$work/$app.dmg"
  apps=/Applications
  [ -w "$apps" ] || apps=$HOME/Applications
  mkdir -p "$apps"
  ditto "$work/disk/$app.app" "$apps/.$app.new"
  rm -rf "${apps:?}/$app.app"
  mv "$apps/.$app.new" "$apps/$app.app"
  open "$apps/$app.app"
  echo "$app is in $apps."
}

on_linux() {
  share=${XDG_DATA_HOME:-$HOME/.local/share}
  mkdir -p "$share/$app" "$share/applications"
  file=$share/$app/$app.AppImage
  get "$from/$app.AppImage" "$file.new"
  chmod +x "$file.new"
  mv "$file.new" "$file"
  # Its own entry for the list of apps, pointed at where it is.
  (cd "$work" && "$file" --appimage-extract '*.desktop' >/dev/null && "$file" --appimage-extract 'usr/share/icons/*' >/dev/null)
  cp "$(find "$work/squashfs-root/usr/share/icons" -name '*.png' -size +0 | sort -V | tail -1)" "$share/$app/icon.png"
  entry=$(basename "$(find "$work/squashfs-root" -maxdepth 1 -name '*.desktop')")
  sed -e "s|^Exec=.*|Exec=$file %U|" -e "s|^Icon=.*|Icon=$share/$app/icon.png|" "$work/squashfs-root/$entry" >"$share/applications/$entry"
  if [ "$app" = StudyGaze ] && command -v xdg-mime >/dev/null; then xdg-mime default "$entry" x-scheme-handler/studygaze; fi
  echo "$app is in the list of apps."
}

app=${1:-}
case $app in StudyLoop | StudyGaze) ;; *) stop "Say which one: StudyLoop or StudyGaze." ;; esac
from=${FROM:-https://github.com/idreesshaikh/StudyLoop/releases/latest/download}
work=$(mktemp -d)
trap 'hdiutil detach -quiet "$work/disk" 2>/dev/null || true; rm -rf "$work"' EXIT
case $(uname -sm) in
  "Darwin arm64") on_a_mac ;;
  "Linux x86_64") on_linux ;;
  *) stop "$app needs a Mac with Apple silicon or Linux on an Intel or AMD processor. StudyLoop also runs in a browser: https://idreesshaikh.github.io/StudyLoop/get-started/" ;;
esac
