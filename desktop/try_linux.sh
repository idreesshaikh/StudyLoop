#!/bin/sh
# Installs both apps with the command from the guide, starts each from the list of apps as a user does, and takes a study
# through both. On a GNOME desktop, from the repository: sh studytrace/tests/on_gnome.sh sh desktop/try_linux.sh PICTURES
set -eu
windows() {
  gdbus call --session --dest org.gnome.Shell --object-path /org/studytrace/Windows --method org.studytrace.Windows.Get
}
for app in StudyLoop StudyGaze; do
  FROM="file://$PWD/dist" sh docs/install.sh "$app"
  gio launch "$(ls "$XDG_DATA_HOME"/applications/*.desktop | grep -i "$app")" >/dev/null 2>&1 &
  for _ in $(seq 60); do
    if windows | grep -qi "$app"; then opened=$app; break; fi
    sleep 1
  done
  windows
  [ "${opened:-}" = "$app" ] || { echo "$app never showed its window."; exit 1; }
  pkill -f "$XDG_DATA_HOME/$app/"
  while pgrep -f "$XDG_DATA_HOME/$app/" >/dev/null; do sleep 0.2; done
done
node desktop/try_together.mjs "$XDG_DATA_HOME/StudyLoop/AppRun" "$XDG_DATA_HOME/StudyGaze/AppRun" "$1" record
