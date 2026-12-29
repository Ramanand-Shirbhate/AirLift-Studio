"""Core page route, health/setup status, error handlers, and SSE event stream."""
import json
import queue
import time
from flask import Blueprint, Response, jsonify, render_template, render_template_string, request

from backend import config, state
from backend.config import TEMPLATE_VERSION
from backend.network_lan import compute_live
from backend.ota_templates import SETUP_HTML
from backend.state import SETUP_STATE, UI_LOG_QUEUE, WARMUP_STATE
from backend.toolchain import find_arduino_cli, start_setup_thread

bp = Blueprint("pages", __name__)


@bp.route("/")
def index():
    if not SETUP_STATE["done"]:
        return render_template_string(
            SETUP_HTML,
            session_token=state.SESSION_TOKEN,
            app_version=config.APP_VERSION,
        )
    return render_template(
        "index.html",
        ngrok_url=state.CLOUD_STATUS["ngrok_url"],
        r2_bucket=config.R2_BUCKET,
        app_version=config.APP_VERSION,
        session_token=state.SESSION_TOKEN,
    )


@bp.route('/api/health', methods=['GET'])
def api_health():
    """Structured health & diagnostics endpoint for monitoring and UI readiness checks."""
    snap = compute_live()
    return jsonify({
        "ok": True,
        "app": "AirLift Studio",
        "template_version": TEMPLATE_VERSION,
        "ts": int(time.time()),
        "setup_done": bool(SETUP_STATE.get("done")),
        "cli_ready": bool(SETUP_STATE.get("cli_path") or find_arduino_cli()),
        "warmup": dict(WARMUP_STATE),
        "fleets_count": len(snap.get("fleets") or {}),
        "devices_count": len(snap.get("devices") or {}),
        "online_nodes": snap.get("online_nodes", 0),
        "lan_online": snap.get("lan_online", 0),
        "configured": {
            "r2": bool(config.R2_ACCOUNT_ID and config.R2_ACCESS_KEY and config.R2_SECRET_KEY),
            "worker": bool(config.WORKER_BASE_URL),
            "ngrok": bool(config.NGROK_STATIC_DOMAIN),
            "oauth": bool(config.GOOGLE_CLIENT_ID),
        },
        "ngrok": {
            "active": bool(state.CLOUD_STATUS["ngrok_active"]),
            "url": state.CLOUD_STATUS["ngrok_url"],
            "error": state.CLOUD_STATUS["ngrok_last_error"],
        },
    })

@bp.app_errorhandler(404)
def _handle_404(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": f"Endpoint not found: {request.path}"}), 404
    return err

@bp.app_errorhandler(500)
def _handle_500(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Internal server error", "detail": str(err)}), 500
    return err

@bp.route('/api/setup_status')
def setup_status():
    return jsonify(dict(SETUP_STATE, warmup=dict(WARMUP_STATE)))


@bp.route('/api/setup/retry', methods=['POST'])
def setup_retry():
    started = start_setup_thread(reset=True)
    return jsonify({"ok": True, "started": bool(started), "already_running": not started})


@bp.route('/api/events/stream')
def events_stream():
    def generate():
        while True:
            try:
                msg = UI_LOG_QUEUE.get(timeout=20)
                yield f"data: {json.dumps({'text': msg})}\n\n"
            except queue.Empty:
                yield ": keepalive\n\n"
    return Response(generate(), mimetype='text/event-stream')
