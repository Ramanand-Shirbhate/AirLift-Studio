"""pywebview DesktopApi bridge for native OS dialogs, window bounds, and DWM theme sync."""
import sys
import threading

from backend.platform_utils import open_path_in_file_manager, open_url_external
from backend.storage import prefs


def _win32_find_hwnd(title="AirLift Studio"):
    import ctypes
    return ctypes.windll.user32.FindWindowW(None, title)


def _win32_rect_is_visible(x, y, w, h):
    """True if at least a portion of (x,y,w,h) intersects any currently connected monitor."""
    import ctypes
    import ctypes.wintypes as wt
    try:
        user32 = ctypes.windll.user32
        rc = wt.RECT(int(x), int(y), int(x + w), int(y + h))
        MONITOR_DEFAULTTONULL = 0
        hmon = user32.MonitorFromRect(ctypes.byref(rc), MONITOR_DEFAULTTONULL)
        return bool(hmon)
    except Exception:
        return True


def _win32_get_window_placement_bounds(hwnd):
    """Returns normal rect + native maximized state via GetWindowPlacement / IsZoomed."""
    import ctypes
    import ctypes.wintypes as wt

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ("length", wt.UINT),
            ("flags", wt.UINT),
            ("showCmd", wt.UINT),
            ("ptMinPosition", wt.POINT),
            ("ptMaxPosition", wt.POINT),
            ("rcNormalPosition", wt.RECT),
        ]

    user32 = ctypes.windll.user32
    wp = WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(WINDOWPLACEMENT)
    if user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
        rc = wp.rcNormalPosition
        return {
            "x": int(rc.left),
            "y": int(rc.top),
            "width": int(rc.right - rc.left),
            "height": int(rc.bottom - rc.top),
            "maximized": bool(user32.IsZoomed(hwnd)),
        }
    return None


def _win32_set_immersive_dark_mode(hwnd, is_dark: bool) -> bool:
    """Syncs native Windows 10/11 title bar dark/light mode via DwmSetWindowAttribute."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        dwmapi = ctypes.windll.dwmapi
        val = ctypes.c_int(1 if is_dark else 0)
        sz = ctypes.sizeof(val)
        # Attribute 20: Windows 10 2004+ / Windows 11; fallback 19: older Windows 10 builds
        for attr in (20, 19):
            hr = dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), sz)
            if hr == 0:
                return True
    except Exception:
        pass
    return False


def _first_path(result):
    if not result:
        return ""
    if isinstance(result, (list, tuple)):
        return str(result[0]) if result else ""
    return str(result)


class DesktopApi:
    """Lets the UI open real OS dialogs and sync native OS window appearance."""
    def __init__(self, window=None, close_state=None, window_mode=None, saved_bounds=None):
        self._window = window
        self._close_state = close_state if close_state is not None else {
            "is_dirty": False,
            "force_close": False,
            "prompt_open": False,
        }
        self._window_mode = window_mode if window_mode is not None else {"in_setup": False}
        self._saved_bounds = saved_bounds if isinstance(saved_bounds, dict) else {}

    def set_window(self, window):
        self._window = window

    def expand_to_ide_window(self):
        """Expands the compact 560x520 first-run setup window to full IDE dimensions off the JS thread."""
        self._window_mode["in_setup"] = False
        w = self._get_win()
        if w is None:
            return False

        def _expand():
            try:
                saved = prefs.get("window_bounds")
                b = saved if isinstance(saved, dict) else (self._saved_bounds or {})
                tw = max(960, int(b.get("width") or 1280))
                th = max(620, int(b.get("height") or 820))
                try:
                    w.set_title("AirLift Studio")
                except Exception:
                    pass
                w.resize(tw, th)
                sx, sy = b.get("x"), b.get("y")
                if sx is not None and sy is not None:
                    try:
                        w.move(int(sx), int(sy))
                    except Exception:
                        pass
                if b.get("maximized"):
                    try:
                        w.maximize()
                    except Exception:
                        pass
            except Exception:
                pass

        t = threading.Timer(0.02, _expand)
        t.daemon = True
        t.start()
        return True

    def set_dirty_state(self, is_dirty=False):
        """Instant non-blocking update of editor dirty state from JS."""
        self._close_state["is_dirty"] = bool(is_dirty)
        return True

    def cancel_close_prompt(self):
        """Resets modal lock when user cancels the unsaved-changes prompt."""
        self._close_state["prompt_open"] = False
        return True

    def force_close_window(self):
        """Allows immediate close and destroys the window off the JS bridge thread."""
        self._close_state["force_close"] = True
        self._close_state["prompt_open"] = False
        w = self._get_win()
        if w is not None:
            def _destroy():
                try:
                    w.destroy()
                except Exception:
                    pass
            t = threading.Timer(0.02, _destroy)
            t.daemon = True
            t.start()
        return True

    def _get_win(self):
        if self._window is not None:
            return self._window
        try:
            import webview
            return webview.windows[0] if webview.windows else None
        except Exception:
            return None

    def set_native_theme(self, is_dark=True):
        """Syncs Windows 10/11 native title bar theme; clean no-op on Linux/macOS."""
        if sys.platform != "win32":
            return False
        try:
            hwnd = _win32_find_hwnd("AirLift Studio")
            if hwnd:
                return _win32_set_immersive_dark_mode(hwnd, bool(is_dark))
        except Exception:
            pass
        return False

    def get_window_bounds(self):
        """Returns current normal/maximized native window bounds for persistence."""
        if sys.platform == "win32":
            try:
                hwnd = _win32_find_hwnd("AirLift Studio")
                if hwnd:
                    bounds = _win32_get_window_placement_bounds(hwnd)
                    if bounds:
                        return bounds
            except Exception:
                pass
        w = self._get_win()
        if w is not None:
            try:
                return {
                    "x": int(getattr(w, "x", 0) or 0),
                    "y": int(getattr(w, "y", 0) or 0),
                    "width": int(getattr(w, "width", 1280) or 1280),
                    "height": int(getattr(w, "height", 820) or 820),
                    "maximized": False,
                }
            except Exception:
                pass
        return None

    def _kind(self, name):
        import webview
        fd = getattr(webview, "FileDialog", None)
        return getattr(fd, name) if fd is not None else getattr(webview, name + "_DIALOG")

    def open_url(self, url):
        try:
            return open_url_external(url)
        except Exception as e:
            print(f"[DesktopApi] Error opening URL: {e}")
            return False

    def reveal_path(self, path):
        try:
            return open_path_in_file_manager(path)
        except Exception as e:
            print(f"[DesktopApi] Error revealing path: {e}")
            return False

    def choose_bin(self):
        import webview
        try:
            res = webview.windows[0].create_file_dialog(
                self._kind("OPEN"), directory=prefs.get("bin_dir") or "", allow_multiple=False,
                file_types=("Firmware (*.bin)", "All files (*.*)"))
            return _first_path(res)
        except Exception:
            return ""

    def choose_save_path(self, suggested="airlift_firmware.bin"):
        import webview
        try:
            res = webview.windows[0].create_file_dialog(
                self._kind("SAVE"), directory=prefs.get("bin_dir") or "", save_filename=suggested,
                file_types=("Firmware (*.bin)", "All files (*.*)"))
            return _first_path(res)
        except Exception:
            return ""

    def choose_folder(self):
        import webview
        try:
            res = webview.windows[0].create_file_dialog(self._kind("FOLDER"), directory=prefs.get("bin_dir") or "")
            return _first_path(res)
        except Exception:
            return ""

