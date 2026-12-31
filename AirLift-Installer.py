# Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
# SPDX-License-Identifier: AGPL-3.0-or-later
import sys
import subprocess
import os
import stat
import time
import shutil
import platform
import json
import socket
import webbrowser
import threading
import itertools
import queue
import ctypes

# Ensure UTF-8 output encoding across Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

APP_NAME = "AirLift Studio"
APP_VERSION = "2.1.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VENV_DIR = os.path.join(BASE_DIR, "venv")
DOCS_DIR = os.path.join(BASE_DIR, "docs")

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0

REQUIRED_PACKAGES = {
    "flask": "flask",
    "pyserial": "serial",
    "boto3": "boto3",
    "python-dotenv": "dotenv",
    "pyngrok": "pyngrok",
    "pywebview": "webview",
    "requests": "requests",
    "pyinstaller": "PyInstaller",
    "keyring": "keyring",
    "cryptography": "cryptography",
}


# ---------------------------------------------------------------------------
# Environment & Path Helpers
# ---------------------------------------------------------------------------
def get_venv_python():
    return os.path.join(
        VENV_DIR,
        "Scripts" if os.name == "nt" else "bin",
        "python.exe" if os.name == "nt" else "python",
    )


def get_compiled_exe_path():
    os_name = platform.system()
    base_exe = "AirLift_Studio.exe" if os_name == "Windows" else "AirLift_Studio"
    exe_path = os.path.join(BASE_DIR, "dist", base_exe)
    if os_name == "Darwin" and os.path.exists(exe_path + ".app"):
        return exe_path + ".app"
    return exe_path


def is_in_venv():
    return hasattr(sys, "real_prefix") or (hasattr(sys, "base_prefix") and sys.base_prefix != sys.prefix)


def is_port_free(port=5050):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            return s.connect_ex(("127.0.0.1", port)) != 0
    except Exception:
        return True


def is_git_repo():
    return bool(shutil.which("git")) and os.path.isdir(os.path.join(BASE_DIR, ".git"))


def get_free_disk_gb():
    try:
        usage = shutil.disk_usage(BASE_DIR)
        return usage.free / (1024 ** 3)
    except Exception:
        return None


def get_exe_info():
    exe = get_compiled_exe_path()
    if not os.path.exists(exe):
        return None
    try:
        st = os.stat(exe)
        return {
            "path": exe,
            "size_mb": st.st_size / (1024 ** 2),
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
        }
    except Exception:
        return {"path": exe, "size_mb": 0.0, "modified": "Unknown"}


def open_docs_page(page="index.html"):
    target = os.path.join(DOCS_DIR, page)
    if not os.path.exists(target):
        return False, f"Documentation file not found: {target}"
    url = "file:///" + os.path.abspath(target).replace("\\", "/")
    webbrowser.open(url)
    return True, url


def check_python_version(silent=False):
    ok = sys.version_info >= (3, 10)
    if not ok and not silent:
        print("[ERROR] Python 3.10 or higher is required.")
        print(f"Current version: {sys.version}")
        sys.exit(1)
    return ok


def _run_hidden(cmd, **kwargs):
    if os.name == "nt":
        kwargs.setdefault("creationflags", CREATE_NO_WINDOW)
    return subprocess.run(cmd, **kwargs)


def _popen_hidden(cmd, **kwargs):
    if os.name == "nt":
        kwargs.setdefault("creationflags", CREATE_NO_WINDOW)
    return subprocess.Popen(cmd, **kwargs)


# ---------------------------------------------------------------------------
# Linux System Dependency Bootstrapper
# ---------------------------------------------------------------------------
def ensure_linux_system_deps(log_fn=print):
    if platform.system() != "Linux":
        return
    if shutil.which("apt"):
        log_fn("[*] Linux detected. Checking system UI and venv libraries...")
        subprocess.run(["sudo", "apt-get", "update"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        core_deps = ["python3-venv", "python3-pip", "python3-gi", "python3-gi-cairo", "gir1.2-gtk-3.0"]
        subprocess.run(["sudo", "apt-get", "install", "-y"] + core_deps)
        res = subprocess.run(
            ["sudo", "apt-get", "install", "-y", "gir1.2-webkit2-4.1"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if res.returncode != 0:
            subprocess.run(
                ["sudo", "apt-get", "install", "-y", "gir1.2-webkit2-4.0"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
    elif shutil.which("dnf"):
        log_fn("[*] Fedora/RHEL Linux detected. Installing system UI libraries...")
        subprocess.run(["sudo", "dnf", "install", "-y", "python3-pip", "python3-gobject", "gtk3", "webkit2gtk3"])
    elif shutil.which("pacman"):
        log_fn("[*] Arch Linux detected. Installing system UI libraries...")
        subprocess.run(["sudo", "pacman", "-S", "--noconfirm", "python-pip", "python-gobject", "gtk3", "webkit2gtk"])


# ---------------------------------------------------------------------------
# Config, Venv, Dependencies & Shortcuts
# ---------------------------------------------------------------------------
def ensure_config_files(log_fn=print):
    env_file = os.path.join(BASE_DIR, ".env")
    example_file = os.path.join(BASE_DIR, ".env.example")
    if not os.path.exists(env_file) and os.path.exists(example_file):
        log_fn("[*] Creating default '.env' file from '.env.example'...")
        shutil.copyfile(example_file, env_file)


def ensure_venv_and_packages(log_fn=print, status_fn=None, upgrade_packages=False):
    """Creates/validates the isolated venv and installs/upgrades required packages."""
    ensure_linux_system_deps(log_fn=log_fn)

    venv_python = get_venv_python()
    if not os.path.exists(venv_python):
        if status_fn:
            status_fn("Creating Python virtual environment...", 12)
        if os.path.exists(VENV_DIR):
            shutil.rmtree(VENV_DIR, ignore_errors=True)
        log_fn("[*] Creating isolated virtual environment (venv)...")
        proc = _run_hidden(
            [sys.executable, "-m", "venv", "--system-site-packages", VENV_DIR],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to create virtual environment:\n{proc.stderr or proc.stdout}")
        log_fn("[+] Virtual environment created successfully.")
    else:
        log_fn("[+] Using existing virtual environment (venv).")

    if status_fn:
        status_fn("Checking pip and required packages...", 26)

    pip_check = _run_hidden([venv_python, "-m", "pip", "--version"], capture_output=True, text=True)
    if pip_check.returncode != 0:
        log_fn("[*] Bootstrapping pip inside venv...")
        _run_hidden([venv_python, "-m", "ensurepip", "--upgrade"], capture_output=True, text=True)

    check_code = (
        "import importlib.util, json; "
        f"pkgs={REQUIRED_PACKAGES!r}; "
        "missing=[p for p,m in pkgs.items() if importlib.util.find_spec(m) is None]; "
        "print(json.dumps(missing))"
    )
    res = _run_hidden([venv_python, "-c", check_code], capture_output=True, text=True)
    missing = []
    if res.returncode == 0:
        try:
            missing = json.loads(res.stdout.strip() or "[]")
        except Exception:
            missing = list(REQUIRED_PACKAGES.keys())
    else:
        missing = list(REQUIRED_PACKAGES.keys())

    targets = list(REQUIRED_PACKAGES.keys()) if upgrade_packages else missing
    if targets:
        action_word = "Upgrading" if upgrade_packages else "Installing"
        log_fn(f"[*] {action_word} {len(targets)} package(s): {', '.join(targets)} ...")
        if status_fn:
            status_fn(f"{action_word} {len(targets)} Python packages...", 38)
        pip_cmd = [venv_python, "-m", "pip", "install"]
        if upgrade_packages:
            pip_cmd.append("--upgrade")
        pip_cmd.extend(targets)
        proc = _popen_hidden(
            pip_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for line in iter(proc.stdout.readline, ""):
            line = line.strip()
            if line and ("Successfully installed" in line or "Collecting" in line or "Requirement already" not in line):
                log_fn(f"    {line}")
        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to install/upgrade packages (exit {proc.returncode}).")
        log_fn(f"[+] Packages {'upgraded' if upgrade_packages else 'installed'} successfully.")
    else:
        log_fn("[+] All required Python packages are already installed.")

    return venv_python


def _create_windows_lnk(special_folder, lnk_name, target_exe, description):
    vbs_script = (
        'Set oWS = WScript.CreateObject("WScript.Shell")\n'
        f'sDir = oWS.SpecialFolders("{special_folder}")\n'
        f'Set oLink = oWS.CreateShortcut(sDir & "\\{lnk_name}.lnk")\n'
        f'oLink.TargetPath = "{target_exe}"\n'
        f'oLink.WorkingDirectory = "{os.path.dirname(target_exe)}"\n'
        f'oLink.IconLocation = "{target_exe},0"\n'
        f'oLink.Description = "{description}"\n'
        "oLink.Save\n"
    )
    vbs_path = os.path.join(os.environ.get("TEMP", os.getcwd()), f"airlift_sc_{int(time.time() * 1000)}.vbs")
    try:
        with open(vbs_path, "w", encoding="utf-8") as f:
            f.write(vbs_script)
        _run_hidden(["cscript.exe", "//Nologo", vbs_path], capture_output=True)
    finally:
        if os.path.exists(vbs_path):
            try:
                os.remove(vbs_path)
            except OSError:
                pass


def create_shortcuts(exe_path, desktop=True, start_menu=True, log_fn=print):
    os_name = platform.system()
    desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
    try:
        if os_name == "Windows":
            if desktop:
                _create_windows_lnk("Desktop", APP_NAME, exe_path, "AirLift Studio OTA Compiler & Fleet Manager")
                log_fn("[+] Created Desktop shortcut.")
            if start_menu:
                _create_windows_lnk("Programs", APP_NAME, exe_path, "AirLift Studio OTA Compiler & Fleet Manager")
                log_fn("[+] Created Start Menu shortcut.")
        elif os_name == "Darwin" and desktop:
            app_bundle = exe_path if exe_path.endswith(".app") else exe_path + ".app"
            if os.path.exists(app_bundle):
                shortcut_path = os.path.join(desktop_dir, "AirLift Studio.app")
                if os.path.exists(shortcut_path) or os.path.islink(shortcut_path):
                    if os.path.isdir(shortcut_path) and not os.path.islink(shortcut_path):
                        shutil.rmtree(shortcut_path)
                    else:
                        os.remove(shortcut_path)
                os.symlink(app_bundle, shortcut_path)
                log_fn("[+] Created macOS Desktop shortcut.")
        elif os_name == "Linux" and desktop:
            desktop_file = os.path.join(desktop_dir, "AirLift_Studio.desktop")
            content = (
                "[Desktop Entry]\n"
                "Name=AirLift Studio\n"
                "Comment=OTA Compiler & ESP32 Fleet Manager\n"
                f'Exec="{exe_path}"\n'
                "Terminal=false\n"
                "Type=Application\n"
                "Categories=Development;\n"
            )
            with open(desktop_file, "w", encoding="utf-8") as f:
                f.write(content)
            os.chmod(desktop_file, 0o755)
            log_fn("[+] Created Linux Desktop shortcut.")
            log_fn("[i] Tip: For USB serial access on Linux, run: sudo usermod -aG dialout $USER (or uucp on Arch) and re-login.")
    except Exception as e:
        log_fn(f"[!] Could not create shortcut(s): {e}")


def remove_shortcuts(log_fn=print):
    os_name = platform.system()
    if os_name == "Windows":
        candidates = [
            os.path.join(os.path.expanduser("~"), "Desktop", "AirLift Studio.lnk"),
            os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop", "AirLift Studio.lnk"),
            os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "AirLift Studio.lnk"),
            # Legacy WiFeY Studio shortcuts cleanup
            os.path.join(os.path.expanduser("~"), "Desktop", "WiFeY Studio.lnk"),
            os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop", "WiFeY Studio.lnk"),
            os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "WiFeY Studio.lnk"),
        ]
        for lnk in candidates:
            if lnk and os.path.exists(lnk):
                try:
                    os.remove(lnk)
                    log_fn(f"[-] Removed shortcut: {lnk}")
                except Exception as e:
                    log_fn(f"[!] Could not remove shortcut {lnk}: {e}")
    elif os_name == "Darwin":
        desktop_app = os.path.join(os.path.expanduser("~"), "Desktop", "AirLift Studio.app")
        if os.path.exists(desktop_app) or os.path.islink(desktop_app):
            try:
                if os.path.isdir(desktop_app) and not os.path.islink(desktop_app):
                    shutil.rmtree(desktop_app)
                else:
                    os.remove(desktop_app)
                log_fn(f"[-] Removed shortcut: {desktop_app}")
            except Exception as e:
                log_fn(f"[!] Could not remove shortcut: {e}")
    elif os_name == "Linux":
        desktop_lnk = os.path.join(os.path.expanduser("~"), "Desktop", "AirLift_Studio.desktop")
        if os.path.exists(desktop_lnk):
            try:
                os.remove(desktop_lnk)
                log_fn(f"[-] Removed shortcut: {desktop_lnk}")
            except Exception as e:
                log_fn(f"[!] Could not remove shortcut: {e}")


def launch_wifey_app(log_fn=print):
    os_name = platform.system()
    exe_path = get_compiled_exe_path()
    if os.path.exists(exe_path):
        log_fn(f"[*] Launching {os.path.basename(exe_path)}...")
        if os_name == "Darwin":
            subprocess.Popen(["open", exe_path])
        else:
            subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path))
        return True
    venv_py = get_venv_python()
    app_py = os.path.join(BASE_DIR, "app.py")
    if os.path.exists(venv_py) and os.path.exists(app_py):
        log_fn("[*] Compiled executable not found; launching app.py from venv...")
        subprocess.Popen([venv_py, app_py], cwd=BASE_DIR)
        return True
    log_fn("[ERROR] Neither compiled executable nor venv app.py could be launched.")
    return False


def stop_running_wifey_processes(log_fn=print):
    """Stops any running AirLift Studio instance so Windows releases locks on dist\\AirLift_Studio.exe."""
    os_name = platform.system()
    try:
        if os_name == "Windows":
            res = _run_hidden(
                ["taskkill", "/F", "/T", "/IM", "AirLift_Studio.exe"],
                capture_output=True, text=True,
            )
            _run_hidden(["taskkill", "/F", "/T", "/IM", "WiFeY_Studio.exe"], capture_output=True, text=True)
            if res.returncode == 0:
                log_fn("[*] Closed running AirLift_Studio.exe process(es) to release file lock.")
                time.sleep(1.1)
        else:
            subprocess.run(["pkill", "-f", "AirLift_Studio"], capture_output=True)
            time.sleep(0.5)
    except Exception:
        pass


def cleanup_old_exe_backups(dist_dir):
    if not os.path.isdir(dist_dir):
        return
    for name in os.listdir(dist_dir):
        if name.startswith("AirLift_Studio.exe.old_") or name.startswith("AirLift_Studio.old_"):
            old_path = os.path.join(dist_dir, name)
            try:
                os.chmod(old_path, stat.S_IWRITE)
                os.remove(old_path)
            except Exception:
                pass


def prepare_output_file(exe_path, log_fn=print):
    dist_dir = os.path.dirname(exe_path)
    os.makedirs(dist_dir, exist_ok=True)
    cleanup_old_exe_backups(dist_dir)

    if not os.path.exists(exe_path):
        return

    for attempt in range(5):
        try:
            if os.path.isdir(exe_path):
                shutil.rmtree(exe_path)
            else:
                os.chmod(exe_path, stat.S_IWRITE)
                os.remove(exe_path)
            return
        except PermissionError:
            if attempt == 0:
                stop_running_wifey_processes(log_fn=log_fn)
            time.sleep(0.7 * (attempt + 1))
        except Exception:
            break

    if os.path.exists(exe_path):
        backup_path = f"{exe_path}.old_{int(time.time())}"
        try:
            os.rename(exe_path, backup_path)
            log_fn(f"[!] Existing executable was locked; moved aside to {os.path.basename(backup_path)}.")
        except Exception as e:
            log_fn(f"[!] Warning: Could not remove or rename existing executable ({e}).")


def _build_executable(venv_python, exe_path, clean=True, log_fn=print, status_fn=None):
    prepare_output_file(exe_path, log_fn=log_fn)
    if status_fn:
        status_fn("Building AirLift Studio desktop executable...", 56)
    log_fn("[*] Starting PyInstaller build (first run may take 1-3 minutes)...")

    build_command = [
        venv_python, "-m", "PyInstaller",
        "--onefile",
        "--noconsole",
        "--noconfirm",
    ]
    if clean:
        build_command.append("--clean")
    ico_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "airlift.ico")
    frontend_dir = os.path.join(BASE_DIR, "frontend")
    build_command.extend([
        "--name", "AirLift_Studio",
        "--collect-data", "botocore",
        "--copy-metadata", "botocore",
        "--hidden-import", "serial.tools.list_ports",
        "--hidden-import", "keyring",
        "--hidden-import", "cryptography",
        "--hidden-import", "backend.platform_utils",
        "--hidden-import", "backend.secrets",
        "--hidden-import", "backend.security",
        "--hidden-import", "backend.routes.pages",
        "--hidden-import", "backend.routes.auth_routes",
        "--hidden-import", "backend.routes.build_routes",
        "--hidden-import", "backend.routes.ota_routes",
        "--hidden-import", "backend.routes.serial_routes",
        "--hidden-import", "backend.routes.library_routes",
        "--hidden-import", "backend.routes.collab_routes",
        "--hidden-import", "backend.routes.settings_routes",
        "--hidden-import", "backend.updater",
        "--hidden-import", "backend.routes.update_routes",
    ])
    if os.path.isdir(frontend_dir):
        build_command.extend(["--add-data", f"{frontend_dir}{os.pathsep}frontend"])
    if os.path.isfile(ico_path):
        build_command.extend(["--icon", ico_path])
    build_command.append(os.path.join(BASE_DIR, "app.py"))

    last_code = 1
    for attempt in range(2):
        saw_perm_error = False
        proc = _popen_hidden(
            build_command,
            cwd=BASE_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for line in iter(proc.stdout.readline, ""):
            clean_line = line.rstrip()
            if clean_line:
                log_fn(f"    {clean_line}")
                if "PermissionError" in clean_line or "WinError 5" in clean_line or "Access is denied" in clean_line:
                    saw_perm_error = True
        proc.wait()
        last_code = proc.returncode
        if last_code == 0:
            break
        if attempt == 0 and saw_perm_error:
            log_fn("[!] File lock detected (WinError 5). Closing running processes and retrying build...")
            stop_running_wifey_processes(log_fn=log_fn)
            prepare_output_file(exe_path, log_fn=log_fn)
            time.sleep(1.2)
            continue
        break

    if last_code != 0:
        raise RuntimeError(
            f"PyInstaller build failed with exit code {last_code}. "
            "Check the details log for more information."
        )
    if not os.path.exists(exe_path):
        raise RuntimeError(f"Compiled executable not found at {exe_path}")
    log_fn("[+] Compilation successful! Executable generated in dist/.")


def _try_git_pull(log_fn=print, status_fn=None):
    if not is_git_repo():
        log_fn("[!] Not a git repository (or git not found) — skipping source pull.")
        return False
    if status_fn:
        status_fn("Checking for source updates (git pull)...", 10)
    status = _run_hidden(["git", "status", "--porcelain"], cwd=BASE_DIR, capture_output=True, text=True)
    if status.returncode == 0 and (status.stdout or "").strip():
        log_fn("[!] Local uncommitted changes detected — skipping git pull to avoid overwriting your edits.")
        return False
    log_fn("[*] Pulling latest changes from git remote...")
    pull = _run_hidden(["git", "pull", "--ff-only"], cwd=BASE_DIR, capture_output=True, text=True)
    if pull.returncode == 0:
        out = (pull.stdout or "").strip()
        log_fn(f"[+] Git pull: {out.splitlines()[-1] if out else 'Already up to date.'}")
        return True
    err = (pull.stderr or pull.stdout or "git pull failed").strip().splitlines()[0]
    log_fn(f"[!] Could not pull updates ({err}) — continuing with local source files.")
    return False


# ---------------------------------------------------------------------------
# Pipelines: Install / Update / Uninstall
# ---------------------------------------------------------------------------
def execute_install_pipeline(
    log_fn=print,
    status_fn=None,
    create_desktop=True,
    create_start_menu=True,
    auto_launch=False,
):
    os_name = platform.system()
    log_fn("=" * 54)
    log_fn(f"  Installing {APP_NAME} ({os_name} / Python {platform.python_version()})")
    log_fn("=" * 54)

    if not check_python_version(silent=True):
        raise RuntimeError(f"Python 3.10 or higher is required (found {platform.python_version()}).")

    stop_running_wifey_processes(log_fn=log_fn)
    venv_python = ensure_venv_and_packages(log_fn=log_fn, status_fn=status_fn, upgrade_packages=False)
    ensure_config_files(log_fn=log_fn)

    exe_path = get_compiled_exe_path()
    _build_executable(venv_python, exe_path, clean=True, log_fn=log_fn, status_fn=status_fn)

    if status_fn:
        status_fn("Creating shortcuts...", 90)
    if create_desktop or create_start_menu:
        create_shortcuts(exe_path, desktop=create_desktop, start_menu=create_start_menu, log_fn=log_fn)

    if auto_launch:
        if status_fn:
            status_fn(f"Launching {APP_NAME}...", 96)
        launch_wifey_app(log_fn=log_fn)

    if status_fn:
        status_fn("Installation complete!", 100)
    log_fn(f"[SUCCESS] {APP_NAME} is installed and ready!")
    return {
        "action": "install",
        "exe_path": exe_path,
        "launched": bool(auto_launch),
        "notes": [
            f"Executable: {exe_path}",
            f"Virtual environment: {VENV_DIR}",
            "Shortcuts created" if (create_desktop or create_start_menu) else "No shortcuts created",
        ],
    }


def execute_update_pipeline(
    log_fn=print,
    status_fn=None,
    git_pull=True,
    upgrade_packages=True,
    clean_rebuild=False,
    refresh_shortcuts=True,
    auto_launch=False,
):
    os_name = platform.system()
    log_fn("=" * 54)
    log_fn(f"  Updating {APP_NAME} ({os_name} / Python {platform.python_version()})")
    log_fn("=" * 54)
    log_fn("[*] Preserving your databases, preferences, .env, cloud vault, and caches.")

    if not check_python_version(silent=True):
        raise RuntimeError(f"Python 3.10 or higher is required (found {platform.python_version()}).")

    stop_running_wifey_processes(log_fn=log_fn)

    pulled = False
    if git_pull:
        pulled = _try_git_pull(log_fn=log_fn, status_fn=status_fn)

    venv_python = ensure_venv_and_packages(
        log_fn=log_fn,
        status_fn=status_fn,
        upgrade_packages=upgrade_packages,
    )
    ensure_config_files(log_fn=log_fn)

    exe_path = get_compiled_exe_path()
    _build_executable(venv_python, exe_path, clean=clean_rebuild, log_fn=log_fn, status_fn=status_fn)

    if status_fn:
        status_fn("Updating shortcuts...", 90)
    if refresh_shortcuts:
        create_shortcuts(exe_path, desktop=True, start_menu=True, log_fn=log_fn)
        for _legacy in (
            os.path.join(os.path.expanduser("~"), "Desktop", "WiFeY Studio.lnk"),
            os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop", "WiFeY Studio.lnk"),
            os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "WiFeY Studio.lnk"),
        ):
            if _legacy and os.path.exists(_legacy):
                try:
                    os.remove(_legacy)
                    log_fn(f"[-] Removed legacy shortcut: {_legacy}")
                except Exception:
                    pass

    if auto_launch:
        if status_fn:
            status_fn(f"Launching updated {APP_NAME}...", 96)
        launch_wifey_app(log_fn=log_fn)

    if status_fn:
        status_fn("Update complete!", 100)
    log_fn(f"[SUCCESS] {APP_NAME} updated successfully!")
    notes = [
        f"Executable rebuilt: {exe_path}",
        "User data, fleets, preferences & cloud login were preserved.",
    ]
    if git_pull:
        notes.insert(0, "Source updated via git pull." if pulled else "Built from current local source files.")
    return {
        "action": "update",
        "exe_path": exe_path,
        "launched": bool(auto_launch),
        "notes": notes,
    }


def execute_uninstall_pipeline(
    log_fn=print,
    status_fn=None,
    remove_venv=True,
    wipe_user_data=False,
):
    log_fn("=" * 54)
    log_fn(f"  Removing {APP_NAME}")
    log_fn("=" * 54)
    if status_fn:
        status_fn(f"Closing running {APP_NAME} processes...", 15)
    stop_running_wifey_processes(log_fn=log_fn)

    os_name = platform.system()
    removed_items = []

    app_folders = ["build", "dist", "__pycache__"]
    if remove_venv:
        app_folders.append("venv")

    data_files = ["airlift_db.json", "airlift_db.json.tmp", "airlift_prefs.json", "airlift_prefs.json.tmp", "wifey_db.json", "wifey_prefs.json", ".env"]
    data_folders = ["build_cache", "core_cache", "sketch_source", ".wrangler", "cloud_vault", "webview_data"]

    if status_fn:
        status_fn("Removing application files and shortcuts...", 40)

    remove_shortcuts(log_fn=log_fn)

    for d in app_folders:
        path = os.path.join(BASE_DIR, d)
        if os.path.exists(path):
            try:
                if d == "venv" and os.name == "nt" and is_in_venv():
                    subprocess.Popen(f'cmd /c timeout /t 2 /nobreak > NUL & rmdir /s /q "{path}"', shell=True)
                    log_fn(f"[-] Scheduled folder deletion on exit: {d}")
                else:
                    shutil.rmtree(path)
                    log_fn(f"[-] Deleted folder: {d}")
                removed_items.append(d)
            except Exception as e:
                log_fn(f"[!] Could not delete folder {d}: {e}")

    if wipe_user_data:
        if status_fn:
            status_fn("Deleting user data, settings, and caches...", 72)
        for f in data_files:
            path = os.path.join(BASE_DIR, f)
            if os.path.exists(path):
                try:
                    os.remove(path)
                    log_fn(f"[-] Deleted: {f}")
                    removed_items.append(f)
                except Exception as e:
                    log_fn(f"[!] Could not delete {f}: {e}")
        for d in data_folders:
            path = os.path.join(BASE_DIR, d)
            if os.path.exists(path):
                try:
                    shutil.rmtree(path)
                    log_fn(f"[-] Deleted folder: {d}")
                    removed_items.append(d)
                except Exception as e:
                    log_fn(f"[!] Could not delete folder {d}: {e}")
        if os_name == "Windows":
            for folder in (
                os.path.join(os.environ.get("APPDATA", ""), "AirLift_Studio"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "AirLift_Studio"),
            ):
                if folder and os.path.exists(folder):
                    shutil.rmtree(folder, ignore_errors=True)
                    log_fn(f"[-] Deleted folder: {folder}")
                    removed_items.append(folder)

    if status_fn:
        status_fn("Uninstallation complete!", 100)
    log_fn(f"[SUCCESS] {APP_NAME} removal complete.")
    notes = [
        "Removed compiled executable, build artifacts, and shortcuts.",
    ]
    if remove_venv:
        notes.append("Removed Python virtual environment (venv).")
    if wipe_user_data:
        notes.append("Deleted all local databases, preferences, .env, and caches.")
    else:
        notes.append("Preserved your databases, preferences, .env, and caches.")
    notes.append("Source files (app.py, backend/, frontend/, etc.) were kept intact.")
    return {"action": "uninstall", "removed": removed_items, "notes": notes}


# ---------------------------------------------------------------------------
# CLI Fallback Mode
# ---------------------------------------------------------------------------
def run_cli_mode():
    check_python_version()
    if not is_in_venv():
        venv_py = ensure_venv_and_packages(log_fn=print)
        script_path = os.path.abspath(sys.argv[0])
        res = subprocess.run([venv_py, script_path, "--cli"])
        sys.exit(res.returncode)

    print("=" * 52)
    print(f"      {APP_NAME} Setup Wizard (CLI)")
    print("=" * 52)
    print("1. Install AirLift Studio")
    print("2. Update AirLift Studio (preserve data)")
    print("3. Delete / Uninstall AirLift Studio")
    print("4. Launch AirLift Studio")
    print("5. Open Documentation")
    print("6. Exit")

    choice = input("\nSelect an option [1-6]: ").strip()
    try:
        if choice == "1":
            execute_install_pipeline(log_fn=print, auto_launch=True)
        elif choice == "2":
            execute_update_pipeline(log_fn=print, auto_launch=True)
        elif choice == "3":
            wipe = input("Also delete all user data & databases? [y/N]: ").strip().lower() == "y"
            if wipe:
                confirm = input("Type 'DELETE' to confirm permanent data wipe: ").strip()
                if confirm != "DELETE":
                    print("[!] Cancelled.")
                    return
            execute_uninstall_pipeline(log_fn=print, remove_venv=True, wipe_user_data=wipe)
        elif choice == "4":
            launch_wifey_app(log_fn=print)
        elif choice == "5":
            ok, msg = open_docs_page("index.html")
            print(f"[{'+' if ok else 'ERROR'}] {msg}")
        else:
            print("Exiting...")
    except Exception as e:
        print(f"[ERROR] {e}")


# ---------------------------------------------------------------------------
# Genuine Classic Installer Wizard GUI with AirLift Teal Tint
# ---------------------------------------------------------------------------
def run_gui_mode(initial_mode=None):
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    import tkinter as tk
    from tkinter import ttk, messagebox, scrolledtext

    # Dark-slate AirLift Studio floating installer palette
    BG_WIN      = "#14161b"   # Main window canvas
    BG_CARD     = "#1a1c23"   # Raised card / surface
    BG_CARD_ALT = "#20232b"   # Hover / elevated surface
    BG_LOG      = "#0f1116"   # Monospace log console
    BG_FOOTER   = "#181a20"   # Bottom action bar
    BORDER      = "#2a2d37"
    BORDER_HI   = "#3b404e"
    TEAL        = "#00b4b6"   # Primary AirLift teal
    TEAL_DARK   = "#0e9395"
    TEAL_SOFT   = "#122b2e"
    TEAL_BORDER = "#1f5a5c"
    TEXT        = "#e4e7ef"
    MUTED       = "#8a92a4"
    WHITE       = "#f8fafc"
    GREEN       = "#34d399"
    GREEN_SOFT  = "#102821"
    DANGER      = "#f43f5e"
    DANGER_DARK = "#be123c"
    DANGER_SOFT = "#2a141a"
    DANGER_BDR  = "#5e2230"

    root = tk.Tk(className="airlift-studio-installer")
    root.title(f"{APP_NAME} Installer")
    root.configure(bg=BG_WIN)

    _ico_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "airlift.ico")
    _png_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "airlift-desktop-256.png")
    if not os.path.isfile(_png_path):
        _png_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "favicon.png")
    try:
        if os.name == "nt" and os.path.isfile(_ico_path):
            root.iconbitmap(_ico_path)
        if os.path.isfile(_png_path):
            root._airlift_win_icon = tk.PhotoImage(file=_png_path)
            root.iconphoto(True, root._airlift_win_icon)
    except Exception:
        pass

    # Crisp 52x52 header logo (uses Pillow LANCZOS when available, else integer subsample)
    _header_logo_img = None
    if os.path.isfile(_png_path):
        try:
            from PIL import Image, ImageTk
            _pil_img = Image.open(_png_path).convert("RGBA").resize((52, 52), Image.LANCZOS)
            _header_logo_img = ImageTk.PhotoImage(_pil_img)
        except Exception:
            try:
                _raw_logo = tk.PhotoImage(file=_png_path)
                _w = _raw_logo.width()
                if _w >= 120:
                    _factor = max(2, round(_w / 52))
                    _header_logo_img = _raw_logo.subsample(_factor, _factor)
                else:
                    _header_logo_img = _raw_logo
            except Exception:
                _header_logo_img = None
    if _header_logo_img is not None:
        root._airlift_header_logo = _header_logo_img

    # Compact centered horizontal landscape floating window (720x440, DPI-aware, never maximized)
    try:
        dpi_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        dpi_scale = 1.0
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    W = min(int(720 * dpi_scale), max(680, sw - 40))
    H = min(int(440 * dpi_scale), max(420, sh - 60))
    root.minsize(min(int(680 * dpi_scale), sw - 40), min(int(420 * dpi_scale), sh - 60))
    root.resizable(False, False)
    root.update_idletasks()
    sx = max(0, (sw - W) // 2)
    sy = max(0, (sh - H) // 2 - 12)
    root.geometry(f"{W}x{H}+{sx}+{sy}")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(
        "AirLift.Horizontal.TProgressbar",
        troughcolor="#20232b",
        background=TEAL,
        bordercolor=BORDER,
        lightcolor=TEAL,
        darkcolor=TEAL_DARK,
        thickness=8,
    )
    style.configure(
        "AirLiftDanger.Horizontal.TProgressbar",
        troughcolor="#2a1a1f",
        background=DANGER,
        bordercolor=DANGER_BDR,
        lightcolor=DANGER,
        darkcolor=DANGER_DARK,
        thickness=8,
    )

    # --- Shared Wizard State ---
    log_queue = queue.Queue()
    state = {
        "page": "welcome",         # welcome | options | progress | finish
        "mode": "install",         # install | update | uninstall
        "busy": False,
        "result": None,
        "log_lines": [],
    }

    var_desktop = tk.BooleanVar(value=True)
    var_startmenu = tk.BooleanVar(value=True)
    var_autolaunch = tk.BooleanVar(value=True)
    var_git_pull = tk.BooleanVar(value=is_git_repo())
    var_upgrade_pkgs = tk.BooleanVar(value=True)
    var_clean_rebuild = tk.BooleanVar(value=False)
    var_refresh_sc = tk.BooleanVar(value=True)
    var_rm_venv = tk.BooleanVar(value=True)
    var_wipe_data = tk.BooleanVar(value=False)
    var_delete_confirm = tk.StringVar(value="")
    var_finish_launch = tk.BooleanVar(value=True)
    var_status = tk.StringVar(value="Preparing...")
    var_pct = tk.StringVar(value="0%")

    def push_log(msg):
        log_queue.put(("log", str(msg)))

    def push_status(text, pct=None):
        log_queue.put(("status", (text, pct)))

    # --- Graphical Elevation Helper (pkexec first, masked password modal -> sudo -S stdin fallback) ---
    def prompt_masked_password(reason="Administrator privileges are required to continue."):
        """Displays a themed masked password dialog and returns the entered string (or None if cancelled)."""
        pw_holder = {"value": None}
        dlg = tk.Toplevel(root)
        dlg.title("Authentication Required")
        dlg.configure(bg=BG_WIN)
        dlg.resizable(False, False)
        dlg.transient(root)

        dw, dh = 400, 210
        dlg.update_idletasks()
        px = root.winfo_x() + max(0, (root.winfo_width() - dw) // 2)
        py = root.winfo_y() + max(0, (root.winfo_height() - dh) // 2)
        dlg.geometry(f"{dw}x{dh}+{max(0, px)}+{max(0, py)}")

        body = tk.Frame(dlg, bg=BG_WIN, padx=22, pady=18)
        body.pack(fill="both", expand=True)

        tk.Label(body, text="Administrator Password Required", font=("Segoe UI", 11, "bold"), bg=BG_WIN, fg=WHITE, anchor="w").pack(fill="x")
        tk.Label(body, text=reason, font=("Segoe UI", 8), bg=BG_WIN, fg=MUTED, anchor="w", wraplength=356, justify="left").pack(fill="x", pady=(4, 12))

        pw_var = tk.StringVar()
        ent = tk.Entry(
            body,
            textvariable=pw_var,
            show="•",
            bg=BG_LOG,
            fg=WHITE,
            insertbackground=TEAL,
            relief="flat",
            highlightbackground="#334155",
            highlightcolor=TEAL,
            highlightthickness=1,
            font=("Segoe UI", 10),
        )
        ent.pack(fill="x", ipady=5)
        ent.focus_set()

        btn_row = tk.Frame(body, bg=BG_WIN)
        btn_row.pack(fill="x", pady=(16, 0))

        def _submit(_e=None):
            pw_holder["value"] = pw_var.get()
            pw_var.set("")
            dlg.destroy()

        def _cancel(_e=None):
            pw_holder["value"] = None
            pw_var.set("")
            dlg.destroy()

        ent.bind("<Return>", _submit)
        dlg.bind("<Escape>", _cancel)
        dlg.protocol("WM_DELETE_WINDOW", _cancel)

        mk_footer_btn(btn_row, "Cancel", _cancel).pack(side="right", padx=(8, 0))
        mk_footer_btn(btn_row, "Continue", _submit, primary=True).pack(side="right")

        dlg.grab_set()
        root.wait_window(dlg)
        return pw_holder["value"]

    def run_privileged_command(cmd, reason="Administrator privileges are required to install system packages."):
        """Runs a privileged command using pkexec (Linux GUI), masked sudo -S stdin fallback, osascript (macOS), or direct root."""
        os_name = platform.system()
        if os_name == "Linux":
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
                return res.returncode, (res.stderr or res.stdout or "").strip()

            if shutil.which("sudo"):
                if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
                    res = subprocess.run(["sudo", "-n"] + cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
                    return res.returncode, (res.stderr or res.stdout or "").strip()

            has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
            if has_display and shutil.which("pkexec"):
                res = subprocess.run(["pkexec"] + cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
                if res.returncode == 126:
                    return 126, "Authentication cancelled."
                if res.returncode != 127:
                    return res.returncode, (res.stderr or res.stdout or "").strip()

            if shutil.which("sudo"):
                pwd = prompt_masked_password(reason)
                if pwd is None:
                    return 126, "Authentication cancelled."
                try:
                    res = subprocess.run(
                        ["sudo", "-S", "-p", ""] + cmd,
                        input=pwd + "\n",
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    return res.returncode, (res.stderr or res.stdout or "").strip()
                finally:
                    pwd = ""
            return 127, "No elevation tool (pkexec/sudo) available."

        if os_name == "Darwin":
            import shlex
            escaped = " ".join(shlex.quote(str(a)) for a in cmd).replace("\\", "\\\\").replace('"', '\\"')
            res = subprocess.run(
                ["osascript", "-e", f'do shell script "{escaped}" with administrator privileges'],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            return res.returncode, (res.stderr or res.stdout or "").strip()

        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return res.returncode, (res.stderr or res.stdout or "").strip()

    # Keep references accessible for privileged helper tests and callbacks
    root._prompt_masked_password = prompt_masked_password
    root._run_privileged_command = run_privileged_command

    # --- Persistent Top Brand Header ---
    header = tk.Frame(root, bg=BG_CARD, padx=22, pady=12)
    header.pack(side="top", fill="x")
    tk.Frame(root, bg=BORDER, height=1).pack(side="top", fill="x")

    if _header_logo_img is not None:
        tk.Label(header, image=_header_logo_img, bg=BG_CARD, bd=0).pack(side="left", padx=(0, 14))
    else:
        _fallback_c = tk.Canvas(header, width=48, height=48, bg=TEAL_SOFT, highlightthickness=1, highlightbackground=TEAL_BORDER)
        _fallback_c.pack(side="left", padx=(0, 14))
        _fallback_c.create_text(24, 24, text="AL", fill=TEAL, font=("Segoe UI", 14, "bold"))

    hdr_text = tk.Frame(header, bg=BG_CARD)
    hdr_text.pack(side="left", fill="x", expand=True)

    title_row = tk.Frame(hdr_text, bg=BG_CARD)
    title_row.pack(anchor="w")
    tk.Label(title_row, text="AirLift", font=("Segoe UI", 17, "bold"), bg=BG_CARD, fg=TEAL).pack(side="left")
    tk.Label(title_row, text=" Studio", font=("Segoe UI", 17, "bold"), bg=BG_CARD, fg=WHITE).pack(side="left")
    tk.Label(
        title_row,
        text=f"v{APP_VERSION}",
        font=("Consolas", 8, "bold"),
        bg=TEAL_SOFT,
        fg=TEAL,
        padx=7,
        pady=2,
        highlightbackground=TEAL_BORDER,
        highlightthickness=1,
    ).pack(side="left", padx=(10, 0), pady=(3, 0))

    hdr_subtitle = tk.StringVar(value="OTA IDE & Fleet Manager for ESP32 / ESP8266")
    tk.Label(hdr_text, textvariable=hdr_subtitle, font=("Segoe UI", 9), bg=BG_CARD, fg=MUTED, anchor="w").pack(anchor="w", pady=(2, 0))

    # --- Pack footer FIRST with side="bottom" so action buttons are always visible ---
    footer = tk.Frame(root, bg=BG_FOOTER)
    footer.pack(side="bottom", fill="x")
    tk.Frame(root, bg=BORDER, height=1).pack(side="bottom", fill="x")

    footer_inner = tk.Frame(footer, bg=BG_FOOTER, padx=22, pady=10)
    footer_inner.pack(fill="x")

    footer_left = tk.Label(
        footer_inner,
        text=f"Python {platform.python_version()}  •  {platform.system()}",
        font=("Consolas", 8),
        bg=BG_FOOTER,
        fg=MUTED,
    )
    footer_left.pack(side="left")

    footer_btns = tk.Frame(footer_inner, bg=BG_FOOTER)
    footer_btns.pack(side="right")

    content_host = tk.Frame(root, bg=BG_WIN, padx=22, pady=12)
    content_host.pack(side="top", fill="both", expand=True)

    def mk_footer_btn(parent, text, cmd, primary=False, danger=False, width=10):
        bg = TEAL if primary else (DANGER if danger else BG_CARD_ALT)
        fg = "#0b1417" if primary else (WHITE if danger else TEXT)
        abg = "#00c8ca" if primary else (DANGER_DARK if danger else "#2a2e39")
        bdr = TEAL if primary else (DANGER_DARK if danger else BORDER_HI)
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=abg,
            activeforeground=fg,
            disabledforeground="#586073",
            relief="flat",
            highlightbackground=bdr,
            highlightthickness=1,
            font=("Segoe UI", 9, "bold" if (primary or danger) else "normal"),
            cursor="hand2",
            padx=max(16, width + 6),
            pady=7,
            bd=0,
        )

    refs = {}

    def clear_host():
        for w in content_host.winfo_children():
            w.destroy()
        for w in footer_btns.winfo_children():
            w.destroy()
        refs.clear()

    def make_mode_row(parent, title, desc, mode_key, accent=TEAL, soft=TEAL_SOFT, border_hi=TEAL, recommended=False):
        card = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, cursor="hand2")
        card.pack(fill="x", pady=4)
        inner = tk.Frame(card, bg=BG_CARD, padx=14, pady=8, cursor="hand2")
        inner.pack(fill="x")

        bar = tk.Frame(inner, bg=accent, width=3)
        bar.pack(side="left", fill="y", padx=(0, 12))

        txt = tk.Frame(inner, bg=BG_CARD, cursor="hand2")
        txt.pack(side="left", fill="both", expand=True)

        top = tk.Frame(txt, bg=BG_CARD, cursor="hand2")
        top.pack(fill="x")
        lbl_title = tk.Label(top, text=title, font=("Segoe UI", 10, "bold"), bg=BG_CARD, fg=WHITE, cursor="hand2")
        lbl_title.pack(side="left")
        badge = None
        if recommended:
            badge = tk.Label(
                top,
                text="RECOMMENDED",
                font=("Segoe UI", 7, "bold"),
                bg=soft,
                fg=accent,
                padx=6,
                pady=1,
                cursor="hand2",
            )
            badge.pack(side="left", padx=(8, 0))
        lbl_desc = tk.Label(txt, text=desc, font=("Segoe UI", 8), bg=BG_CARD, fg=MUTED, anchor="w", cursor="hand2")
        lbl_desc.pack(fill="x", pady=(2, 0))

        arrow = tk.Label(inner, text="›", font=("Segoe UI", 15, "bold"), bg=BG_CARD, fg=accent, cursor="hand2")
        arrow.pack(side="right", padx=(8, 2))

        all_bg = (inner, txt, top, lbl_title, lbl_desc, arrow)

        def on_enter(_e):
            card.config(highlightbackground=border_hi)
            for w in all_bg:
                w.config(bg=soft)

        def on_leave(_e):
            card.config(highlightbackground=BORDER)
            for w in all_bg:
                w.config(bg=BG_CARD)

        def on_click(_e):
            state["mode"] = mode_key
            show_options_page()

        for w in (card, inner, bar, txt, top, lbl_title, lbl_desc, arrow, *([badge] if badge else [])):
            w.bind("<Enter>", on_enter)
            w.bind("<Leave>", on_leave)
            w.bind("<Button-1>", on_click)

    # -----------------------------------------------------------------------
    # PAGE 1: Welcome / Action Picker
    # -----------------------------------------------------------------------
    def show_welcome_page():
        state["page"] = "welcome"
        clear_host()
        hdr_subtitle.set("OTA IDE & Fleet Manager for ESP32 / ESP8266")

        exe_info = get_exe_info()
        installed = exe_info is not None

        status_bg = GREEN_SOFT if installed else TEAL_SOFT
        status_fg = GREEN if installed else TEAL
        status_txt = (
            f"Installed  •  {exe_info['size_mb']:.1f} MB  •  Built {exe_info['modified']}"
            if installed
            else "Ready for first-time setup"
        )
        tk.Label(
            content_host,
            text=f"  {status_txt}  ",
            font=("Segoe UI", 8, "bold"),
            bg=status_bg,
            fg=status_fg,
            pady=4,
            highlightbackground=BORDER,
            highlightthickness=1,
        ).pack(anchor="w", pady=(0, 12))

        make_mode_row(
            content_host,
            "Install AirLift Studio",
            "Set up Python environment, install packages, build app & add shortcuts.",
            "install",
            accent=TEAL, soft=TEAL_SOFT, border_hi=TEAL,
            recommended=not installed,
        )
        make_mode_row(
            content_host,
            "Update AirLift Studio",
            "Rebuild desktop app & refresh dependencies — keeps your fleets & settings.",
            "update",
            accent=TEAL, soft=TEAL_SOFT, border_hi=TEAL,
            recommended=installed,
        )
        make_mode_row(
            content_host,
            "Uninstall AirLift Studio",
            "Remove app, shortcuts, venv, and optionally delete saved local data.",
            "uninstall",
            accent=DANGER, soft=DANGER_SOFT, border_hi=DANGER_BDR,
        )

        util_row = tk.Frame(content_host, bg=BG_WIN)
        util_row.pack(fill="x", pady=(14, 0))

        if installed or os.path.exists(get_venv_python()):
            lnk_launch = tk.Label(
                util_row,
                text="▶  Launch AirLift Studio",
                font=("Segoe UI", 9, "bold"),
                bg=BG_WIN,
                fg=GREEN,
                cursor="hand2",
            )
            lnk_launch.pack(side="left")
            lnk_launch.bind("<Button-1>", lambda _e: launch_wifey_app(log_fn=print))

        if os.path.exists(os.path.join(DOCS_DIR, "index.html")):
            lnk_docs = tk.Label(
                util_row,
                text="Setup Guide",
                font=("Segoe UI", 9, "underline"),
                bg=BG_WIN,
                fg=TEAL,
                cursor="hand2",
            )
            lnk_docs.pack(side="right")
            lnk_docs.bind("<Button-1>", lambda _e: open_docs_page("index.html"))

        free_gb = get_free_disk_gb()
        disk_note = f"{free_gb:.1f} GB free" if free_gb is not None else "Disk N/A"
        tk.Label(
            content_host,
            text=f"{BASE_DIR}  •  {disk_note}",
            font=("Consolas", 7),
            bg=BG_WIN,
            fg=MUTED,
            anchor="w",
        ).pack(side="bottom", fill="x")

        mk_footer_btn(footer_btns, "Close", on_close).pack(side="right")

    # -----------------------------------------------------------------------
    # PAGE 2: Mode-Specific Options
    # -----------------------------------------------------------------------
    def show_options_page():
        state["page"] = "options"
        mode = state["mode"]
        clear_host()

        if mode == "install":
            hdr_subtitle.set("Configure shortcuts and install options.")
        elif mode == "update":
            hdr_subtitle.set("Update app while keeping your fleets, devices, and settings.")
        else:
            hdr_subtitle.set("Choose which components to remove from this computer.")

        def mk_soft_checkbox(parent, text, var, sub=None, enabled=True, fg="#e2e8f0", row_bg=BG_CARD, with_card_border=True, grid_pos=None):
            """Eye-friendly dark checkbox row with zero harsh pure-white outlines or focus rings."""
            container = tk.Frame(
                parent,
                bg=row_bg,
                highlightbackground="#2b3342" if with_card_border else row_bg,
                highlightthickness=1 if with_card_border else 0,
                padx=10 if with_card_border else 0,
                pady=5 if with_card_border else 2,
                cursor="hand2" if enabled else "arrow",
            )
            if grid_pos is not None:
                r_idx, c_idx, c_span = grid_pos
                container.grid(row=r_idx, column=c_idx, columnspan=c_span, sticky="ew", padx=3, pady=3)
            else:
                container.pack(fill="x", pady=2)

            box_canvas = tk.Canvas(
                container,
                width=18,
                height=18,
                bg=row_bg,
                highlightthickness=0,
                bd=0,
                takefocus=1 if enabled else 0,
                cursor="hand2" if enabled else "arrow",
            )
            box_canvas.pack(side="left", anchor="n", pady=(1, 0))

            text_col = tk.Frame(container, bg=row_bg, cursor="hand2" if enabled else "arrow")
            text_col.pack(side="left", fill="x", expand=True, padx=(9, 0))

            lbl_main = tk.Label(
                text_col,
                text=text,
                bg=row_bg,
                fg=fg if enabled else "#64748b",
                font=("Segoe UI", 9, "bold" if sub else "normal"),
                anchor="w",
                justify="left",
                cursor="hand2" if enabled else "arrow",
            )
            lbl_main.pack(fill="x")

            lbl_sub = None
            if sub:
                lbl_sub = tk.Label(
                    text_col,
                    text=sub,
                    bg=row_bg,
                    fg="#94a3b8",
                    font=("Segoe UI", 8),
                    anchor="w",
                    wraplength=455,
                    justify="left",
                    cursor="hand2" if enabled else "arrow",
                )
                lbl_sub.pack(fill="x", pady=(1, 0))

            cb_state = {"cmd": None, "focused": False, "hover": False}

            def _draw_box(*_args):
                if not box_canvas.winfo_exists():
                    return
                box_canvas.delete("all")
                checked = bool(var.get())
                if not enabled:
                    fill_c = "#151922"
                    bdr_c = "#28303e"
                    tick_c = "#475569"
                elif checked:
                    fill_c = "#0d9488"
                    bdr_c = "#2dd4bf" if cb_state["focused"] else "#14b8a6"
                    tick_c = "#0b1417"
                else:
                    fill_c = "#111827"
                    bdr_c = "#2dd4bf" if cb_state["focused"] else ("#475569" if cb_state["hover"] else "#334155")
                    tick_c = ""
                if cb_state["focused"] and enabled:
                    box_canvas.create_rectangle(1, 1, 17, 17, outline="#1f6f6a", width=1)
                box_canvas.create_rectangle(2, 2, 16, 16, fill=fill_c, outline=bdr_c, width=1)
                if checked and tick_c:
                    box_canvas.create_line(5, 9, 8, 12, 13, 6, fill=tick_c, width=2, capstyle="round", joinstyle="round")

            def _set_bg(bg_val):
                for w in (container, box_canvas, text_col, lbl_main, *([lbl_sub] if lbl_sub else [])):
                    if w.winfo_exists():
                        w.config(bg=bg_val)

            def _toggle(_e=None):
                if not enabled:
                    return
                var.set(not var.get())
                _draw_box()
                if cb_state["cmd"]:
                    cb_state["cmd"]()

            def _on_enter(_e=None):
                if not enabled:
                    return
                cb_state["hover"] = True
                if with_card_border:
                    _set_bg("#1f242f")
                    container.config(highlightbackground="#334155")
                _draw_box()

            def _on_leave(_e=None):
                cb_state["hover"] = False
                if with_card_border:
                    _set_bg(row_bg)
                    container.config(highlightbackground="#2b3342")
                _draw_box()

            def _on_focus_in(_e=None):
                cb_state["focused"] = True
                _draw_box()

            def _on_focus_out(_e=None):
                cb_state["focused"] = False
                _draw_box()

            class _SoftCheckHandle:
                def config(self, command=None, **_kw):
                    if command is not None:
                        cb_state["cmd"] = command

            prev_tid = getattr(var, "_soft_cb_tid", None)
            if prev_tid:
                try:
                    var.trace_remove("write", prev_tid)
                except Exception:
                    pass
            setattr(var, "_soft_cb_tid", var.trace_add("write", _draw_box))

            for w in (container, box_canvas, text_col, lbl_main, *([lbl_sub] if lbl_sub else [])):
                w.bind("<Button-1>", _toggle)
                w.bind("<Enter>", _on_enter)
                w.bind("<Leave>", _on_leave)
            box_canvas.bind("<FocusIn>", _on_focus_in)
            box_canvas.bind("<FocusOut>", _on_focus_out)
            box_canvas.bind("<space>", _toggle)
            box_canvas.bind("<Return>", _toggle)

            _draw_box()
            return _SoftCheckHandle()

        def mk_check(parent, text, var, sub=None, enabled=True, fg="#e2e8f0", grid_pos=None):
            return mk_soft_checkbox(parent, text, var, sub=sub, enabled=enabled, fg=fg, row_bg=BG_CARD, with_card_border=True, grid_pos=grid_pos)

        if mode in ("install", "update"):
            path_box = tk.Frame(content_host, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=6)
            path_box.pack(fill="x", pady=(0, 8))
            tk.Label(path_box, text="APPLICATION FOLDER", font=("Segoe UI", 7, "bold"), bg=BG_CARD, fg=MUTED).pack(anchor="w")
            tk.Label(path_box, text=BASE_DIR, font=("Consolas", 8), bg=BG_CARD, fg=TEXT, anchor="w").pack(fill="x", pady=(1, 0))

        opt_card = tk.Frame(content_host, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=8)
        opt_card.pack(fill="x")

        if mode == "install":
            opt_card.columnconfigure(0, weight=1, uniform="opt")
            opt_card.columnconfigure(1, weight=1, uniform="opt")
            mk_check(opt_card, "Create Desktop shortcut", var_desktop, grid_pos=(0, 0, 1))
            if platform.system() == "Windows":
                mk_check(opt_card, "Create Start Menu shortcut", var_startmenu, grid_pos=(0, 1, 1))
                mk_check(opt_card, f"Launch {APP_NAME} when finished", var_autolaunch, grid_pos=(1, 0, 2))
            else:
                mk_check(opt_card, f"Launch {APP_NAME} when finished", var_autolaunch, grid_pos=(0, 1, 1))

            free_gb = get_free_disk_gb()
            py_ok = check_python_version(silent=True)
            info = tk.Frame(content_host, bg=TEAL_SOFT, highlightbackground=TEAL_BORDER, highlightthickness=1, padx=12, pady=7)
            info.pack(fill="x", pady=(8, 0))
            tk.Label(
                info,
                text=(
                    f"Python {platform.python_version()} ({'OK' if py_ok else 'Needs 3.10+'})  •  "
                    f"Venv: {'Found' if os.path.exists(get_venv_python()) else 'New'}  •  "
                    f"Free: {f'{free_gb:.1f} GB' if free_gb is not None else 'N/A'}"
                ),
                font=("Segoe UI", 8, "bold" if not py_ok else "normal"),
                bg=TEAL_SOFT,
                fg=DANGER if not py_ok else TEXT,
                anchor="w",
            ).pack(fill="x")

            btn_go = mk_footer_btn(footer_btns, "Install", start_operation, primary=True)
            if not py_ok:
                btn_go.config(state="disabled")

        elif mode == "update":
            git_ok = is_git_repo()
            if not git_ok:
                var_git_pull.set(False)
            opt_card.columnconfigure(0, weight=1, uniform="opt")
            opt_card.columnconfigure(1, weight=1, uniform="opt")
            mk_check(opt_card, "Pull latest source updates (git pull)", var_git_pull, enabled=git_ok, grid_pos=(0, 0, 1))
            mk_check(opt_card, "Upgrade Python packages", var_upgrade_pkgs, grid_pos=(0, 1, 1))
            mk_check(opt_card, "Clean rebuild (clear cache)", var_clean_rebuild, grid_pos=(1, 0, 1))
            mk_check(opt_card, "Refresh Desktop shortcuts", var_refresh_sc, grid_pos=(1, 1, 1))
            mk_check(opt_card, f"Launch {APP_NAME} after update", var_autolaunch, grid_pos=(2, 0, 2))

            keep_note = tk.Frame(content_host, bg=GREEN_SOFT, highlightbackground="#1f5c45", highlightthickness=1, padx=12, pady=6)
            keep_note.pack(fill="x", pady=(8, 0))
            tk.Label(
                keep_note,
                text="Safe Update: Fleets, devices, login, settings, and caches are preserved.",
                font=("Segoe UI", 8),
                bg=GREEN_SOFT,
                fg=GREEN,
                anchor="w",
            ).pack(fill="x")

            btn_go = mk_footer_btn(footer_btns, "Update", start_operation, primary=True)

        else:
            locked_var = tk.BooleanVar(value=True)
            mk_check(opt_card, "Remove compiled app, build artifacts & shortcuts", locked_var, enabled=False)
            mk_check(opt_card, "Remove Python virtual environment (venv)", var_rm_venv)
            chk_wipe = mk_check(
                opt_card,
                "Delete all user data, databases, settings & caches",
                var_wipe_data,
                sub="Removes airlift_db.json, airlift_prefs.json, .env, cloud_vault, and caches.",
                fg=DANGER,
            )

            warn_box = tk.Frame(content_host, bg=DANGER_SOFT, highlightbackground=DANGER_BDR, highlightthickness=1, padx=12, pady=8)
            warn_box.pack(fill="x", pady=(10, 0))
            tk.Label(
                warn_box,
                text="Source files (app.py, backend/, frontend/) are never deleted.",
                font=("Segoe UI", 8),
                bg=DANGER_SOFT,
                fg=DANGER,
                anchor="w",
            ).pack(fill="x")

            confirm_frame = tk.Frame(warn_box, bg=DANGER_SOFT)
            tk.Label(confirm_frame, text="Type DELETE to confirm:", font=("Segoe UI", 8, "bold"), bg=DANGER_SOFT, fg=DANGER).pack(side="left", padx=(0, 8))
            tk.Entry(
                confirm_frame,
                textvariable=var_delete_confirm,
                font=("Consolas", 9, "bold"),
                width=12,
                bg=BG_LOG,
                fg=DANGER,
                insertbackground=DANGER,
                relief="flat",
                highlightbackground=DANGER_BDR,
                highlightthickness=1,
            ).pack(side="left")

            btn_go = mk_footer_btn(footer_btns, "Uninstall", start_operation, danger=True)

            def sync_uninstall_guard(*_args):
                if not confirm_frame.winfo_exists() or not btn_go.winfo_exists():
                    return
                if var_wipe_data.get():
                    confirm_frame.pack(fill="x", pady=(6, 0))
                    ok = var_delete_confirm.get().strip() == "DELETE"
                    btn_go.config(state="normal" if ok else "disabled")
                else:
                    confirm_frame.pack_forget()
                    btn_go.config(state="normal")

            for _var, _attr in ((var_wipe_data, "_wipe_trace"), (var_delete_confirm, "_del_trace")):
                prev_tid = getattr(_var, _attr, None)
                if prev_tid:
                    try:
                        _var.trace_remove("write", prev_tid)
                    except Exception:
                        pass
                setattr(_var, _attr, _var.trace_add("write", sync_uninstall_guard))
            chk_wipe.config(command=sync_uninstall_guard)
            var_delete_confirm.set("")
            sync_uninstall_guard()

        mk_footer_btn(footer_btns, "Close", on_close).pack(side="right", padx=(8, 0))
        btn_go.pack(side="right", padx=(8, 0))
        mk_footer_btn(footer_btns, "Back", show_welcome_page).pack(side="right")

    # -----------------------------------------------------------------------
    # PAGE 3: Compact Progress + Always-Visible Auto-Scrolling Log
    # -----------------------------------------------------------------------
    def show_progress_page():
        state["page"] = "progress"
        mode = state["mode"]
        clear_host()

        subtitles = {
            "install": "Installing AirLift Studio — this may take a minute.",
            "update": "Updating AirLift Studio — your data is preserved.",
            "uninstall": "Removing selected AirLift Studio components.",
        }
        hdr_subtitle.set(subtitles[mode])

        row_top = tk.Frame(content_host, bg=BG_WIN)
        row_top.pack(fill="x", pady=(2, 6))
        tk.Label(row_top, textvariable=var_status, font=("Segoe UI", 9, "bold"), bg=BG_WIN, fg=WHITE).pack(side="left")
        tk.Label(
            row_top,
            textvariable=var_pct,
            font=("Consolas", 9, "bold"),
            bg=BG_WIN,
            fg=DANGER if mode == "uninstall" else TEAL,
        ).pack(side="right")

        pb_style = "AirLiftDanger.Horizontal.TProgressbar" if mode == "uninstall" else "AirLift.Horizontal.TProgressbar"
        pb = ttk.Progressbar(content_host, style=pb_style, mode="determinate", maximum=100, value=4)
        pb.pack(fill="x", pady=(0, 12))
        refs["pb"] = pb

        log_hdr = tk.Frame(content_host, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        log_hdr.pack(fill="x")
        tk.Label(log_hdr, text="ACTIVITY LOG", font=("Consolas", 7, "bold"), bg=BG_CARD, fg=MUTED, padx=10, pady=4).pack(side="left")
        tk.Button(
            log_hdr,
            text="Copy",
            command=lambda: (root.clipboard_clear(), root.clipboard_append("\n".join(state["log_lines"])), var_status.set("Log copied to clipboard.")),
            bg=BG_CARD,
            fg=TEAL,
            activebackground=BG_CARD_ALT,
            activeforeground=TEAL,
            relief="flat",
            font=("Segoe UI", 8),
            cursor="hand2",
            padx=10,
        ).pack(side="right")

        log_widget = scrolledtext.ScrolledText(
            content_host,
            bg=BG_LOG,
            fg=TEXT,
            font=("Consolas", 8),
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            wrap="word",
            height=7,
            state="disabled",
            padx=8,
            pady=6,
        )
        log_widget.pack(fill="both", expand=True)
        log_widget.tag_config("ok", foreground=GREEN)
        log_widget.tag_config("err", foreground="#fb7185")
        log_widget.tag_config("warn", foreground="#fbbf24")
        log_widget.tag_config("info", foreground="#38bdf8")
        refs["log"] = log_widget

        for line in state["log_lines"]:
            _insert_log_line(log_widget, line)

        btn_cancel = mk_footer_btn(footer_btns, "Close", on_close)
        btn_cancel.config(state="disabled")
        btn_cancel.pack(side="right")

    # -----------------------------------------------------------------------
    # PAGE 4: Finish / Summary
    # -----------------------------------------------------------------------
    def show_finish_page(level, payload):
        state["page"] = "finish"
        mode = state["mode"]
        clear_host()

        if level == "ok":
            titles = {
                "install": f"{APP_NAME} Installed",
                "update": f"{APP_NAME} Updated",
                "uninstall": f"{APP_NAME} Removed",
            }
            heading = titles[mode]
            heading_fg = GREEN
            hdr_subtitle.set("Operation completed successfully.")
            notes = payload.get("notes", []) if isinstance(payload, dict) else []
            already_launched = bool(payload.get("launched")) if isinstance(payload, dict) else False
        else:
            heading = "Setup Failed"
            heading_fg = DANGER
            hdr_subtitle.set("Review the error below or retry.")
            notes = [str(payload)]
            already_launched = True

        tk.Label(content_host, text=heading, font=("Segoe UI", 15, "bold"), bg=BG_WIN, fg=heading_fg, anchor="w").pack(fill="x", pady=(4, 10))

        box_bg = BG_CARD if level == "ok" else DANGER_SOFT
        box_bdr = BORDER if level == "ok" else DANGER_BDR
        summary = tk.Frame(content_host, bg=box_bg, highlightbackground=box_bdr, highlightthickness=1, padx=14, pady=12)
        summary.pack(fill="x")
        for note in notes:
            bullet = "✓  " if level == "ok" else "✕  "
            tk.Label(
                summary,
                text=f"{bullet}{note}",
                font=("Segoe UI", 9),
                bg=box_bg,
                fg=TEXT if level == "ok" else "#fda4af",
                anchor="w",
                wraplength=490,
                justify="left",
            ).pack(fill="x", pady=2)

        offer_launch = (level == "ok" and mode in ("install", "update") and not already_launched)
        if offer_launch:
            var_finish_launch.set(True)
            launch_row = tk.Frame(content_host, bg=BG_WIN, cursor="hand2")
            launch_row.pack(anchor="w", pady=(14, 0))
            launch_cb = tk.Canvas(launch_row, width=18, height=18, bg=BG_WIN, highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
            launch_cb.pack(side="left", padx=(0, 8))
            launch_lbl = tk.Label(launch_row, text=f"Launch {APP_NAME} now", bg=BG_WIN, fg="#e2e8f0", font=("Segoe UI", 9, "bold"), cursor="hand2")
            launch_lbl.pack(side="left")

            def _draw_launch_cb(*_a):
                if not launch_cb.winfo_exists():
                    return
                launch_cb.delete("all")
                if var_finish_launch.get():
                    launch_cb.create_rectangle(2, 2, 16, 16, fill="#0d9488", outline="#14b8a6", width=1)
                    launch_cb.create_line(5, 9, 8, 12, 13, 6, fill="#0b1417", width=2, capstyle="round", joinstyle="round")
                else:
                    launch_cb.create_rectangle(2, 2, 16, 16, fill="#111827", outline="#334155", width=1)

            def _toggle_launch(_e=None):
                var_finish_launch.set(not var_finish_launch.get())
                _draw_launch_cb()

            for _w in (launch_row, launch_cb, launch_lbl):
                _w.bind("<Button-1>", _toggle_launch)
            launch_cb.bind("<space>", _toggle_launch)
            _draw_launch_cb()

        lnk_log = tk.Label(
            content_host,
            text="Copy full setup log to clipboard",
            font=("Segoe UI", 8, "underline"),
            bg=BG_WIN,
            fg=TEAL,
            cursor="hand2",
        )
        lnk_log.pack(side="bottom", anchor="w")
        lnk_log.bind(
            "<Button-1>",
            lambda _e: (root.clipboard_clear(), root.clipboard_append("\n".join(state["log_lines"])), messagebox.showinfo("Copied", "Setup log copied to clipboard.")),
        )

        def on_finish():
            if offer_launch and var_finish_launch.get():
                launch_wifey_app(log_fn=print)
            root.destroy()

        if level == "ok":
            if offer_launch:
                mk_footer_btn(footer_btns, "Close", root.destroy).pack(side="right", padx=(8, 0))
                mk_footer_btn(footer_btns, "Launch AirLift Studio", on_finish, primary=True).pack(side="right")
            else:
                mk_footer_btn(footer_btns, "Close", on_finish, primary=True).pack(side="right")
        else:
            mk_footer_btn(footer_btns, "Close", root.destroy).pack(side="right", padx=(8, 0))
            mk_footer_btn(footer_btns, "Retry", start_operation, primary=True).pack(side="right", padx=(8, 0))
            mk_footer_btn(footer_btns, "Back", show_welcome_page).pack(side="right")

    # -----------------------------------------------------------------------
    # Worker Execution & Log Polling
    # -----------------------------------------------------------------------
    def _insert_log_line(widget, line):
        tag = ""
        if "[SUCCESS]" in line or "[+]" in line:
            tag = "ok"
        elif "[ERROR]" in line:
            tag = "err"
        elif "[!]" in line or "[WARNING]" in line:
            tag = "warn"
        elif "[*]" in line:
            tag = "info"
        widget.config(state="normal")
        widget.insert("end", line + "\n", tag)
        widget.see("end")
        widget.config(state="disabled")

    def start_operation():
        if state["busy"]:
            return
        mode = state["mode"]
        state["busy"] = True
        state["log_lines"] = []
        var_status.set("Starting...")
        var_pct.set("4%")
        show_progress_page()

        def worker():
            try:
                if mode == "install":
                    res = execute_install_pipeline(
                        log_fn=push_log,
                        status_fn=push_status,
                        create_desktop=var_desktop.get(),
                        create_start_menu=var_startmenu.get(),
                        auto_launch=var_autolaunch.get(),
                    )
                elif mode == "update":
                    res = execute_update_pipeline(
                        log_fn=push_log,
                        status_fn=push_status,
                        git_pull=var_git_pull.get(),
                        upgrade_packages=var_upgrade_pkgs.get(),
                        clean_rebuild=var_clean_rebuild.get(),
                        refresh_shortcuts=var_refresh_sc.get(),
                        auto_launch=var_autolaunch.get(),
                    )
                else:
                    res = execute_uninstall_pipeline(
                        log_fn=push_log,
                        status_fn=push_status,
                        remove_venv=var_rm_venv.get(),
                        wipe_user_data=var_wipe_data.get(),
                    )
                log_queue.put(("done", ("ok", res)))
            except Exception as exc:
                push_log(f"[ERROR] {exc}")
                log_queue.put(("done", ("error", str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    def poll_queue():
        while True:
            try:
                kind, payload = log_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                state["log_lines"].append(payload)
                lw = refs.get("log")
                if lw is not None:
                    _insert_log_line(lw, payload)
            elif kind == "status":
                text, pct = payload
                var_status.set(text)
                if pct is not None:
                    var_pct.set(f"{int(pct)}%")
                    pb = refs.get("pb")
                    if pb is not None:
                        pb["value"] = pct
            elif kind == "done":
                level, res = payload
                state["busy"] = False
                if level == "ok":
                    var_pct.set("100%")
                    pb = refs.get("pb")
                    if pb is not None:
                        pb["value"] = 100
                show_finish_page(level, res)
        root.after(80, poll_queue)

    def on_close():
        if state["busy"]:
            if not messagebox.askyesno(
                "Operation in Progress",
                f"A {state['mode']} task is still running. Exit anyway?",
                parent=root,
            ):
                return
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    if initial_mode in ("install", "update", "uninstall"):
        state["mode"] = initial_mode
        show_options_page()
    else:
        show_welcome_page()
    root.after(80, poll_queue)
    root.mainloop()


if __name__ == "__main__":
    if "--cli" in sys.argv:
        run_cli_mode()
    else:
        _init_mode = "update" if "--update" in sys.argv else None
        try:
            run_gui_mode(initial_mode=_init_mode)
        except Exception as gui_err:
            print(f"[!] Could not launch GUI ({gui_err}). Falling back to CLI mode...\n")
            run_cli_mode()
