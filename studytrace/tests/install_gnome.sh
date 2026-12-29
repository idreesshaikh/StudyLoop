#!/bin/sh
# What on_gnome.sh needs, on an Ubuntu without a desktop. All of it is part of Ubuntu's own.
set -e
sudo apt-get update -q
sudo apt-get install -qy --no-install-recommends gnome-shell xwayland xdg-desktop-portal-gnome pipewire wireplumber \
  gstreamer1.0-tools gstreamer1.0-pipewire gstreamer1.0-plugins-good adwaita-icon-theme gnome-text-editor \
  python3-gi gir1.2-atspi-2.0 at-spi2-core "$@"
