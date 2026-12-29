"""Centralized cross-platform OS helpers for Windows, macOS, and Linux."""
import os
import platform
import shutil
import socket
import subprocess
import sys
import webbrowser


def is_windows() -> bool:
    return sys.platform.startswith("win") or os.name == "nt"


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def get_data_dir() -> str:
    """Returns OS-standard writable user data directory (supports AIRLIFT_DATA_DIR override)."""
    override = os.environ.get("AIRLIFT_DATA_DIR", "").strip()
    if override:
        path = os.path.abspath(os.path.expanduser(override))
    elif is_windows():
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        path = os.path.join(base, "AirLiftStudio")
    elif is_macos():
        path = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "AirLiftStudio")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        path = os.path.join(base, "AirLiftStudio")
    os.makedirs(path, exist_ok=True)
    return path


def subprocess_kwargs(include_stdin: bool = True) -> dict:
    """Returns safe OS-appropriate kwargs for subprocess.run / subprocess.Popen."""
    kw = {}
    if is_windows():
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    else:
        kw["start_new_session"] = True
    if include_stdin:
        kw["stdin"] = subprocess.DEVNULL
    return kw


def open_url_external(url: str) -> bool:
    """Opens an HTTP(S) URL in the user's default browser across Windows, macOS, and Linux."""
    u = str(url or "").strip()
    if not u:
        return False
    try:
        if is_windows() and hasattr(os, "startfile"):
            os.startfile(u)
            return True
        if is_macos():
            res = subprocess.run(["open", u], **subprocess_kwargs())
            if res.returncode == 0:
                return True
        elif is_linux():
            if shutil.which("xdg-open"):
                res = subprocess.run(["xdg-open", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **subprocess_kwargs())
                if res.returncode == 0:
                    return True
    except Exception:
        pass
    try:
        return bool(webbrowser.open_new_tab(u))
    except Exception:
        return False


def open_path_in_file_manager(path: str) -> bool:
    """Reveals a file (or opens a folder) in the native OS file manager."""
    target = os.path.abspath(os.path.expanduser(str(path or "")))
    if not target:
        return False
    try:
        if is_windows():
            if os.path.isfile(target):
                subprocess.Popen(["explorer", "/select,", target], stdin=subprocess.DEVNULL)
            else:
                subprocess.Popen(["explorer", target], stdin=subprocess.DEVNULL)
            return True
        if is_macos():
            if os.path.isfile(target):
                subprocess.Popen(["open", "-R", target], **subprocess_kwargs())
            else:
                subprocess.Popen(["open", target], **subprocess_kwargs())
            return True
        if is_linux() and shutil.which("xdg-open"):
            folder = target if os.path.isdir(target) else os.path.dirname(target)
            subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **subprocess_kwargs())
            return True
    except Exception:
        return False
    return False


def find_arduino_cli(extra_dirs=None):
    """Locates arduino-cli across PATH, DATA_DIR/bin, and OS-standard installation directories."""
    cli = shutil.which("arduino-cli")
    if cli and os.path.exists(cli):
        return cli

    exe_name = "arduino-cli.exe" if is_windows() else "arduino-cli"
    candidates = []

    if extra_dirs:
        for d in extra_dirs:
            if d:
                candidates.append(os.path.join(d, exe_name))

    data_dir = get_data_dir()
    candidates.extend([
        os.path.join(data_dir, "bin", exe_name),
        os.path.join(data_dir, exe_name),
    ])

    home = os.path.expanduser("~")
    if is_windows():
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        app_data = os.environ.get("APPDATA", "")
        candidates.extend([
            r"C:\arduino-cli\arduino-cli.exe",
            os.path.join(local_app, "Programs", "arduino-cli", "arduino-cli.exe"),
            os.path.join(prog_files, "Arduino CLI", "arduino-cli.exe"),
            os.path.join(prog_files, "arduino-cli", "arduino-cli.exe"),
            os.path.join(prog_x86, "Arduino CLI", "arduino-cli.exe"),
            os.path.join(app_data, "AirLift_Studio", "arduino-cli.exe"),
            os.path.join(app_data, "WiFeY_Studio", "arduino-cli.exe"),
        ])
    elif is_macos():
        candidates.extend([
            "/opt/homebrew/bin/arduino-cli",
            "/usr/local/bin/arduino-cli",
            os.path.join(home, "bin", "arduino-cli"),
            os.path.join(home, ".local", "bin", "arduino-cli"),
        ])
    else:
        candidates.extend([
            "/usr/local/bin/arduino-cli",
            os.path.join(home, ".local", "bin", "arduino-cli"),
            os.path.join(home, "bin", "arduino-cli"),
            os.path.join(home, ".arduino-cli", "arduino-cli"),
        ])

    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return None


def get_primary_lan_ip() -> str:
    """Determines the active outbound LAN IPv4 address across Windows, macOS, and Linux."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        try:
            s.close()
        except Exception:
            pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def format_serial_error(exc: Exception, port: str = "") -> str:
    """Formats serial connection errors with actionable OS hints (e.g. Linux dialout/uucp permissions)."""
    msg = str(exc or "")
    port_str = str(port or "")
    is_perm = isinstance(exc, PermissionError) or "permission denied" in msg.lower() or "errno 13" in msg.lower()
    if is_linux() and is_perm and ("ttyUSB" in port_str or "ttyACM" in port_str or "/dev/tty" in port_str):
        return (
            f"Permission denied opening {port_str}. On Linux, add your user to the serial group "
            f"with `sudo usermod -aG dialout $USER` (or `sudo usermod -aG uucp $USER` on Arch Linux), "
            f"then log out and back in."
        )
    if is_windows() and is_perm:
        return f"Access denied opening {port_str}. Close any other Serial Monitor / IDE using that COM port and retry."
    return msg or f"Could not open serial port {port_str}."


def get_os_arch_label() -> tuple:
    """Returns normalized (os_name, arch) tuple e.g. ('windows', 'x64'), ('macos', 'arm64'), ('linux', 'x64')."""
    if is_windows():
        os_name = "windows"
    elif is_macos():
        os_name = "macos"
    else:
        os_name = "linux"
    mach = (platform.machine() or "").lower()
    if mach in ("arm64", "aarch64"):
        arch = "arm64"
    elif mach in ("x86_64", "amd64", "x64"):
        arch = "x64"
    else:
        arch = mach or "x64"
    return os_name, arch
