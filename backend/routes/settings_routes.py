"""Settings (.env), local prefs, Cloud/LAN mode toggle, DB snapshot, and /api/live routes."""
import os
import threading
from flask import Blueprint, jsonify, request

from backend import config, state
from backend.cloud import activate_cloud_sync_now, ensure_ngrok_tunnel, stop_ngrok_tunnel
from backend.auth import is_local_user
from backend.network_lan import compute_live
from backend.state import SETUP_STATE, _CLOUD_SYNC_WAKE, _S3_LOCK, emit_ui_log
from backend.storage import (
    MAX_WORKSPACE_BYTES,
    MAX_WORKSPACE_FILES,
    _sanitize_sketch_filename,
    db,
    get_sync_mode,
    prefs,
    workspace_autosave,
)
from backend.toolchain import find_arduino_cli

bp = Blueprint("settings_routes", __name__)

@bp.route('/api/db', methods=['GET'])
def get_db():
    return jsonify(db.get_all())


@bp.route('/api/prefs', methods=['GET', 'POST'])
def prefs_route():
    if request.method == 'GET':
        return jsonify(prefs.all())
    try:
        return jsonify(prefs.update(request.json or {}))
    except (TypeError, ValueError) as e:
        return jsonify({"error": f"Invalid preference value: {e}"}), 400

# --- LIVE STATUS ---
@bp.route('/api/live', methods=['GET'])
def live_route():
    return jsonify(compute_live())


@bp.route('/api/settings', methods=['GET', 'POST'])
def settings_route():
    # Mutates backend.config.* and backend.state.CLOUD_STATUS['s3_client'] directly
    user_prof = db.get_user_profile()

    if request.method == 'GET':
        return jsonify({
            "r2_account_id": config.R2_ACCOUNT_ID,
            "r2_access_key": config.R2_ACCESS_KEY,
            "r2_secret_key": config.R2_SECRET_KEY,
            "r2_bucket": config.R2_BUCKET,
            "ngrok_domain": config.NGROK_STATIC_DOMAIN,
            "ngrok_token": config.NGROK_AUTHTOKEN,
            "worker_base_url": config.WORKER_BASE_URL,
            "google_client_id": config.GOOGLE_CLIENT_ID,
            "google_client_secret": config.GOOGLE_CLIENT_SECRET,
            "google_sub": user_prof.get("google_sub", ""),
            "google_email": user_prof.get("email", ""),
            "google_id_token": user_prof.get("id_token", ""),
            "google_picture": user_prof.get("picture", ""),
            "configured": {
                "r2": bool(config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY and config.R2_SECRET_KEY),
                "worker": bool(config.WORKER_BASE_URL),
                "ngrok": config.is_ngrok_configured(),
                "oauth": bool(config.GOOGLE_CLIENT_ID or config.WORKER_BASE_URL),
                "cli": bool(SETUP_STATE.get("cli_path") or find_arduino_cli()),
            }
        })
    
    # POST - update .env and runtime globals
    data = request.json or {}
    config.R2_ACCOUNT_ID = data.get('r2_account_id', '').strip()
    config.R2_ACCESS_KEY = data.get('r2_access_key', '').strip()
    config.R2_SECRET_KEY = data.get('r2_secret_key', '').strip()
    config.R2_BUCKET = data.get('r2_bucket', 'wifey-firmware').strip()
    config.NGROK_STATIC_DOMAIN = data.get('ngrok_domain', '').strip()
    config.NGROK_AUTHTOKEN = data.get('ngrok_token', '').strip()
    config.WORKER_BASE_URL = data.get('worker_base_url', '').strip().rstrip('/')
    config.GOOGLE_CLIENT_ID = data.get('google_client_id', '').strip()
    if 'google_client_secret' in data:
        config.GOOGLE_CLIENT_SECRET = data.get('google_client_secret', '').strip()

    sub = data.get('google_sub', '').strip()
    email = data.get('google_email', '').strip()
    id_tok = data.get('google_id_token', '').strip()
    pic = data.get('google_picture', '').strip()
    if sub or email or id_tok or pic:
        db.set_user_profile(
            google_sub=sub or None,
            email=email or None,
            id_token=id_tok or None,
            picture=pic or None
        )

    with _S3_LOCK:
        state.CLOUD_STATUS["s3_client"] = None  # Reset client so next call uses updated credentials

    lines = [
        f"config.NGROK_STATIC_DOMAIN={config.NGROK_STATIC_DOMAIN}",
        f"config.NGROK_AUTHTOKEN={config.NGROK_AUTHTOKEN}",
        f"config.R2_ACCOUNT_ID={config.R2_ACCOUNT_ID}",
        f"config.R2_ACCESS_KEY={config.R2_ACCESS_KEY}",
        f"config.R2_SECRET_KEY={config.R2_SECRET_KEY}",
        f"config.R2_BUCKET={config.R2_BUCKET}",
        f"config.WORKER_BASE_URL={config.WORKER_BASE_URL}",
        f"config.GOOGLE_CLIENT_ID={config.GOOGLE_CLIENT_ID}",
        f"config.GOOGLE_CLIENT_SECRET={config.GOOGLE_CLIENT_SECRET}"
    ]
    try:
        with open(config.ENV_FILE_PATH, 'w', encoding='utf-8') as f:
            f.write("\n".join(lines) + "\n")
        if config.is_ngrok_configured() and get_sync_mode() == "cloud":
            threading.Thread(target=ensure_ngrok_tunnel, daemon=True).start()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# --- CLOUD / LAN SYNC MODE TOGGLE ---
def _network_mode_payload():
    return {
        "success": True,
        "mode": get_sync_mode(),
        "cloud_connecting": bool(state.CLOUD_STATUS["cloud_connecting"]),
        "ngrok_active": bool(state.CLOUD_STATUS["ngrok_active"]),
        "ngrok_url": state.CLOUD_STATUS["ngrok_url"],
        "ngrok_error": state.CLOUD_STATUS["ngrok_last_error"],
        "last_cloud_sync": float(state.CLOUD_STATUS["last_cloud_sync_at"] or 0.0),
    }

@bp.route('/api/network/mode', methods=['GET', 'POST'])
def network_mode_route():
    if request.method == 'GET':
        return jsonify(_network_mode_payload())
    data = request.json or {}
    mode = str(data.get('mode') or '').strip().lower()
    if mode not in ('cloud', 'lan'):
        return jsonify({"success": False, "error": "Mode must be 'cloud' or 'lan'"}), 400
    if mode == 'cloud' and is_local_user():
        return jsonify({
            "success": False,
            "error": True,
            "requires_auth": True,
            "message": "Sign in with Google to enable Cloud Mode."
        }), 401
    prefs.update({"sync_mode": mode})
    if mode == 'cloud':
        emit_ui_log("[Mode] Switched to Cloud mode — activating cloud sync...")
        _CLOUD_SYNC_WAKE.set()
        threading.Thread(target=activate_cloud_sync_now, args=("manual toggle",), daemon=True).start()
    else:
        emit_ui_log("[Mode] Switched to LAN mode — pausing cloud sync & tunnel.")
        threading.Thread(target=stop_ngrok_tunnel, daemon=True).start()
    payload = _network_mode_payload()
    payload["cloud_connecting"] = (mode == 'cloud')
    return jsonify(payload)


# --- WORKSPACE AUTO-SAVE & PROJECT FOLDER SAVE/OPEN ---
_ALLOWED_PROJECT_EXTS = ('.ino', '.pde', '.h', '.hpp', '.cpp', '.c')


@bp.route('/api/workspace/autosave', methods=['GET', 'POST'])
def workspace_autosave_route():
    if request.method == 'GET':
        ws = workspace_autosave.load()
        if not ws:
            return jsonify({"exists": False})
        return jsonify({"exists": True, "workspace": ws})

    data = request.get_json(silent=True)
    if data is None:
        # Handle navigator.sendBeacon fallback if content-type wasn't parsed
        try:
            import json as _json
            data = _json.loads((request.get_data(as_text=True) or "").strip() or "{}")
        except Exception:
            data = None
    try:
        doc = workspace_autosave.save(data)
        return jsonify({"ok": True, "updated_at": doc["updated_at"]})
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to save workspace: {e}"}), 500


@bp.route('/api/workspace/save_folder', methods=['POST'])
def workspace_save_folder_route():
    data = request.get_json(silent=True) or {}
    folder_path = os.path.expanduser(str(data.get("folder_path") or "").strip())
    files = data.get("files")
    if not folder_path:
        return jsonify({"ok": False, "error": "Folder path is required."}), 400
    if not isinstance(files, dict) or not files:
        return jsonify({"ok": False, "error": "No sketch files to save."}), 400
    if len(files) > MAX_WORKSPACE_FILES:
        return jsonify({"ok": False, "error": f"Too many sketch files (max {MAX_WORKSPACE_FILES})."}), 400

    total_bytes = 0
    validated = {}
    for fname, content in files.items():
        safe = _sanitize_sketch_filename(fname)
        if not safe or not safe.lower().endswith(_ALLOWED_PROJECT_EXTS):
            return jsonify({"ok": False, "error": f"Unsupported or invalid sketch filename: {fname!r}"}), 400
        text = content if isinstance(content, str) else str(content if content is not None else "")
        total_bytes += len(text.encode("utf-8"))
        if total_bytes > MAX_WORKSPACE_BYTES:
            return jsonify({"ok": False, "error": "Project exceeds 5 MB limit."}), 400
        validated[safe] = text

    try:
        os.makedirs(folder_path, exist_ok=True)
        saved = []
        for safe, text in validated.items():
            target = os.path.join(folder_path, safe)
            tmp = target + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, target)
            saved.append(safe)
        project_name = os.path.basename(os.path.normpath(folder_path)) or "AirLiftSketch"
        return jsonify({"ok": True, "folder_path": folder_path, "project_name": project_name, "saved_files": saved})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to save project folder: {e}"}), 500


@bp.route('/api/workspace/open_folder', methods=['POST'])
def workspace_open_folder_route():
    data = request.get_json(silent=True) or {}
    folder_path = os.path.expanduser(str(data.get("folder_path") or "").strip())
    if not folder_path or not os.path.isdir(folder_path):
        return jsonify({"ok": False, "error": "Selected project folder does not exist."}), 400

    try:
        files = {}
        total_bytes = 0
        for fname in sorted(os.listdir(folder_path)):
            if not fname.lower().endswith(_ALLOWED_PROJECT_EXTS):
                continue
            fpath = os.path.join(folder_path, fname)
            if not os.path.isfile(fpath):
                continue
            if len(files) >= MAX_WORKSPACE_FILES:
                break
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            total_bytes += len(text.encode("utf-8"))
            if total_bytes > MAX_WORKSPACE_BYTES:
                return jsonify({"ok": False, "error": "Project folder exceeds 5 MB limit."}), 400
            files[fname] = text

        if not files:
            return jsonify({"ok": False, "error": "No .ino, .pde, .h, .hpp, .cpp, or .c files found in folder."}), 400

        folder_name = os.path.basename(os.path.normpath(folder_path)) or "AirLiftSketch"
        main_file = next((k for k in files if os.path.splitext(k)[0].lower() == folder_name.lower() and k.lower().endswith(('.ino', '.pde'))), None)
        if not main_file:
            main_file = next((k for k in files if k.lower().endswith(('.ino', '.pde'))), next(iter(files)))
        return jsonify({
            "ok": True,
            "folder_path": folder_path,
            "project_name": folder_name,
            "main_file": main_file,
            "files": files,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to open project folder: {e}"}), 500
