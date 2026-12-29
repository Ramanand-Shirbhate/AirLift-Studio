# Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
# SPDX-License-Identifier: AGPL-3.0-or-later
"""AirLift Studio — Desktop IDE & ESP32/ESP8266 OTA Fleet Manager entry point."""
import os
import socket
import sys
import threading
import time

from flask import Flask

# Importing backend.config first ensures HiddenPopen patch & DATA_DIR exist before any subprocess runs
from backend.config import APP_DIR, APP_PORT, WEBVIEW_DATA_DIR, resource_path
from backend.cloud import background_cloud_collab_loop
from backend.desktop_api import DesktopApi, _win32_rect_is_visible
from backend.network_lan import lan_monitor_thread, udp_beacon_listener
from backend.pinggy_mgr import cleanup_stale_pinggy_pids, stop_active_wan_session
from backend.routes import register_blueprints
from backend.security import init_security
from backend.serial_mgr import close_serial_connection
from backend import state
from backend.state import WSERIAL_SESSIONS
from backend.storage import db, prefs
from backend.toolchain import setup_environment_thread


def create_app() -> Flask:
    flask_app = Flask(
        __name__,
        template_folder=resource_path("frontend/templates"),
        static_folder=resource_path("frontend/static"),
        static_url_path="/static",
    )
    init_security(flask_app)
    register_blueprints(flask_app)
    return flask_app


app = create_app()


def main():
    import webview

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    def start_server():
        # Bind to 0.0.0.0 so LAN ESP32/ESP8266 devices can reach local manifests & binaries
        app.run(host="0.0.0.0", port=APP_PORT, debug=False, use_reloader=False)

    threading.Thread(target=start_server, daemon=True).start()
    threading.Thread(target=cleanup_stale_pinggy_pids, daemon=True).start()
    threading.Thread(target=setup_environment_thread, daemon=True).start()
    threading.Thread(target=udp_beacon_listener, daemon=True).start()
    threading.Thread(target=lan_monitor_thread, daemon=True).start()

    # Wait until Flask is accepting connections before starting Cloud Sync & opening the window
    for _ in range(60):
        try:
            with socket.create_connection(("127.0.0.1", APP_PORT), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)

    threading.Thread(target=background_cloud_collab_loop, daemon=True).start()

    is_win = (sys.platform == "win32")
    desktop_api = DesktopApi()
    ico_path = resource_path(
        os.path.join("frontend", "static", "icons", "airlift.ico" if is_win else "favicon.png")
    )

    # Restore saved window geometry safely (fallback to 1280x820 if off-screen / unplugged monitor)
    saved_bounds = prefs.get("window_bounds")
    win_w, win_h = 1280, 820
    win_x, win_y = None, None
    start_maximized = False
    if isinstance(saved_bounds, dict):
        sw = max(960, int(saved_bounds.get("width") or 1280))
        sh = max(620, int(saved_bounds.get("height") or 820))
        sx = saved_bounds.get("x")
        sy = saved_bounds.get("y")
        start_maximized = bool(saved_bounds.get("maximized", False))
        win_w, win_h = sw, sh
        if sx is not None and sy is not None:
            if not is_win or _win32_rect_is_visible(sx, sy, sw, sh):
                win_x, win_y = int(sx), int(sy)
            else:
                win_w, win_h = 1280, 820
                win_x, win_y = None, None

    win_kwargs = {
        "title": "AirLift Studio",
        "url": f"http://127.0.0.1:{APP_PORT}",
        "width": win_w,
        "height": win_h,
        "min_size": (960, 620),
        "background_color": "#14161b",
        "frameless": False,
        "resizable": True,
        "zoomable": False,
        "js_api": desktop_api,
    }
    if win_x is not None and win_y is not None:
        win_kwargs["x"] = win_x
        win_kwargs["y"] = win_y

    win = webview.create_window(**win_kwargs)
    desktop_api.set_window(win)
    state.MAIN_WINDOW = win

    def _persist_window_bounds():
        try:
            b = desktop_api.get_window_bounds()
            if b:
                prefs.update({"window_bounds": b})
        except Exception:
            pass
        try:
            stop_active_wan_session()
        except Exception:
            pass

    try:
        win.events.closing += _persist_window_bounds
    except Exception:
        pass

    # Windows native title-bar & taskbar icon (exact DPI sizes) + dark mode title bar default
    if is_win:
        def _apply_win32_icon_and_theme():
            try:
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = None
                for _ in range(30):
                    hwnd = user32.FindWindowW(None, "AirLift Studio")
                    if hwnd:
                        break
                    time.sleep(0.1)
                if not hwnd:
                    return

                if os.path.isfile(ico_path):
                    IMAGE_ICON = 1
                    LR_LOADFROMFILE = 0x0010
                    WM_SETICON = 0x0080
                    ICON_SMALL = 0
                    ICON_BIG = 1
                    SM_CXICON = 11
                    SM_CYICON = 12
                    SM_CXSMICON = 49
                    SM_CYSMICON = 50
                    cx_sm = max(16, user32.GetSystemMetrics(SM_CXSMICON) or 16)
                    cy_sm = max(16, user32.GetSystemMetrics(SM_CYSMICON) or 16)
                    cx_lg = max(32, user32.GetSystemMetrics(SM_CXICON) or 32)
                    cy_lg = max(32, user32.GetSystemMetrics(SM_CYICON) or 32)
                    hicon_sm = user32.LoadImageW(None, ico_path, IMAGE_ICON, cx_sm, cy_sm, LR_LOADFROMFILE)
                    hicon_lg = user32.LoadImageW(None, ico_path, IMAGE_ICON, cx_lg, cy_lg, LR_LOADFROMFILE)
                    if hicon_sm:
                        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_sm)
                    if hicon_lg:
                        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_lg)

                desktop_api.set_native_theme(True)
                if start_maximized:
                    win.maximize()
            except Exception:
                pass

        try:
            win.events.shown += lambda: threading.Thread(target=_apply_win32_icon_and_theme, daemon=True).start()
        except Exception:
            threading.Thread(target=_apply_win32_icon_and_theme, daemon=True).start()
    elif start_maximized:
        try:
            win.events.shown += lambda: win.maximize()
        except Exception:
            pass

    start_kwargs = {"debug": False}
    try:
        import inspect
        _params = inspect.signature(webview.start).parameters
        if "private_mode" in _params:
            start_kwargs["private_mode"] = False
        if "storage_path" in _params:
            os.makedirs(WEBVIEW_DATA_DIR, exist_ok=True)
            start_kwargs["storage_path"] = WEBVIEW_DATA_DIR
        if "icon" in _params and os.path.isfile(ico_path):
            start_kwargs["icon"] = ico_path
    except Exception:
        pass

    try:
        webview.start(**start_kwargs)
    finally:
        try:
            stop_active_wan_session()
        except Exception:
            pass
        close_serial_connection()
        for _s in list(WSERIAL_SESSIONS.values()):
            try:
                _s.close()
            except Exception:
                pass
        db.save()


if __name__ == "__main__":
    main()
