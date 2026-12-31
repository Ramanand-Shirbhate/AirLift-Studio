"""Cloudflare Worker client, R2 S3 fallback, optional Ngrok manager, account recovery & collab sync."""
import json
import os
import random
import re
import secrets
import socket
import threading
import time
import urllib.parse

import boto3
import requests
from botocore.config import Config

from backend import config, state
from backend.auth import (
    CLOUD_SESSION,
    build_cloud_headers,
    get_active_cloud_slot,
    get_valid_id_token,
    is_local_user,
)
from backend.config import UDP_PORT, email_storage_key, normalize_email, safe_name, vault_path
from backend.network_lan import get_local_ip, nudge_devices
from backend.state import LAN_NODES, LAN_NODES_LOCK, _CLOUD_SYNC_WAKE, _NGROK_LOCK, _S3_LOCK, emit_ui_log
from backend.storage import db, get_sync_mode

def stop_ngrok_tunnel():
    """Cleanly stops any local pyngrok tunnel when switching to LAN mode."""
    # uses state.CLOUD_STATUS
    with _NGROK_LOCK:
        try:
            from pyngrok import ngrok
            for t in (ngrok.get_tunnels() or []):
                try:
                    ngrok.disconnect(t.public_url)
                except Exception:
                    pass
        except Exception:
            pass
        state.CLOUD_STATUS["ngrok_active"] = False
        state.CLOUD_STATUS["ngrok_url"] = "http://127.0.0.1:5050"
        state.CLOUD_STATUS["ngrok_last_error"] = ""
        state.CLOUD_STATUS["cloud_connecting"] = False
    return True

def ensure_ngrok_tunnel(force=False):
    """Connects or verifies Ngrok ONLY when config.NGROK_AUTHTOKEN & config.NGROK_STATIC_DOMAIN are explicitly configured."""
    # uses state.CLOUD_STATUS
    if not force and get_sync_mode() == "lan":
        state.CLOUD_STATUS["ngrok_active"] = False
        state.CLOUD_STATUS["ngrok_url"] = "http://127.0.0.1:5050"
        state.CLOUD_STATUS["ngrok_last_error"] = ""
        state.CLOUD_STATUS["cloud_connecting"] = False
        return False
    clean_domain = config.normalize_ngrok_domain(config.NGROK_STATIC_DOMAIN)
    if not clean_domain or not (config.NGROK_AUTHTOKEN or "").strip():
        # Ngrok is optional — Cloud Mode works cleanly with Cloudflare Worker + R2 alone
        state.CLOUD_STATUS["ngrok_active"] = False
        state.CLOUD_STATUS["ngrok_url"] = "http://127.0.0.1:5050"
        state.CLOUD_STATUS["ngrok_last_error"] = ""
        state.CLOUD_STATUS["cloud_connecting"] = False
        return False
    with _NGROK_LOCK:
        state.CLOUD_STATUS["cloud_connecting"] = True
        try:
            # 1. Check if an existing ngrok instance on this PC or another session is already serving the static domain
            try:
                probe = requests.get(
                    f"https://{clean_domain}/api/setup_status",
                    headers={"ngrok-skip-browser-warning": "true"},
                    timeout=(1.2, 2.0)
                )
                if probe.status_code == 200:
                    state.CLOUD_STATUS["ngrok_url"] = f"https://{clean_domain}"
                    state.CLOUD_STATUS["ngrok_active"] = True
                    state.CLOUD_STATUS["ngrok_last_error"] = ""
                    return True
            except Exception:
                pass

            # 2. Start / reuse a local pyngrok tunnel
            try:
                import logging
                logging.getLogger("pyngrok").setLevel(logging.CRITICAL)
                from pyngrok import ngrok, conf
                pyngrok_cfg = conf.get_default()
                pyngrok_cfg.log_event_callback = lambda *_a, **_kw: None
                ngrok.set_auth_token(config.NGROK_AUTHTOKEN)
                try:
                    tunnels = ngrok.get_tunnels()
                except Exception:
                    tunnels = []
                existing = [t for t in tunnels if clean_domain in (t.public_url or "")]
                if existing:
                    state.CLOUD_STATUS["ngrok_url"] = existing[0].public_url.rstrip('/')
                    state.CLOUD_STATUS["ngrok_active"] = True
                    state.CLOUD_STATUS["ngrok_last_error"] = ""
                    return True

                target_url = f"https://{clean_domain}"
                try:
                    # pyngrok v9+ / ngrok v3 agent endpoint config
                    ngrok_tunnel = ngrok.connect(5050, url=target_url)
                except Exception as v3_err:
                    v3_msg = str(v3_err)
                    # Fall back to legacy keyword args only for older pyngrok / ngrok v2 agents
                    if "ERR_NGROK_334" in v3_msg or "already online" in v3_msg:
                        raise
                    if ("unexpected keyword argument" in v3_msg) or ("field url not found" in v3_msg):
                        ngrok_tunnel = ngrok.connect(5050, domain=clean_domain, bind_tls=True)
                    else:
                        raise

                state.CLOUD_STATUS["ngrok_url"] = ngrok_tunnel.public_url.rstrip('/')
                state.CLOUD_STATUS["ngrok_active"] = True
                state.CLOUD_STATUS["ngrok_last_error"] = ""
                if 'emit_ui_log' in globals():
                    emit_ui_log(f"[Ngrok] Optional tunnel online: {state.CLOUD_STATUS["ngrok_url"]}")
                return True
            except Exception as e:
                err_str = str(e)
                if "ERR_NGROK_334" in err_str or "already online" in err_str:
                    state.CLOUD_STATUS["ngrok_url"] = f"https://{clean_domain}"
                    state.CLOUD_STATUS["ngrok_active"] = True
                    state.CLOUD_STATUS["ngrok_last_error"] = ""
                    return True
                state.CLOUD_STATUS["ngrok_active"] = False
                state.CLOUD_STATUS["ngrok_url"] = "http://127.0.0.1:5050"
                state.CLOUD_STATUS["ngrok_last_error"] = err_str[:300]
                print(f"[Ngrok] Tunnel failed: {state.CLOUD_STATUS["ngrok_last_error"]}")
                return False
        finally:
            state.CLOUD_STATUS["cloud_connecting"] = False

def activate_cloud_sync_now(reason="startup"):
    """Activates Cloudflare Worker sync (and optional Ngrok if configured) when in Cloud mode with a signed-in user."""
    # uses state.CLOUD_STATUS
    if get_sync_mode() != "cloud":
        return
    if is_local_user():
        return
    if 'emit_ui_log' in globals():
        emit_ui_log(f"[Cloud Sync] Activating cloud sync ({reason})...")
    if config.is_ngrok_configured():
        ok = ensure_ngrok_tunnel()
        if ok and 'emit_ui_log' in globals():
            emit_ui_log(f"[Ngrok] Optional tunnel online: {state.CLOUD_STATUS["ngrok_url"]}")
        elif 'emit_ui_log' in globals() and state.CLOUD_STATUS["ngrok_last_error"]:
            short_err = state.CLOUD_STATUS["ngrok_last_error"].splitlines()[0][:140]
            emit_ui_log(f"[Ngrok] Optional tunnel unavailable ({short_err}) — Worker + R2 cloud sync remains active.")
    try:
        if 'poll_collaboration_updates' in globals():
            poll_collaboration_updates()
        if 'sync_account_to_cloud' in globals():
            sync_account_to_cloud(force=False)
        state.CLOUD_STATUS["last_cloud_sync_at"] = time.time()
    except Exception as e:
        print(f"[Cloud Sync] Initial sync error: {e}")


def build_cloud_manifest_tiers(fleet_id, device_id=None, owner_slot=None, owner_email=None):
    """Returns (global_url, custom_fleet_url, device_url) for 3-tier OTA polling: All Nodes > Fleet > Node."""
    if not config.WORKER_BASE_URL:
        return "", "", ""
    slot = get_active_cloud_slot(owner_slot=owner_slot, owner_email=owner_email)
    if not slot:
        return "", "", ""
    base = config.WORKER_BASE_URL.rstrip("/")
    global_url = f"{base}/users/{slot}/DefaultFleet/manifest.json"
    eff_fleet = str(fleet_id or "DefaultFleet").strip() or "DefaultFleet"
    if eff_fleet == "DefaultFleet" or eff_fleet.lower() == "all nodes":
        fleet_url = ""
    else:
        fleet_url = f"{base}/users/{slot}/{safe_name(eff_fleet)}/manifest.json"
    dev_url = f"{base}/users/{slot}/devices/{safe_name(device_id)}/manifest.json" if device_id else ""
    return global_url, fleet_url, dev_url


def build_cloud_manifest_urls(fleet_id, device_id=None, owner_slot=None, owner_email=None):
    """Returns (fleet_manifest_url, device_manifest_url) on Cloudflare Worker, or ('', '') if unavailable."""
    global_url, fleet_url, dev_url = build_cloud_manifest_tiers(
        fleet_id, device_id=device_id, owner_slot=owner_slot, owner_email=owner_email
    )
    return (fleet_url or global_url), dev_url

def push_cloud_manifest_update(fleet_id, target_build=0, download_url="", device_id=None,
                               owner_slot=None, owner_email=None, clear=False, id_token=None):
    """Updates or clears a static manifest.json on the Cloudflare Worker so cloud-polling ESP32/ESP8266 stay in sync."""
    if not config.WORKER_BASE_URL:
        return False
    prof = db.get_user_profile()
    # In explicit LAN mode, skip cloud manifest push cleanly (firmware is served directly over LAN).
    if not owner_slot and get_sync_mode() == "lan":
        return False

    token = get_valid_id_token(id_token)
    if not (token or prof.get("google_sub") or prof.get("email")):
        return False
    payload = {
        "fleet": fleet_id or "DefaultFleet",
        "device_id": device_id or "",
        "target_build": int(target_build or 0),
        "download_url": download_url or "",
        "clear": bool(clear),
        "owner_slot": owner_slot or "",
        "owner_email": normalize_email(owner_email) if owner_email else "",
    }
    try:
        resp = cloud_request(
            "POST",
            f"{config.WORKER_BASE_URL}/api/manifest/update",
            retries=2,
            backoff=0.4,
            timeout=(4.0, 10.0),
            json=payload,
            headers=build_cloud_headers(token, {"Content-Type": "application/json"}),
        )
        return bool(resp is not None and resp.status_code in (200, 201))
    except Exception as e:
        print(f"[Worker Manifest Update] Warning: {e}")
        return False

def cloud_request(method, url, retries=3, backoff=0.6, timeout=(5.0, 15.0), **kwargs):
    """Executes an HTTP request against Cloud Worker / OAuth with exponential backoff + jitter."""
    last_exc = None
    for attempt in range(retries):
        try:
            resp = CLOUD_SESSION.request(method, url, timeout=timeout, **kwargs)
            if resp.status_code not in (408, 429, 500, 502, 503, 504):
                return resp
            last_exc = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
        except requests.RequestException as exc:
            last_exc = exc
        if attempt < retries - 1:
            sleep_s = backoff * (2 ** attempt) + random.uniform(0.05, 0.25)
            time.sleep(sleep_s)
    if last_exc:
        raise last_exc
    return None


def reset_s3_client():
    # uses state.CLOUD_STATUS
    with _S3_LOCK:
        state.CLOUD_STATUS["s3_client"] = None

def get_s3_client():
    # uses state.CLOUD_STATUS
    with _S3_LOCK:
        if not config.R2_ACCOUNT_ID or not config.R2_ACCESS_KEY or not config.R2_SECRET_KEY:
            raise ValueError("Cloudflare R2 credentials not configured. Please update your settings.")
        if state.CLOUD_STATUS["s3_client"] is None:
            state.CLOUD_STATUS["s3_client"] = boto3.client(
                "s3",
                endpoint_url=f"https://{config.R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
                aws_access_key_id=config.R2_ACCESS_KEY,
                aws_secret_access_key=config.R2_SECRET_KEY,
                config=Config(
                    signature_version="s3v4",
                    connect_timeout=8,
                    read_timeout=30,
                    retries={"max_attempts": 4, "mode": "adaptive"},
                    tcp_keepalive=True,
                    max_pool_connections=20,
                )
            )
        return state.CLOUD_STATUS["s3_client"]

def s3_operation_with_retry(fn, retries=3):
    last_err = None
    for attempt in range(retries):
        try:
            s3 = get_s3_client()
            return fn(s3)
        except Exception as e:
            last_err = e
            reset_s3_client()
            if attempt < retries - 1:
                time.sleep(0.5 * (2 ** attempt))
    raise last_err


def resolve_api_url(url_str):
    """Replaces localhost/127.0.0.1 with PC local network IP for ESP32 connectivity."""
    if not url_str:
        return f"http://{get_local_ip()}:5050"
    url_str = url_str.rstrip('/')
    if "127.0.0.1" in url_str or "localhost" in url_str:
        local_ip = get_local_ip()
        url_str = url_str.replace("127.0.0.1", local_ip).replace("localhost", local_ip)
    return url_str

def safe_name(value):
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(value))[:64] or "x"

def lan_firmware_url(filename):
    raw_port = (os.environ.get("AIRLIFT_PORT") or "").strip()
    try:
        port = int(raw_port) if raw_port else int(getattr(config, "APP_PORT", 5050) or 5050)
    except ValueError:
        port = int(getattr(config, "APP_PORT", 5050) or 5050)
    return f"http://{get_local_ip()}:{port}/api/lan/firmware/{filename}"

def prune_lan_firmware(keep=16):
    try:
        files = sorted((os.path.join(config.LAN_FIRMWARE_DIR, f) for f in os.listdir(config.LAN_FIRMWARE_DIR) if f.endswith(".bin")),
                       key=os.path.getmtime, reverse=True)
        for old in files[keep:]:
            try:
                os.remove(old)
            except OSError:
                pass
    except Exception:
        pass

def upload_firmware_to_cloud(fleet_id, binary_bytes, build_num, id_token=None,
                             owner_slot=None, owner_email=None, device_id=None):
    build_num = int(build_num)
    os.makedirs(config.LAN_FIRMWARE_DIR, exist_ok=True)
    # Always keep a LAN copy (own file per fleet/build, so deploys never overwrite each other)
    lan_name = f"{safe_name(fleet_id)}_build_{build_num}.bin"
    # Only cache locally for own deploys so a collaborator's shared deploy doesn't shadow owner's local file name
    if not owner_slot:
        try:
            with open(os.path.join(config.LAN_FIRMWARE_DIR, lan_name), "wb") as f:
                f.write(binary_bytes)
            prune_lan_firmware()
        except Exception as e:
            print(f"[LAN Cache] Error saving binary: {e}")

    # In explicit LAN mode, serve firmware directly from the local LAN server without cloud upload.
    if not owner_slot and get_sync_mode() == "lan":
        return lan_firmware_url(lan_name)

    token = get_valid_id_token(id_token)
    prof = db.get_user_profile()
    has_user = bool(token or prof.get("google_sub") or prof.get("email"))

    # 1. Cloudflare Worker Gateway (with retries, grant-verified shared X-Owner-Slot & static manifest.json)
    if config.WORKER_BASE_URL and has_user:
        worker_upload_url = f"{config.WORKER_BASE_URL}/api/firmware/upload"
        extra_hdrs = {
            "X-Fleet-ID": safe_name(fleet_id),
            "X-Build-Num": str(build_num),
        }
        if owner_slot:
            extra_hdrs["X-Owner-Slot"] = safe_name(owner_slot)
        if owner_email:
            extra_hdrs["X-Owner-Email"] = normalize_email(owner_email)
        if device_id:
            extra_hdrs["X-Device-ID"] = safe_name(device_id)
        for attempt in range(3):
            try:
                headers = build_cloud_headers(token, extra_hdrs)
                files = {"file": (f"{safe_name(fleet_id)}_build_{build_num}.bin", binary_bytes, "application/octet-stream")}
                data = {"fleet": safe_name(fleet_id), "build": str(build_num)}
                resp = CLOUD_SESSION.post(worker_upload_url, headers=headers, files=files, data=data, timeout=(10.0, 90.0))
                if resp.status_code in (200, 201):
                    res_json = resp.json()
                    url = res_json.get("download_url") or res_json.get("url")
                    if url:
                        return url
                print(f"[Worker] Upload attempt {attempt + 1}/3 returned {resp.status_code}: {resp.text[:160]}")
                if resp.status_code in (401, 403):
                    emit_ui_log(f"[Cloud] [ERROR] Worker upload rejected (HTTP {resp.status_code}): check sign-in or shared permission.")
                    break
            except Exception as e:
                print(f"[Worker] Upload attempt {attempt + 1}/3 error: {e}")
            if attempt < 2:
                time.sleep(0.8 * (2 ** attempt))
    else:
        if not config.WORKER_BASE_URL:
            print("[Worker] Upload skipped: WORKER_BASE_URL not configured")
        elif not has_user:
            print("[Worker] Upload skipped: no signed-in cloud user identity")

    # 2. Direct Cloudflare R2 S3 fallback (with adaptive retries + static manifest.json write)
    if config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY and config.R2_SECRET_KEY:
        try:
            target_slot = get_active_cloud_slot(owner_slot=owner_slot, owner_email=owner_email)
            remote_key = f"users/{target_slot}/{safe_name(fleet_id)}/firmware_b{build_num}.bin" if target_slot else f"{safe_name(fleet_id)}/build_{build_num}.bin"
            def _put_and_sign(s3):
                s3.put_object(
                    Bucket=config.R2_BUCKET,
                    Key=remote_key,
                    Body=binary_bytes,
                    ContentType="application/octet-stream"
                )
                signed_url = s3.generate_presigned_url(
                    'get_object',
                    Params={'Bucket': config.R2_BUCKET, 'Key': remote_key},
                    ExpiresIn=86400
                )
                if target_slot:
                    m_key = (f"users/{target_slot}/devices/{safe_name(device_id)}/manifest.json"
                             if device_id else f"users/{target_slot}/{safe_name(fleet_id)}/manifest.json")
                    m_body = json.dumps({
                        "target_build": build_num,
                        "version": build_num,
                        "firmware_url": signed_url,
                        "download_url": signed_url,
                        "fleet": fleet_id,
                        "device_id": device_id or None,
                        "updated_at": int(time.time() * 1000),
                    }).encode("utf-8")
                    s3.put_object(Bucket=config.R2_BUCKET, Key=m_key, Body=m_body, ContentType="application/json", CacheControl="no-store")
                return signed_url
            return s3_operation_with_retry(_put_and_sign, retries=3)
        except Exception as e:
            print(f"[R2] Direct S3 upload error: {e}")

    # 3. LAN / Tunnel HTTP fallback
    if not owner_slot:
        try:
            with open(os.path.join(config.LAN_FIRMWARE_DIR, lan_name), "wb") as f:
                f.write(binary_bytes)
        except Exception:
            pass
    if state.CLOUD_STATUS["ngrok_active"] and state.CLOUD_STATUS["ngrok_url"].startswith("https://"):
        return f"{state.CLOUD_STATUS["ngrok_url"].rstrip('/')}/api/lan/firmware/{lan_name}"
    return lan_firmware_url(lan_name)


def cloud_store_write_json(slot_key, payload_dict, token=None):
    """Writes a JSON state object to Local Vault, Cloudflare Worker, and Cloudflare R2 with retry logic."""
    if not slot_key:
        return False
    raw_bytes = json.dumps(payload_dict, indent=2).encode("utf-8")
    wrote_local = False
    remote_configured = False
    wrote_remote = False

    # 1. Always persist in local multi-account vault (enables instant local recovery & offline resilience)
    try:
        os.makedirs(config.CLOUD_VAULT_DIR, exist_ok=True)
        vp = vault_path(slot_key)
        tmp = f"{vp}.{secrets.token_hex(4)}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(raw_bytes.decode("utf-8"))
        os.replace(tmp, vp)
        wrote_local = True
    except Exception as e:
        print(f"[CloudVault] Local write error for {slot_key}: {e}")

    prof = db.get_user_profile()
    if is_local_user(prof):
        return wrote_local
    is_collab_slot = str(slot_key).endswith("_collab")
    has_auth = bool(is_collab_slot or token or prof.get("id_token") or prof.get("google_sub") or prof.get("email"))

    # 2. Cloudflare Worker Gateway (with retries)
    if config.WORKER_BASE_URL and has_auth:
        remote_configured = True
        try:
            url = f"{config.WORKER_BASE_URL}/users/{slot_key}/airlift_db.json"
            headers = build_cloud_headers(token, {"Content-Type": "application/json"})
            resp = cloud_request("PUT", url, retries=3, backoff=0.5, timeout=(4.0, 10.0), data=raw_bytes, headers=headers)
            if resp is not None and resp.status_code in (200, 201, 204):
                wrote_remote = True
        except Exception as e:
            print(f"[CloudStore Worker PUT] {slot_key}: {e}")

    # 3. Direct Cloudflare R2 S3 fallback
    if config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY and config.R2_SECRET_KEY:
        remote_configured = True
        try:
            def _put_db(s3):
                s3.put_object(
                    Bucket=config.R2_BUCKET,
                    Key=f"users/{slot_key}/airlift_db.json",
                    Body=raw_bytes,
                    ContentType="application/json"
                )
            s3_operation_with_retry(_put_db, retries=2)
            wrote_remote = True
        except Exception as e:
            print(f"[CloudStore R2 PUT] {slot_key}: {e}")

    # If remote cloud is configured but failed due to transient network error, signal caller to retry later
    if remote_configured and not wrote_remote:
        db._cloud_dirty = True
    return wrote_remote or wrote_local

def cloud_store_read_json(slot_key, token=None):
    """Reads the freshest JSON state object from Cloudflare Worker, Cloudflare R2, or Local Vault."""
    if not slot_key:
        return None
    candidates = []
    prof = db.get_user_profile()
    if is_local_user(prof):
        return wrote_local
    is_collab_slot = str(slot_key).endswith("_collab")
    has_auth = bool(is_collab_slot or token or prof.get("id_token") or prof.get("google_sub") or prof.get("email"))

    # 1. Cloudflare Worker Gateway
    if config.WORKER_BASE_URL and has_auth:
        try:
            for _db_name in ("airlift_db.json", "wifey_db.json"):
                url = f"{config.WORKER_BASE_URL}/users/{slot_key}/{_db_name}"
                headers = build_cloud_headers(token)
                resp = cloud_request("GET", url, retries=2, backoff=0.4, timeout=(4.0, 8.0), headers=headers)
                if resp is not None and resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and (data.get("devices") is not None or data.get("manifest") is not None or data.get("updated_at") or data.get("inbox_requests") is not None or data.get("public_catalog") is not None):
                        candidates.append(data)
                        break
        except Exception:
            pass

    # 2. Cloudflare R2 S3
    if config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY and config.R2_SECRET_KEY:
        try:
            def _get_db(s3):
                for _db_name in ("airlift_db.json", "wifey_db.json"):
                    try:
                        obj = s3.get_object(Bucket=config.R2_BUCKET, Key=f"users/{slot_key}/{_db_name}")
                        return json.loads(obj['Body'].read().decode('utf-8'))
                    except Exception:
                        continue
                return None
            data = s3_operation_with_retry(_get_db, retries=2)
            if isinstance(data, dict):
                candidates.append(data)
        except Exception:
            pass

    # 3. Local multi-account vault fallback
    vp = vault_path(slot_key)
    if os.path.exists(vp):
        try:
            with open(vp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                candidates.append(data)
        except Exception:
            pass

    if not candidates:
        return None
    candidates.sort(
        key=lambda d: (
            float(d.get("updated_at", 0) or 0),
            len(d.get("inbox_requests", []) or []),
            len(d.get("active_grants", []) or []),
            len(d.get("devices", {}) or {})
        ),
        reverse=True
    )
    return candidates[0]

def broadcast_lan_collab(packet):
    """Broadcasts a real-time collaboration event over UDP port 53535 so LAN Studio peers react instantly."""
    try:
        msg = dict(packet)
        msg["airlift_collab"] = True
        msg["wifey_collab"] = True
        raw = json.dumps(msg).encode("utf-8")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if hasattr(socket, "SO_BROADCAST"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.sendto(raw, ("255.255.255.255", UDP_PORT))
            sock.sendto(raw, ("127.0.0.1", UDP_PORT))
        finally:
            sock.close()
    except Exception:
        pass

def build_owner_grant_snapshot(snapshot_data, scope_type, target_id):
    """Extracts the permitted manifest and devices subset for a given grant scope."""
    all_manifests = snapshot_data.get("manifest", {}) or {}
    all_devices = snapshot_data.get("devices", {}) or {}
    perm_manifests = {}
    perm_devices = {}

    if scope_type == "all" or target_id == "*":
        for k, v in all_manifests.items():
            perm_manifests[k] = dict(v) if isinstance(v, dict) else {"target_build": 100, "firmware_url": ""}
        for k, v in all_devices.items():
            if isinstance(v, dict):
                perm_devices[k] = dict(v)
    elif scope_type == "fleet":
        if target_id in all_manifests and isinstance(all_manifests[target_id], dict):
            perm_manifests[target_id] = dict(all_manifests[target_id])
        else:
            perm_manifests[target_id] = {"target_build": 100, "firmware_url": ""}
        for k, v in all_devices.items():
            if isinstance(v, dict) and v.get("fleet") == target_id:
                perm_devices[k] = dict(v)
    elif scope_type == "node":
        dev = all_devices.get(target_id)
        if isinstance(dev, dict):
            perm_devices[target_id] = dict(dev)
            fl_name = dev.get("fleet", "DefaultFleet")
            if fl_name in all_manifests and isinstance(all_manifests[fl_name], dict):
                perm_manifests[fl_name] = dict(all_manifests[fl_name])
            else:
                perm_manifests[fl_name] = {"target_build": 100, "firmware_url": ""}

    return perm_manifests, perm_devices

def sync_account_to_cloud(force=False):
    """Pushes the signed-in user's database and collaboration mailbox to Cloud & Vault."""
    prof = db.get_user_profile()
    if is_local_user(prof):
        return None
    sub = (prof.get("google_sub") or "").strip()
    email = normalize_email(prof.get("email"))
    token = (prof.get("id_token") or "").strip()
    if not sub and not email:
        return False

    now = time.time()
    with db.lock:
        if not force and not db._cloud_dirty:
            return False
        db._cloud_dirty = False
        db._data["updated_at"] = now
        snapshot = json.loads(json.dumps(db._data))

    # Write primary user DB under both google_sub and email_storage_key so any PC can recover by either key
    if sub:
        cloud_store_write_json(sub, snapshot, token=token)
    ekey = email_storage_key(email)
    if ekey:
        cloud_store_write_json(ekey, snapshot, token=token)

        # Also update the owner's public collaboration mailbox ({ekey}_collab)
        collab_slot = f"{ekey}_collab"
        existing_box = cloud_store_read_json(collab_slot, token=token) or {}
        existing_inbox = existing_box.get("inbox_requests", []) if isinstance(existing_box, dict) else []
        existing_mutations = existing_box.get("shared_mutations", []) if isinstance(existing_box, dict) else []
        existing_grants = existing_box.get("active_grants", []) if isinstance(existing_box, dict) else []

        # Merge any local access_requests statuses back into the mailbox
        by_id = {r.get("request_id"): dict(r) for r in existing_inbox if isinstance(r, dict) and r.get("request_id")}
        for local_req in snapshot.get("access_requests", []):
            if isinstance(local_req, dict) and local_req.get("request_id"):
                by_id[local_req["request_id"]] = dict(local_req)

        # Refresh live snapshots inside active grants (including push-delivered grants from other owners)
        grants_map = {
            g.get("grant_id"): dict(g)
            for g in existing_grants
            if isinstance(g, dict) and g.get("grant_id") and normalize_email(g.get("owner_email")) != email
        }
        for g in snapshot.get("access_grants", []):
            if not isinstance(g, dict) or not g.get("grant_id"):
                continue
            g_copy = dict(g)
            if g_copy.get("status") == "approved" and float(g_copy.get("expires_at", 0) or 0) > now:
                pm, pd = build_owner_grant_snapshot(snapshot, g_copy.get("scope_type", "all"), g_copy.get("target_id", "*"))
                g_copy["manifest"] = pm
                g_copy["devices"] = pd
                g_copy["owner_email"] = email
                g_copy["owner_sub"] = sub
                g_copy["owner_url"] = state.CLOUD_STATUS["ngrok_url"]
            grants_map[g_copy["grant_id"]] = g_copy
        active_grants = list(grants_map.values())

        catalog_fleets = list((snapshot.get("manifest") or {}).keys())
        if "DefaultFleet" not in catalog_fleets and snapshot.get("devices"):
            catalog_fleets.insert(0, "DefaultFleet")
        catalog_nodes = [
            {"id": did, "fleet": d.get("fleet", "DefaultFleet"), "build": int(d.get("current_build", 100))}
            for did, d in (snapshot.get("devices") or {}).items() if isinstance(d, dict)
        ]

        collab_payload = {
            "owner_email": email,
            "owner_sub": sub,
            "owner_url": state.CLOUD_STATUS["ngrok_url"],
            "updated_at": now,
            "public_catalog": {
                "fleets": catalog_fleets,
                "nodes": catalog_nodes
            },
            "inbox_requests": list(by_id.values()),
            "active_grants": active_grants,
            "shared_mutations": existing_mutations[-100:]
        }
        cloud_store_write_json(collab_slot, collab_payload, token=token)

    return True

def recover_account_state_from_cloud(google_sub, email, id_token="", clear_previous_if_different=True):
    """Recovers all active nodes, fleets, and collaboration permissions for the user across any PC."""
    email_norm = normalize_email(email)
    sub_clean = str(google_sub or "").strip()
    ekey = email_storage_key(email_norm)

    prev_prof = db.get_user_profile()
    prev_email = normalize_email(prev_prof.get("email"))
    prev_sub = str(prev_prof.get("google_sub") or "").strip()

    # If switching directly from one signed-in user to a different user, save previous user first and reset workspace
    if clear_previous_if_different and ((prev_email and email_norm and prev_email != email_norm) or (prev_sub and sub_clean and prev_sub != sub_clean)):
        try:
            sync_account_to_cloud(force=True)
        except Exception:
            pass
        db.reset_workspace_for_account_switch()
        with LAN_NODES_LOCK:
            LAN_NODES.clear()

    # Fetch remote state from sub slot and email slot
    remote_by_sub = cloud_store_read_json(sub_clean, token=id_token) if sub_clean else None
    remote_by_email = cloud_store_read_json(ekey, token=id_token) if ekey else None

    recovered_nodes = 0
    recovered_fleets = 0
    with db.lock:
        for remote in (remote_by_sub, remote_by_email):
            if not isinstance(remote, dict):
                continue
            try:
                rem_max = int(remote.get("max_allocated_build") or 100)
                if rem_max > int(db._data.get("max_allocated_build") or 100):
                    db._data["max_allocated_build"] = rem_max
            except (TypeError, ValueError):
                pass
            # Merge manifests (fleets)
            for fl_name, fl_data in (remote.get("manifest") or {}).items():
                if not isinstance(fl_data, dict):
                    continue
                local_fl = db._data["manifest"].get(fl_name)
                if not local_fl or int(fl_data.get("target_build", 100)) >= int(local_fl.get("target_build", 100)):
                    db._data["manifest"][fl_name] = {
                        "target_build": int(fl_data.get("target_build", 100)),
                        "firmware_url": fl_data.get("firmware_url", "") or (local_fl or {}).get("firmware_url", "")
                    }
            # Merge active hardware nodes (devices)
            for dev_id, dev_data in (remote.get("devices") or {}).items():
                if not isinstance(dev_data, dict):
                    continue
                local_dev = db._data["devices"].get(dev_id)
                if not local_dev:
                    db._data["devices"][dev_id] = dict(dev_data)
                else:
                    # Keep the most recently seen / highest build state
                    rem_seen = float(dev_data.get("last_seen", 0) or 0)
                    loc_seen = float(local_dev.get("last_seen", 0) or 0)
                    if rem_seen >= loc_seen:
                        merged = dict(local_dev)
                        merged.update(dev_data)
                        merged["current_build"] = max(int(local_dev.get("current_build", 100)), int(dev_data.get("current_build", 100)))
                        db._data["devices"][dev_id] = merged
        # Never let a stale remote device override shadow a higher merged global/fleet target_build
        global_tb = 100
        try:
            global_tb = max(100, int((db._data.get("manifest", {}).get("DefaultFleet") or {}).get("target_build", 100)))
        except (TypeError, ValueError):
            global_tb = 100
        for dev_data in db._data.get("devices", {}).values():
            if not isinstance(dev_data, dict):
                continue
            try:
                fl_tb = int(db._data.get("manifest", {}).get(dev_data.get("fleet"), {}).get("target_build", 100))
            except (TypeError, ValueError):
                fl_tb = 100
            floor_tb = max(global_tb, fl_tb)
            # Keep target_build monotonic with legacy custom_build_override if missing
            if "target_build" not in dev_data or dev_data.get("target_build") is None:
                try:
                    dev_data["target_build"] = max(100, int(dev_data.get("custom_build_override") or 100))
                except (TypeError, ValueError):
                    dev_data["target_build"] = 100
            ov = dev_data.get("custom_build_override")
            if ov is not None and not isinstance(ov, bool):
                try:
                    if int(ov) < floor_tb:
                        dev_data["custom_build_override"] = None
                        dev_data["custom_firmware_url"] = None
                except (TypeError, ValueError):
                    pass

            # Merge collaboration lists by ID
            for key_name, id_field in (
                ("access_requests", "request_id"),
                ("outgoing_requests", "request_id"),
                ("access_grants", "grant_id"),
                ("shared_with_me", "grant_id")
            ):
                existing_map = {item.get(id_field): item for item in db._data.get(key_name, []) if isinstance(item, dict) and item.get(id_field)}
                for item in (remote.get(key_name) or []):
                    if isinstance(item, dict) and item.get(id_field):
                        existing_map[item[id_field]] = dict(item)
                db._data[key_name] = list(existing_map.values())

        recovered_nodes = len(db._data.get("devices", {}))
        recovered_fleets = len(db._data.get("manifest", {}))

    db.save(sync_cloud=True)
    # Also pull latest collaboration mailbox updates (incoming requests & shared grants)
    poll_collaboration_updates()
    sync_account_to_cloud(force=True)

    emit_ui_log(f"🎉 [Account Sync] Recovered {recovered_nodes} active node(s) and {recovered_fleets} fleet(s) for {email_norm or sub_clean}.")
    return {"recovered_nodes": recovered_nodes, "recovered_fleets": recovered_fleets}

def poll_collaboration_updates():
    """Polls the signed-in user's collaboration mailbox for incoming requests, collaborator mutations,
    and refreshes any shared grants from other owners."""
    prof = db.get_user_profile()
    if is_local_user(prof):
        return
    my_email = normalize_email(prof.get("email"))
    my_sub = (prof.get("google_sub") or "").strip()
    my_token = (prof.get("id_token") or "").strip()
    if not my_email:
        return

    now = time.time()
    my_ekey = email_storage_key(my_email)
    changed_local = False

    # 1. Check our own collaboration mailbox ({my_ekey}_collab) for incoming requests & collaborator mutations
    my_box = cloud_store_read_json(f"{my_ekey}_collab", token=my_token)
    if isinstance(my_box, dict):
        with db.lock:
            known_reqs = {r.get("request_id"): r for r in db._data.get("access_requests", []) if isinstance(r, dict) and r.get("request_id")}
            for req in (my_box.get("inbox_requests") or []):
                if not isinstance(req, dict) or not req.get("request_id"):
                    continue
                rid = req["request_id"]
                if rid not in known_reqs:
                    known_reqs[rid] = dict(req)
                    changed_local = True
                    emit_ui_log(f"🔔 [Collab] New permission request from {req.get('requester_email')} for {req.get('scope_type')}: '{req.get('target_id')}' ({req.get('requested_duration_min')}m)")
                elif req.get("status") != known_reqs[rid].get("status") and known_reqs[rid].get("status") == "pending":
                    known_reqs[rid].update(req)
                    changed_local = True
            db._data["access_requests"] = list(known_reqs.values())

            # Apply any mutations pushed by authorized collaborators within their valid grant window
            applied_ids = set(db._data.get("applied_mutations", []))
            grants_by_id = {
                g.get("grant_id"): g for g in db._data.get("access_grants", [])
                if isinstance(g, dict) and g.get("status") == "approved"
            }
            for mut in (my_box.get("shared_mutations") or []):
                if not isinstance(mut, dict):
                    continue
                mid = mut.get("mutation_id")
                gid = mut.get("grant_id")
                if not mid or mid in applied_ids:
                    continue
                grant = grants_by_id.get(gid)
                mut_time = float(mut.get("timestamp", 0) or 0)
                if not grant or mut_time > float(grant.get("expires_at", 0) or 0):
                    applied_ids.add(mid)
                    continue

                mtype = mut.get("type")
                actor = mut.get("actor_email", "collaborator")
                if mtype == "deploy_fleet":
                    fl = mut.get("fleet") or "DefaultFleet"
                    bnum = int(mut.get("target_build", 101))
                    furl = mut.get("firmware_url", "")
                    manifest = db._data.setdefault("manifest", {})
                    if fl == "DefaultFleet":
                        manifest["DefaultFleet"] = {"target_build": bnum, "firmware_url": furl}
                        for fn in list(manifest.keys()):
                            manifest[fn] = {"target_build": bnum, "firmware_url": furl}
                        for d in db._data.get("devices", {}).values():
                            if isinstance(d, dict):
                                d["target_build"] = bnum
                                d["custom_firmware_url"] = furl
                                d["custom_build_override"] = None
                    else:
                        manifest[fl] = {"target_build": bnum, "firmware_url": furl}
                        for d in db._data.get("devices", {}).values():
                            if isinstance(d, dict) and d.get("fleet") == fl:
                                d["target_build"] = bnum
                                d["custom_firmware_url"] = furl
                                d["custom_build_override"] = None
                    changed_local = True
                    label_fl = "All Nodes" if fl == "DefaultFleet" else f"your fleet '{fl}'"
                    emit_ui_log(f"🤝 [Collab] {actor} deployed Build #{bnum} to {label_fl}.")
                    nudge_devices(fleet=fl)
                elif mtype == "deploy_nodes":
                    bnum = int(mut.get("target_build", 101))
                    furl = mut.get("firmware_url", "")
                    nids = mut.get("device_ids") or []
                    for did in nids:
                        if did in db._data.get("devices", {}):
                            db._data["devices"][did]["target_build"] = bnum
                            db._data["devices"][did]["custom_build_override"] = bnum
                            db._data["devices"][did]["custom_firmware_url"] = furl
                    changed_local = True
                    emit_ui_log(f"🤝 [Collab] {actor} deployed Build #{bnum} to node(s): {', '.join(nids)}.")
                    nudge_devices(device_ids=nids)
                elif mtype == "override_node":
                    did = mut.get("device_id")
                    if did in db._data.get("devices", {}):
                        if mut.get("clear"):
                            db._data["devices"][did]["custom_build_override"] = None
                            db._data["devices"][did]["custom_firmware_url"] = None
                        else:
                            db._data["devices"][did]["custom_build_override"] = int(mut.get("build_num", 100))
                            db._data["devices"][did]["custom_firmware_url"] = mut.get("firmware_url")
                        changed_local = True
                        emit_ui_log(f"🤝 [Collab] {actor} updated build override on node '{did}'.")
                elif mtype == "reassign_fleet":
                    did = mut.get("device_id")
                    nfl = mut.get("new_fleet")
                    if did in db._data.get("devices", {}) and nfl:
                        db._data["devices"][did]["fleet"] = nfl
                        db._data.setdefault("manifest", {}).setdefault(nfl, {"target_build": 100, "firmware_url": ""})
                        changed_local = True
                        emit_ui_log(f"🤝 [Collab] {actor} reassigned node '{did}' to fleet '{nfl}'.")

                applied_ids.add(mid)
            db._data["applied_mutations"] = list(applied_ids)[-200:]

            # Mark expired grants on owner side
            for g in db._data.get("access_grants", []):
                if isinstance(g, dict) and g.get("status") == "approved" and float(g.get("expires_at", 0) or 0) <= now:
                    g["status"] = "expired"
                    changed_local = True
                    emit_ui_log(f"⏱ [Collab] Shared access for {g.get('grantee_email')} on '{g.get('target_id')}' has expired.")

            # Also pick up any grants push-delivered directly into our own mailbox ({my_ekey}_collab)
            cur_shared_map = {x.get("grant_id"): x for x in db._data.get("shared_with_me", []) if isinstance(x, dict) and x.get("grant_id")}
            for g in (my_box.get("active_grants") or []):
                if isinstance(g, dict) and normalize_email(g.get("grantee_email")) == my_email and g.get("grant_id"):
                    gid = g["grant_id"]
                    prev = cur_shared_map.get(gid)
                    cur_shared_map[gid] = dict(g)
                    if not prev or prev.get("status") != g.get("status") or prev.get("expires_at") != g.get("expires_at"):
                        changed_local = True
                    # Also sync corresponding outgoing_request status
                    for out_r in db._data.get("outgoing_requests", []):
                        if isinstance(out_r, dict) and out_r.get("request_id") == g.get("request_id"):
                            if out_r.get("status") != g.get("status"):
                                out_r["status"] = g.get("status", "approved")
                                out_r["approved_duration_min"] = g.get("duration_min")
                                out_r["expires_at"] = g.get("expires_at")
                                changed_local = True
            db._data["shared_with_me"] = list(cur_shared_map.values())

    # 2. Check outgoing requests & active shared grants from other owners
    with db.lock:
        tracked_owners = {
            normalize_email(r.get("owner_email"))
            for r in (db._data.get("outgoing_requests", []) + db._data.get("shared_with_me", []))
            if isinstance(r, dict) and r.get("owner_email")
        }

    new_shared_with_me = {}
    with db.lock:
        for g in db._data.get("shared_with_me", []):
            if isinstance(g, dict) and g.get("grant_id"):
                new_shared_with_me[g["grant_id"]] = dict(g)

    for owner_email in tracked_owners:
        if not owner_email or owner_email == my_email:
            continue
        o_ekey = email_storage_key(owner_email)
        o_box = cloud_store_read_json(f"{o_ekey}_collab", token=my_token)
        if not isinstance(o_box, dict):
            continue

        # Update outgoing request statuses
        remote_reqs = {r.get("request_id"): r for r in (o_box.get("inbox_requests") or []) if isinstance(r, dict) and r.get("request_id")}
        with db.lock:
            for out_r in db._data.get("outgoing_requests", []):
                rid = out_r.get("request_id")
                if rid and rid in remote_reqs:
                    r_stat = remote_reqs[rid].get("status", "pending")
                    if out_r.get("status") != r_stat:
                        out_r.update(remote_reqs[rid])
                        changed_local = True
                        if r_stat == "approved":
                            emit_ui_log(f"🎉 [Collab] {owner_email} approved your access request for '{out_r.get('target_id')}' ({out_r.get('approved_duration_min')} mins)!")
                        elif r_stat == "denied":
                            emit_ui_log(f"❌ [Collab] {owner_email} declined your access request for '{out_r.get('target_id')}'.")

        # Refresh active grants granted to my_email
        for g in (o_box.get("active_grants") or []):
            if not isinstance(g, dict) or normalize_email(g.get("grantee_email")) != my_email:
                continue
            gid = g.get("grant_id")
            if not gid:
                continue
            prev_g = new_shared_with_me.get(gid)
            new_shared_with_me[gid] = dict(g)
            if not prev_g and g.get("status") == "approved" and float(g.get("expires_at", 0) or 0) > now:
                changed_local = True
                emit_ui_log(f"🔓 [Collab] Active shared access granted by {owner_email} for {g.get('scope_type')}: '{g.get('target_id')}'.")
            elif prev_g and prev_g.get("status") == "approved" and g.get("status") == "revoked":
                changed_local = True
                emit_ui_log(f"🔒 [Collab] Shared access from {owner_email} for '{g.get('target_id')}' was revoked.")

    # Expire any shared_with_me entries whose duration elapsed
    for gid, g in list(new_shared_with_me.items()):
        if g.get("status") == "approved" and float(g.get("expires_at", 0) or 0) <= now:
            g["status"] = "expired"
            changed_local = True
            emit_ui_log(f"⏱ [Collab] Your shared access to {g.get('owner_email')}'s '{g.get('target_id')}' has expired.")

    with db.lock:
        if new_shared_with_me != {g.get("grant_id"): g for g in db._data.get("shared_with_me", []) if isinstance(g, dict) and g.get("grant_id")}:
            db._data["shared_with_me"] = list(new_shared_with_me.values())
            changed_local = True

    if changed_local:
        db.save(sync_cloud=True)

def handle_lan_collab_packet(packet, sender_ip):
    """Handles real-time UDP collaboration notifications and direct payload sync on the same LAN."""
    prof = db.get_user_profile()
    my_email = normalize_email(prof.get("email"))
    if not my_email:
        return
    target_email = normalize_email(packet.get("target_email"))
    if target_email and target_email == my_email:
        req_obj = packet.get("request_obj")
        grant_obj = packet.get("grant_obj")
        decision_val = packet.get("decision")
        req_id_val = packet.get("request_id")
        changed = False
        with db.lock:
            if isinstance(req_obj, dict) and req_obj.get("request_id"):
                known = {r.get("request_id"): r for r in db._data.get("access_requests", []) if isinstance(r, dict) and r.get("request_id")}
                if req_obj["request_id"] not in known:
                    emit_ui_log(f"🔔 [Collab] Incoming permission request from {req_obj.get('requester_email')} for {req_obj.get('scope_type')}: '{req_obj.get('target_id')}' ({req_obj.get('requested_duration_min')}m)")
                known[req_obj["request_id"]] = dict(req_obj)
                db._data["access_requests"] = list(known.values())
                changed = True
            if isinstance(grant_obj, dict) and grant_obj.get("grant_id"):
                shared = {g.get("grant_id"): g for g in db._data.get("shared_with_me", []) if isinstance(g, dict) and g.get("grant_id")}
                shared[grant_obj["grant_id"]] = dict(grant_obj)
                db._data["shared_with_me"] = list(shared.values())
                for out_r in db._data.get("outgoing_requests", []):
                    if isinstance(out_r, dict) and out_r.get("request_id") == grant_obj.get("request_id"):
                        out_r["status"] = grant_obj.get("status", "approved")
                        out_r["approved_duration_min"] = grant_obj.get("duration_min")
                        out_r["expires_at"] = grant_obj.get("expires_at")
                emit_ui_log(f"🔓 [Collab] Shared access granted by {grant_obj.get('owner_email')} for '{grant_obj.get('target_id')}' ({grant_obj.get('duration_min')}m)!")
                changed = True
            elif decision_val == "deny" and req_id_val:
                for out_r in db._data.get("outgoing_requests", []):
                    if isinstance(out_r, dict) and out_r.get("request_id") == req_id_val:
                        out_r["status"] = "denied"
                        changed = True
        if changed:
            db.save(sync_cloud=False)
        threading.Thread(target=poll_collaboration_updates, daemon=True).start()

def push_shared_mutation_to_owner(grant, mutation_dict):
    """Pushes a collaborator's verified action to the owner via the hardened Worker /api/collab/shared_mutation endpoint."""
    owner_email = normalize_email(grant.get("owner_email"))
    owner_sub = (grant.get("owner_sub") or "").strip()
    if not owner_email:
        return False
    now = time.time()
    if float(grant.get("expires_at", 0) or 0) <= now or grant.get("status", "approved") != "approved":
        raise ValueError("Shared access permission has expired or been revoked.")

    prof = db.get_user_profile()
    mut = dict(mutation_dict)
    mut["grant_id"] = grant.get("grant_id")
    mut["actor_email"] = normalize_email(prof.get("email")) or "collaborator"
    mut["timestamp"] = now

    pushed_remote = False
    if config.WORKER_BASE_URL and not is_local_user(prof):
        try:
            url = f"{config.WORKER_BASE_URL.rstrip('/')}/api/collab/shared_mutation"
            headers = build_cloud_headers(prof.get("id_token"), {"Content-Type": "application/json"})
            resp = cloud_request(
                "POST",
                url,
                retries=2,
                backoff=0.4,
                timeout=(4.0, 10.0),
                headers=headers,
                json={
                    "owner_email": owner_email,
                    "owner_slot": owner_sub or email_storage_key(owner_email),
                    "grant_id": grant.get("grant_id"),
                    "mutation": mut,
                },
            )
            if resp is not None and resp.status_code in (200, 201):
                pushed_remote = True
        except Exception as e:
            print(f"[Collab Mutation] Worker POST failed: {e}")

    # Local vault fallback when Worker is unreachable (never overwrites remote mailbox directly)
    if not pushed_remote:
        o_ekey = email_storage_key(owner_email)
        vp = vault_path(f"{o_ekey}_collab")
        try:
            box = json.load(open(vp, "r", encoding="utf-8")) if os.path.exists(vp) else {
                "owner_email": owner_email, "owner_sub": owner_sub, "updated_at": now,
                "public_catalog": {"fleets": [], "nodes": []}, "inbox_requests": [],
                "active_grants": [], "shared_mutations": []
            }
            mut.setdefault("mutation_id", f"mut_{secrets.token_hex(8)}")
            box.setdefault("shared_mutations", []).append(mut)
            box["updated_at"] = now
            with open(vp, "w", encoding="utf-8") as vf:
                json.dump(box, vf, indent=2)
        except Exception:
            pass

    # Update local shared_with_me copy immediately
    with db.lock:
        for sg in db._data.get("shared_with_me", []):
            if isinstance(sg, dict) and sg.get("grant_id") == grant.get("grant_id"):
                if mut.get("type") == "deploy_fleet":
                    fl = mut.get("fleet") or "DefaultFleet"
                    bnum = int(mut.get("target_build", 101))
                    furl = mut.get("firmware_url", "")
                    s_man = sg.setdefault("manifest", {})
                    if fl == "DefaultFleet":
                        s_man["DefaultFleet"] = {"target_build": bnum, "firmware_url": furl}
                        for fn in list(s_man.keys()):
                            s_man[fn] = {"target_build": bnum, "firmware_url": furl}
                        for d in (sg.get("devices") or {}).values():
                            if isinstance(d, dict):
                                d["target_build"] = bnum
                                d["custom_firmware_url"] = furl
                                d["custom_build_override"] = None
                    else:
                        s_man[fl] = {"target_build": bnum, "firmware_url": furl}
                        for d in (sg.get("devices") or {}).values():
                            if isinstance(d, dict) and d.get("fleet") == fl:
                                d["target_build"] = bnum
                                d["custom_firmware_url"] = furl
                                d["custom_build_override"] = None
                elif mut.get("type") == "deploy_nodes":
                    for did in (mut.get("device_ids") or []):
                        if did in (sg.get("devices") or {}):
                            sg["devices"][did]["target_build"] = int(mut.get("target_build", 101))
                            sg["devices"][did]["custom_build_override"] = int(mut.get("target_build", 101))
                            sg["devices"][did]["custom_firmware_url"] = mut.get("firmware_url", "")
    db.save(sync_cloud=False)
    broadcast_lan_collab({"target_email": owner_email, "event": "shared_mutation"})
    return True

def background_cloud_collab_loop():
    """Background daemon that syncs Cloud DB & polls collab every 60s in Cloud mode; completely paused in LAN/offline mode."""
    # uses state.CLOUD_STATUS
    last_poll = 0.0
    last_ngrok_check = 0.0
    POLL_INTERVAL = 60.0
    if get_sync_mode() == "cloud" and not is_local_user():
        last_ngrok_check = time.time()
        last_poll = last_ngrok_check
        try:
            activate_cloud_sync_now("startup")
        except Exception:
            pass
    while True:
        _CLOUD_SYNC_WAKE.wait(timeout=5.0)
        woke = _CLOUD_SYNC_WAKE.is_set()
        _CLOUD_SYNC_WAKE.clear()
        try:
            if get_sync_mode() == "lan" or is_local_user():
                continue
            now = time.time()
            if config.is_ngrok_configured() and (woke or (now - last_ngrok_check >= 60.0)):
                last_ngrok_check = now
                ensure_ngrok_tunnel()
            if db._cloud_dirty:
                if sync_account_to_cloud(force=False):
                    state.CLOUD_STATUS["last_cloud_sync_at"] = time.time()
            if woke or (now - last_poll >= POLL_INTERVAL):
                last_poll = now
                poll_collaboration_updates()
                poll_cloud_device_reports()
        except Exception:
            pass


_SEEN_CLOUD_REPORTS = {}


def poll_cloud_device_reports():
    """Merges remote WAN post-reboot flash reports from R2 into local DB and emits UI events."""
    slot = get_active_cloud_slot()
    if not slot or not config.WORKER_BASE_URL:
        return
    try:
        url = f"{config.WORKER_BASE_URL}/users/{slot}/device_reports.json"
        resp = requests.get(url, headers=build_cloud_headers(), timeout=8)
        if resp.status_code != 200:
            return
        reports = resp.json()
        if not isinstance(reports, dict):
            return
        changed = False
        for dev_id, rep in reports.items():
            if not isinstance(rep, dict):
                continue
            new_build = int(rep.get("new_build") or 0)
            updated_at = int(rep.get("updated_at") or 0)
            prev_ts = _SEEN_CLOUD_REPORTS.get(dev_id, 0)
            if updated_at > prev_ts:
                _SEEN_CLOUD_REPORTS[dev_id] = updated_at
                dev = db.get_device(dev_id)
                if dev:
                    old_b = int(dev.get("current_build") or 0)
                    db.update_device_seen(dev_id, current_build=new_build if new_build > 0 else None)
                    changed = True
                    if new_build > 0 and new_build != old_b and prev_ts > 0:
                        emit_ui_log(f"[OTA Flash Verified] Remote WAN node '{dev_id}' updated to build #{new_build}!")
        if changed:
            db.save(sync_cloud=False)
    except Exception:
        pass


def refresh_presigned_url(url):
    """Re-signs stored R2 links on every check-in, so a node that polls days later never hits an expired URL."""
    if not url or "X-Amz-Signature" not in url:
        return url
    if not (config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY and config.R2_SECRET_KEY):
        return url
    try:
        parsed = urllib.parse.urlparse(url)
        path = urllib.parse.unquote(parsed.path).lstrip('/')
        prefix = config.R2_BUCKET + "/"
        if not path.startswith(prefix):
            return url
        return get_s3_client().generate_presigned_url(
            'get_object', Params={'Bucket': config.R2_BUCKET, 'Key': path[len(prefix):]}, ExpiresIn=3600)
    except Exception as e:
        print(f"[R2] Re-sign error: {e}")
        return url
