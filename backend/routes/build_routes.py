"""Preview, streaming compile, .bin download/save/inspect, and USB provisioning /flash/stream routes."""
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from flask import Blueprint, Response, jsonify, request, send_file

_ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


def _clean_cli_line(line: str) -> str:
    return _ANSI_ESCAPE_RE.sub('', line or '').rstrip()

from backend.config import CREATE_NO_WINDOW, DEFAULT_FQBN, NET_MODE_LABELS, OUTPUT_DIR, SKETCH_FILE, VERIFIED_DIR
from backend.ota_templates import PROV_USER_CODE
from backend.platform_utils import subprocess_kwargs
from backend.serial_mgr import close_serial_connection
from backend.state import BUILD_LOCK, LAST_BUILD, SETUP_STATE, WARMUP_STATE
from backend.storage import db, prefs
from backend.toolchain import (
    autosave_bin_copy,
    find_arduino_cli,
    get_current_binary,
    register_verified,
    repair_arduino_cli_board_urls,
    validate_firmware_image,
    write_sketch_if_changed,
)
from backend.wrapper import (
    analyze_wrapper_config,
    apply_ota_partition,
    build_firmware_source,
    generate_wrapped_code,
    get_board_build_dir,
    get_wrapper_options,
)

bp = Blueprint("build_routes", __name__)

@bp.route('/api/wrapper/analyze', methods=['POST'])
def wrapper_analyze_route():
    data = request.json or {}
    fqbn = apply_ota_partition(data.get('fqbn', DEFAULT_FQBN))
    res = analyze_wrapper_config(
        data.get('code', ''),
        extra_files=data.get('extra_files'),
        runtime_config=data.get('runtime_config'),
        fqbn=fqbn,
    )
    return jsonify(res)

@bp.route('/preview', methods=['POST'])
def preview_code():
    data = request.json or {}
    try:
        fqbn = apply_ota_partition(data.get('fqbn', DEFAULT_FQBN))
        opts = get_wrapper_options(data)
        wrapped = generate_wrapped_code(
            data.get('ssid'), data.get('pass'), data.get('api_url'),
            data.get('topic'), data.get('code'), opts=opts, fqbn=fqbn,
            runtime_config=opts.get("runtime_config"),
            extra_files=data.get("extra_files"),
        )
        return jsonify({"code": wrapped})
    except Exception as e:
        return jsonify({"code": "// Error generating preview:\n" + str(e)})


@bp.route('/api/compile/stream', methods=['POST'])
def compile_stream_route():
    data = request.json or {}
    force = bool(data.get('force'))

    def generate():
        t0 = time.time()
        try:
            final_code, build_hash, info = build_firmware_source(data)
        except Exception as e:
            yield f"[Build] [ERROR] Could not generate firmware source: {e}\n"
            return

        if info.get("custom_wrapped"):
            yield "[Build] Source: Custom-edited OTA_Wrapped.ino preview\n"
        mode_note = "auto-detected" if info["auto"] else "selected"
        yield f"[Build] Wi-Fi mode: {NET_MODE_LABELS[info['net_mode']]} ({mode_note})\n"

        cached = os.path.join(VERIFIED_DIR, build_hash + ".bin")
        if not force and os.path.exists(cached):
            try:
                shutil.copyfile(cached, os.path.join(OUTPUT_DIR, "AirLiftSketch.ino.bin"))
            except Exception:
                pass
            register_verified(build_hash, cached)
            yield f"[Build] [SUCCESS] Sketch unchanged since the last Verify - reusing the compiled binary ({os.path.getsize(cached) / 1024:.1f} KB). No recompile needed.\n"
            return

        cli_path = SETUP_STATE.get("cli_path") or find_arduino_cli()
        if not cli_path:
            yield "[Build] [ERROR] Arduino CLI executable was not found on this machine.\n"
            return
        repair_arduino_cli_board_urls(cli_path)

        if WARMUP_STATE["state"] == "running":
            yield "[Build] Toolchain warm-up is still preloading libraries - your build starts right after it.\n"
        if not BUILD_LOCK.acquire(blocking=False):
            yield "[Build] Another build is running - waiting for it to finish...\n"
            BUILD_LOCK.acquire()

        proc = None
        try:
            try:
                write_sketch_if_changed(final_code, info.get("extra_files"))
            except Exception as e:
                yield f"[Build] [ERROR] Failed writing sketch: {e}\n"
                return

            out_bin = os.path.join(OUTPUT_DIR, "AirLiftSketch.ino.bin")
            if os.path.exists(out_bin):
                try:
                    os.remove(out_bin)
                except OSError:
                    pass

            if WARMUP_STATE["state"] == "done":
                yield "[Build] Launching arduino-cli compiler (libraries already preloaded)...\n"
            else:
                yield "[Build] Launching arduino-cli compiler... (first run takes ~2 mins)\n"

            board_build_dir = get_board_build_dir(info["fqbn"])
            os.makedirs(OUTPUT_DIR, exist_ok=True)
            compile_cmd = [
                cli_path, "compile", "--no-color",
                "--fqbn", info["fqbn"],
                "--build-path", board_build_dir,
                "--output-dir", OUTPUT_DIR,
                "-j", "0",
                SKETCH_FILE
            ]
            proc = subprocess.Popen(
                compile_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                **subprocess_kwargs()
            )
            for line in iter(proc.stdout.readline, ''):
                clean = _clean_cli_line(line)
                if clean:
                    yield f"[CLI] {clean}\n"
            proc.stdout.close()
            return_code = proc.wait()

            if return_code != 0:
                yield f"[Build] [ERROR] Compilation failed with exit code {return_code}.\n"
            elif os.path.exists(out_bin):
                register_verified(build_hash, out_bin)
                size_kb = os.path.getsize(out_bin) / 1024
                yield f"[Build] [SUCCESS] Compilation completed in {time.time() - t0:.1f}s! Binary size: {size_kb:.1f} KB - verified and ready to deploy (no recompile needed).\n"
                saved = autosave_bin_copy(out_bin)
                if saved:
                    yield f"[File] Copy saved to {saved}\n"
            else:
                yield "[Build] [ERROR] Compilation succeeded but output binary was missing.\n"
        except Exception as e:
            yield f"[Build] [ERROR] Exception during compilation: {e}\n"
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            BUILD_LOCK.release()

    return Response(generate(), mimetype='text/plain')

@bp.route('/api/download_bin', methods=['GET'])
def download_bin_route():
    _, src = get_current_binary()
    if src:
        return send_file(src, as_attachment=True, download_name="airlift_firmware.bin", mimetype="application/octet-stream")
    return jsonify({"error": "No compiled binary found. Please compile first."}), 404

@bp.route('/api/bin/info', methods=['GET'])
def bin_info_route():
    data, src = get_current_binary()
    if not data:
        return jsonify({"available": False})
    return jsonify({"available": True, "size": len(data), "hash": LAST_BUILD.get("hash", "")[:12], "time": LAST_BUILD.get("time", 0)})

@bp.route('/api/bin/save_as', methods=['POST'])
def bin_save_as_route():
    """Copies the verified binary to any location chosen in the native Save dialog."""
    data = request.json or {}
    dest = os.path.expanduser(str(data.get('path') or '').strip())
    if not dest:
        return jsonify({"success": False, "error": "No destination path given."}), 400
    if not dest.lower().endswith(".bin"):
        dest += ".bin"
    _, src = get_current_binary()
    if not src:
        return jsonify({"success": False, "error": "No compiled binary found. Verify the sketch first."}), 404
    try:
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        shutil.copyfile(src, dest)
        return jsonify({"success": True, "path": dest, "size": os.path.getsize(dest)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/bin/inspect', methods=['POST'])
def bin_inspect_route():
    """Checks a .bin chosen from anywhere on disk before it is staged for deployment."""
    data = request.json or {}
    path = os.path.expanduser(str(data.get('path') or '').strip())
    if not path or not path.lower().endswith(".bin") or not os.path.isfile(path):
        return jsonify({"valid": False, "error": "Choose an existing .bin file."}), 400
    try:
        with open(path, "rb") as f:
            blob = f.read()
        err = validate_firmware_image(blob)
        return jsonify({"valid": not err, "error": err, "name": os.path.basename(path), "size": len(blob), "path": path})
    except Exception as e:
        return jsonify({"valid": False, "error": str(e)}), 500


@bp.route('/flash/stream', methods=['POST'])
def flash_stream_route():
    data = request.json or {}
    port = data.get('port')
    baud = str(data.get('baud', '115200'))
    fleet_id = (data.get('fleet_id') or 'DefaultFleet').strip() or 'DefaultFleet'
    device_id = (data.get('device_id') or 'node_1').strip() or 'node_1'
    fqbn = apply_ota_partition(data.get('fqbn', DEFAULT_FQBN))

    # Automatically generate cryptographically random device_token (dt_ + 16 hex chars)
    device_token = data.get('device_token') or data.get('auth_token')
    if not device_token:
        device_token = f"dt_{secrets.token_hex(8)}"

    try:
        raw_ib = data.get('initial_build', 100)
        initial_build = max(100, int(raw_ib)) if raw_ib not in (None, '') and not isinstance(raw_ib, bool) else 100
    except (TypeError, ValueError):
        initial_build = 100

    def generate():
        close_serial_connection()
        time.sleep(0.5)

        cli_path = SETUP_STATE.get("cli_path") or find_arduino_cli()
        if not cli_path:
            yield "[Hardware] [ERROR] Arduino CLI not found.\n"
            return
        repair_arduino_cli_board_urls(cli_path)
        if not port:
            yield "[Hardware] [ERROR] No COM port selected!\n"
            return

        opts = get_wrapper_options({"net_mode": "sta"})
        prov_rc = dict(opts.get("runtime_config") or {})
        prov_rc["connectivity_mode"] = "online"
        full_code = generate_wrapped_code(
            data.get('ssid', ''), data.get('pass', ''), data.get('api_url'), "", PROV_USER_CODE,
            build_num=initial_build, device_token=device_token, opts=opts,
            provision=True, device_id=device_id, fleet_id=fleet_id, fqbn=fqbn,
            runtime_config=prov_rc)

        yield f"[System] Generated device token: {device_token}\n"
        yield f"[System] Stamping initial firmware build: #{initial_build}\n"

        if not BUILD_LOCK.acquire(blocking=False):
            yield "[Build] Another build is running - waiting for it to finish...\n"
            BUILD_LOCK.acquire()
        try:
            try:
                write_sketch_if_changed(full_code)
            except Exception as e:
                yield f"[Hardware] [ERROR] Failed to write provisioning sketch: {e}\n"
                return

            board_build_dir = get_board_build_dir(fqbn)
            yield f"[Build] Compiling Pull-OTA bootloader sketch for {fqbn} (board build cache)...\n"
            compile_cmd = [cli_path, "compile", "--no-color", "--fqbn", fqbn, "--build-path", board_build_dir, "-j", "0", SKETCH_FILE]
            proc_comp = subprocess.Popen(compile_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         encoding='utf-8', errors='replace', bufsize=1, **subprocess_kwargs())
            for line in proc_comp.stdout:
                clean = _clean_cli_line(line)
                if clean:
                    yield f"[CLI] {clean}\n"
            proc_comp.wait()
            if proc_comp.returncode != 0:
                yield f"[Build] [ERROR] Compilation failed with code {proc_comp.returncode}.\n"
                return

            yield f"[Upload] Starting USB upload to {port} @ {baud} baud...\n"
            upload_cmd = [cli_path, "upload", "--no-color", "-p", port, "--fqbn", fqbn, "--input-dir", board_build_dir,
                          "--upload-property", f"upload.speed={baud}", SKETCH_FILE]
            proc_up = subprocess.Popen(upload_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                       encoding='utf-8', errors='replace', bufsize=1, **subprocess_kwargs())
            for line in proc_up.stdout:
                clean = _clean_cli_line(line)
                if clean:
                    yield f"[CLI] {clean}\n"
            proc_up.wait()
            if proc_up.returncode != 0:
                yield f"[Upload] [ERROR] Upload failed with code {proc_up.returncode}.\n"
                return
        finally:
            BUILD_LOCK.release()

        # Register node and issue initial build integer 100
        db.register_or_update_device(device_id, fleet_id, device_token=device_token, current_build=initial_build)
        db.clear_node_override(device_id)

        yield f"[System] [SUCCESS] 🎉 ESP32 node '{device_id}' provisioned for fleet '{fleet_id}'!\n"
        yield f"[System] Token: {device_token} | Initial Build: #{initial_build}\n"
        yield f"[System] The node checks {data.get('api_url')} for OTA updates every {prefs.get('poll_seconds')}s - no restart needed after a deploy.\n"

    return Response(generate(), mimetype='text/plain')
