# Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
# SPDX-License-Identifier: AGPL-3.0-or-later
"""AirLift Studio — Desktop IDE & ESP32/ESP8266 OTA Fleet Manager entry point."""
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback

from flask import Flask

# Importing backend.config first ensures HiddenPopen patch & DATA_DIR exist before any subprocess runs
from backend.config import APP_DIR, APP_PORT, DATA_DIR, WEBVIEW_DATA_DIR, resource_path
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
from backend.toolchain import find_arduino_cli, setup_environment_thread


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


def _is_missing_gtk_runtime() -> bool:
    """Returns True on Linux when PyGObject/GTK3/GDK3/WebKit2GTK runtime cannot be loaded."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import gi
        gi.require_version("Gdk", "3.0")
        gi.require_version("Gtk", "3.0")
        for ver in ("4.1", "4.0"):
            try:
                gi.require_version("WebKit2", ver)
                from gi.repository import Gdk, Gtk, WebKit2  # noqa: F401
                return False
            except (ImportError, ValueError):
                continue
        return True
    except Exception:
        return True


def _linux_webkit_missing() -> bool:
    return _is_missing_gtk_runtime()


def _linux_distro_install_cmd() -> str:
    """Returns the distro-specific command to install GTK3 + WebKit2GTK on Linux."""
    os_ids = ""
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as f:
            os_ids = f.read().lower()
    except OSError:
        pass

    if shutil.which("apt-get") or any(k in os_ids for k in ("ubuntu", "debian", "linuxmint", "pop")):
        return "sudo apt install -y python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1"
    if shutil.which("dnf") or any(k in os_ids for k in ("fedora", "nobara", "rhel", "centos", "rocky", "alma")):
        return "sudo dnf install -y python3-gobject gtk3 webkit2gtk4.1"
    if shutil.which("pacman") or any(k in os_ids for k in ("arch", "manjaro", "endeavouros")):
        return "sudo pacman -S --needed python-gobject gtk3 webkit2gtk-4.1"
    if shutil.which("zypper") or "suse" in os_ids:
        return "sudo zypper install -y python3-gobject typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1"
    return "Install python3-gi / python3-gobject, GTK 3, and WebKit2GTK (4.1 or 4.0) for your distribution."


def _write_startup_log(hint: str = "", extra_details: str = "") -> str:
    """Writes startup traceback & environment details to DATA_DIR/startup.log on failure."""
    log_path = os.path.join(DATA_DIR, "startup.log")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(f"AirLift Studio startup failure ({time.strftime('%Y-%m-%d %H:%M:%S')})\n")
            f.write(f"Platform: {sys.platform} | Python: {sys.version.splitlines()[0]}\n")
            f.write(
                f"DISPLAY={os.environ.get('DISPLAY', '')!r} "
                f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '')!r} "
                f"XDG_SESSION_TYPE={os.environ.get('XDG_SESSION_TYPE', '')!r} "
                f"WEBKIT_DISABLE_DMABUF_RENDERER={os.environ.get('WEBKIT_DISABLE_DMABUF_RENDERER', '')!r}\n"
            )
            if hint:
                f.write(f"\nHint: {hint}\n")
            f.write("\n" + traceback.format_exc())
            if extra_details:
                f.write("\n" + extra_details.rstrip() + "\n")
        return log_path
    except Exception:
        return ""


def _show_linux_startup_error_dialog(message: str) -> None:
    """Shows a lightweight desktop error dialog on Linux when a GUI display is active."""
    if not sys.platform.startswith("linux"):
        return
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return
    try:
        zenity = shutil.which("zenity")
        if zenity:
            subprocess.run(
                [zenity, "--error", "--title=AirLift Studio Startup Error", "--width=480", f"--text={message}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            return
        notify = shutil.which("notify-send")
        if notify:
            subprocess.run(
                [notify, "-u", "critical", "AirLift Studio Startup Error", message],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
    except Exception:
        pass


def _capture_gtk_backend_traceback() -> str:
    """Attempts to import webview.platforms.gtk to capture the real inner GTK error traceback."""
    try:
        import webview.platforms.gtk  # noqa: F401
        return ""
    except Exception:
        return "Inner webview.platforms.gtk import error:\n" + traceback.format_exc()


def _report_linux_startup_failure(exc: BaseException) -> None:
    """Logs, prints, and surfaces a visible desktop alert when Linux GUI startup fails."""
    missing_gtk = _is_missing_gtk_runtime()
    extra_details = ""

    if missing_gtk:
        install_cmd = _linux_distro_install_cmd()
        hint = f"Missing GTK3 / WebKit2GTK runtime. Install it with:\n{install_cmd}"
        dialog_msg = (
            "AirLift Studio could not start because the GTK3 / WebKit2GTK runtime is missing.\n\n"
            f"Run this command in your terminal, then relaunch:\n{install_cmd}"
        )
    elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        hint = "No graphical display server detected (DISPLAY and WAYLAND_DISPLAY are unset)."
        dialog_msg = hint
    else:
        extra_details = _capture_gtk_backend_traceback()
        hint = (
            f"Desktop webview failed to initialize even though GTK3 / WebKit2GTK is installed: {exc}"
        )
        dialog_msg = (
            "AirLift Studio failed to initialize its GTK3 / WebKit2GTK window.\n\n"
            f"Error: {exc}"
        )

    log_path = _write_startup_log(hint, extra_details=extra_details)
    if log_path:
        dialog_msg += f"\n\nLog saved to:\n{log_path}"

    try:
        sys.stderr.write(f"\n[AirLift Studio] Startup failed: {exc}\n{hint}\n")
        if extra_details:
            sys.stderr.write(f"\n{extra_details}\n")
        if log_path:
            sys.stderr.write(f"Details saved to: {log_path}\n")
        sys.stderr.flush()
    except Exception:
        pass

    _show_linux_startup_error_dialog(dialog_msg)


def _needs_first_run_setup() -> bool:
    """Fast check for whether AirLift Studio needs its compact floating first-run setup window."""
    if state.SETUP_STATE.get("done"):
        return False
    if not find_arduino_cli():
        return True
    for _ in range(15):
        if state.SETUP_STATE.get("done"):
            return False
        if state.SETUP_STATE.get("error"):
            return True
        time.sleep(0.1)
    return not state.SETUP_STATE.get("done")


def _center_window_xy(width: int, height: int, is_lin: bool, is_win: bool):
    """Returns centered (x, y) on the primary display when available, else (None, None)."""
    try:
        if is_lin:
            import gi
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk
            display = Gdk.Display.get_default()
            if display is not None:
                monitor = display.get_primary_monitor() or display.get_monitor(0)
                if monitor is not None:
                    geo = monitor.get_geometry()
                    return (
                        geo.x + max(0, (geo.width - width) // 2),
                        geo.y + max(0, (geo.height - height) // 2),
                    )
        elif is_win:
            import ctypes
            user32 = ctypes.windll.user32
            sw = int(user32.GetSystemMetrics(0) or 0)
            sh = int(user32.GetSystemMetrics(1) or 0)
            if sw > 0 and sh > 0:
                return max(0, (sw - width) // 2), max(0, (sh - height) // 2)
    except Exception:
        pass
    return None, None


def main():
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
    is_lin = sys.platform.startswith("linux")
    saved_bounds = prefs.get("window_bounds")
    close_state = {"is_dirty": False, "force_close": False, "prompt_open": False}
    window_mode = {"in_setup": False}
    desktop_api = DesktopApi(close_state=close_state, window_mode=window_mode, saved_bounds=saved_bounds)

    if is_win:
        ico_path = resource_path(os.path.join("frontend", "static", "icons", "airlift.ico"))
    elif is_lin:
        ico_candidates = [
            resource_path(os.path.join("frontend", "static", "icons", "airlift-desktop-256.png")),
            os.path.join(
                os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                "icons", "hicolor", "256x256", "apps", "airlift-studio.png",
            ),
            resource_path(os.path.join("frontend", "static", "icons", "favicon.png")),
        ]
        ico_path = next((p for p in ico_candidates if p and os.path.isfile(p)), ico_candidates[-1])
    else:
        ico_path = resource_path(os.path.join("frontend", "static", "icons", "favicon.png"))

    if is_lin:
        try:
            import gi
            gi.require_version("Gdk", "3.0")
            gi.require_version("Gtk", "3.0")
            from gi.repository import GLib, Gdk, Gtk
            GLib.set_prgname("airlift-studio")
            GLib.set_application_name("AirLift Studio")
            Gdk.set_program_class("airlift-studio")
            Gtk.Window.set_default_icon_name("airlift-studio")
            if ico_path and os.path.exists(ico_path):
                Gtk.Window.set_default_icon_from_file(ico_path)
        except Exception:
            pass

    needs_setup = _needs_first_run_setup()
    window_mode["in_setup"] = needs_setup

    if needs_setup:
        # Compact centered floating installer window during first-run toolchain setup
        win_w, win_h = 560, 520
        win_min = (500, 460)
        win_x, win_y = _center_window_xy(win_w, win_h, is_lin, is_win)
        start_maximized = False
    else:
        # Restore saved IDE window geometry safely (fallback to 1280x820 if off-screen / unplugged monitor)
        win_w, win_h = 1280, 820
        win_min = (960, 620)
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
        "title": "AirLift Studio Setup" if needs_setup else "AirLift Studio",
        "url": f"http://127.0.0.1:{APP_PORT}",
        "width": win_w,
        "height": win_h,
        "min_size": win_min,
        "background_color": "#14161b",
        "frameless": False,
        "confirm_close": False,
        "resizable": True,
        "zoomable": False,
        "js_api": desktop_api,
    }
    if win_x is not None and win_y is not None:
        win_kwargs["x"] = win_x
        win_kwargs["y"] = win_y

    cleanup_lock = threading.Lock()
    cleanup_done = {"started": False}

    def _run_bounded_cleanup(timeout_sec: float = 1.5):
        with cleanup_lock:
            if cleanup_done["started"]:
                return
            cleanup_done["started"] = True
        try:
            db.save(sync_cloud=False)
        except Exception:
            pass

        def _bg_teardown():
            try:
                stop_active_wan_session()
            except Exception:
                pass
            try:
                close_serial_connection()
            except Exception:
                pass
            for _s in list(WSERIAL_SESSIONS.values()):
                try:
                    _s.close()
                except Exception:
                    pass

        t = threading.Thread(target=_bg_teardown, daemon=True)
        t.start()
        t.join(timeout=timeout_sec)

    exit_code = 0
    try:
        import webview

        win = webview.create_window(**win_kwargs)
        desktop_api.set_window(win)
        state.MAIN_WINDOW = win

        cached_bounds = {
            "bounds": dict(saved_bounds) if isinstance(saved_bounds, dict) else {
                "width": 1280,
                "height": 820,
                "maximized": False,
            }
        }

        def _on_resized(w_val, h_val):
            if window_mode.get("in_setup"):
                return
            try:
                cur = dict(cached_bounds["bounds"] or {})
                cur["width"] = max(960, int(w_val))
                cur["height"] = max(620, int(h_val))
                cached_bounds["bounds"] = cur
            except Exception:
                pass

        def _on_moved(x_val, y_val):
            if window_mode.get("in_setup"):
                return
            try:
                cur = dict(cached_bounds["bounds"] or {})
                cur["x"] = int(x_val)
                cur["y"] = int(y_val)
                cached_bounds["bounds"] = cur
            except Exception:
                pass

        try:
            win.events.resized += _on_resized
            win.events.moved += _on_moved
        except Exception:
            pass

        def _on_closing():
            # Never call get_window_bounds() or evaluate_js() synchronously inside closing (deadlocks GTK!)
            if close_state["force_close"] or not close_state["is_dirty"]:
                if not window_mode.get("in_setup") and cached_bounds["bounds"]:
                    try:
                        prefs.update({"window_bounds": cached_bounds["bounds"]})
                    except Exception:
                        pass
                threading.Thread(target=_run_bounded_cleanup, args=(1.0,), daemon=True).start()
                return True

            if not close_state["prompt_open"]:
                close_state["prompt_open"] = True

                def _prompt_unsaved():
                    try:
                        win.evaluate_js("window.showUnsavedCloseModal && window.showUnsavedCloseModal()")
                    except Exception:
                        close_state["prompt_open"] = False

                t = threading.Timer(0.01, _prompt_unsaved)
                t.daemon = True
                t.start()

            return False

        def _on_closed():
            if not window_mode.get("in_setup") and cached_bounds["bounds"]:
                try:
                    prefs.update({"window_bounds": cached_bounds["bounds"]})
                except Exception:
                    pass

        try:
            win.events.closing += _on_closing
            win.events.closed += _on_closed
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
        except Exception as first_exc:
            if (
                sys.platform.startswith("linux")
                and not os.environ.get("WEBKIT_DISABLE_DMABUF_RENDERER")
                and not _is_missing_gtk_runtime()
            ):
                # Retry once without DMABUF only after a runtime WebKit failure (keep default fast/intact)
                os.environ["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"
                webview.start(**start_kwargs)
            else:
                raise first_exc
    except Exception as exc:
        if sys.platform.startswith("linux"):
            _report_linux_startup_failure(exc)
            exit_code = 1
        else:
            raise
    finally:
        _run_bounded_cleanup(1.5)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
    os._exit(exit_code)


if __name__ == "__main__":
    main()
