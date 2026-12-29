"""Cloud DB sync, account recovery, and time-bound team collaboration routes."""
import json
import os
import secrets
import threading
import time
from flask import Blueprint, jsonify, request

from backend import config, state
from backend.auth import build_cloud_headers, get_valid_id_token, is_local_user
from backend.network_lan import compute_live
from backend.cloud import (
    broadcast_lan_collab,
    build_owner_grant_snapshot,
    cloud_request,
    cloud_store_read_json,
    cloud_store_write_json,
    poll_collaboration_updates,
    recover_account_state_from_cloud,
    sync_account_to_cloud,
)
from backend.config import email_storage_key, normalize_email, vault_path
from backend.state import _CLOUD_SYNC_WAKE, emit_ui_log
from backend.storage import db, get_sync_mode

bp = Blueprint("collab_routes", __name__)

@bp.route('/api/cloud/sync', methods=['GET', 'POST'])
def cloud_sync():
    global db
    user_prof = db.get_user_profile()
    raw_token = request.headers.get('Authorization', '').replace('Bearer ', '').strip() or user_prof.get("id_token")
    token = get_valid_id_token(raw_token)
    google_sub = request.args.get('google_sub') or user_prof.get("google_sub")

    if request.method == 'GET':
        if not google_sub:
            return jsonify({"error": "Missing google_sub for cloud sync"}), 400

        remote_db = cloud_store_read_json(google_sub, token=token)
        if isinstance(remote_db, dict) and (remote_db.get("devices") is not None or remote_db.get("manifest") is not None):
            with db.lock:
                db._data = remote_db
            db.load()
            db.save(sync_cloud=False)
            emit_ui_log("[Cloud Sync] Successfully downloaded and verified database from cloud storage.")
            return jsonify({"success": True, "db": db.get_all()})

        return jsonify({"error": "Cloud database not found or cloud credentials not configured."}), 404

    else:
        data = request.json or {}
        sub = data.get('google_sub') or google_sub
        email = data.get('email') or user_prof.get("email")
        new_token = data.get('id_token') or token
        if sub:
            db.set_user_profile(google_sub=sub, email=email, id_token=new_token)
            google_sub = sub
            token = get_valid_id_token(new_token)

        if not google_sub:
            return jsonify({"error": "Missing google_sub for cloud sync"}), 400

        ok = cloud_store_write_json(google_sub, db.get_all(), token=token)
        if email:
            cloud_store_write_json(email_storage_key(email), db.get_all(), token=token)
        if ok:
            emit_ui_log("[Cloud Sync] Successfully synchronized database to cloud storage.")
            return jsonify({"success": True})

        return jsonify({"error": "Cloud upload failed across all configured providers."}), 500


@bp.route('/api/account/recover', methods=['POST'])
def account_recover_route():
    prof = db.get_user_profile()
    sub = prof.get("google_sub", "")
    email = prof.get("email", "")
    token = prof.get("id_token", "")
    if not sub and not email:
        return jsonify({"success": False, "error": "Please sign in with Google first."}), 400
    res = recover_account_state_from_cloud(sub, email, token, clear_previous_if_different=False)
    return jsonify({"success": True, **res, "live": compute_live()})

@bp.route('/api/collab/state', methods=['GET'])
def collab_state_route():
    _CLOUD_SYNC_WAKE.set()
    if get_sync_mode() == "cloud" and not is_local_user():
        poll_collaboration_updates()
    now = time.time()
    snap = db.get_all()
    prof = snap.get("user_profile", {})

    incoming = []
    for r in snap.get("access_requests", []):
        if isinstance(r, dict):
            incoming.append(dict(r))
    incoming.sort(key=lambda x: float(x.get("created_at", 0) or 0), reverse=True)

    outgoing = []
    for r in snap.get("outgoing_requests", []):
        if isinstance(r, dict):
            rc = dict(r)
            exp = float(rc.get("expires_at", 0) or 0)
            rc["remaining_sec"] = max(0, int(exp - now)) if exp > now else 0
            outgoing.append(rc)
    outgoing.sort(key=lambda x: float(x.get("created_at", 0) or 0), reverse=True)

    grants = []
    for g in snap.get("access_grants", []):
        if isinstance(g, dict):
            gc = dict(g)
            exp = float(gc.get("expires_at", 0) or 0)
            gc["remaining_sec"] = max(0, int(exp - now)) if exp > now else 0
            if gc.get("status") == "approved" and exp <= now:
                gc["status"] = "expired"
            grants.append(gc)
    grants.sort(key=lambda x: float(x.get("granted_at", 0) or 0), reverse=True)

    shared_with_me = []
    for g in snap.get("shared_with_me", []):
        if isinstance(g, dict):
            gc = dict(g)
            exp = float(gc.get("expires_at", 0) or 0)
            gc["remaining_sec"] = max(0, int(exp - now)) if exp > now else 0
            if gc.get("status") == "approved" and exp <= now:
                gc["status"] = "expired"
            shared_with_me.append(gc)
    shared_with_me.sort(key=lambda x: float(x.get("granted_at", 0) or 0), reverse=True)

    return jsonify({
        "my_email": prof.get("email", ""),
        "incoming_requests": incoming,
        "outgoing_requests": outgoing,
        "my_grants": grants,
        "shared_with_me": shared_with_me,
        "now": now
    })

@bp.route('/api/collab/catalog', methods=['GET'])
def collab_catalog_route():
    owner_email = normalize_email(request.args.get('owner_email', ''))
    if not owner_email:
        return jsonify({"error": "Enter the owner's Google email address first."}), 400
    prof = db.get_user_profile()
    if is_local_user(prof):
        return jsonify({"success": False, "error": "Sign in with Google to look up another user's fleet catalog."}), 401

    fleets_set = []
    nodes_map = {}

    # 1. Preferred: hardened Worker filtered catalog endpoint
    if config.WORKER_BASE_URL:
        try:
            url = f"{config.WORKER_BASE_URL.rstrip('/')}/api/collab/catalog"
            headers = build_cloud_headers(prof.get("id_token"))
            resp = cloud_request("GET", url, retries=2, backoff=0.4, timeout=(4.0, 8.0), headers=headers, params={"owner_email": owner_email})
            if resp is not None and resp.status_code == 200:
                cat = (resp.json() or {}).get("catalog") or {}
                for f in (cat.get("fleets") or []):
                    if f and f not in fleets_set:
                        fleets_set.append(f)
                for n in (cat.get("nodes") or []):
                    if isinstance(n, dict) and n.get("id"):
                        nodes_map[n["id"]] = {
                            "id": n["id"],
                            "fleet": n.get("fleet", "DefaultFleet"),
                            "build": int(n.get("build", 100))
                        }
        except Exception:
            pass

    # 2. Local vault fallback if Worker didn't have it
    if not fleets_set and not nodes_map:
        o_ekey = email_storage_key(owner_email)
        vp = vault_path(f"{o_ekey}_collab")
        if os.path.exists(vp):
            try:
                box = json.load(open(vp, "r", encoding="utf-8"))
                if isinstance(box, dict) and isinstance(box.get("public_catalog"), dict):
                    for f in (box["public_catalog"].get("fleets") or []):
                        if f and f not in fleets_set:
                            fleets_set.append(f)
                    for n in (box["public_catalog"].get("nodes") or []):
                        if isinstance(n, dict) and n.get("id"):
                            nodes_map[n["id"]] = {
                                "id": n["id"],
                                "fleet": n.get("fleet", "DefaultFleet"),
                                "build": int(n.get("build", 100))
                            }
            except Exception:
                pass

    if fleets_set or nodes_map:
        if "DefaultFleet" not in fleets_set:
            fleets_set.insert(0, "DefaultFleet")
        return jsonify({
            "success": True,
            "owner_email": owner_email,
            "catalog": {
                "fleets": fleets_set,
                "nodes": list(nodes_map.values())
            }
        })

    return jsonify({
        "success": False,
        "error": f"No published fleet/node catalog found yet for '{owner_email}'. Ensure '{owner_email}' has signed in or synced at least once, or enter the Fleet/Node ID manually."
    })

@bp.route('/api/collab/request', methods=['POST'])
def collab_request_route():
    data = request.json or {}
    prof = db.get_user_profile()
    requester_email = normalize_email(prof.get("email") or data.get("requester_email"))
    requester_sub = (prof.get("google_sub") or "").strip()
    if not requester_email:
        return jsonify({"error": "Please sign in with Google before requesting access to another user's nodes."}), 400

    owner_email = normalize_email(data.get("owner_email"))
    if not owner_email:
        return jsonify({"error": "Owner's Google email is required."}), 400
    if owner_email == requester_email:
        return jsonify({"error": "You already own the nodes on your account."}), 400

    scope_type = str(data.get("scope_type") or "all").strip().lower()
    if scope_type not in ("all", "fleet", "node"):
        scope_type = "all"
    target_id = "*" if scope_type == "all" else str(data.get("target_id") or "").strip()
    if not target_id:
        return jsonify({"error": f"Please specify the target {scope_type} name/ID."}), 400

    try:
        duration_min = max(1, min(525600, int(data.get("duration_min", 60))))
    except Exception:
        duration_min = 60

    note = str(data.get("note") or "").strip()[:240]
    now = time.time()
    req_obj = {
        "request_id": f"req_{secrets.token_hex(6)}",
        "requester_email": requester_email,
        "requester_sub": requester_sub,
        "owner_email": owner_email,
        "scope_type": scope_type,
        "target_id": target_id,
        "requested_duration_min": duration_min,
        "note": note,
        "status": "pending",
        "created_at": now,
        "approved_duration_min": None,
        "expires_at": None
    }

    # Submit via hardened Worker endpoint (stamps requester identity from verified Google JWT)
    submitted_remote = False
    if config.WORKER_BASE_URL and not is_local_user(prof):
        try:
            url = f"{config.WORKER_BASE_URL.rstrip('/')}/api/collab/submit_request"
            headers = build_cloud_headers(prof.get("id_token"), {"Content-Type": "application/json"})
            resp = cloud_request(
                "POST",
                url,
                retries=2,
                backoff=0.4,
                timeout=(4.0, 10.0),
                headers=headers,
                json={
                    "request_id": req_obj["request_id"],
                    "owner_email": owner_email,
                    "scope_type": scope_type,
                    "target_id": target_id,
                    "duration_seconds": duration_min * 60,
                    "note": note,
                },
            )
            if resp is not None and resp.status_code in (200, 201):
                r_req = (resp.json() or {}).get("request")
                if isinstance(r_req, dict):
                    req_obj.update(r_req)
                submitted_remote = True
        except Exception as e:
            print(f"[Collab Request] Worker submit failed: {e}")

    # Local vault fallback when Worker is unreachable
    if not submitted_remote:
        o_ekey = email_storage_key(owner_email)
        vp = vault_path(f"{o_ekey}_collab")
        try:
            box = json.load(open(vp, "r", encoding="utf-8")) if os.path.exists(vp) else {
                "owner_email": owner_email, "owner_sub": "", "updated_at": now,
                "public_catalog": {"fleets": [], "nodes": []}, "inbox_requests": [],
                "active_grants": [], "shared_mutations": []
            }
            box.setdefault("inbox_requests", []).append(req_obj)
            box["updated_at"] = now
            with open(vp, "w", encoding="utf-8") as vf:
                json.dump(box, vf, indent=2)
        except Exception:
            pass

    # Save in requester's outgoing_requests
    with db.lock:
        db._data.setdefault("outgoing_requests", []).append(req_obj)
    db.save(sync_cloud=True)
    _CLOUD_SYNC_WAKE.set()
    threading.Thread(target=sync_account_to_cloud, kwargs={"force": True}, daemon=True).start()
    broadcast_lan_collab({"target_email": owner_email, "event": "access_request", "request_obj": req_obj})

    msg = f"[Collab] Sent permission request to {owner_email} for {scope_type}: '{target_id}' ({duration_min} mins)."
    emit_ui_log(msg)
    return jsonify({"success": True, "request": req_obj, "message": msg})

@bp.route('/api/collab/respond', methods=['POST'])
def collab_respond_route():
    data = request.json or {}
    request_id = str(data.get("request_id") or "").strip()
    decision = str(data.get("decision") or "").strip().lower()
    if not request_id or decision not in ("approve", "deny"):
        return jsonify({"error": "Invalid request_id or decision."}), 400

    try:
        assigned_duration_min = max(1, min(525600, int(data.get("duration_min", 60))))
    except Exception:
        assigned_duration_min = 60

    now = time.time()
    prof = db.get_user_profile()
    my_email = normalize_email(prof.get("email"))
    my_sub = (prof.get("google_sub") or "").strip()

    target_req = None
    grant_obj = None
    with db.lock:
        for r in db._data.get("access_requests", []):
            if isinstance(r, dict) and r.get("request_id") == request_id:
                target_req = r
                break
        if not target_req:
            return jsonify({"error": "Permission request not found."}), 404

        if decision == "deny":
            target_req["status"] = "denied"
            target_req["responded_at"] = now
        else:
            expires_at = now + (assigned_duration_min * 60)
            target_req["status"] = "approved"
            target_req["approved_duration_min"] = assigned_duration_min
            target_req["granted_at"] = now
            target_req["expires_at"] = expires_at
            target_req["responded_at"] = now

            pm, pd = build_owner_grant_snapshot(db._data, target_req.get("scope_type", "all"), target_req.get("target_id", "*"))
            grant_obj = {
                "grant_id": f"grant_{secrets.token_hex(6)}",
                "request_id": request_id,
                "owner_email": my_email or target_req.get("owner_email", ""),
                "owner_sub": my_sub,
                "owner_url": state.CLOUD_STATUS["ngrok_url"],
                "grantee_email": normalize_email(target_req.get("requester_email")),
                "grantee_sub": target_req.get("requester_sub", ""),
                "scope_type": target_req.get("scope_type", "all"),
                "target_id": target_req.get("target_id", "*"),
                "duration_min": assigned_duration_min,
                "granted_at": now,
                "expires_at": expires_at,
                "status": "approved",
                "manifest": pm,
                "devices": pd
            }
            db._data.setdefault("access_grants", []).append(grant_obj)

    db.save(sync_cloud=True)
    sync_account_to_cloud(force=True)

    requester_email = normalize_email(target_req.get("requester_email"))
    # Push grant directly into requester's collaboration mailbox so requester receives it immediately
    if requester_email and grant_obj:
        req_ekey = email_storage_key(requester_email)
        req_box = cloud_store_read_json(f"{req_ekey}_collab") or {
            "owner_email": requester_email,
            "owner_sub": target_req.get("requester_sub", ""),
            "updated_at": now,
            "public_catalog": {"fleets": [], "nodes": []},
            "inbox_requests": [],
            "active_grants": [],
            "shared_mutations": []
        }
        grants_by_id = {g.get("grant_id"): g for g in (req_box.get("active_grants") or []) if isinstance(g, dict) and g.get("grant_id")}
        grants_by_id[grant_obj["grant_id"]] = grant_obj
        req_box["active_grants"] = list(grants_by_id.values())
        req_box["updated_at"] = now
        cloud_store_write_json(f"{req_ekey}_collab", req_box)

    broadcast_lan_collab({
        "target_email": requester_email,
        "event": "request_responded",
        "decision": decision,
        "request_id": request_id,
        "grant_obj": grant_obj
    })

    if decision == "approve":
        msg = f"✅ [Collab] Permitted {requester_email} to access {target_req.get('scope_type')} '{target_req.get('target_id')}' for {assigned_duration_min} minute(s)."
    else:
        msg = f"🚫 [Collab] Denied access request from {requester_email} for '{target_req.get('target_id')}'."
    emit_ui_log(msg)
    return jsonify({"success": True, "request": target_req, "grant": grant_obj, "message": msg})

@bp.route('/api/collab/revoke', methods=['POST'])
def collab_revoke_route():
    data = request.json or {}
    grant_id = str(data.get("grant_id") or "").strip()
    if not grant_id:
        return jsonify({"error": "Missing grant_id"}), 400

    now = time.time()
    grantee_email = ""
    target_id = ""
    with db.lock:
        for g in db._data.get("access_grants", []):
            if isinstance(g, dict) and g.get("grant_id") == grant_id:
                g["status"] = "revoked"
                g["expires_at"] = now
                grantee_email = normalize_email(g.get("grantee_email"))
                target_id = g.get("target_id", "*")
                req_id = g.get("request_id")
                for r in db._data.get("access_requests", []):
                    if isinstance(r, dict) and r.get("request_id") == req_id:
                        r["status"] = "revoked"
                        r["expires_at"] = now
                break

    if not grantee_email:
        return jsonify({"error": "Grant not found"}), 404

    db.save(sync_cloud=True)
    sync_account_to_cloud(force=True)
    broadcast_lan_collab({"target_email": grantee_email, "event": "grant_revoked"})

    msg = f"🔒 [Collab] Revoked {grantee_email}'s access to '{target_id}'."
    emit_ui_log(msg)
    return jsonify({"success": True, "message": msg})

@bp.route('/api/collab/extend', methods=['POST'])
def collab_extend_route():
    data = request.json or {}
    grant_id = str(data.get("grant_id") or "").strip()
    try:
        add_min = max(1, min(10080, int(data.get("add_minutes", 30))))
    except Exception:
        add_min = 30

    now = time.time()
    grantee_email = ""
    target_id = ""
    new_exp = 0
    with db.lock:
        for g in db._data.get("access_grants", []):
            if isinstance(g, dict) and g.get("grant_id") == grant_id:
                base_exp = max(now, float(g.get("expires_at", 0) or 0))
                new_exp = base_exp + (add_min * 60)
                g["expires_at"] = new_exp
                g["status"] = "approved"
                g["duration_min"] = int(g.get("duration_min", 0) or 0) + add_min
                grantee_email = normalize_email(g.get("grantee_email"))
                target_id = g.get("target_id", "*")
                break

    if not grantee_email:
        return jsonify({"error": "Grant not found"}), 404

    db.save(sync_cloud=True)
    sync_account_to_cloud(force=True)
    if grantee_email:
        g_ekey = email_storage_key(grantee_email)
        g_box = cloud_store_read_json(f"{g_ekey}_collab")
        if isinstance(g_box, dict):
            changed_box = False
            for ag in g_box.get("active_grants", []):
                if isinstance(ag, dict) and ag.get("grant_id") == grant_id:
                    ag["expires_at"] = new_exp
                    ag["status"] = "approved"
                    changed_box = True
            if changed_box:
                g_box["updated_at"] = now
                cloud_store_write_json(f"{g_ekey}_collab", g_box)
    broadcast_lan_collab({"target_email": grantee_email, "event": "grant_extended"})

    msg = f"⏱ [Collab] Extended {grantee_email}'s access to '{target_id}' by +{add_min}m."
    emit_ui_log(msg)
    return jsonify({"success": True, "expires_at": new_exp, "message": msg})
