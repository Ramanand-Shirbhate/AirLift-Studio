"""Paths, resource_path(), OS DATA_DIR migration, constants, version, and env config."""
import os
import re
import shutil
import subprocess
import sys
from dotenv import load_dotenv

from backend.platform_utils import get_data_dir, is_windows, subprocess_kwargs

# --- PYINSTALLER HIDDEN TERMINAL PATCH (Windows only) ---
if is_windows():
    _original_popen = subprocess.Popen

    class HiddenPopen(_original_popen):
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            if kwargs.get("stdin") is None:
                kwargs["stdin"] = subprocess.DEVNULL
            super().__init__(*args, **kwargs)

    subprocess.Popen = HiddenPopen

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if is_windows() else 0

# --- APPLICATION INSTALL/SOURCE DIR vs OS-STANDARD WRITABLE DATA_DIR ---
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DATA_DIR = get_data_dir()


def resource_path(rel_path: str) -> str:
    """Resolves bundled read-only resources (templates, static assets, icons) in dev and PyInstaller _MEIPASS."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


# --- ONE-TIME MIGRATION FROM APP_DIR -> DATA_DIR ---
def _migrate_legacy_files_to_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.abspath(APP_DIR) == os.path.abspath(DATA_DIR):
        return
    migrations = [
        ("airlift_db.json", "airlift_db.json"),
        ("wifey_db.json", "airlift_db.json"),
        ("airlift_prefs.json", "airlift_prefs.json"),
        ("wifey_prefs.json", "airlift_prefs.json"),
        (".env", ".env"),
    ]
    for src_name, dst_name in migrations:
        src_p = os.path.join(APP_DIR, src_name)
        dst_p = os.path.join(DATA_DIR, dst_name)
        if os.path.isfile(src_p) and not os.path.exists(dst_p):
            try:
                shutil.copy2(src_p, dst_p)
                print(f"[Migration] Migrated {src_name} -> {dst_p}")
            except Exception as _mig_err:
                print(f"[Migration] Warning copying {src_p}: {_mig_err}")


_migrate_legacy_files_to_data_dir()

# Load environment variables from DATA_DIR/.env (fallback APP_DIR/.env if present)
ENV_FILE_PATH = os.path.join(DATA_DIR, ".env")
load_dotenv(ENV_FILE_PATH)

# --- WRITABLE CACHE, STORAGE & DATABASE DIRECTORIES (all under DATA_DIR) ---
CORE_CACHE_DIR = os.path.join(DATA_DIR, "core_cache")
BUILD_CACHE_DIR = os.path.join(DATA_DIR, "build_cache")
CLOUD_VAULT_DIR = os.path.join(DATA_DIR, "cloud_vault")
FIRMWARE_STORAGE_DIR = os.path.join(DATA_DIR, "firmware_storage")
OUTPUT_DIR = os.path.join(FIRMWARE_STORAGE_DIR, "output")
VERIFIED_DIR = os.path.join(FIRMWARE_STORAGE_DIR, "verified_bins")
LAN_FIRMWARE_DIR = os.path.join(FIRMWARE_STORAGE_DIR, "lan_firmware")
SKETCH_DIR = os.path.join(DATA_DIR, "sketch_source", "AirLiftSketch")
SKETCH_FILE = os.path.join(SKETCH_DIR, "AirLiftSketch.ino")
WEBVIEW_DATA_DIR = os.path.join(DATA_DIR, "webview_data")
UPDATES_DIR = os.path.join(DATA_DIR, "updates")

for _d in (
    CORE_CACHE_DIR,
    BUILD_CACHE_DIR,
    CLOUD_VAULT_DIR,
    FIRMWARE_STORAGE_DIR,
    OUTPUT_DIR,
    VERIFIED_DIR,
    LAN_FIRMWARE_DIR,
    SKETCH_DIR,
    WEBVIEW_DATA_DIR,
    UPDATES_DIR,
):
    os.makedirs(_d, exist_ok=True)

# --- DATABASE & PREFERENCES PATHS ---
LEGACY_DB_PATH = os.path.join(DATA_DIR, "wifey_db.json")
DB_PATH = os.path.join(DATA_DIR, "airlift_db.json")
LEGACY_PREFS_PATH = os.path.join(DATA_DIR, "wifey_prefs.json")
PREFS_PATH = os.path.join(DATA_DIR, "airlift_prefs.json")
WORKSPACE_AUTOSAVE_PATH = os.path.join(DATA_DIR, "workspace_autosave.json")
PINGGY_PID_PATH = os.path.join(DATA_DIR, "pinggy.pid")
PINGGY_SSH_KEY_PATH = os.path.join(DATA_DIR, "ssh", "airlift_pinggy_ed25519")
BIN_DIR = os.path.join(DATA_DIR, "bin")
LAST_BUILD_FILE = os.path.join(VERIFIED_DIR, "last.json")

# --- APPLICATION VERSION & UPDATE REPOSITORY ---
APP_VERSION = "2.0.1"
DEFAULT_GITHUB_REPO = "Ramanand-Shirbhate/AirLift-Studio"
GITHUB_REPO = os.getenv("AIRLIFT_GITHUB_REPO", "").strip() or DEFAULT_GITHUB_REPO


def parse_semver(version_str: str):
    """Parses a semantic version string (e.g. 'v1.2.3-beta.1') into (numeric_tuple, is_prerelease)."""
    raw = str(version_str or "").strip()
    if raw.lower().startswith("v"):
        raw = raw[1:]
    if not raw:
        return ((), False)
    core_part, _, pre_part = raw.partition("-")
    core_part = core_part.split("+", 1)[0]
    nums = []
    for seg in core_part.split("."):
        m = re.match(r"(\d+)", seg.strip())
        if not m:
            break
        nums.append(int(m.group(1)))
    if not nums:
        return ((), False)
    return (tuple(nums), bool(pre_part.strip()))


def is_newer_version(latest: str, current: str) -> bool:
    """Returns True when `latest` is strictly newer than `current` (handles leading 'v')."""
    l_nums, l_pre = parse_semver(latest)
    c_nums, c_pre = parse_semver(current)
    if not l_nums:
        return False
    if not c_nums:
        return True
    max_len = max(len(l_nums), len(c_nums))
    l_pad = l_nums + (0,) * (max_len - len(l_nums))
    c_pad = c_nums + (0,) * (max_len - len(c_nums))
    if l_pad != c_pad:
        return l_pad > c_pad
    return c_pre and not l_pre


# --- BOARD / NETWORK CONSTANTS ---
DEFAULT_FQBN = "esp32:esp32:esp32"
TEMPLATE_VERSION = "5"
UDP_PORT = 53535
WSERIAL_PORT = 2323
WAN_BRIDGE_PORT_PRIMARY = 5055
WAN_BRIDGE_PORT_ROLLOVER = 5056
LAN_ONLINE_SECS = 15
APP_PORT = 5050

NET_MODE_IDS = {"sta": 0, "ap_sta": 1, "ota_ap": 2}
NET_MODE_LABELS = {0: "Wi-Fi Client (STA)", 1: "Wi-Fi + AP (STA+AP)", 2: "AP Only (OTA Window)"}

# --- MUTABLE CLOUD / OAUTH / NGROK CONFIG (always access via `config.<NAME>`) ---
WORKER_BASE_URL = os.getenv("WORKER_BASE_URL", "https://airlift-gateway.07ramanand.workers.dev").rstrip("/")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID", "")
R2_ACCESS_KEY = os.getenv("R2_ACCESS_KEY", "")
R2_SECRET_KEY = os.getenv("R2_SECRET_KEY", "")
R2_BUCKET = os.getenv("R2_BUCKET", "wifey-firmware")
NGROK_STATIC_DOMAIN = os.getenv("NGROK_STATIC_DOMAIN", "").strip()
NGROK_AUTHTOKEN = os.getenv("NGROK_AUTHTOKEN", "").strip()


def normalize_ngrok_domain(raw_domain):
    d = str(raw_domain or "").strip()
    d = re.sub(r"^https?://", "", d, flags=re.I)
    return d.split("/")[0].strip()


def is_ngrok_configured():
    return bool((NGROK_AUTHTOKEN or "").strip() and normalize_ngrok_domain(NGROK_STATIC_DOMAIN))


def safe_name(s, fallback="default"):
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", str(s or "")).strip("_")
    return cleaned[:64] or fallback


def normalize_email(email_str):
    return str(email_str or "").strip().lower()


def email_storage_key(email_str):
    clean = normalize_email(email_str)
    if not clean:
        return ""
    return "email_" + re.sub(r"[^a-z0-9._-]", "_", clean)


def vault_path(slot_key):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(slot_key))
    return os.path.join(CLOUD_VAULT_DIR, f"{safe}.json")


__all__ = [
    "APP_DIR", "DATA_DIR", "resource_path", "ENV_FILE_PATH", "subprocess_kwargs",
    "CREATE_NO_WINDOW", "CORE_CACHE_DIR", "BUILD_CACHE_DIR", "CLOUD_VAULT_DIR",
    "FIRMWARE_STORAGE_DIR", "OUTPUT_DIR", "VERIFIED_DIR", "LAN_FIRMWARE_DIR",
    "SKETCH_DIR", "SKETCH_FILE", "WEBVIEW_DATA_DIR", "UPDATES_DIR",
    "DB_PATH", "PREFS_PATH", "WORKSPACE_AUTOSAVE_PATH", "PINGGY_PID_PATH", "PINGGY_SSH_KEY_PATH", "BIN_DIR", "LAST_BUILD_FILE",
    "APP_VERSION", "DEFAULT_GITHUB_REPO", "GITHUB_REPO", "parse_semver", "is_newer_version",
    "DEFAULT_FQBN", "TEMPLATE_VERSION", "UDP_PORT", "WSERIAL_PORT", "WAN_BRIDGE_PORT_PRIMARY", "WAN_BRIDGE_PORT_ROLLOVER", "LAN_ONLINE_SECS", "APP_PORT",
    "NET_MODE_IDS", "NET_MODE_LABELS",
    "WORKER_BASE_URL", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
    "R2_ACCOUNT_ID", "R2_ACCESS_KEY", "R2_SECRET_KEY", "R2_BUCKET",
    "NGROK_STATIC_DOMAIN", "NGROK_AUTHTOKEN",
    "normalize_ngrok_domain", "is_ngrok_configured", "safe_name",
    "normalize_email", "email_storage_key", "vault_path",
]
