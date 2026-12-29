"""In-app update check, download status, and self-apply routes."""
from flask import Blueprint, jsonify, request

from backend.updater import check_for_updates, get_update_status, start_apply_update

bp = Blueprint("update_routes", __name__)


@bp.route("/api/app/update/check", methods=["GET"])
def app_update_check():
    force = str(request.args.get("force", "")).strip().lower() in ("1", "true", "yes")
    return jsonify(check_for_updates(force=force))


@bp.route("/api/app/update/status", methods=["GET"])
def app_update_status():
    return jsonify(get_update_status())


@bp.route("/api/app/update/apply", methods=["POST"])
def app_update_apply():
    payload, status_code = start_apply_update()
    return jsonify(payload), status_code
