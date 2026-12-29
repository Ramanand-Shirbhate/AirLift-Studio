"""USB serial (/api/ports, /api/serial/*) and wireless TCP :2323 serial (/api/wserial/*) routes."""
import json
import socket
import time
import serial
import serial.tools.list_ports
from flask import Blueprint, Response, jsonify, request

from backend.config import LAN_ONLINE_SECS, WSERIAL_PORT
from backend.pinggy_mgr import get_active_wan_session, start_wan_session, stop_active_wan_session
from backend.platform_utils import format_serial_error
from backend.serial_mgr import WirelessSerialSession, close_serial_connection
from backend.state import LAN_NODES, LAN_NODES_LOCK, SERIAL_LOCK, SERIAL_STATE, WSERIAL_LOCK, WSERIAL_SESSIONS
from backend.storage import db

bp = Blueprint("serial_routes", __name__)

@bp.route('/api/ports', methods=['GET'])
def get_ports():
    ports = [{"device": p.device, "desc": p.description} for p in serial.tools.list_ports.comports()]
    return jsonify(ports)

@bp.route('/api/serial/connect', methods=['POST'])
def serial_connect():
    data = request.json or {}
    port = data.get('port')
    baud = int(data.get('baud', 115200))
    
    close_serial_connection()
    try:
        with SERIAL_LOCK:
            s = serial.Serial(port, baud, timeout=0.5)
            SERIAL_STATE["serial_obj"] = s
            SERIAL_STATE["port"] = port
            SERIAL_STATE["baud"] = baud
            SERIAL_STATE["is_running"] = True
        return jsonify({"status": "connected"})
    except Exception as e:
        return jsonify({"error": format_serial_error(e, port)}), 400

@bp.route('/api/serial/disconnect', methods=['POST'])
def serial_disconnect():
    close_serial_connection()
    return jsonify({"status": "disconnected"})

@bp.route('/api/serial/send', methods=['POST'])
def serial_send():
    data = request.json or {}
    text = data.get('text', '')
    line_ending = data.get('line_ending', '\r\n')
    
    # Unescape literal backslash escapes
    line_ending = line_ending.replace('\\r', '\r').replace('\\n', '\n')
    
    with SERIAL_LOCK:
        s = SERIAL_STATE.get("serial_obj")
        if not s or not s.is_open:
            return jsonify({"error": "Serial port is not open."}), 400
        try:
            s.write((text + line_ending).encode('utf-8'))
            s.flush()
            return jsonify({"status": "sent"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

@bp.route('/api/serial/stream')
def serial_stream():
    def generate():
        while True:
            with SERIAL_LOCK:
                if not SERIAL_STATE["is_running"] or not SERIAL_STATE["serial_obj"]:
                    break
                s = SERIAL_STATE["serial_obj"]
                try:
                    if s.is_open and s.in_waiting > 0:
                        raw = s.readline().decode('utf-8', errors='replace')
                        yield f"data: {json.dumps({'text': raw})}\n\n"
                    else:
                        time.sleep(0.04)
                except Exception as e:
                    err_text = f"[Serial Error] {str(e)}\n"
                    yield f"data: {json.dumps({'text': err_text})}\n\n"
                    break
    return Response(generate(), mimetype='text/event-stream')


@bp.route('/api/wserial/connect', methods=['POST'])
def wserial_connect():
    data = request.json or {}
    device_id = str(data.get('device_id') or '').strip()
    ip = str(data.get('ip') or '').strip()
    port = WSERIAL_PORT
    if not ip:
        with LAN_NODES_LOCK:
            node = dict(LAN_NODES.get(device_id) or {})
        if not node or (time.time() - node.get("last_seen", 0)) > LAN_ONLINE_SECS * 3:
            return jsonify({"error": "That node is not live on the LAN right now. Wait for its beacon, or type its IP address."}), 404
        ip = node.get("ip", "")
        port = int(node.get("tcp") or WSERIAL_PORT)
    try:
        socket.inet_aton(ip)
    except OSError:
        return jsonify({"error": f"'{ip}' is not a valid IPv4 address."}), 400
    accessible = db.get_all_accessible_devices()
    dev_rec = accessible.get(device_id) if device_id else None
    dev_token = (dev_rec or {}).get("device_token", "")
    if not dev_token:
        return jsonify({"error": "Select a registered device to authenticate wireless serial (v4 TCP :2323)."}), 400
    key = device_id or ip
    with WSERIAL_LOCK:
        old = WSERIAL_SESSIONS.pop(key, None)
    if old:
        old.close()
    sess = WirelessSerialSession(key, ip, port, device_token=dev_token)
    try:
        sess.connect()
    except PermissionError as e:
        return jsonify({"error": str(e)}), 401
    except Exception as e:
        return jsonify({"error": f"Could not open {ip}:{port} ({e}). The node must run a v4 build with 'Mirror Serial to LAN' enabled."}), 502
    with WSERIAL_LOCK:
        WSERIAL_SESSIONS[key] = sess
    return jsonify({"status": "connected", "key": key, "ip": ip, "port": port})

@bp.route('/api/wserial/disconnect', methods=['POST'])
def wserial_disconnect():
    key = str((request.json or {}).get('key') or '')
    with WSERIAL_LOCK:
        sess = WSERIAL_SESSIONS.pop(key, None)
    if sess:
        sess.close()
    return jsonify({"status": "disconnected"})

@bp.route('/api/wserial/send', methods=['POST'])
def wserial_send():
    data = request.json or {}
    key = str(data.get('key') or '')
    text = data.get('text', '')
    line_ending = str(data.get('line_ending', '\r\n')).replace('\\r', '\r').replace('\\n', '\n')
    with WSERIAL_LOCK:
        sess = WSERIAL_SESSIONS.get(key)
    if not sess or not sess.alive:
        return jsonify({"error": "Wireless serial is not connected."}), 400
    try:
        sess.send(text + line_ending)
        return jsonify({"status": "sent"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@bp.route('/api/wserial/stream')
def wserial_stream():
    key = request.args.get('key', '')
    with WSERIAL_LOCK:
        sess = WSERIAL_SESSIONS.get(key)
    if not sess:
        return jsonify({"error": "No such wireless serial session."}), 404

    def generate():
        last = 0
        while True:
            with sess.cond:
                if sess.seq <= last and sess.alive:
                    sess.cond.wait(timeout=10)
                items = [it for it in sess.buf if it[0] > last]
                alive = sess.alive
            if items:
                for _, text in items:
                    yield f"data: {json.dumps({'text': text})}\n\n"
                last = items[-1][0]
            elif not alive:
                yield f"data: {json.dumps({'closed': True})}\n\n"
                return
            else:
                yield ": keepalive\n\n"
    return Response(generate(), mimetype='text/event-stream')


# --- ON-DEMAND PINGGY WAN SERIAL BRIDGE ---
@bp.route('/api/wan_serial/connect', methods=['POST'])
def wan_serial_connect():
    data = request.json or {}
    device_id = str(data.get('device_id') or '').strip()
    if not device_id:
        return jsonify({"error": "Select a registered device for WAN Serial."}), 400
    accessible = db.get_all_accessible_devices()
    dev_rec = accessible.get(device_id)
    dev_token = (dev_rec or {}).get("device_token", "")
    if not dev_token:
        return jsonify({"error": f"Device '{device_id}' has no registered token."}), 400
    use_tls = bool(data.get('tls', True))
    sess = start_wan_session(device_id, dev_token, use_tls=use_tls)
    return jsonify({"status": "starting", **sess.status_dict()})


@bp.route('/api/wan_serial/status', methods=['GET'])
def wan_serial_status():
    sess = get_active_wan_session()
    if not sess:
        return jsonify({"alive": False, "state": "idle", "connected": False, "message": "WAN Serial idle."})
    return jsonify(sess.status_dict())


@bp.route('/api/wan_serial/disconnect', methods=['POST'])
def wan_serial_disconnect():
    stop_active_wan_session()
    return jsonify({"status": "disconnected"})


@bp.route('/api/wan_serial/send', methods=['POST'])
def wan_serial_send():
    data = request.json or {}
    text = str(data.get('text', ''))
    line_ending = str(data.get('line_ending', '\r\n')).replace('\\r', '\r').replace('\\n', '\n')
    sess = get_active_wan_session()
    if not sess or not sess.alive:
        return jsonify({"error": "WAN Serial is not active."}), 400
    try:
        sess.send(text + line_ending)
        return jsonify({"status": "sent"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route('/api/wan_serial/trigger_ota', methods=['POST'])
def wan_serial_trigger_ota():
    sess = get_active_wan_session()
    if not sess or not sess.alive:
        return jsonify({"error": "WAN Serial is not active."}), 400
    try:
        sess.send("AIRLIFT_CMD_CHECK_OTA\n")
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@bp.route('/api/wan_serial/stream')
def wan_serial_stream():
    sess = get_active_wan_session()
    if not sess:
        return jsonify({"error": "No active WAN Serial session."}), 404

    def generate():
        last = 0
        while True:
            with sess.cond:
                if sess.seq <= last and sess.alive:
                    sess.cond.wait(timeout=4)
                items = [it for it in sess.buf if it[0] > last]
                st = sess.status_dict()
            yield f"data: {json.dumps({'status': st})}\n\n"
            if items:
                for _, text in items:
                    yield f"data: {json.dumps({'text': text})}\n\n"
                last = items[-1][0]
            if not st["alive"]:
                yield f"data: {json.dumps({'closed': True, 'status': st})}\n\n"
                return
    return Response(generate(), mimetype='text/event-stream')
