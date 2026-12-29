"""Flask localhost gatekeeper, ZIP upload hardening, UDP HMAC signing & Wireless Serial auth helpers."""
import hashlib
import hmac
import ipaddress
import os
import secrets
import zipfile
from flask import jsonify, request

from backend import state

_LOOPBACK_ADDRS = {"127.0.0.1", "::1"}
_MAX_ZIP_UNCOMPRESSED = 50 * 1024 * 1024  # 50 MB
_MAX_ZIP_FILES = 2000
_FORBIDDEN_ZIP_EXTS = {
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi",
    ".dll", ".so", ".dylib", ".app", ".sh",
}

# Routes reachable by ESP32/ESP8266 devices from any LAN IP
_LAN_DEVICE_ROUTES = {
    ("GET", "/api/manifest"),
    ("POST", "/api/device/notify_flash"),
}

# Browser/UI routes restricted to loopback only (no session token header needed)
_LOOPBACK_ONLY_EXACT = {
    "/": {"GET"},
    "/api/health": {"GET"},
    "/api/auth/callback": {"GET"},
}


def is_loopback_request(req) -> bool:
    """True only when the TCP peer is loopback (ignores spoofed proxy headers)."""
    addr = str(req.remote_addr or "").strip()
    if addr.startswith("::ffff:"):
        addr = addr[7:]
    return addr in _LOOPBACK_ADDRS


def is_private_lan_ipv4(ip_str: str) -> bool:
    """True for RFC1918 private LAN IPv4 addresses (10.*, 172.16-31.*, 192.168.*)."""
    try:
        ip = ipaddress.IPv4Address(str(ip_str or "").strip())
        return ip in ipaddress.IPv4Network("10.0.0.0/8") or \
            ip in ipaddress.IPv4Network("172.16.0.0/12") or \
            ip in ipaddress.IPv4Network("192.168.0.0/16")
    except Exception:
        return False


def _extract_supplied_session_token(req) -> str:
    tok = (req.headers.get("X-AirLift-Token") or "").strip()
    if tok:
        return tok
    return (req.args.get("token") or "").strip()


def init_security(flask_app):
    """Installs strict before_request gatekeeper locking port 5050 to localhost + per-launch session token."""

    @flask_app.before_request
    def _airlift_gatekeeper():
        path = request.path or "/"
        method = request.method.upper()

        # 1. LAN device-facing routes (allowed from any LAN IP; handlers verify Bearer device_token)
        if (method, path) in _LAN_DEVICE_ROUTES:
            return None
        if method == "GET" and path.startswith("/api/lan/firmware/"):
            return None

        # 2. Loopback-only UI / static / OAuth callback / health routes
        if method == "GET" and path.startswith("/static/"):
            if not is_loopback_request(request):
                return jsonify({"error": "Forbidden: loopback access only."}), 403
            return None
        allowed_methods = _LOOPBACK_ONLY_EXACT.get(path)
        if allowed_methods and method in allowed_methods:
            if not is_loopback_request(request):
                return jsonify({"error": "Forbidden: loopback access only."}), 403
            return None

        # 3. All other endpoints (/api/*, /preview, /flash/stream) require loopback + session token
        if not is_loopback_request(request):
            return jsonify({"error": "Forbidden: admin endpoint is restricted to localhost."}), 403

        supplied = _extract_supplied_session_token(request)
        if not supplied or not hmac.compare_digest(supplied, state.SESSION_TOKEN):
            return jsonify({"error": "Forbidden: missing or invalid AirLift session token."}), 403

        return None


def safe_zip_inspect(zip_path: str):
    """Validates an uploaded Arduino library ZIP before passing it to arduino-cli.
    Returns (ok: bool, error_message: str).
    """
    if not os.path.isfile(zip_path):
        return False, "Uploaded ZIP file could not be read."
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_FILES:
                return False, f"ZIP rejected: too many files ({len(infos)} > {_MAX_ZIP_FILES})."

            total_size = 0
            for info in infos:
                name = str(info.filename or "")
                # Reject absolute paths or Windows drive roots
                if name.startswith(("/", "\\")) or (len(name) >= 2 and name[1] == ":"):
                    return False, f"ZIP rejected: absolute path detected ('{name}')."
                # Reject path traversal segments
                norm_parts = name.replace("\\", "/").split("/")
                if ".." in norm_parts:
                    return False, f"ZIP rejected: path traversal detected ('{name}')."
                # Reject POSIX symlinks (S_IFLNK = 0o120000)
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    return False, f"ZIP rejected: symbolic link entry detected ('{name}')."
                # Reject executable payloads (allow directory entries ending in '/')
                if not info.is_dir():
                    ext = os.path.splitext(name.lower())[1]
                    if ext in _FORBIDDEN_ZIP_EXTS:
                        return False, f"ZIP rejected: executable file '{name}' is not permitted."
                    total_size += max(0, int(info.file_size or 0))
                    if total_size > _MAX_ZIP_UNCOMPRESSED:
                        return False, "ZIP rejected: uncompressed size exceeds the 50 MB safety limit."
    except zipfile.BadZipFile:
        return False, "Uploaded file is not a valid ZIP archive."
    except Exception as exc:
        return False, f"ZIP inspection failed: {exc}"
    return True, ""


# --- Cryptographic protocol helpers (v4 UDP Beacons, Nudges, Wireless Serial :2323) ---
def hash_beacon_token(device_token: str) -> str:
    """Computes SHA-256 hex of 'beacon:' + device_token so raw tokens never cross Wi-Fi."""
    msg = f"beacon:{device_token}".encode("utf-8")
    return hashlib.sha256(msg).hexdigest()


def sign_udp_nudge(device_token: str, device_id: str, server_url: str, nonce: str) -> str:
    """Computes HMAC-SHA256 hex authenticating a dynamic-IP LAN update nudge."""
    payload = f"check_update|{device_id}|{server_url}|{nonce}".encode("utf-8")
    return hmac.new(str(device_token).encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_udp_nudge(device_token: str, device_id: str, server_url: str, nonce: str, sig: str) -> bool:
    """Verifies an HMAC-SHA256 UDP nudge signature in constant time."""
    if not (device_token and device_id and server_url and nonce and sig):
        return False
    expected = sign_udp_nudge(device_token, device_id, server_url, nonce)
    return hmac.compare_digest(expected.lower(), str(sig).strip().lower())


def build_signed_udp_nudge_packet(device_token: str, device_id: str, server_url: str, nonce: str = None) -> dict:
    n = nonce or secrets.token_hex(8)
    return {
        "v": 4,
        "cmd": "check_update",
        "device_id": device_id,
        "server": server_url,
        "nonce": n,
        "sig": sign_udp_nudge(device_token, device_id, server_url, n),
    }


def compute_wserial_auth(device_token: str, nonce: str) -> str:
    """Computes HMAC-SHA256 hex response for TCP :2323 challenge-response auth."""
    payload = f"wserial:{nonce}".encode("utf-8")
    return hmac.new(str(device_token).encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_wserial_auth(device_token: str, nonce: str, response_hex: str) -> bool:
    if not (device_token and nonce and response_hex):
        return False
    expected = compute_wserial_auth(device_token, nonce)
    return hmac.compare_digest(expected.lower(), str(response_hex).strip().lower())
