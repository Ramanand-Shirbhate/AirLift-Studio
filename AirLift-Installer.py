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
APP_VERSION = "2.0.1"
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

    # Classic Installer Palette with AirLift Studio Teal Tint
    BG_WIN      = "#f4f7f8"   # Clean light wizard canvas
    BG_CARD     = "#ffffff"   # Crisp raised option card
    BG_FOOTER   = "#e7eef0"   # Classic bottom button bar
    BG_SIDE     = "#0f2027"   # Deep slate-teal brand sidebar
    BG_SIDE_ALT = "#162d36"   # Subtle gradient band
    BORDER      = "#d2dde1"
    BORDER_SOFT = "#e1eaed"
    TEAL        = "#009ea0"   # Primary AirLift tint
    TEAL_DARK   = "#007f82"
    TEAL_SOFT   = "#e6f5f5"
    TEAL_BORDER = "#8fd4d5"
    TEXT        = "#16232a"
    MUTED       = "#556a74"
    WHITE       = "#ffffff"
    GREEN       = "#0d8a5f"
    GREEN_SOFT  = "#e6f6f0"
    AMBER       = "#b87400"
    DANGER      = "#c23048"
    DANGER_DARK = "#a12438"
    DANGER_SOFT = "#fdf0f2"
    DANGER_BDR  = "#eabbc3"

    root = tk.Tk()
    root.title(f"{APP_NAME} Setup")
    root.configure(bg=BG_WIN)
    try:
        _ico_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "airlift.ico")
        _png_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "airlift-desktop-256.png")
        if not os.path.isfile(_png_path):
            _png_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "favicon.png")
        if os.name == "nt" and os.path.isfile(_ico_path):
            root.iconbitmap(_ico_path)
        if os.path.isfile(_png_path):
            root._airlift_win_icon = tk.PhotoImage(file=_png_path)
            root.iconphoto(True, root._airlift_win_icon)
    except Exception:
        pass

    # Load native Tkinter PNG logo for sidebar branding (no Pillow required at runtime)
    _sidebar_logo_img = None
    try:
        _banner_path = os.path.join(BASE_DIR, "frontend", "static", "icons", "airlift-installer-banner.png")
        if os.path.isfile(_banner_path):
            _sidebar_logo_img = tk.PhotoImage(file=_banner_path)
            root._airlift_sidebar_logo = _sidebar_logo_img
    except Exception:
        _sidebar_logo_img = None

    # DPI-aware sizing so headers and footer buttons never clip at 125%/150%/175% Windows scaling
    try:
        dpi_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        dpi_scale = 1.0
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    W = min(int(780 * dpi_scale), sw - 60)
    H = min(int(580 * dpi_scale), sh - 80)
    root.minsize(min(int(700 * dpi_scale), sw - 80), min(int(520 * dpi_scale), sh - 100))
    root.resizable(True, True)

    # Center on screen
    root.update_idletasks()
    sx = max(0, (sw - W) // 2)
    sy = max(20, (sh - H) // 2 - 20)
    root.geometry(f"{W}x{H}+{sx}+{sy}")

    # Subtle custom ttk styling
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(
        "AirLift.Horizontal.TProgressbar",
        troughcolor="#dce6e9",
        background=TEAL,
        bordercolor=BORDER,
        lightcolor=TEAL,
        darkcolor=TEAL_DARK,
        thickness=12,
    )
    style.configure(
        "AirLiftDanger.Horizontal.TProgressbar",
        troughcolor="#eddadd",
        background=DANGER,
        bordercolor=DANGER_BDR,
        lightcolor=DANGER,
        darkcolor=DANGER_DARK,
        thickness=12,
    )

    # --- Shared Wizard State ---
    log_queue = queue.Queue()
    state = {
        "page": "welcome",         # welcome | options | progress | finish
        "mode": "install",         # install | update | uninstall
        "busy": False,
        "result": None,            # ("ok"|"error", payload_or_msg)
        "show_details": False,
        "log_lines": [],
    }

    # Option vars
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

    # --- Canvas Artwork Helpers (Zero External Assets!) ---
    def draw_chip_icon(canvas, cx, cy, size, stroke="#00d2d4", fill=None):
        s = size
        h = s / 2
        # Pins
        for offset in (-s * 0.28, 0, s * 0.28):
            canvas.create_line(cx + offset, cy - h - s * 0.16, cx + offset, cy - h, fill=stroke, width=2)
            canvas.create_line(cx + offset, cy + h, cx + offset, cy + h + s * 0.16, fill=stroke, width=2)
            canvas.create_line(cx - h - s * 0.16, cy + offset, cx - h, cy + offset, fill=stroke, width=2)
            canvas.create_line(cx + h, cy + offset, cx + h + s * 0.16, cy + offset, fill=stroke, width=2)
        # Outer body
        canvas.create_rectangle(cx - h, cy - h, cx + h, cy + h, outline=stroke, width=2.5, fill=fill or "")
        # Inner core
        ih = s * 0.24
        canvas.create_rectangle(cx - ih, cy - ih, cx + ih, cy + ih, outline=stroke, width=2)

    def build_brand_sidebar(parent, mode_icon="chip", caption="OTA Compiler &\nFleet Manager"):
        sb_w = int(198 * min(dpi_scale, 1.35))
        c = tk.Canvas(parent, width=sb_w, bg=BG_SIDE, highlightthickness=0, bd=0)
        c.pack(side="left", fill="y")

        def _redraw(event=None):
            c.delete("all")
            h = max(int(event.height if event else c.winfo_height()), 520)
            cx = sb_w / 2
            c.create_rectangle(0, 0, sb_w, h, fill=BG_SIDE, outline="")
            c.create_polygon(0, h * 0.62, sb_w, h * 0.45, sb_w, h, 0, h, fill=BG_SIDE_ALT, outline="")
            c.create_polygon(0, h * 0.78, sb_w, h * 0.64, sb_w, h, 0, h, fill="#1b3a44", outline="")
            c.create_line(sb_w - 1, 0, sb_w - 1, h, fill=TEAL, width=2)

            trace_col = "#245460"
            ty = h * 0.74
            c.create_line(18, ty, sb_w * 0.32, ty, sb_w * 0.40, ty - 16, sb_w * 0.74, ty - 16, fill=trace_col, width=1.5)
            c.create_oval(sb_w * 0.74 - 4, ty - 20, sb_w * 0.74 + 4, ty - 12, outline="#00b4b6", width=1.5)
            c.create_line(18, ty + 24, sb_w * 0.47, ty + 24, sb_w * 0.55, ty + 40, sb_w * 0.87, ty + 40, fill=trace_col, width=1.5)
            c.create_oval(sb_w * 0.87 - 4, ty + 36, sb_w * 0.87 + 4, ty + 44, outline="#00b4b6", width=1.5)

            r = 46
            cy = 98
            if mode_icon == "ok":
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#14323c", outline="#00b4b6", width=2)
                c.create_line(cx - 18, cy + 1, cx - 5, cy + 15, cx + 21, cy - 14, fill="#34d399", width=4.5, capstyle="round", joinstyle="round")
            elif mode_icon == "error":
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#14323c", outline="#00b4b6", width=2)
                c.create_line(cx - 15, cy - 15, cx + 15, cy + 15, fill="#fb7185", width=4.5, capstyle="round")
                c.create_line(cx + 15, cy - 15, cx - 15, cy + 15, fill="#fb7185", width=4.5, capstyle="round")
            elif mode_icon == "trash":
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#14323c", outline="#00b4b6", width=2)
                c.create_line(cx - 17, cy - 8, cx + 17, cy - 8, fill="#fbbf24", width=3, capstyle="round")
                c.create_rectangle(cx - 13, cy - 4, cx + 13, cy + 18, outline="#fbbf24", width=2.5)
                c.create_line(cx - 7, cy - 13, cx + 7, cy - 13, fill="#fbbf24", width=2.5, capstyle="round")
            elif _sidebar_logo_img is not None:
                c.create_image(cx, cy, image=_sidebar_logo_img)
            else:
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#14323c", outline="#00b4b6", width=2)
                draw_chip_icon(c, cx, cy, 36, stroke="#00d2d4", fill="#0f2830")

            c.create_text(cx, cy + 78, text="AirLift", fill="#00d2d4", font=("Segoe UI", 21, "bold"))
            c.create_text(cx, cy + 106, text="STUDIO", fill="#dcecef", font=("Segoe UI", 10, "bold"))
            c.create_line(cx - 38, cy + 124, cx + 38, cy + 124, fill="#285966", width=1)
            c.create_text(cx, cy + 152, text=caption, fill="#9bbec6", font=("Segoe UI", 9), justify="center")
            c.create_text(cx, h - 24, text=f"v{APP_VERSION}  •  {platform.system()}", fill="#7aa1aa", font=("Consolas", 8))

        c.bind("<Configure>", _redraw)
        _redraw()
        return c

    def build_inner_header(parent, title, subtitle):
        # Auto-sized height (no pack_propagate(False)) so title & subtitle never clip on high-DPI displays
        hdr = tk.Frame(parent, bg=WHITE)
        hdr.pack(fill="x")
        left = tk.Frame(hdr, bg=WHITE)
        left.pack(side="left", fill="x", expand=True, padx=(24, 10), pady=14)
        tk.Label(left, text=title, font=("Segoe UI", 13, "bold"), bg=WHITE, fg=TEXT, anchor="w").pack(fill="x")
        tk.Label(left, text=subtitle, font=("Segoe UI", 9), bg=WHITE, fg=MUTED, anchor="w", justify="left").pack(fill="x", pady=(3, 0))
        icon_c = tk.Canvas(hdr, width=60, height=60, bg=WHITE, highlightthickness=0, bd=0)
        icon_c.pack(side="right", padx=(6, 20), pady=10)
        icon_c.create_oval(8, 8, 52, 52, fill=TEAL_SOFT, outline=TEAL_BORDER, width=1.5)
        draw_chip_icon(icon_c, 30, 30, 19, stroke=TEAL)
        tk.Frame(parent, bg=TEAL, height=2).pack(fill="x")

    # --- Pack footer FIRST with side="bottom" so buttons are ALWAYS visible regardless of DPI/content ---
    footer = tk.Frame(root, bg=BG_FOOTER)
    footer.pack(side="bottom", fill="x")
    footer_sep = tk.Frame(root, bg=BORDER, height=1)
    footer_sep.pack(side="bottom", fill="x")

    footer_inner = tk.Frame(footer, bg=BG_FOOTER)
    footer_inner.pack(fill="x", padx=18, pady=10)

    footer_left = tk.Frame(footer_inner, bg=BG_FOOTER)
    footer_left.pack(side="left")
    footer_note = tk.Label(
        footer_left,
        text=f"{APP_NAME} Setup  •  Python {platform.python_version()}",
        font=("Segoe UI", 8),
        bg=BG_FOOTER,
        fg=MUTED,
    )
    footer_note.pack(side="left")

    footer_btns = tk.Frame(footer_inner, bg=BG_FOOTER)
    footer_btns.pack(side="right")

    content_host = tk.Frame(root, bg=BG_WIN)
    content_host.pack(side="top", fill="both", expand=True)

    def mk_footer_btn(parent, text, cmd, primary=False, danger=False, width=11):
        bg = TEAL if primary else (DANGER if danger else WHITE)
        fg = WHITE if (primary or danger) else TEXT
        abg = TEAL_DARK if primary else (DANGER_DARK if danger else "#edf3f5")
        bdr = TEAL_DARK if primary else (DANGER_DARK if danger else "#c2cfd4")
        btn = tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=abg,
            activeforeground=fg,
            disabledforeground="#95a5ad",
            relief="flat",
            highlightbackground=bdr,
            highlightthickness=1,
            font=("Segoe UI", 9, "bold" if (primary or danger) else "normal"),
            cursor="hand2",
            padx=max(14, width + 4),
            pady=6,
        )
        return btn

    # Widgets refreshed dynamically per page
    refs = {}

    def clear_host():
        for w in content_host.winfo_children():
            w.destroy()
        for w in footer_btns.winfo_children():
            w.destroy()
        refs.clear()

    def make_mode_row(parent, title, desc, mode_key, accent=TEAL, soft=TEAL_SOFT, border_hi=TEAL, recommended=False):
        card = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, cursor="hand2")
        card.pack(fill="x", pady=5)
        inner = tk.Frame(card, bg=BG_CARD, padx=14, pady=11, cursor="hand2")
        inner.pack(fill="x")

        # Left color bar
        bar = tk.Frame(inner, bg=accent, width=4)
        bar.pack(side="left", fill="y", padx=(0, 12))

        txt = tk.Frame(inner, bg=BG_CARD, cursor="hand2")
        txt.pack(side="left", fill="both", expand=True)

        top = tk.Frame(txt, bg=BG_CARD, cursor="hand2")
        top.pack(fill="x")
        lbl_title = tk.Label(top, text=title, font=("Segoe UI", 10, "bold"), bg=BG_CARD, fg=TEXT, cursor="hand2")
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

        arrow = tk.Label(inner, text="›", font=("Segoe UI", 16, "bold"), bg=BG_CARD, fg=accent, cursor="hand2")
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
    # PAGE 1: Welcome / Action Picker (Install / Update / Delete)
    # -----------------------------------------------------------------------
    def show_welcome_page():
        state["page"] = "welcome"
        clear_host()
        build_brand_sidebar(content_host, mode_icon="chip")

        right = tk.Frame(content_host, bg=BG_WIN, padx=26, pady=22)
        right.pack(side="left", fill="both", expand=True)

        exe_info = get_exe_info()
        installed = exe_info is not None

        tk.Label(
            right,
            text=f"Welcome to {APP_NAME} Setup",
            font=("Segoe UI", 15, "bold"),
            bg=BG_WIN,
            fg=TEXT,
            anchor="w",
        ).pack(fill="x")

        status_bg = GREEN_SOFT if installed else TEAL_SOFT
        status_fg = GREEN if installed else TEAL_DARK
        status_txt = (
            f"Installed  •  {exe_info['size_mb']:.1f} MB  •  Built {exe_info['modified']}"
            if installed
            else "Not installed yet  •  Ready for first-time setup"
        )
        pill = tk.Label(
            right,
            text=f"  {status_txt}  ",
            font=("Segoe UI", 8, "bold"),
            bg=status_bg,
            fg=status_fg,
            pady=3,
            anchor="w",
        )
        pill.pack(anchor="w", pady=(6, 12))

        tk.Label(
            right,
            text="Choose what you want to do with AirLift Studio:",
            font=("Segoe UI", 9),
            bg=BG_WIN,
            fg=MUTED,
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        make_mode_row(
            right,
            "Install AirLift Studio",
            "Create Python environment, install packages, build app & add shortcuts.",
            "install",
            accent=TEAL, soft=TEAL_SOFT, border_hi=TEAL,
            recommended=not installed,
        )
        make_mode_row(
            right,
            "Update AirLift Studio",
            "Rebuild desktop app & refresh dependencies — keeps your data & settings.",
            "update",
            accent=TEAL_DARK, soft=TEAL_SOFT, border_hi=TEAL,
            recommended=installed,
        )
        make_mode_row(
            right,
            "Delete / Uninstall AirLift Studio",
            "Remove app executable, shortcuts, venv, and optionally all local data.",
            "uninstall",
            accent=DANGER, soft=DANGER_SOFT, border_hi=DANGER_BDR,
        )

        # Quick utility links
        util_row = tk.Frame(right, bg=BG_WIN)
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
                text="Open Setup Guide",
                font=("Segoe UI", 9, "underline"),
                bg=BG_WIN,
                fg=TEAL_DARK,
                cursor="hand2",
            )
            lnk_docs.pack(side="right")
            lnk_docs.bind("<Button-1>", lambda _e: open_docs_page("index.html"))

        # Subtle environment line
        free_gb = get_free_disk_gb()
        disk_note = f"{free_gb:.1f} GB free" if free_gb is not None else "Disk check N/A"
        tk.Label(
            right,
            text=f"Folder: {BASE_DIR}   •   {disk_note}",
            font=("Consolas", 7),
            bg=BG_WIN,
            fg=MUTED,
            anchor="w",
        ).pack(side="bottom", fill="x")

        # Footer
        btn_cancel = mk_footer_btn(footer_btns, "Cancel", on_close)
        btn_cancel.pack(side="right", padx=(6, 0))

    # -----------------------------------------------------------------------
    # PAGE 2: Mode-Specific Options
    # -----------------------------------------------------------------------
    def show_options_page():
        state["page"] = "options"
        mode = state["mode"]
        clear_host()

        if mode == "install":
            build_inner_header(
                content_host,
                f"Install {APP_NAME}",
                "Configure shortcuts and installation preferences before setup begins.",
            )
        elif mode == "update":
            build_inner_header(
                content_host,
                f"Update {APP_NAME}",
                "Rebuild the desktop app while keeping all your fleets, devices, and settings.",
            )
        else:
            build_inner_header(
                content_host,
                f"Delete / Uninstall {APP_NAME}",
                "Choose which components to remove from this computer.",
            )

        body = tk.Frame(content_host, bg=BG_WIN, padx=26, pady=18)
        body.pack(fill="both", expand=True)

        def mk_check(parent, text, var, sub=None, enabled=True, fg=TEXT):
            row = tk.Frame(parent, bg=BG_CARD)
            row.pack(fill="x", pady=4)
            chk = tk.Checkbutton(
                row,
                text=text,
                variable=var,
                bg=BG_CARD,
                fg=fg if enabled else "#8ea0a8",
                selectcolor=WHITE,
                activebackground=BG_CARD,
                activeforeground=TEXT,
                font=("Segoe UI", 9, "bold" if sub else "normal"),
                anchor="w",
                state="normal" if enabled else "disabled",
                cursor="hand2" if enabled else "arrow",
            )
            chk.pack(fill="x")
            if sub:
                tk.Label(row, text=sub, font=("Segoe UI", 8), bg=BG_CARD, fg=MUTED, anchor="w").pack(fill="x", padx=(24, 4))
            return chk

        # Path Box
        if mode in ("install", "update"):
            path_box = tk.Frame(body, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
            path_box.pack(fill="x", pady=(0, 12))
            tk.Label(path_box, text="APPLICATION FOLDER", font=("Segoe UI", 7, "bold"), bg=BG_CARD, fg=MUTED).pack(anchor="w")
            tk.Label(path_box, text=BASE_DIR, font=("Consolas", 9), bg=BG_CARD, fg=TEXT, anchor="w").pack(fill="x", pady=(2, 0))

        opt_card = tk.Frame(body, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        opt_card.pack(fill="x")

        if mode == "install":
            mk_check(opt_card, "Create Desktop shortcut", var_desktop)
            if platform.system() == "Windows":
                mk_check(opt_card, "Create Start Menu shortcut", var_startmenu)
            mk_check(opt_card, f"Launch {APP_NAME} automatically when finished", var_autolaunch)

            free_gb = get_free_disk_gb()
            py_ok = check_python_version(silent=True)
            info = tk.Frame(body, bg=TEAL_SOFT, highlightbackground=TEAL_BORDER, highlightthickness=1, padx=12, pady=9)
            info.pack(fill="x", pady=(12, 0))
            tk.Label(
                info,
                text=(
                    f"Environment Check:  Python {platform.python_version()} "
                    f"({'OK' if py_ok else 'Requires 3.10+'})   •   "
                    f"Venv: {'Existing' if os.path.exists(get_venv_python()) else 'Will be created'}   •   "
                    f"Free space: {f'{free_gb:.1f} GB' if free_gb is not None else 'N/A'}"
                ),
                font=("Segoe UI", 8, "bold" if not py_ok else "normal"),
                bg=TEAL_SOFT,
                fg=DANGER if not py_ok else TEXT,
                anchor="w",
            ).pack(fill="x")

            btn_go = mk_footer_btn(footer_btns, "Install", start_operation, primary=True, width=12)
            if not py_ok:
                btn_go.config(state="disabled")

        elif mode == "update":
            git_ok = is_git_repo()
            if not git_ok:
                var_git_pull.set(False)
            mk_check(
                opt_card,
                "Pull latest source updates (git pull)",
                var_git_pull,
                sub="Enabled automatically when this folder is a git repository." if git_ok else "Not a git repository — will rebuild from local files.",
                enabled=git_ok,
            )
            mk_check(opt_card, "Upgrade required Python packages", var_upgrade_pkgs)
            mk_check(
                opt_card,
                "Clean rebuild (slower, clears PyInstaller cache first)",
                var_clean_rebuild,
            )
            mk_check(opt_card, "Refresh Desktop & Start Menu shortcuts", var_refresh_sc)
            mk_check(opt_card, f"Launch {APP_NAME} after update", var_autolaunch)

            keep_note = tk.Frame(body, bg=GREEN_SOFT, highlightbackground="#a9dec9", highlightthickness=1, padx=12, pady=8)
            keep_note.pack(fill="x", pady=(10, 0))
            tk.Label(
                keep_note,
                text="Safe Update: Your fleets, devices, login, airlift_db.json, airlift_prefs.json, .env, and caches are preserved.",
                font=("Segoe UI", 8),
                bg=GREEN_SOFT,
                fg=GREEN,
                anchor="w",
            ).pack(fill="x")

            btn_go = mk_footer_btn(footer_btns, "Update", start_operation, primary=True, width=12)

        else:
            # Uninstall options
            locked_var = tk.BooleanVar(value=True)
            mk_check(
                opt_card,
                "Remove compiled app, build artifacts & shortcuts (dist, build)",
                locked_var,
                enabled=False,
            )
            mk_check(opt_card, "Remove Python virtual environment (venv)", var_rm_venv)
            chk_wipe = mk_check(
                opt_card,
                "Also delete all user data, databases, settings & caches",
                var_wipe_data,
                sub="Deletes airlift_db.json, airlift_prefs.json, .env, cloud_vault, webview_data, core_cache, build_cache.",
                fg=DANGER,
            )

            warn_box = tk.Frame(body, bg=DANGER_SOFT, highlightbackground=DANGER_BDR, highlightthickness=1, padx=12, pady=10)
            warn_box.pack(fill="x", pady=(12, 0))
            warn_lbl = tk.Label(
                warn_box,
                text="Source files (app.py, backend/, frontend/, AirLift-Installer.py) are never deleted.",
                font=("Segoe UI", 8),
                bg=DANGER_SOFT,
                fg=DANGER,
                anchor="w",
            )
            warn_lbl.pack(fill="x")

            confirm_frame = tk.Frame(warn_box, bg=DANGER_SOFT)
            tk.Label(
                confirm_frame,
                text="Type DELETE to confirm permanent data removal:",
                font=("Segoe UI", 8, "bold"),
                bg=DANGER_SOFT,
                fg=DANGER,
            ).pack(side="left", padx=(0, 8))
            ent_confirm = tk.Entry(
                confirm_frame,
                textvariable=var_delete_confirm,
                font=("Consolas", 9, "bold"),
                width=14,
                bg=WHITE,
                fg=DANGER,
                relief="flat",
                highlightbackground=DANGER_BDR,
                highlightthickness=1,
            )
            ent_confirm.pack(side="left")

            btn_go = mk_footer_btn(footer_btns, "Uninstall", start_operation, danger=True, width=12)

            def sync_uninstall_guard(*_args):
                if not confirm_frame.winfo_exists() or not btn_go.winfo_exists():
                    return
                if var_wipe_data.get():
                    confirm_frame.pack(fill="x", pady=(8, 0))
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

        # Footer buttons (right-to-left classic order: Back, Action, Cancel)
        btn_cancel = mk_footer_btn(footer_btns, "Cancel", on_close)
        btn_cancel.pack(side="right", padx=(6, 0))
        btn_go.pack(side="right", padx=(6, 0))
        btn_back = mk_footer_btn(footer_btns, "< Back", show_welcome_page)
        btn_back.pack(side="right", padx=(0, 0))

    # -----------------------------------------------------------------------
    # PAGE 3: Progress + Collapsible Activity Details
    # -----------------------------------------------------------------------
    def show_progress_page():
        state["page"] = "progress"
        state["show_details"] = False
        mode = state["mode"]
        clear_host()

        titles = {
            "install": (f"Installing {APP_NAME}", "Please wait while AirLift Studio is set up on your computer."),
            "update": (f"Updating {APP_NAME}", "Please wait while AirLift Studio is updated. Your data is safe."),
            "uninstall": (f"Uninstalling {APP_NAME}", "Please wait while selected components are removed."),
        }
        build_inner_header(content_host, *titles[mode])

        body = tk.Frame(content_host, bg=BG_WIN, padx=26, pady=18)
        body.pack(fill="both", expand=True)

        row_top = tk.Frame(body, bg=BG_WIN)
        row_top.pack(fill="x", pady=(4, 6))
        tk.Label(row_top, textvariable=var_status, font=("Segoe UI", 9, "bold"), bg=BG_WIN, fg=TEXT).pack(side="left")
        tk.Label(row_top, textvariable=var_pct, font=("Consolas", 9, "bold"), bg=BG_WIN, fg=DANGER if mode == "uninstall" else TEAL_DARK).pack(side="right")

        pb_style = "AirLiftDanger.Horizontal.TProgressbar" if mode == "uninstall" else "AirLift.Horizontal.TProgressbar"
        pb = ttk.Progressbar(body, style=pb_style, mode="determinate", maximum=100, value=4)
        pb.pack(fill="x")
        refs["pb"] = pb

        # Toggle button for activity log (classic genuine installer pattern!)
        det_row = tk.Frame(body, bg=BG_WIN)
        det_row.pack(fill="x", pady=(12, 6))

        log_holder = tk.Frame(body, bg=BG_WIN)
        log_hdr = tk.Frame(log_holder, bg="#14262e")
        log_hdr.pack(fill="x")
        tk.Label(log_hdr, text="SETUP DETAILS", font=("Consolas", 7, "bold"), bg="#14262e", fg="#8eb2ba", padx=8, pady=3).pack(side="left")

        log_widget = scrolledtext.ScrolledText(
            log_holder,
            bg="#0f1d23",
            fg="#dcecef",
            font=("Consolas", 8),
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            wrap="word",
            height=12,
            state="disabled",
        )
        log_widget.pack(fill="both", expand=True)
        log_widget.tag_config("ok", foreground="#34d399")
        log_widget.tag_config("err", foreground="#fb7185")
        log_widget.tag_config("warn", foreground="#fbbf24")
        log_widget.tag_config("info", foreground="#22d3ee")
        refs["log"] = log_widget

        def copy_log():
            root.clipboard_clear()
            root.clipboard_append("\n".join(state["log_lines"]))
            var_status.set("Copied setup log to clipboard.")

        tk.Button(log_hdr, text="Copy", command=copy_log, bg="#14262e", fg="#22d3ee", relief="flat", font=("Segoe UI", 8), cursor="hand2", padx=8).pack(side="right")

        # Populate any already-received lines
        for line in state["log_lines"]:
            _insert_log_line(log_widget, line)

        btn_det = mk_footer_btn(det_row, "Show details ▾", lambda: toggle_details(), width=14)
        btn_det.pack(side="left")

        def toggle_details():
            state["show_details"] = not state["show_details"]
            if state["show_details"]:
                btn_det.config(text="Hide details ▴")
                log_holder.pack(fill="both", expand=True)
            else:
                btn_det.config(text="Show details ▾")
                log_holder.pack_forget()

        refs["toggle_details"] = toggle_details
        refs["show_details_btn"] = btn_det

        # Footer (disabled Cancel/Next while running)
        btn_cancel = mk_footer_btn(footer_btns, "Cancel", on_close)
        btn_cancel.config(state="disabled")
        btn_cancel.pack(side="right", padx=(6, 0))
        btn_next = mk_footer_btn(footer_btns, "Next >", lambda: None, primary=True)
        btn_next.config(state="disabled")
        btn_next.pack(side="right", padx=(6, 0))

    # -----------------------------------------------------------------------
    # PAGE 4: Finish / Summary
    # -----------------------------------------------------------------------
    def show_finish_page(level, payload):
        state["page"] = "finish"
        mode = state["mode"]
        clear_host()

        if level == "ok":
            icon_kind = "trash" if mode == "uninstall" else "ok"
            titles = {
                "install": f"{APP_NAME} Installed",
                "update": f"{APP_NAME} Updated",
                "uninstall": f"{APP_NAME} Removed",
            }
            heading = titles[mode]
            heading_fg = TEXT
            notes = payload.get("notes", []) if isinstance(payload, dict) else []
            already_launched = bool(payload.get("launched")) if isinstance(payload, dict) else False
        else:
            icon_kind = "error"
            heading = "Operation Failed"
            heading_fg = DANGER
            notes = [str(payload)]
            already_launched = True

        build_brand_sidebar(
            content_host,
            mode_icon=icon_kind,
            caption="Setup Complete" if level == "ok" else "Setup Interrupted",
        )

        right = tk.Frame(content_host, bg=BG_WIN, padx=26, pady=24)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(right, text=heading, font=("Segoe UI", 16, "bold"), bg=BG_WIN, fg=heading_fg, anchor="w").pack(fill="x")
        sub = (
            "Setup has finished successfully. You can close this wizard now."
            if level == "ok"
            else "Something went wrong. Review the details below or open the log."
        )
        tk.Label(right, text=sub, font=("Segoe UI", 9), bg=BG_WIN, fg=MUTED, anchor="w", wraplength=440, justify="left").pack(fill="x", pady=(6, 14))

        box_bg = BG_CARD if level == "ok" else DANGER_SOFT
        box_bdr = BORDER if level == "ok" else DANGER_BDR
        summary = tk.Frame(right, bg=box_bg, highlightbackground=box_bdr, highlightthickness=1, padx=14, pady=12)
        summary.pack(fill="x")
        for note in notes:
            bullet = "•  " if level == "ok" else "✕  "
            tk.Label(
                summary,
                text=f"{bullet}{note}",
                font=("Segoe UI", 9),
                bg=box_bg,
                fg=TEXT if level == "ok" else DANGER,
                anchor="w",
                wraplength=410,
                justify="left",
            ).pack(fill="x", pady=2)

        offer_launch = (level == "ok" and mode in ("install", "update") and not already_launched)
        if offer_launch:
            var_finish_launch.set(True)
            tk.Checkbutton(
                right,
                text=f"Launch {APP_NAME} now",
                variable=var_finish_launch,
                bg=BG_WIN,
                fg=TEXT,
                selectcolor=WHITE,
                activebackground=BG_WIN,
                font=("Segoe UI", 9, "bold"),
            ).pack(anchor="w", pady=(16, 0))

        # Subtle link to view full log
        lnk_log = tk.Label(
            right,
            text="Copy full setup log to clipboard",
            font=("Segoe UI", 8, "underline"),
            bg=BG_WIN,
            fg=TEAL_DARK,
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

        btn_finish = mk_footer_btn(footer_btns, "Finish", on_finish, primary=True, width=12)
        btn_finish.pack(side="right", padx=(6, 0))
        if level != "ok":
            btn_retry = mk_footer_btn(footer_btns, "< Back", show_welcome_page, width=11)
            btn_retry.pack(side="right", padx=(6, 0))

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
