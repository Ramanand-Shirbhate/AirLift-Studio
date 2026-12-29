"""Cross-platform verified in-app update checker & self-updater backed by GitHub Releases."""
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import requests

from backend import config, state
from backend.platform_utils import get_os_arch_label, is_linux, is_windows, open_path_in_file_manager
from backend.serial_mgr import close_serial_connection
from backend.storage import db, prefs

_CACHE_TTL_SEC = 600.0  # 10-minute in-memory check cache
_MIN_ASSET_BYTES = 1_048_576  # 1 MB sanity floor
_ALLOWED_GITHUB_HOSTS = ("github.com",)
_CACHE_LOCK = threading.Lock()
_UPDATE_CACHE = {"ts": 0.0, "result": None}
_LAST_CHECK_RESULT = None


def is_allowed_download_url(url: str) -> bool:
    """Strict allowlist: only HTTPS URLs hosted on github.com or *.githubusercontent.com."""
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in _ALLOWED_GITHUB_HOSTS or host.endswith(".githubusercontent.com")


def _set_update_state(state_name=None, percent=None, downloaded_bytes=None, total_bytes=None, message=None, saved_path=None):
    if state_name is not None:
        state.UPDATE_STATE["state"] = state_name
    if percent is not None:
        state.UPDATE_STATE["percent"] = max(0, min(100, int(percent)))
    if downloaded_bytes is not None:
        state.UPDATE_STATE["downloaded_bytes"] = int(downloaded_bytes)
    if total_bytes is not None:
        state.UPDATE_STATE["total_bytes"] = int(total_bytes)
    if message is not None:
        state.UPDATE_STATE["message"] = str(message)
    if saved_path is not None:
        state.UPDATE_STATE["saved_path"] = str(saved_path)


def get_update_status() -> dict:
    return dict(state.UPDATE_STATE)


def _select_platform_asset(assets, os_name=None, arch=None):
    """Matches the release asset for the current OS & architecture."""
    if not isinstance(assets, list):
        return None
    if not os_name or not arch:
        os_name, arch = get_os_arch_label()

    by_name = {}
    for item in assets:
        if isinstance(item, dict) and item.get("name"):
            by_name[str(item["name"]).lower()] = item

    if os_name == "windows":
        preferred_names = ["airlift_studio-windows-x64.exe", "airlift_studio.exe"]
        for nm in preferred_names:
            if nm in by_name:
                return by_name[nm]
        for nm, item in by_name.items():
            if nm.endswith(".exe"):
                return item
    elif os_name == "macos":
        if arch == "arm64":
            preferred_names = ["airlift_studio-macos-arm64.zip", "airlift_studio-macos-x64.zip"]
        else:
            preferred_names = ["airlift_studio-macos-x64.zip", "airlift_studio-macos-arm64.zip"]
        for nm in preferred_names:
            if nm in by_name:
                return by_name[nm]
        for nm, item in by_name.items():
            if "macos" in nm and nm.endswith((".zip", ".dmg")):
                return item
    else:
        preferred_names = ["airlift_studio-linux-x64.tar.gz"]
        for nm in preferred_names:
            if nm in by_name:
                return by_name[nm]
        for nm, item in by_name.items():
            if nm.endswith((".appimage", ".tar.gz")) and "macos" not in nm:
                return item
    return None


def _select_checksums_asset(assets):
    if not isinstance(assets, list):
        return None
    for item in assets:
        if isinstance(item, dict) and str(item.get("name") or "").lower() == "sha256sums.txt":
            return item
    return None


def parse_sha256sums(text: str, target_filename: str) -> str:
    """Parses standard sha256sum output and returns lowercase hex digest for target_filename."""
    target_low = os.path.basename(str(target_filename or "")).lower()
    if not target_low:
        return ""
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].strip().lower(), parts[1].strip().lstrip("*").strip()
        if len(digest) == 64 and os.path.basename(fname).lower() == target_low:
            try:
                int(digest, 16)
                return digest
            except ValueError:
                continue
    return ""


def compute_file_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _installer_path() -> str:
    return os.path.join(config.APP_DIR, "AirLift-Installer.py")


def _is_linux_managed_venv() -> bool:
    """True when running from the install.sh-managed Linux native venv (~/.local/share/AirLiftStudio/app/src)."""
    if not is_linux() or getattr(sys, "frozen", False):
        return False
    parent_dir = os.path.dirname(os.path.abspath(config.APP_DIR))
    return os.path.isfile(os.path.join(parent_dir, "AirLift_Studio"))


def _releases_page_url(repo: str) -> str:
    return f"https://github.com/{repo}/releases" if repo else ""


def check_for_updates(force: bool = False) -> dict:
    """Checks GitHub Releases API (5s timeout, 10-min cache) and returns normalized JSON dict."""
    global _LAST_CHECK_RESULT

    repo = (config.GITHUB_REPO or "").strip().strip("/")
    current_version = config.APP_VERSION
    is_frozen = bool(getattr(sys, "frozen", False))
    os_name, arch = get_os_arch_label()
    managed_linux = _is_linux_managed_venv()
    has_installer = (not is_frozen) and (not managed_linux) and os.path.isfile(_installer_path())

    if not repo:
        return {
            "ok": False,
            "current_version": current_version,
            "is_frozen": is_frozen,
            "os": os_name,
            "arch": arch,
            "can_auto_update": False,
            "can_launch_installer": has_installer,
            "message": "Update repository is not configured.",
        }

    now = time.time()
    if not force:
        with _CACHE_LOCK:
            cached = _UPDATE_CACHE.get("result")
            if cached is not None and (now - float(_UPDATE_CACHE.get("ts", 0.0)) < _CACHE_TTL_SEC):
                return dict(cached)

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"AirLift-Studio/{current_version}",
    }

    try:
        resp = requests.get(api_url, headers=headers, timeout=5)
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.RequestException):
        return {
            "ok": False,
            "offline": True,
            "current_version": current_version,
            "is_frozen": is_frozen,
            "os": os_name,
            "arch": arch,
            "can_auto_update": False,
            "can_launch_installer": has_installer,
            "release_url": _releases_page_url(repo),
            "message": "Unable to reach update server (offline).",
        }

    if resp.status_code == 404:
        res = {
            "ok": True,
            "current_version": current_version,
            "latest_version": current_version,
            "update_available": False,
            "is_frozen": is_frozen,
            "os": os_name,
            "arch": arch,
            "can_auto_update": False,
            "can_launch_installer": has_installer,
            "release_name": "",
            "release_notes": "",
            "release_url": _releases_page_url(repo),
            "asset_name": "",
            "asset_size": 0,
            "download_url": "",
            "checksums_url": "",
            "published_at": "",
            "message": "You are on the latest version.",
        }
        with _CACHE_LOCK:
            _UPDATE_CACHE["ts"] = now
            _UPDATE_CACHE["result"] = dict(res)
        _LAST_CHECK_RESULT = dict(res)
        return res

    if not resp.ok:
        return {
            "ok": False,
            "current_version": current_version,
            "is_frozen": is_frozen,
            "os": os_name,
            "arch": arch,
            "can_auto_update": False,
            "can_launch_installer": has_installer,
            "release_url": _releases_page_url(repo),
            "message": f"Update check failed (HTTP {resp.status_code}).",
        }

    try:
        data = resp.json() or {}
    except Exception:
        return {
            "ok": False,
            "current_version": current_version,
            "is_frozen": is_frozen,
            "os": os_name,
            "arch": arch,
            "can_auto_update": False,
            "can_launch_installer": has_installer,
            "release_url": _releases_page_url(repo),
            "message": "Invalid response received from update server.",
        }

    tag_name = str(data.get("tag_name") or "").strip()
    latest_version = tag_name[1:] if tag_name.lower().startswith("v") else tag_name
    latest_version = latest_version or current_version
    update_available = config.is_newer_version(tag_name or latest_version, current_version)

    assets = data.get("assets") or []
    asset = _select_platform_asset(assets, os_name=os_name, arch=arch)
    checksums_asset = _select_checksums_asset(assets)
    asset_name = str(asset.get("name") or "") if asset else ""
    asset_size = int(asset.get("size") or 0) if asset else 0
    raw_dl_url = str(asset.get("browser_download_url") or "") if asset else ""
    valid_dl_url = raw_dl_url if is_allowed_download_url(raw_dl_url) else ""
    raw_cs_url = str(checksums_asset.get("browser_download_url") or "") if checksums_asset else ""
    valid_cs_url = raw_cs_url if is_allowed_download_url(raw_cs_url) else ""

    release_url = str(data.get("html_url") or _releases_page_url(repo)).strip()
    if release_url and not is_allowed_download_url(release_url):
        release_url = _releases_page_url(repo)

    res = {
        "ok": True,
        "current_version": current_version,
        "latest_version": latest_version,
        "update_available": bool(update_available),
        "is_frozen": is_frozen,
        "os": os_name,
        "arch": arch,
        "can_auto_update": bool(is_frozen and valid_dl_url),
        "can_launch_installer": has_installer,
        "release_name": str(data.get("name") or f"AirLift Studio v{latest_version}"),
        "release_notes": str(data.get("body") or "").strip(),
        "release_url": release_url,
        "asset_name": asset_name,
        "asset_size": asset_size,
        "download_url": valid_dl_url,
        "checksums_url": valid_cs_url,
        "published_at": str(data.get("published_at") or ""),
        "message": (
            f"AirLift Studio v{latest_version} is available."
            if update_available
            else "You are on the latest version."
        ),
    }

    with _CACHE_LOCK:
        _UPDATE_CACHE["ts"] = now
        _UPDATE_CACHE["result"] = dict(res)
    _LAST_CHECK_RESULT = dict(res)
    return res


def verify_pe_executable(file_path: str):
    """Validates downloaded Windows PE executable (>= 1 MB and begins with b'MZ')."""
    if not os.path.isfile(file_path):
        return False, "Downloaded update file was not found."
    try:
        size = os.path.getsize(file_path)
    except OSError as exc:
        return False, f"Could not inspect downloaded file: {exc}"
    if size < _MIN_ASSET_BYTES:
        return False, f"Downloaded binary is too small ({size} bytes; minimum 1 MB required)."
    try:
        with open(file_path, "rb") as fh:
            header = fh.read(2)
    except OSError as exc:
        return False, f"Could not read downloaded file: {exc}"
    if header != b"MZ":
        return False, "Downloaded file is not a valid Windows executable (missing MZ header)."
    return True, ""


def build_windows_swap_script(pid: int, exe_path: str, new_path: str, old_path: str, bat_path: str) -> str:
    """Generates a safe Windows batch script that waits for PID exit, swaps EXE with rollback, relaunches, and self-deletes."""
    exe_q = exe_path.replace('"', "")
    new_q = new_path.replace('"', "")
    old_q = old_path.replace('"', "")
    bat_q = bat_path.replace('"', "")
    return f'''@echo off
setlocal enableextensions
set "PID={int(pid)}"
set "EXE={exe_q}"
set "NEW={new_q}"
set "OLD={old_q}"
set /a TRIES=0

:waitloop
tasklist /FI "PID eq %PID%" 2>nul | findstr /R /C:" %PID% " >nul
if not errorlevel 1 (
    set /a TRIES+=1
    if %TRIES% GEQ 20 goto swap
    ping 127.0.0.1 -n 2 >nul
    goto waitloop
)

:swap
if not exist "%NEW%" goto cleanup
if exist "%OLD%" del /f /q "%OLD%" >nul 2>&1

if exist "%EXE%" (
    move /y "%EXE%" "%OLD%" >nul 2>&1
    if errorlevel 1 (
        ping 127.0.0.1 -n 2 >nul
        move /y "%EXE%" "%OLD%" >nul 2>&1
    )
)

move /y "%NEW%" "%EXE%" >nul 2>&1
if errorlevel 1 (
    if exist "%OLD%" move /y "%OLD%" "%EXE%" >nul 2>&1
    goto cleanup
)

if exist "%OLD%" del /f /q "%OLD%" >nul 2>&1
start "" "%EXE%"

:cleanup
(goto) 2>nul & del /f /q "{bat_q}" >nul 2>&1
'''


def _flush_user_state():
    try:
        db.save(sync_cloud=False)
    except Exception:
        pass
    try:
        close_serial_connection()
    except Exception:
        pass
    for _s in list(state.WSERIAL_SESSIONS.values()):
        try:
            _s.close()
        except Exception:
            pass


def _exit_application_soon(delay_sec: float = 0.6):
    def _shutdown():
        time.sleep(delay_sec)
        _flush_user_state()
        win = state.MAIN_WINDOW
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        time.sleep(0.15)
        os._exit(0)

    threading.Thread(target=_shutdown, daemon=True).start()


def _download_and_apply_worker(download_url: str, asset_name: str, expected_size: int = 0, checksums_url: str = ""):
    os_name, _ = get_os_arch_label()
    win_mode = is_windows()
    os.makedirs(config.UPDATES_DIR, exist_ok=True)
    if win_mode:
        exe_path = os.path.abspath(sys.executable)
        new_path = os.path.join(config.APP_DIR, "AirLift_Studio.exe.new")
        old_path = os.path.join(config.APP_DIR, "AirLift_Studio.exe.old")
    else:
        safe_asset = os.path.basename(asset_name or f"AirLift_Studio-{os_name}.archive")
        new_path = os.path.join(config.UPDATES_DIR, safe_asset)
        exe_path = ""
        old_path = ""

    pid = os.getpid()
    bat_path = os.path.join(tempfile.gettempdir(), f"airlift_updater_{pid}.bat")

    try:
        if not is_allowed_download_url(download_url):
            raise ValueError("Download URL is not from an allowed GitHub HTTPS origin.")

        expected_sha256 = ""
        if checksums_url and is_allowed_download_url(checksums_url):
            try:
                cs_resp = requests.get(checksums_url, timeout=(6, 15), allow_redirects=True)
                if cs_resp.ok and is_allowed_download_url(cs_resp.url):
                    expected_sha256 = parse_sha256sums(cs_resp.text, asset_name)
            except Exception:
                expected_sha256 = ""

        _set_update_state("downloading", 0, 0, expected_size or 0, "Downloading update...", saved_path="")

        with requests.get(download_url, stream=True, timeout=(10, 60), allow_redirects=True) as resp:
            if not is_allowed_download_url(resp.url):
                raise ValueError("Redirected download URL is not from an allowed GitHub HTTPS origin.")
            if not resp.ok:
                raise RuntimeError(f"Download failed (HTTP {resp.status_code}).")

            total_bytes = int(resp.headers.get("Content-Length") or expected_size or 0)
            downloaded = 0
            _set_update_state("downloading", 0, 0, total_bytes, "Downloading update...")

            with open(new_path, "wb") as out_fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    out_fh.write(chunk)
                    downloaded += len(chunk)
                    pct = int((downloaded * 100) / total_bytes) if total_bytes > 0 else 0
                    _set_update_state("downloading", pct, downloaded, total_bytes, "Downloading update...")

        _set_update_state("verifying", 100, downloaded, max(total_bytes, downloaded), "Verifying downloaded file...")
        if downloaded < _MIN_ASSET_BYTES:
            raise ValueError(f"Downloaded update is too small ({downloaded} bytes; minimum 1 MB required).")

        if expected_sha256:
            actual_sha256 = compute_file_sha256(new_path)
            if actual_sha256 != expected_sha256:
                raise ValueError("SHA-256 integrity check failed. Update aborted safely.")

        if win_mode:
            ok, err_msg = verify_pe_executable(new_path)
            if not ok:
                raise ValueError(err_msg)

            _flush_user_state()
            script = build_windows_swap_script(pid, exe_path, new_path, old_path, bat_path)
            with open(bat_path, "w", encoding="utf-8", newline="\r\n") as bat_fh:
                bat_fh.write(script)

            _set_update_state("applying", 100, downloaded, max(total_bytes, downloaded), "Restarting AirLift Studio...")
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
                subprocess, "DETACHED_PROCESS", 0x00000008
            )
            subprocess.Popen(["cmd.exe", "/c", bat_path], close_fds=True, creationflags=creation_flags)
            _exit_application_soon(delay_sec=0.6)
        else:
            # macOS & Linux: open verified archive folder in native file manager for safe manual replacement
            open_path_in_file_manager(new_path)
            _set_update_state(
                "ready_manual",
                100,
                downloaded,
                max(total_bytes, downloaded),
                f"Verified update saved to {new_path}. Replace the existing AirLift Studio app with it and relaunch.",
                saved_path=new_path,
            )
    except Exception as exc:
        try:
            if os.path.exists(new_path):
                os.remove(new_path)
        except OSError:
            pass
        _set_update_state("error", 0, 0, 0, str(exc) or "Update failed.")
    finally:
        if state.UPDATE_STATE.get("state") != "applying":
            try:
                state.UPDATE_LOCK.release()
            except RuntimeError:
                pass


def start_apply_update() -> tuple:
    """Starts applying an available update in frozen (all OSes) or source/dev mode."""
    is_frozen = bool(getattr(sys, "frozen", False))
    info = _LAST_CHECK_RESULT or check_for_updates(force=False)

    if is_frozen:
        download_url = str((info or {}).get("download_url") or "").strip()
        asset_name = str((info or {}).get("asset_name") or "").strip()
        checksums_url = str((info or {}).get("checksums_url") or "").strip()
        expected_size = int((info or {}).get("asset_size") or 0)
        if not download_url or not is_allowed_download_url(download_url):
            return (
                {
                    "ok": False,
                    "message": "No verified release archive found for this operating system.",
                    "release_url": (info or {}).get("release_url", ""),
                },
                400,
            )

        if not state.UPDATE_LOCK.acquire(blocking=False):
            return (
                {"ok": False, "busy": True, "message": "An update is already in progress."},
                409,
            )

        _set_update_state("downloading", 0, 0, expected_size, "Preparing update download...", saved_path="")
        threading.Thread(
            target=_download_and_apply_worker,
            args=(download_url, asset_name, expected_size, checksums_url),
            daemon=True,
        ).start()
        return (
            {"ok": True, "mode": "frozen", "state": "downloading", "message": "Downloading update..."},
            200,
        )

    # Source / Dev mode
    if _is_linux_managed_venv():
        return (
            {
                "ok": True,
                "mode": "browser",
                "open_url": (info or {}).get("release_url", "") or _releases_page_url(config.GITHUB_REPO),
                "message": "Re-run install.sh to update your Linux installation, or open the GitHub release page.",
            },
            200,
        )

    installer = _installer_path()
    if os.path.isfile(installer):
        try:
            _flush_user_state()
            kw = {"cwd": config.APP_DIR, "close_fds": True}
            if is_windows():
                kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
                    subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
                )
            else:
                kw["start_new_session"] = True
            subprocess.Popen([sys.executable, installer, "--update"], **kw)
            _set_update_state("applying", 100, 0, 0, "Launching AirLift Studio Updater...")
            _exit_application_soon(delay_sec=0.6)
            return (
                {
                    "ok": True,
                    "mode": "installer",
                    "state": "applying",
                    "message": "Launching AirLift Studio Updater...",
                },
                200,
            )
        except Exception as exc:
            return (
                {
                    "ok": False,
                    "message": f"Could not launch updater script: {exc}",
                    "open_url": (info or {}).get("release_url", ""),
                },
                500,
            )

    return (
        {
            "ok": True,
            "mode": "browser",
            "open_url": (info or {}).get("release_url", "") or _releases_page_url(config.GITHUB_REPO),
            "message": "Open the GitHub release page to download the latest version.",
        },
        200,
    )
