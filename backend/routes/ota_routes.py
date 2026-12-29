"""Device manifests, flash notifications, OTA deployments, fleet management, and LAN firmware serving."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from flask import Blueprint, jsonify, request, send_file

from backend.cloud import (
    build_cloud_manifest_urls,
    lan_firmware_url,
    push_cloud_manifest_update,
    push_shared_mutation_to_owner,
    refresh_presigned_url,
    sync_account_to_cloud,
    upload_firmware_to_cloud,
)
from backend.config import LAN_FIRMWARE_DIR, LAN_ONLINE_SECS, OUTPUT_DIR, email_storage_key, safe_name
from backend.network_lan import nudge_devices
from backend.state import LAN_NODES, LAN_NODES_LOCK, emit_ui_log
from backend.storage import db, prefs
from backend.toolchain import get_current_binary, validate_firmware_image

bp = Blueprint("ota_routes", __name__)

@bp.route('/api/device/delete', methods=['POST'])
def delete_device_route():
    data = request.json or {}
    device_id = data.get('device_id')
    if device_id:
        db.delete_device(device_id)
        return jsonify({"success": True})
    return jsonify({"error": "Missing device_id"}), 400

@bp.route('/api/fleet/create', methods=['POST'])
def create_fleet_route():
    data = request.json or {}
    fleet = data.get('fleet')
    if fleet:
        db.create_fleet(fleet)
        return jsonify({"success": True})
    return jsonify({"error": "Missing fleet name"}), 400



def _is_lan_request(req):
    """Returns True when the request arrived directly from a private LAN IP (not via a remote proxy)."""
    if req.headers.get("X-Forwarded-For") or "ngrok" in (req.host or "").lower():
        return False
    addr = str(req.remote_addr or "")
    return addr.startswith(("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.30.", "172.31."))

@bp.route('/api/manifest', methods=['GET'])
def api_manifest():
    fleet_id = request.args.get('fleet', 'DefaultFleet')
    device_id = request.args.get('device')
    try:
        reported_build = int(request.args.get('build')) if request.args.get('build') not in (None, '') else None
    except ValueError:
        reported_build = None
    auth_header = request.headers.get('Authorization', '')

    token = auth_header.replace('Bearer ', '').strip() if 'Bearer ' in auth_header else auth_header.strip()

    device_info = db.get_device(device_id) if device_id else None
    shared_owner_slot = None
    shared_owner_email = None
    target_build, firmware_url = None, ""

    if device_info:
        expected_token = device_info.get("device_token")
        if not expected_token or not token or not hmac.compare_digest(token, expected_token):
            return jsonify({"error": "Unauthorized: invalid device token"}), 401
        fleet_id = device_info.get("fleet", fleet_id)
        db.update_device_seen(device_id, current_build=reported_build)
        target_build, firmware_url = db.get_target_build(fleet_id, device_id)
    else:
        matched_shared = False
        if device_id:
            for g in db.get_active_shared_grants():
                s_dev = (g.get("devices") or {}).get(device_id)
                if isinstance(s_dev, dict):
                    expected_token = s_dev.get("device_token") or ""
                    if not expected_token or not token or not hmac.compare_digest(token, expected_token):
                        return jsonify({"error": "Unauthorized: invalid device token"}), 401
                    fleet_id = s_dev.get("fleet", fleet_id)
                    shared_owner_slot = g.get("owner_sub") or email_storage_key(g.get("owner_email"))
                    shared_owner_email = g.get("owner_email")
                    if s_dev.get("custom_build_override") is not None:
                        target_build = int(s_dev["custom_build_override"])
                        firmware_url = s_dev.get("custom_firmware_url") or ""
                    else:
                        s_fl = (g.get("manifest") or {}).get(fleet_id, {})
                        target_build = int(s_fl.get("target_build", 100))
                        firmware_url = s_fl.get("firmware_url") or ""
                    matched_shared = True
                    break
        if not matched_shared:
            if not token or not token.startswith("dt_"):
                return jsonify({"error": "Unauthorized: valid device_token required"}), 401
            if device_id:
                db.register_or_update_device(device_id, fleet_id, device_token=token,
                                             current_build=reported_build)
            target_build, firmware_url = db.get_target_build(fleet_id, device_id)

    firmware_url = refresh_presigned_url(firmware_url)

    lan_name = f"{safe_name(fleet_id)}_build_{int(target_build)}.bin"
    lan_file = os.path.join(LAN_FIRMWARE_DIR, lan_name)
    fw_sha256 = ""
    if os.path.isfile(lan_file):
        try:
            with open(lan_file, "rb") as _bf:
                fw_sha256 = hashlib.sha256(_bf.read()).hexdigest()
        except Exception:
            fw_sha256 = ""
    is_remote_cloud_url = bool(firmware_url and firmware_url.startswith("https://") and "/api/lan/firmware/" not in firmware_url)
    if _is_lan_request(request) and os.path.isfile(lan_file) and not shared_owner_slot and not is_remote_cloud_url:
        firmware_url = lan_firmware_url(lan_name)
    elif not _is_lan_request(request) and firmware_url and "/api/lan/firmware/" in firmware_url:
        fname = firmware_url.split("/api/lan/firmware/")[-1]
        scheme = request.headers.get("X-Forwarded-Proto", request.scheme or "https")
        firmware_url = f"{scheme}://{request.host}/api/lan/firmware/{fname}"

    cloud_fleet_url, cloud_dev_url = build_cloud_manifest_urls(
        fleet_id, device_id=device_id, owner_slot=shared_owner_slot, owner_email=shared_owner_email
    )
    return jsonify({
        "target_build": int(target_build),
        "download_url": firmware_url or "",
        "sha256": fw_sha256,
        "cloud_manifest_url": cloud_fleet_url,
        "cloud_device_manifest_url": cloud_dev_url,
    })

@bp.route('/api/device/notify_flash', methods=['POST'])
def notify_flash():
    data = request.json or {}
    device_id = data.get('device_id')
    status = data.get('status', 'SUCCESS')
    new_build = data.get('new_build')
    device_token = data.get('device_token')
    
    auth_header = request.headers.get('Authorization', '')
    token = device_token or (auth_header.replace('Bearer ', '').strip() if 'Bearer ' in auth_header else '')

    if not device_id:
        return jsonify({"error": "Missing device_id"}), 400

    dev = db.get_device(device_id)
    if not dev:
        for g in db.get_active_shared_grants():
            s_dev = (g.get("devices") or {}).get(device_id)
            if isinstance(s_dev, dict):
                dev = s_dev
                break
    if dev:
        expected = dev.get("device_token") or ""
        if not expected or not token or not hmac.compare_digest(token, expected):
            return jsonify({"error": "Unauthorized device token"}), 401

    if status.upper() == "SUCCESS" and new_build is not None:
        try:
            build_int = int(new_build)
        except:
            build_int = 100
        db.update_device_seen(device_id, current_build=build_int)
        
        # Clear custom override if target reached
        if dev and dev.get("custom_build_override") is not None and build_int >= dev.get("custom_build_override"):
            db.clear_node_override(device_id)

        msg = f"🎉 [OTA Flash Verified] Node '{device_id}' successfully updated to build #{build_int}!"
        try:
            print(f"[OTA Flash Verified] Node '{device_id}' successfully updated to build #{build_int}!")
        except Exception:
            pass
        emit_ui_log(msg)
        return jsonify({"success": True, "device_id": device_id, "current_build": build_int})

    return jsonify({"success": True})


@bp.route('/api/device/reassign_fleet', methods=['POST'])
def reassign_fleet_route():
    data = request.json or {}
    device_id = data.get('device_id')
    new_fleet = data.get('new_fleet')
    if not device_id or not new_fleet:
        return jsonify({"error": "Missing device_id or new_fleet"}), 400

    if db.get_device(device_id):
        db.reassign_fleet(device_id, new_fleet)
    else:
        # Check if device is in an active shared grant
        matched_grant = None
        for g in db.get_active_shared_grants():
            if device_id in (g.get("devices") or {}):
                matched_grant = g
                break
        if not matched_grant:
            return jsonify({"error": f"No active permission to modify node '{device_id}'."}), 403
        push_shared_mutation_to_owner(matched_grant, {
            "type": "reassign_fleet",
            "device_id": device_id,
            "new_fleet": new_fleet
        })

    msg = f"[System] Reassigned node '{device_id}' to fleet '{new_fleet}'."
    emit_ui_log(msg)
    return jsonify({"success": True, "device_id": device_id, "new_fleet": new_fleet})

@bp.route('/api/device/override', methods=['POST'])
def device_override_route():
    data = request.json or {}
    device_id = data.get('device_id')
    build_num = data.get('build_num')
    firmware_url = data.get('firmware_url')
    clear = data.get('clear', False)

    if not device_id:
        return jsonify({"error": "Missing device_id"}), 400

    if db.get_device(device_id):
        dev = db.get_device(device_id) or {}
        dev_fleet = dev.get("fleet", "DefaultFleet")
        if clear or build_num is None:
            db.clear_node_override(device_id)
            threading.Thread(
                target=push_cloud_manifest_update,
                kwargs={"fleet_id": dev_fleet, "device_id": device_id, "clear": True},
                daemon=True
            ).start()
            msg = f"[System] Cleared custom build override for node '{device_id}'."
        else:
            db.set_node_override(device_id, int(build_num), firmware_url)
            threading.Thread(
                target=push_cloud_manifest_update,
                kwargs={"fleet_id": dev_fleet, "device_id": device_id, "target_build": int(build_num), "download_url": firmware_url or ""},
                daemon=True
            ).start()
            msg = f"[System] Set custom override on node '{device_id}': build #{build_num}."
    else:
        matched_grant = None
        for g in db.get_active_shared_grants():
            if device_id in (g.get("devices") or {}):
                matched_grant = g
                break
        if not matched_grant:
            return jsonify({"error": f"No active permission to override node '{device_id}'."}), 403
        o_slot = matched_grant.get("owner_sub") or email_storage_key(matched_grant.get("owner_email"))
        o_email = matched_grant.get("owner_email")
        dev_fleet = ((matched_grant.get("devices") or {}).get(device_id) or {}).get("fleet", "DefaultFleet")
        threading.Thread(
            target=push_cloud_manifest_update,
            kwargs={
                "fleet_id": dev_fleet,
                "device_id": device_id,
                "target_build": int(build_num) if build_num is not None else 0,
                "download_url": firmware_url or "",
                "clear": bool(clear or build_num is None),
                "owner_slot": o_slot,
                "owner_email": o_email,
            },
            daemon=True
        ).start()
        push_shared_mutation_to_owner(matched_grant, {
            "type": "override_node",
            "device_id": device_id,
            "clear": bool(clear or build_num is None),
            "build_num": int(build_num) if build_num is not None else None,
            "firmware_url": firmware_url
        })
        msg = f"[Collab] Updated build override on shared node '{device_id}'."

    emit_ui_log(msg)
    return jsonify({"success": True, "device_id": device_id})

@bp.route('/api/lan/devices', methods=['GET'])
def get_lan_devices():
    now = time.time()
    active_nodes = []
    accessible = db.get_all_accessible_devices()
    with LAN_NODES_LOCK:
        for dev_id, info in list(LAN_NODES.items()):
            if dev_id in accessible:
                is_online = (now - info.get("last_seen", 0)) < LAN_ONLINE_SECS
                active_nodes.append({
                    **info,
                    "online": is_online
                })
    return jsonify({"devices": active_nodes})

@bp.route('/api/lan/firmware/<filename>', methods=['GET'])
def lan_firmware_route(filename):
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "", 1).strip() if auth_header.startswith("Bearer ") else ""
    valid_tokens = db.get_all_device_tokens()
    if not token or not any(hmac.compare_digest(token, vt) for vt in valid_tokens if vt):
        return jsonify({"error": "Unauthorized: valid device token required"}), 401

    fname = os.path.basename(filename)
    for folder in (LAN_FIRMWARE_DIR, OUTPUT_DIR):
        bin_path = os.path.join(folder, fname)
        if os.path.isfile(bin_path):
            resp = send_file(bin_path, mimetype="application/octet-stream", as_attachment=False)
            try:
                with open(bin_path, "rb") as _bf:
                    resp.headers["X-Firmware-SHA256"] = hashlib.sha256(_bf.read()).hexdigest()
            except Exception:
                pass
            resp.headers["Cache-Control"] = "no-store"
            return resp
    return jsonify({"error": "Firmware binary not found"}), 404


# =====================================================================
#  OFFLINE ENCRYPTED DEVICE TRANSFER (.airlift-backup)
# =====================================================================
def _derive_backup_key(passphrase: str, salt: bytes, iterations: int = 200_000) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_device_backup(payload_obj: dict, passphrase: str) -> dict:
    iterations = 200_000
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_backup_key(passphrase, salt, iterations)
    plaintext = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plaintext, None)
    return {
        "format": "airlift-device-backup",
        "version": 1,
        "kdf": "pbkdf2-sha256",
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_device_backup(envelope: dict, passphrase: str) -> dict:
    if not isinstance(envelope, dict) or envelope.get("format") != "airlift-device-backup":
        raise ValueError("Invalid backup file format.")
    if int(envelope.get("version") or 0) != 1 or envelope.get("kdf") != "pbkdf2-sha256":
        raise ValueError("Unsupported backup version or KDF.")
    iterations = int(envelope.get("iterations") or 200_000)
    if iterations < 50_000 or iterations > 2_000_000:
        raise ValueError("Unsupported PBKDF2 iteration count.")
    salt = base64.b64decode(envelope["salt"])
    nonce = base64.b64decode(envelope["nonce"])
    ct = base64.b64decode(envelope["ciphertext"])
    key = _derive_backup_key(passphrase, salt, iterations)
    plaintext = AESGCM(key).decrypt(nonce, ct, None)
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Backup payload is corrupted.")
    return data


@bp.route('/api/devices/export', methods=['POST'])
def export_devices_route():
    data = request.json or {}
    passphrase = str(data.get("passphrase") or "")
    if len(passphrase) < 6:
        return jsonify({"ok": False, "error": "Passphrase must be at least 6 characters."}), 400

    snap = db.get_all()
    payload = {
        "exported_at": time.time(),
        "fleets": snap.get("manifest") or {},
        "devices": snap.get("devices") or {},
    }
    envelope = encrypt_device_backup(payload, passphrase)
    suggested_name = f"AirLift_Devices_{time.strftime('%Y%m%d')}.airlift-backup"
    return jsonify({
        "ok": True,
        "filename": suggested_name,
        "backup": envelope,
        "fleets_count": len(payload["fleets"]),
        "devices_count": len(payload["devices"]),
    })


@bp.route('/api/devices/import', methods=['POST'])
def import_devices_route():
    data = request.json or {}
    passphrase = str(data.get("passphrase") or "")
    envelope = data.get("backup")
    if not passphrase:
        return jsonify({"ok": False, "error": "Passphrase is required."}), 400
    if isinstance(envelope, str):
        try:
            envelope = json.loads(envelope)
        except Exception:
            return jsonify({"ok": False, "error": "Backup file is not valid JSON."}), 400
    if not isinstance(envelope, dict):
        return jsonify({"ok": False, "error": "Backup data is missing or invalid."}), 400

    try:
        payload = decrypt_device_backup(envelope, passphrase)
    except Exception:
        return jsonify({"ok": False, "error": "Incorrect passphrase or corrupted backup file."}), 400

    imp_fleets = payload.get("fleets") if isinstance(payload.get("fleets"), dict) else {}
    imp_devices = payload.get("devices") if isinstance(payload.get("devices"), dict) else {}
    fleets_added = 0
    devices_added = 0
    devices_updated = 0

    with db.lock:
        manifest = db._data.setdefault("manifest", {})
        devices = db._data.setdefault("devices", {})
        for fname, fdata in imp_fleets.items():
            if not isinstance(fdata, dict):
                continue
            if fname not in manifest:
                manifest[fname] = {
                    "target_build": int(fdata.get("target_build", 100) or 100),
                    "firmware_url": str(fdata.get("firmware_url") or ""),
                }
                fleets_added += 1
        for did, ddata in imp_devices.items():
            if not isinstance(ddata, dict) or not ddata.get("device_token"):
                continue
            if did not in devices:
                devices[did] = {
                    "fleet": str(ddata.get("fleet") or "DefaultFleet"),
                    "device_token": str(ddata["device_token"]),
                    "current_build": int(ddata.get("current_build", 100) or 100),
                    "last_seen": float(ddata.get("last_seen", 0) or 0),
                    "custom_build_override": ddata.get("custom_build_override"),
                    "custom_firmware_url": ddata.get("custom_firmware_url"),
                }
                devices_added += 1
            else:
                existing = devices[did]
                if existing.get("device_token") != ddata["device_token"] or existing.get("fleet") != ddata.get("fleet"):
                    existing["device_token"] = str(ddata["device_token"])
                    existing["fleet"] = str(ddata.get("fleet") or existing.get("fleet") or "DefaultFleet")
                    existing["current_build"] = max(int(existing.get("current_build", 100) or 100), int(ddata.get("current_build", 100) or 100))
                    devices_updated += 1
    db.save(sync_cloud=True)
    emit_ui_log(f"[Transfer] Imported backup: +{fleets_added} fleet(s), +{devices_added} new device(s), {devices_updated} updated.")
    return jsonify({
        "ok": True,
        "fleets_added": fleets_added,
        "devices_added": devices_added,
        "devices_updated": devices_updated,
    })


# =====================================================================
def parse_topic(topic):
    """'Fleet/fleet/update' -> (Fleet, None); 'Fleet/devices/node_1/update' -> (Fleet, node_1)."""
    parts = (topic or "").split('/')
    fleet = parts[0] if parts and parts[0] else "DefaultFleet"
    if len(parts) >= 3 and parts[1] == "devices" and parts[2]:
        return fleet, parts[2]
    return fleet, None

def parse_id_list(raw):
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str):
        try:
            val = json.loads(raw)
            if isinstance(val, list):
                return [str(x) for x in val if str(x).strip()]
        except Exception:
            pass
        return [x.strip() for x in raw.split(',') if x.strip()]
    return []

def deploy_to_targets(binary_bytes, fleet=None, device_ids=None, target_build=None):
    """Publishes a firmware image to own or time-bound shared fleets/nodes, then nudges LAN nodes immediately."""
    err = validate_firmware_image(binary_bytes)
    if err:
        raise ValueError(err)
    snapshot = db.get_all()
    own_registry = snapshot.get("devices", {})
    all_accessible = db.get_all_accessible_devices()
    active_grants = db.get_active_shared_grants()

    if device_ids:
        ids = [d for d in dict.fromkeys(device_ids) if d in all_accessible]
        if not ids:
            raise ValueError("None of the selected nodes exist or your shared access permission has expired.")
        own_ids = [d for d in ids if d in own_registry]
        shared_ids = [d for d in ids if d not in own_registry]

        needed = [int(all_accessible[d].get("current_build", 100)) + 1 for d in ids]
        needed += [db.get_next_build_number(f) for f in {all_accessible[d].get("fleet", "DefaultFleet") for d in ids}]
        build = int(target_build) if target_build else max(needed)
        first_fleet = all_accessible[ids[0]].get("fleet", "DefaultFleet")
        url = ""
        if own_ids:
            url = upload_firmware_to_cloud(first_fleet, binary_bytes, build, device_id=own_ids[0])
            for d in own_ids:
                db.set_node_override(d, build, url)
                if d != own_ids[0]:
                    push_cloud_manifest_update(
                        all_accessible[d].get("fleet", first_fleet),
                        build, url, device_id=d
                    )

        if shared_ids:
            by_grant = {}
            for d in shared_ids:
                gid = all_accessible[d].get("grant_id")
                by_grant.setdefault(gid, []).append(d)
            for gid, g_devs in by_grant.items():
                grant = next((g for g in active_grants if g.get("grant_id") == gid), None)
                if not grant:
                    raise ValueError(f"Shared permission for {', '.join(g_devs)} has expired.")
                o_email = grant.get("owner_email")
                o_slot = grant.get("owner_sub") or email_storage_key(o_email)
                g_fleet = all_accessible[g_devs[0]].get("fleet", "DefaultFleet")
                shared_url = upload_firmware_to_cloud(
                    g_fleet, binary_bytes, build,
                    owner_slot=o_slot, owner_email=o_email, device_id=g_devs[0]
                )
                url = url or shared_url
                for extra_d in g_devs[1:]:
                    push_cloud_manifest_update(
                        all_accessible[extra_d].get("fleet", g_fleet),
                        build, shared_url,
                        device_id=extra_d, owner_slot=o_slot, owner_email=o_email
                    )
                push_shared_mutation_to_owner(grant, {
                    "type": "deploy_nodes",
                    "device_ids": g_devs,
                    "target_build": build,
                    "firmware_url": shared_url
                })

        nudged = nudge_devices(device_ids=ids)
        label = f"{len(ids)} selected node(s): {', '.join(ids)}"
    else:
        fleet = fleet or "DefaultFleet"
        own_has_fleet = (fleet in (snapshot.get("manifest") or {})) or any(d.get("fleet") == fleet for d in own_registry.values())
        shared_grant = None
        for g in active_grants:
            if fleet in (g.get("manifest") or {}) or (g.get("scope_type") == "all") or (g.get("scope_type") == "fleet" and g.get("target_id") == fleet):
                shared_grant = g
                break

        if shared_grant and not own_has_fleet:
            s_fl = (shared_grant.get("manifest") or {}).get(fleet, {})
            s_builds = [int(s_fl.get("target_build", 100))] + [
                int(d.get("current_build", 100)) for d in (shared_grant.get("devices") or {}).values()
                if isinstance(d, dict) and d.get("fleet") == fleet
            ]
            build = int(target_build) if target_build else max(max(s_builds) + 1, 101)
            o_email = shared_grant.get("owner_email")
            o_slot = shared_grant.get("owner_sub") or email_storage_key(o_email)
            url = upload_firmware_to_cloud(fleet, binary_bytes, build, owner_slot=o_slot, owner_email=o_email)
            push_shared_mutation_to_owner(shared_grant, {
                "type": "deploy_fleet",
                "fleet": fleet,
                "target_build": build,
                "firmware_url": url
            })
            nudged = nudge_devices(fleet=fleet)
            label = f"Shared fleet '{fleet}' (owner: {o_email})"
        else:
            build = int(target_build) if target_build else db.get_next_build_number(fleet)
            url = upload_firmware_to_cloud(fleet, binary_bytes, build)
            db.set_fleet_target_build(fleet, build, url)
            nudged = nudge_devices(fleet=fleet)
            label = f"Entire fleet '{fleet}'"

    threading.Thread(target=sync_account_to_cloud, kwargs={"force": True}, daemon=True).start()
    poll = int(prefs.get("poll_seconds", 30) or 0)
    lines = [f"🎉 SUCCESS! Deployed build #{build} to {label}."]
    if url.startswith("http://"):
        lines.append("⚠ Cloud upload was unavailable (check R2 / Worker settings) - the binary is served over your LAN only; remote nodes cannot fetch it.")
    if nudged:
        lines.append(f"{nudged} LAN node(s) were told to update right now - no restart needed.")
    when = f"within ~{poll}s" if poll > 0 else "after their next reboot (OTA polling is off)"
    lines.append(f"Other nodes pick it up {when}.")
    return {"target_build": build, "url": url, "nudged": nudged, "message": "\n".join(lines)}

@bp.route('/api/deploy_compiled', methods=['POST'])
def deploy_compiled_route():
    try:
        data = request.json or {}
        binary_bytes, _ = get_current_binary()
        if not binary_bytes:
            return jsonify({"error": True, "logs": "❌ No compiled binary found. Please Verify (compile) first."})
        fleet, topic_device = parse_topic(data.get('topic', 'DefaultFleet/fleet/update'))
        device_ids = parse_id_list(data.get('device_ids')) or ([topic_device] if topic_device else [])
        res = deploy_to_targets(binary_bytes, fleet=fleet, device_ids=device_ids, target_build=data.get('target_build'))
        emit_ui_log(res["message"])
        return jsonify({"error": False, "logs": res["message"], "target_build": res["target_build"]})
    except Exception as e:
        return jsonify({"error": True, "logs": f"❌ Deployment Failed: {str(e)}"})

@bp.route('/api/deploy', methods=['POST'])
def deploy_binary():
    """Deploys a .bin chosen by file picker, drag-and-drop (multipart 'bin_file') or local path ('bin_path')."""
    try:
        binary_bytes = None
        label = ""
        if 'bin_file' in request.files:
            up = request.files['bin_file']
            binary_bytes = up.read()
            label = up.filename or "uploaded.bin"
        elif request.form.get('bin_path'):
            path = os.path.expanduser(request.form.get('bin_path').strip())
            if not path.lower().endswith(".bin") or not os.path.isfile(path):
                return jsonify({"error": True, "logs": "❌ The selected .bin file no longer exists."})
            with open(path, "rb") as f:
                binary_bytes = f.read()
            label = os.path.basename(path)
        if not binary_bytes:
            return jsonify({"error": True, "logs": "❌ No binary file provided in deployment request."})

        fleet, topic_device = parse_topic(request.form.get('topic', 'DefaultFleet/fleet/update'))
        device_ids = parse_id_list(request.form.get('device_ids')) or ([topic_device] if topic_device else [])
        res = deploy_to_targets(binary_bytes, fleet=fleet, device_ids=device_ids, target_build=request.form.get('target_build') or None)
        msg = f"[Deploy] {label} ({len(binary_bytes) / 1024:.1f} KB)\n" + res["message"]
        emit_ui_log(res["message"])
        return jsonify({"error": False, "logs": msg, "target_build": res["target_build"]})
    except Exception as e:
        return jsonify({"error": True, "logs": f"❌ Deployment Failed: {str(e)}"})

@bp.route('/api/fleets/batch_update', methods=['POST'])
def batch_update_fleets():
    fleet_ids_raw = request.form.get('fleet_ids') or (request.json.get('fleet_ids') if request.is_json else None)
    target_build = request.form.get('target_build') or (request.json.get('target_build') if request.is_json else None)
    fleet_ids = parse_id_list(fleet_ids_raw)
    if not fleet_ids:
        return jsonify({"error": "No fleets specified"}), 400

    if 'bin_file' in request.files:
        binary_bytes = request.files['bin_file'].read()
    else:
        binary_bytes, _ = get_current_binary()
    if not binary_bytes:
        return jsonify({"error": "No binary provided or compiled yet. Please compile first."}), 400

    updated = []
    try:
        for fleet in fleet_ids:
            res = deploy_to_targets(binary_bytes, fleet=fleet, target_build=int(target_build) if target_build else None)
            updated.append(f"{fleet} (#{res['target_build']})")
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    log_msg = f"🎉 [Batch Deploy] Deployed to {len(updated)} fleets: {', '.join(updated)}"
    emit_ui_log(log_msg)
    return jsonify({"success": True, "updated_fleets": updated, "message": log_msg})

# --- FLEET REMOVAL ---
@bp.route('/api/fleet/delete', methods=['POST'])
def delete_fleet_route():
    data = request.json or {}
    fleet = (data.get('fleet') or '').strip()
    if not fleet:
        return jsonify({"success": False, "error": "Missing fleet name"}), 400
    if fleet == "DefaultFleet":
        return jsonify({"success": False, "error": "DefaultFleet is the built-in fleet and cannot be removed."}), 400
    snapshot = db.get_all()
    in_use = any(d.get("fleet") == fleet for d in snapshot.get("devices", {}).values())
    if fleet not in snapshot.get("manifest", {}) and not in_use:
        return jsonify({"success": False, "error": f"Fleet '{fleet}' does not exist."}), 404
    moved = db.delete_fleet(fleet, "DefaultFleet")
    emit_ui_log(f"[System] Removed fleet '{fleet}'. {len(moved)} node(s) moved to DefaultFleet.")
    return jsonify({"success": True, "moved": moved})
