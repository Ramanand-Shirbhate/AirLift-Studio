"""Google PKCE OAuth helpers, Worker /api/auth/* proxy calls, token refresh, and local profile detection."""
import base64
import json
import os
import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from backend import config, state
from backend.config import email_storage_key, normalize_email, safe_name
from backend.storage import db


def _build_cloud_session():
    sess = requests.Session()
    retry_strategy = Retry(
        total=3,
        connect=3,
        read=3,
        status=3,
        backoff_factor=0.5,
        status_forcelist=(408, 429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry_strategy, pool_connections=16, pool_maxsize=32)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


CLOUD_SESSION = _build_cloud_session()


def is_local_user(prof=None):
    """True when unauthenticated or using Local / Offline (LAN) Workspace."""
    if prof is None:
        prof = db.get_user_profile()
    sub = str(prof.get("google_sub") or "").strip()
    email = str(prof.get("email") or "").strip().lower()
    if prof.get("is_local"):
        return True
    if sub == "local_workspace" or email in ("local@airlift.studio", "local@wifey.studio"):
        return True
    if not sub and not email:
        return True
    return False


def decode_jwt_exp(token_str):
    if not token_str or "." not in token_str:
        return 0
    try:
        parts = token_str.split(".")
        if len(parts) < 2:
            return 0
        b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64.encode("utf-8")).decode("utf-8"))
        return float(payload.get("exp", 0) or 0)
    except Exception:
        return 0


def get_google_client_id(force_refresh=False):
    """Returns configured GOOGLE_CLIENT_ID or fetches public client_id from Cloudflare Worker /api/auth/config."""
    local_id = (config.GOOGLE_CLIENT_ID or os.getenv("GOOGLE_CLIENT_ID", "")).strip()
    if local_id:
        return local_id
    now = time.time()
    if (
        not force_refresh
        and state.CLOUD_STATUS["cached_oauth_client_id"]
        and (now - state.CLOUD_STATUS["cached_oauth_fetch_at"] < 3600)
    ):
        return state.CLOUD_STATUS["cached_oauth_client_id"]
    if config.WORKER_BASE_URL:
        try:
            resp = CLOUD_SESSION.get(
                f"{config.WORKER_BASE_URL.rstrip('/')}/api/auth/config",
                timeout=(4.0, 6.0),
            )
            if resp.ok:
                cid = str((resp.json() or {}).get("client_id") or "").strip()
                if cid:
                    state.CLOUD_STATUS["cached_oauth_client_id"] = cid
                    state.CLOUD_STATUS["cached_oauth_fetch_at"] = now
                    return cid
        except Exception as e:
            print(f"[Auth Config] Worker fetch failed: {e}")
    return state.CLOUD_STATUS["cached_oauth_client_id"]


def get_valid_id_token(explicit_token=None):
    """Returns a fresh Google ID token, automatically refreshing via Worker /api/auth/refresh or local OAuth secret."""
    prof = db.get_user_profile()
    if is_local_user(prof) and not explicit_token:
        return ""
    tok = (explicit_token or prof.get("id_token") or "").strip()
    refresh_tok = (prof.get("refresh_token") or "").strip()
    if not tok and not refresh_tok:
        return ""
    now = time.time()
    exp = float(prof.get("token_expiry", 0) or 0) or decode_jwt_exp(tok)
    if tok and (exp == 0 or exp - now > 180):
        return tok
    if not refresh_tok:
        return tok
    with state._TOKEN_REFRESH_LOCK:
        prof = db.get_user_profile()
        tok2 = (prof.get("id_token") or "").strip()
        exp2 = float(prof.get("token_expiry", 0) or 0) or decode_jwt_exp(tok2)
        if tok2 and exp2 - time.time() > 180:
            return tok2
        try:
            local_id = (config.GOOGLE_CLIENT_ID or "").strip()
            local_secret = (config.GOOGLE_CLIENT_SECRET or "").strip()
            if local_id and local_secret:
                resp = CLOUD_SESSION.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": local_id,
                        "client_secret": local_secret,
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_tok,
                    },
                    timeout=(5.0, 10.0),
                )
            elif config.WORKER_BASE_URL:
                resp = CLOUD_SESSION.post(
                    f"{config.WORKER_BASE_URL.rstrip('/')}/api/auth/refresh",
                    json={"refresh_token": refresh_tok},
                    timeout=(5.0, 10.0),
                )
            else:
                return tok
            if resp.ok:
                tdata = resp.json()
                new_id_tok = tdata.get("id_token", "")
                expires_in = int(tdata.get("expires_in", 3600) or 3600)
                if new_id_tok:
                    db.set_user_profile(id_token=new_id_tok, token_expiry=time.time() + expires_in)
                    return new_id_tok
        except Exception as e:
            print(f"[Auth Refresh] Token refresh warning: {e}")
    return tok


def build_cloud_headers(token=None, extra=None):
    prof = db.get_user_profile()
    valid_tok = get_valid_id_token(token)
    headers = {
        "User-Agent": "AirLift-Studio/2.0",
        "ngrok-skip-browser-warning": "true",
    }
    if valid_tok and "." in valid_tok:
        headers["Authorization"] = f"Bearer {valid_tok}"
    if prof.get("google_sub"):
        headers["X-User-Sub"] = str(prof["google_sub"])
    if prof.get("email"):
        headers["X-User-Email"] = normalize_email(prof["email"])
    if extra:
        headers.update(extra)
    return headers


def get_active_cloud_slot(owner_slot=None, owner_email=None):
    """Returns the R2/Worker namespace slot for an owner (sub preferred, email_key fallback)."""
    if owner_slot:
        return safe_name(owner_slot)
    if owner_email:
        ekey = email_storage_key(owner_email)
        if ekey:
            return safe_name(ekey)
    prof = db.get_user_profile()
    sub = (prof.get("google_sub") or "").strip()
    if sub:
        return safe_name(sub)
    email = normalize_email(prof.get("email"))
    if email:
        return safe_name(email_storage_key(email))
    return ""
