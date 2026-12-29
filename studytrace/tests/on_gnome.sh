#!/bin/sh
# Runs a command on a GNOME desktop of its own that nobody sees: sh on_gnome.sh COMMAND…
# With SCALE=2 GNOME draws everything twice as large, and MONITORS gives it other screens than one of 1920 x 1080.
if [ -z "${XDG_RUNTIME_DIR##*/nobody-sees.*}" ] && [ -n "${XDG_RUNTIME_DIR:-}" ]; then
  log=$XDG_RUNTIME_DIR/log
  trap 'kill $(jobs -p) 2>/dev/null' EXIT
  gsettings set org.gnome.shell enabled-extensions "['studytrace@idreesshaikh.github.io']"
  gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
  pipewire >>"$log" 2>&1 &
  wireplumber >>"$log" 2>&1 &
  gnome-shell --headless --wayland --unsafe-mode ${MONITORS:---virtual-monitor 1920x1080} >>"$log" 2>&1 &
  until [ -S "$XDG_RUNTIME_DIR/wayland-0" ]; do sleep 0.1; done
  export WAYLAND_DISPLAY=wayland-0 DISPLAY=:0 XAUTHORITY=$(echo "$XDG_RUNTIME_DIR"/.mutter-Xwaylandauth.*)
  dbus-update-activation-environment WAYLAND_DISPLAY DISPLAY XAUTHORITY
  # GNOME starts with its overview open, until someone begins to work.
  shell() {
    gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell --method org.gnome.Shell.Eval "$1" 2>>"$log"
  }
  until shell "Main.overview.visible && !Main.layoutManager._startingUp" | grep -q "'true'"; do sleep 0.2; done
  shell "Main.overview.hide()" >>"$log"
  # Somebody has to answer which screen may be shared.
  /usr/bin/python3 "$(dirname "$0")/press_share.py" &
  sleep 2
  [ -z "${SCALE:-}" ] || gdctl set --logical-monitor --primary --monitor Meta-0 --scale "$SCALE"
  "$@"
  exit
fi
export HOME=$(mktemp -d) XDG_RUNTIME_DIR=$(mktemp -d -t nobody-sees.XXXXXX)
export XDG_DATA_HOME=$HOME/.local/share XDG_STATE_HOME=$HOME/.local/state XDG_CONFIG_HOME=$HOME/.config
export XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland
added=$XDG_DATA_HOME/gnome-shell/extensions/studytrace@idreesshaikh.github.io
mkdir -p "$added"
cp "$(dirname "$0")"/../src/studytrace/gnome/* "$added"
exec dbus-run-session -- sh "$0" "$@"
