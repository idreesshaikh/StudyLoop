import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const PATH = '/org/studytrace/Windows';
const INTERFACE = `<node><interface name="org.studytrace.Windows">
  <method name="Get"><arg type="s" direction="out"/></method>
</interface></node>`;
// Windows that are part of the desktop, or that only point at something.
const NOT_APPS = [Meta.WindowType.DESKTOP, Meta.WindowType.DOCK, Meta.WindowType.SPLASHSCREEN, Meta.WindowType.TOOLTIP,
    Meta.WindowType.NOTIFICATION, Meta.WindowType.DND];
const MENUS = [Meta.WindowType.MENU, Meta.WindowType.DROPDOWN_MENU, Meta.WindowType.POPUP_MENU, Meta.WindowType.COMBO,
    Meta.WindowType.OVERRIDE_OTHER];

export default class Windows extends Extension {
    enable() {
        this._exported = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this);
        this._exported.export(Gio.DBus.session, PATH);
    }

    disable() {
        this._exported.unexport();
        this._exported = null;
    }

    /** The screens and the apps' windows on them, front to back, as wayland.py reads them. */
    Get() {
        const {monitors, primaryIndex} = Main.layoutManager;
        const windows = global.get_window_actors().map(actor => actor.meta_window).filter(window =>
            window && window.get_wm_class() && window.showing_on_its_workspace() && window.get_frame_rect().width > 0 &&
            !NOT_APPS.includes(window.window_type));
        return JSON.stringify({
            screens: monitors.map(({x, y, width, height}, index) => ({box: [x, y, width, height], main: index === primaryIndex})),
            windows: windows.reverse().map(window => {
                const {x, y, width, height} = window.get_frame_rect();
                return {
                    class: window.get_wm_class(),
                    pid: window.get_pid(),
                    layer: MENUS.includes(window.window_type) ? 2 : Number(window.is_above()),
                    front: window === global.display.focus_window,
                    wayland: window.get_client_type() === Meta.WindowClientType.WAYLAND,
                    box: [x, y, width, height],
                };
            }),
        });
    }
}
