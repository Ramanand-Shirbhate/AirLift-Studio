"""LAN discovery via v4 hashed UDP :53535 beacons, HMAC-SHA256 signed nudges, and /api/live snapshot."""
import hmac
import json
import socket
import time

from backend import state
from backend.config import LAN_ONLINE_SECS, UDP_PORT
from backend.platform_utils import get_primary_lan_ip
from backend.security import build_signed_udp_nudge_packet, hash_beacon_token
from backend.state import LAN_NODES, LAN_NODES_LOCK, LAN_STATE, emit_ui_log
from backend.storage import db, get_sync_mode, prefs


def handle_lan_collab_packet(packet, sender_ip):
    from backend.cloud import handle_lan_collab_packet as _impl
    return _impl(packet, sender_ip)


def get_local_ip():
    return get_primary_lan_ip()


def _find_device_by_beacon_hash(device_id, token_hash):
    """Matches incoming v4 beacon (device_id, sha256('beacon:' + token)) against accessible devices."""
    if not device_id or not token_hash:
        return None
    reg = db.get_all_accessible_devices().get(device_id)
    if not reg:
        return None
    tok = reg.get("device_token") or ""
    if not tok:
        return None
    expected = hash_beacon_token(tok)
    if hmac.compare_digest(expected.lower(), str(token_hash).strip().lower()):
        return reg
    return None


def udp_beacon_listener():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_BROADCAST"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", UDP_PORT))
    except Exception as e:
        print(f"[UDP Beacon] Bind error on port {UDP_PORT}: {e}")
        return

    print(f"[UDP Beacon] v4 service active (hashed beacons), listening on UDP port {UDP_PORT}...")
    while True:
        try:
            data, addr = sock.recvfrom(2048)
            text = data.decode("utf-8", errors="ignore").strip()
            if not text:
                continue

            if text.startswith("{") and text.endswith("}"):
                try:
                    beacon = json.loads(text)
                    if beacon.get("airlift_collab") or beacon.get("wifey_collab"):
                        try:
                            handle_lan_collab_packet(beacon, addr[0])
                        except Exception:
                            pass
                        continue

                    # Strict v4 hashed beacon check — never accepts raw plaintext device_token over Wi-Fi
                    if int(beacon.get("v") or 0) != 4:
                        continue
                    device_id = str(beacon.get("device_id") or "").strip()
                    token_hash = str(beacon.get("token_hash") or "").strip()
                    ip = str(beacon.get("ip") or addr[0]).strip()
                    build = int(beacon.get("build") or 100)

                    registered = _find_device_by_beacon_hash(device_id, token_hash)
                    if registered:
                        now = time.time()
                        with LAN_NODES_LOCK:
                            LAN_NODES[device_id] = {
                                "device_id": device_id,
                                "token_hash": token_hash.lower(),
                                "ip": ip,
                                "build": build,
                                "fleet": registered.get("fleet", "DefaultFleet"),
                                "tcp": int(beacon.get("tcp") or 2323),
                                "last_seen": now,
                            }
                        db.update_device_seen(device_id, current_build=build)
                except Exception:
                    pass
            elif text.startswith("["):
                log_line = f"[UDP LOG {addr[0]}] {text}\n"
                emit_ui_log(log_line)
        except Exception:
            time.sleep(0.1)


def lan_monitor_thread():
    """Emits [LAN] events the moment a node appears or drops off the network."""
    while True:
        time.sleep(2)
        try:
            now = time.time()
            with LAN_NODES_LOCK:
                snap = {k: ((now - v.get("last_seen", 0)) < LAN_ONLINE_SECS, v.get("ip", "")) for k, v in LAN_NODES.items()}
            for dev_id, (online, ip) in snap.items():
                prev = LAN_STATE.get(dev_id)
                if online and prev is not True:
                    emit_ui_log(f"[LAN] Node '{dev_id}' is now ONLINE ({ip})")
                elif (not online) and prev is True:
                    emit_ui_log(f"[LAN] Node '{dev_id}' went OFFLINE")
                LAN_STATE[dev_id] = online
        except Exception:
            pass


def nudge_devices(device_ids=None, fleet=None):
    """Sends HMAC-SHA256 signed v4 UDP nudges advertising this PC's current dynamic LAN IP."""
    now = time.time()
    with LAN_NODES_LOCK:
        nodes = [dict(n) for n in LAN_NODES.values() if now - n.get("last_seen", 0) < LAN_ONLINE_SECS * 3]
    registry = db.get_all_accessible_devices()
    lan_srv = f"http://{get_primary_lan_ip()}:5050"
    sent = 0
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if hasattr(socket, "SO_BROADCAST"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
    try:
        for n in nodes:
            did = n.get("device_id")
            if device_ids is not None and did not in device_ids:
                continue
            reg = registry.get(did)
            if not reg:
                continue
            if fleet is not None and reg.get("fleet", n.get("fleet")) != fleet:
                continue
            dev_tok = reg.get("device_token", "")
            if not dev_tok:
                continue
            pkt = build_signed_udp_nudge_packet(dev_tok, did, lan_srv)
            msg = json.dumps(pkt).encode("utf-8")
            try:
                sock.sendto(msg, (n["ip"], UDP_PORT))
                sent += 1
            except OSError:
                pass
    finally:
        sock.close()
    return sent


def _node_matches_device(lan_entry, dev_dict) -> bool:
    if not lan_entry or not dev_dict:
        return False
    tok = dev_dict.get("device_token") or ""
    if not tok:
        return False
    expected_hash = hash_beacon_token(tok)
    stored_hash = str(lan_entry.get("token_hash") or "").lower()
    return bool(stored_hash and hmac.compare_digest(expected_hash, stored_hash))


def compute_live():
    """One consistent snapshot of own + time-bound shared fleets & nodes with live online flags."""
    now = time.time()
    snapshot = db.get_all()
    poll = int(prefs.get("poll_seconds", 30) or 0)
    cloud_window = max(90, poll * 3 + 30) if poll > 0 else 900
    with LAN_NODES_LOCK:
        lan = {k: dict(v) for k, v in LAN_NODES.items()}

    devices = {}
    fleets = {}
    for name, f in snapshot.get("manifest", {}).items():
        fleets[name] = {
            "target_build": int(f.get("target_build", 100)),
            "total": 0,
            "online": 0,
            "shared": False,
            "owner_email": "",
            "expires_at": None,
            "remaining_sec": None,
        }
    fleets.setdefault("DefaultFleet", {
        "target_build": 100, "total": 0, "online": 0,
        "shared": False, "owner_email": "", "expires_at": None, "remaining_sec": None,
    })

    lan_online_total = 0
    online_total = 0
    for dev_id, d in snapshot.get("devices", {}).items():
        li = lan.get(dev_id)
        lan_online = bool(li and (now - li.get("last_seen", 0)) < LAN_ONLINE_SECS and _node_matches_device(li, d))
        last_seen = max(float(d.get("last_seen", 0) or 0), float(li.get("last_seen", 0)) if li else 0.0)
        online = lan_online or (now - last_seen) < cloud_window
        fleet = d.get("fleet", "DefaultFleet")
        devices[dev_id] = {
            "fleet": fleet,
            "build": int(d.get("current_build", 100)),
            "online": online,
            "lan": lan_online,
            "ip": li.get("ip", "") if (li and lan_online) else "",
            "last_seen": last_seen,
            "ago": max(0, int(now - last_seen)),
            "override": d.get("custom_build_override"),
            "target_build": int(d.get("target_build", 100) or 100),
            "shared": False,
            "owner_email": "",
            "expires_at": None,
            "remaining_sec": None,
        }
        fl = fleets.setdefault(fleet, {
            "target_build": 100, "total": 0, "online": 0,
            "shared": False, "owner_email": "", "expires_at": None, "remaining_sec": None,
        })
        fl["total"] += 1
        if online:
            fl["online"] += 1
            online_total += 1
        if lan_online:
            lan_online_total += 1

    active_shared = db.get_active_shared_grants()
    for g in active_shared:
        owner_email = g.get("owner_email", "partner")
        exp = float(g.get("expires_at", 0) or 0)
        rem_sec = max(0, int(exp - now))
        s_manifests = g.get("manifest", {}) or {}
        s_devices = g.get("devices", {}) or {}

        for fname, fdata in s_manifests.items():
            if fname not in fleets:
                fleets[fname] = {
                    "target_build": int((fdata or {}).get("target_build", 100)),
                    "total": 0,
                    "online": 0,
                    "shared": True,
                    "owner_email": owner_email,
                    "expires_at": exp,
                    "remaining_sec": rem_sec,
                    "grant_id": g.get("grant_id", ""),
                }

        for dev_id, d in s_devices.items():
            if dev_id in devices or not isinstance(d, dict):
                continue
            li = lan.get(dev_id)
            lan_online = bool(li and (now - li.get("last_seen", 0)) < LAN_ONLINE_SECS and _node_matches_device(li, d))
            last_seen = max(float(d.get("last_seen", 0) or 0), float(li.get("last_seen", 0)) if li else 0.0)
            online = lan_online or (now - last_seen) < cloud_window
            fleet = d.get("fleet", "DefaultFleet")
            devices[dev_id] = {
                "fleet": fleet,
                "build": int(d.get("current_build", 100)),
                "online": online,
                "lan": lan_online,
                "ip": li.get("ip", "") if (li and lan_online) else "",
                "last_seen": last_seen,
                "ago": max(0, int(now - last_seen)),
                "override": d.get("custom_build_override"),
            "target_build": int(d.get("target_build", 100) or 100),
                "shared": True,
                "owner_email": owner_email,
                "expires_at": exp,
                "remaining_sec": rem_sec,
                "grant_id": g.get("grant_id", ""),
            }
            fl = fleets.setdefault(fleet, {
                "target_build": int((s_manifests.get(fleet) or {}).get("target_build", 100)),
                "total": 0,
                "online": 0,
                "shared": True,
                "owner_email": owner_email,
                "expires_at": exp,
                "remaining_sec": rem_sec,
                "grant_id": g.get("grant_id", ""),
            })
            fl["total"] += 1
            if online:
                fl["online"] += 1
                online_total += 1
            if lan_online:
                lan_online_total += 1

    pending_incoming = sum(1 for r in snapshot.get("access_requests", []) if isinstance(r, dict) and r.get("status") == "pending")
    active_grants_out = sum(1 for g in snapshot.get("access_grants", []) if isinstance(g, dict) and g.get("status") == "approved" and float(g.get("expires_at", 0) or 0) > now)

    return {
        "now": now, "fleets": fleets, "devices": devices,
        "lan_online": lan_online_total, "online_nodes": online_total, "total_nodes": len(devices),
        "pending_requests": pending_incoming,
        "active_grants_count": active_grants_out,
        "shared_with_me_count": len(active_shared),
        "sync_mode": get_sync_mode(),
        "cloud_connecting": bool(state.CLOUD_STATUS["cloud_connecting"]),
        "last_cloud_sync": float(state.CLOUD_STATUS["last_cloud_sync_at"] or 0.0),
        "ngrok_active": bool(state.CLOUD_STATUS["ngrok_active"]),
        "ngrok_url": state.CLOUD_STATUS["ngrok_url"],
        "ngrok_error": state.CLOUD_STATUS["ngrok_last_error"],
    }
