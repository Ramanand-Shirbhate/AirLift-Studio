"""Google PKCE OAuth login/callback, local offline LAN bypass, status, and signout routes."""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
import requests
from flask import Blueprint, jsonify, render_template_string, request

from backend import config, state as app_state
from backend.auth import get_google_client_id, is_local_user
from backend.cloud import recover_account_state_from_cloud, stop_ngrok_tunnel, sync_account_to_cloud
from backend.ota_templates import AUTH_CALLBACK_HTML
from backend.platform_utils import open_url_external
from backend.state import LAN_NODES, LAN_NODES_LOCK, OAUTH_STATES, _CLOUD_SYNC_WAKE
from backend.storage import db, prefs

bp = Blueprint("auth_routes", __name__)


def _ephemeral_local_profile():
    return {
        "google_sub": "local_workspace",
        "email": "local@airlift.studio",
        "id_token": "",
        "refresh_token": "",
        "token_expiry": 0,
        "picture": "",
        "is_local": True,
    }


def _has_real_google_session(user_prof) -> bool:
    if not isinstance(user_prof, dict) or is_local_user(user_prof):
        return False
    return bool(
        str(user_prof.get("google_sub") or "").strip()
        or str(user_prof.get("id_token") or "").strip()
        or str(user_prof.get("refresh_token") or "").strip()
    )

@bp.route('/api/auth/login', methods=['GET', 'POST'])
def auth_login():
    client_id = get_google_client_id()
    if not client_id:
        return jsonify({
            "success": False,
            "error": "Google OAuth Client ID is unavailable. Check your internet connection / Worker URL, or enter your own in Settings."
        }), 400

    state = secrets.token_hex(16)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode('ascii')).digest()
    ).decode('ascii').rstrip('=')

    redirect_uri = "http://127.0.0.1:5050/api/auth/callback"
    OAUTH_STATES[state] = {
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "created_at": time.time()
    }

    # Clean up stale states (> 10 mins)
    now = time.time()
    for s in list(OAUTH_STATES.keys()):
        if now - OAUTH_STATES[s]["created_at"] > 600:
            OAUTH_STATES.pop(s, None)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "offline",
        "prompt": "select_account",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256"
    }
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urllib.parse.urlencode(params)}"

    opened = False
    try:
        opened = open_url_external(auth_url)
    except Exception as e:
        print(f"[Auth] Browser launch fallback: {e}")
    return jsonify({"success": True, "auth_url": auth_url, "state": state, "opened_by_server": opened})

@bp.route('/api/auth/local_bypass', methods=['POST'])
def auth_local_bypass():
    # Session-only Offline/LAN Mode: never persist local_workspace across restarts
    app_state.OFFLINE_SESSION_ACTIVE = True
    threading.Thread(target=stop_ngrok_tunnel, daemon=True).start()
    return jsonify({
        "ok": True,
        "success": True,
        "status": True,
        "authenticated": True,
        "is_local": True,
        "sync_mode": "lan",
        "user": _ephemeral_local_profile(),
    })

@bp.route('/api/auth/callback')
def auth_callback():
    code = request.args.get('code')
    state = request.args.get('state')
    error = request.args.get('error')

    if error:
        return render_template_string(AUTH_CALLBACK_HTML, success=False, error=error)

    if not code:
        return render_template_string(AUTH_CALLBACK_HTML, success=False, error="Authorization code is missing from Google redirect.")

    verifier_data = OAUTH_STATES.pop(state, None) if state else None
    code_verifier = (verifier_data.get("code_verifier") or verifier_data.get("verifier") or "") if verifier_data else ""
    redirect_uri = (verifier_data.get("redirect_uri") if verifier_data else None) or "http://127.0.0.1:5050/api/auth/callback"

    if not code_verifier:
        return render_template_string(AUTH_CALLBACK_HTML, success=False, error="Missing or expired PKCE session state. Please start sign-in again.")

    local_id = (config.GOOGLE_CLIENT_ID or "").strip()
    local_secret = (config.GOOGLE_CLIENT_SECRET or "").strip()

    try:
        if local_id and local_secret:
            # Self-hosted mode: exchange directly with Google including PKCE code_verifier
            token_resp = requests.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": local_id,
                    "client_secret": local_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                },
                timeout=15,
            )
        elif config.WORKER_BASE_URL:
            # Standard mode: exchange via Cloudflare Worker so config.GOOGLE_CLIENT_SECRET never ships in the desktop app
            token_resp = requests.post(
                f"{config.WORKER_BASE_URL.rstrip('/')}/api/auth/exchange",
                json={
                    "code": code,
                    "code_verifier": code_verifier,
                    "redirect_uri": redirect_uri,
                },
                timeout=15,
            )
        else:
            return render_template_string(AUTH_CALLBACK_HTML, success=False, error="No Worker URL or local OAuth credentials configured.")
    except Exception as e:
        return render_template_string(AUTH_CALLBACK_HTML, success=False, error=f"Network error during OAuth exchange: {e}")

    if not token_resp.ok:
        err_msg = token_resp.text
        try:
            err_json = token_resp.json()
            err_msg = err_json.get("error_description") or err_json.get("error") or err_msg
        except Exception:
            pass
        return render_template_string(AUTH_CALLBACK_HTML, success=False, error=f"Token exchange failed: {err_msg}")

    token_data = token_resp.json()
    id_token = token_data.get("id_token", "")
    access_token = token_data.get("access_token", "")
    refresh_token = token_data.get("refresh_token", "")
    expires_in = int(token_data.get("expires_in", 3600) or 3600)
    token_expiry = time.time() + expires_in

    user_info = token_data.get("user") if isinstance(token_data.get("user"), dict) else {}
    if not user_info and access_token:
        try:
            ui_resp = requests.get(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=15
            )
            if ui_resp.ok:
                user_info = ui_resp.json()
        except Exception:
            pass

    google_sub = user_info.get("sub", "")
    email = user_info.get("email", "")
    picture = user_info.get("picture", "")

    # Fallback to decode JWT id_token payload if userinfo fields were missing
    if (not google_sub or not email or not picture) and id_token:
        try:
            parts = id_token.split(".")
            if len(parts) >= 2:
                payload_b64 = parts[1]
                payload_b64 += "=" * (-len(payload_b64) % 4)
                jwt_payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode('utf-8')).decode('utf-8'))
                if not google_sub: google_sub = jwt_payload.get("sub", "")
                if not email: email = jwt_payload.get("email", "")
                if not picture: picture = jwt_payload.get("picture", "")
        except Exception:
            pass

    # Save profile with is_local=False and switch automatically to Cloud Mode
    app_state.OFFLINE_SESSION_ACTIVE = False
    with db.lock:
        prof = db._data.setdefault("user_profile", {})
        prof["is_local"] = False
    db.set_user_profile(
        google_sub=google_sub,
        email=email,
        id_token=id_token,
        picture=picture,
        refresh_token=refresh_token,
        token_expiry=token_expiry
    )
    prefs.update({"sync_mode": "cloud"})

    # Recover user's active nodes, fleets, and permissions from Cloud/Vault
    try:
        recover_account_state_from_cloud(google_sub=google_sub, email=email, id_token=id_token, clear_previous_if_different=True)
    except Exception as e:
        print(f"[Auth Callback Recovery] {e}")

    _CLOUD_SYNC_WAKE.set()
    threading.Thread(target=sync_account_to_cloud, kwargs={"force": True}, daemon=True).start()

    return render_template_string(AUTH_CALLBACK_HTML, success=True, email=email or "User")

@bp.route('/api/auth/status')
def auth_status():
    user_prof = db.get_user_profile()
    if _has_real_google_session(user_prof):
        return jsonify({
            "status": True,
            "authenticated": True,
            "is_local": False,
            "user": user_prof,
        })
    if getattr(app_state, "OFFLINE_SESSION_ACTIVE", False):
        return jsonify({
            "status": True,
            "authenticated": True,
            "is_local": True,
            "user": _ephemeral_local_profile(),
        })
    return jsonify({
        "status": False,
        "authenticated": False,
        "is_local": False,
        "user": None,
    })

@bp.route('/api/auth/signout', methods=['POST', 'GET'])
def auth_signout():
    was_local = bool(getattr(app_state, "OFFLINE_SESSION_ACTIVE", False)) or is_local_user()
    app_state.OFFLINE_SESSION_ACTIVE = False
    if was_local:
        return jsonify({
            "success": True,
            "status": False,
            "authenticated": False,
            "message": "Exited Offline Mode.",
        })
    # Flush current user's nodes & fleets to Cloud/Vault before clearing local session
    try:
        sync_account_to_cloud(force=True)
    except Exception:
        pass
    db.reset_workspace_for_account_switch()
    with LAN_NODES_LOCK:
        LAN_NODES.clear()
    return jsonify({"success": True, "status": False, "authenticated": False, "message": "Signed out successfully"})
