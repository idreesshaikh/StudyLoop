"""Answers the desktop's question which screen to share, as someone who works without a mouse does: the first one, which is
the main one in on_gnome.sh. Runs with the system's Python, which has the bindings: /usr/bin/python3 press_share.py"""

import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402


def inside(item) -> list:
    return [child for i in range(item.get_child_count()) if (child := item.get_child_at_index(i))]


def items(item) -> list:
    """An item with everything in it."""
    return [item, *(found for child in inside(item) for found in items(child))]


for _ in range(300):
    time.sleep(0.1)
    try:
        dialog = [part for app in inside(Atspi.get_desktop(0)) if "portal" in app.get_name() for part in items(app)]
        share = [part for part in dialog if part.get_name() == "Share" and "button" in part.get_role_name()]
        if not share:
            continue
        time.sleep(0.5)
        if not share[0].get_state_set().contains(Atspi.StateType.SENSITIVE):  # there are several to choose from
            next(part for part in dialog if part.get_role_name() == "toggle button").do_action(0)
            time.sleep(0.5)
        share[0].do_action(0)
        break
    except GLib.GError:  # something disappeared meanwhile
        continue
