"""Shared runtime locks, events, queues, and mutable state dicts (zero circular imports)."""
import json
import os
import queue
import secrets
import threading

from backend.config import LAST_BUILD_FILE

# Per-launch secret token required on localhost admin APIs (prevents CSRF & LAN takeover)
SESSION_TOKEN = secrets.token_urlsafe(32)

# Shared locks
BUILD_LOCK = threading.Lock()
SERIAL_LOCK = threading.Lock()
WSERIAL_LOCK = threading.Lock()
LAN_NODES_LOCK = threading.Lock()
_TOKEN_REFRESH_LOCK = threading.Lock()
_NGROK_LOCK = threading.Lock()
_S3_LOCK = threading.Lock()
UPDATE_LOCK = threading.Lock()

# Main pywebview window reference (used by self-updater to exit cleanly)
MAIN_WINDOW = None

# In-app self-updater progress state
UPDATE_STATE = {
    "state": "idle",
    "percent": 0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "message": "",
}

# Wake event for 60s background cloud sync / collab loop
_CLOUD_SYNC_WAKE = threading.Event()

# UI SSE log queue
UI_LOG_QUEUE = queue.Queue(maxsize=1000)


def emit_ui_log(msg):
    try:
        UI_LOG_QUEUE.put_nowait(msg)
    except Exception:
        pass


# Setup & toolchain warm-up states
SETUP_STATE = {
    "done": False,
    "status": "Initializing AirLift Studio...",
    "progress": 5,
    "log": "",
    "error": False,
    "cli_path": None,
}
SETUP_LOCK = threading.Lock()
SETUP_RUNNING = False
WARMUP_STATE = {"state": "idle", "message": "", "started": 0, "finished": 0}

# Session-only Offline/LAN Mode flag (never persisted across restarts)
OFFLINE_SESSION_ACTIVE = False

# Verified binary metadata
LAST_BUILD = {"hash": "", "path": "", "size": 0, "time": 0}
try:
    with open(LAST_BUILD_FILE, "r", encoding="utf-8") as _f:
        _lb = json.load(_f)
    if isinstance(_lb, dict) and os.path.exists(_lb.get("path", "")):
        LAST_BUILD.update(_lb)
except Exception:
    pass

# OAuth PKCE state store
OAUTH_STATES = {}

# LAN discovery & serial runtime tables
LAN_NODES = {}
LAN_STATE = {}
SERIAL_STATE = {"port": None, "baud": 115200, "serial_obj": None, "is_running": False}
WSERIAL_SESSIONS = {}

# Mutable cloud / Ngrok / OAuth cache status
CLOUD_STATUS = {
    "ngrok_url": "http://127.0.0.1:5050",
    "ngrok_active": False,
    "ngrok_last_error": "",
    "cloud_connecting": False,
    "last_cloud_sync_at": 0.0,
    "cached_oauth_client_id": "",
    "cached_oauth_fetch_at": 0.0,
    "s3_client": None,
}
