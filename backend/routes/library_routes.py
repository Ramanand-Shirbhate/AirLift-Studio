"""Arduino library listing, search, install, uninstall, ZIP upload, and multi-file example routes."""
import json
import os
import shutil
import subprocess
import tempfile
from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename

from backend.config import CREATE_NO_WINDOW
from backend.platform_utils import subprocess_kwargs
from backend.security import safe_zip_inspect
from backend.state import SETUP_STATE, emit_ui_log
from backend.toolchain import find_arduino_cli, get_core_libraries, get_user_libraries

bp = Blueprint("library_routes", __name__)

@bp.route('/api/lib/list', methods=['GET'])
def list_libraries():
    try:
        all_libs = {}
        # Core libraries first
        all_libs.update(get_core_libraries())
        # User libraries override core if there is a naming collision
        all_libs.update(get_user_libraries())
        
        return jsonify({"libraries": list(all_libs.values())})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@bp.route('/api/lib/uninstall', methods=['POST'])
def uninstall_library():
    data = request.json or {}
    lib_name = data.get('name')
    if not lib_name:
        return jsonify({"success": False, "error": "Library name is required"}), 400
    try:
        user_libs = get_user_libraries()
        # Security Check: Only allow deletion if it exists in the USER libraries dictionary
        if lib_name not in user_libs:
            return jsonify({"success": False, "error": "Library not found or is a protected system library"}), 404
        
        target_path = user_libs[lib_name]["path"]
        
        if os.path.exists(target_path) and os.path.isdir(target_path):
            import shutil
            shutil.rmtree(target_path) 
            return jsonify({"success": True})
        return jsonify({"success": False, "error": "Folder not found"}), 404
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/lib/upload', methods=['POST'])
def upload_library():
    if 'zip_file' not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    file = request.files['zip_file']
    if not file.filename or not file.filename.lower().endswith('.zip'):
        return jsonify({"error": "Only .zip files are supported"}), 400
    cli_path = SETUP_STATE.get("cli_path") or find_arduino_cli()
    if not cli_path:
        return jsonify({"error": "Arduino CLI not found"}), 500

    tmp_dir = tempfile.mkdtemp()
    safe_zip_name = secure_filename(file.filename) or "library.zip"
    zip_path = os.path.join(tmp_dir, safe_zip_name)
    unsafe_enabled = False
    try:
        file.save(zip_path)
        ok_zip, zip_err = safe_zip_inspect(zip_path)
        if not ok_zip:
            return jsonify({"success": False, "error": zip_err}), 400

        kw = subprocess_kwargs()
        subprocess.run([cli_path, "config", "set", "library.enable_unsafe_install", "true"], capture_output=True, **kw)
        unsafe_enabled = True
        res = subprocess.run([cli_path, "lib", "install", "--zip-path", zip_path], capture_output=True, text=True, encoding='utf-8', errors='replace', **kw)
        err_msg = (res.stderr or "").strip() or (res.stdout or "").strip()
        if res.returncode == 0:
            return jsonify({"success": True})
        return jsonify({"success": False, "error": err_msg or "Failed to install ZIP"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if unsafe_enabled:
            try:
                subprocess.run([cli_path, "config", "set", "library.enable_unsafe_install", "false"], capture_output=True, **subprocess_kwargs())
            except Exception:
                pass
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass
        if os.path.exists(tmp_dir):
            try:
                os.rmdir(tmp_dir)
            except OSError:
                pass

@bp.route('/api/lib/examples', methods=['GET'])
def get_library_examples():
    examples = []
    try:
        all_libs = {}
        all_libs.update(get_core_libraries())
        all_libs.update(get_user_libraries())
        
        for lib_name, lib_info in all_libs.items():
            base_dir = lib_info.get("path")
            if not base_dir or not os.path.exists(base_dir): continue
            
            examples_dir = os.path.join(base_dir, "examples")
            if os.path.isdir(examples_dir):
                for root, _, files in os.walk(examples_dir):
                    for file in files:
                        if file.endswith('.ino') or file.endswith('.pde'):
                            full_path = os.path.join(root, file)
                            rel_path = os.path.relpath(full_path, examples_dir)
                            example_name = os.path.splitext(rel_path)[0].replace(os.sep, ' > ')
                            examples.append({"library": lib_name, "name": example_name, "path": full_path})
                            
        return jsonify({"examples": examples})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@bp.route('/api/lib/search', methods=['GET'])
def search_online_libraries():
    query = (request.args.get('q') or '').strip()
    if not query or len(query) < 2:
        return jsonify({"libraries": []})
    cli_path = SETUP_STATE.get("cli_path") or find_arduino_cli()
    if not cli_path:
        return jsonify({"error": "Arduino CLI not found"}), 500
    try:
        res = subprocess.run(
            [cli_path, "lib", "search", query, "--format", "json"],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=25, **subprocess_kwargs()
        )
        data = json.loads(res.stdout or "{}")
        results = []
        installed_map = get_user_libraries()
        for item in (data.get("libraries") or [])[:40]:
            name = item.get("name", "")
            latest = item.get("latest", {}) or {}
            versions = item.get("available_versions") or []
            if not versions and latest.get("version"):
                versions = [latest.get("version")]
            versions = list(reversed(versions[-12:]))
            results.append({
                "name": name,
                "author": latest.get("author", "Community"),
                "version": latest.get("version", ""),
                "versions": versions,
                "sentence": latest.get("sentence", "") or latest.get("paragraph", ""),
                "website": latest.get("website", ""),
                "category": latest.get("category", "General"),
                "installed": name in installed_map,
                "installed_version": installed_map.get(name, {}).get("version", "")
            })
        return jsonify({"libraries": results})
    except Exception as e:
        return jsonify({"error": f"Library search failed: {str(e)}"}), 500

@bp.route('/api/lib/install', methods=['POST'])
def install_online_library():
    data = request.json or {}
    name = (data.get('name') or '').strip()
    version = (data.get('version') or '').strip()
    if not name:
        return jsonify({"success": False, "error": "Library name is required"}), 400
    cli_path = SETUP_STATE.get("cli_path") or find_arduino_cli()
    if not cli_path:
        return jsonify({"success": False, "error": "Arduino CLI not found"}), 500
    target_spec = f"{name}@{version}" if version else name
    try:
        emit_ui_log(f"[Library] Downloading & installing '{target_spec}' from Arduino Library Registry...")
        res = subprocess.run(
            [cli_path, "lib", "install", target_spec],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=120, **subprocess_kwargs()
        )
        if res.returncode == 0:
            emit_ui_log(f"🎉 [Library] Installed '{target_spec}' successfully!")
            return jsonify({"success": True, "installed": target_spec})
        err_msg = (res.stderr or "").strip() or (res.stdout or "").strip() or "Installation failed"
        return jsonify({"success": False, "error": err_msg}), 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/lib/example/content', methods=['POST'])
def get_example_content():
    path = (request.json or {}).get('path', '')
    if not path or not os.path.exists(path) or not (path.endswith('.ino') or path.endswith('.pde')):
        return jsonify({"error": "Invalid example file path"}), 400
    try:
        example_dir = os.path.dirname(os.path.abspath(path))
        main_filename = os.path.basename(path)
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            main_code = f.read()

        # Keep the example's real main filename and fetch all companion files (.h, .hpp, .cpp, .c, .ino, .pde)
        files = {main_filename: main_code}
        for fname in sorted(os.listdir(example_dir)):
            fpath = os.path.join(example_dir, fname)
            if not os.path.isfile(fpath) or fname == main_filename:
                continue
            if fname.lower().endswith(('.h', '.hpp', '.cpp', '.c', '.ino', '.pde')):
                try:
                    with open(fpath, 'r', encoding='utf-8', errors='replace') as af:
                        files[fname] = af.read()
                except Exception:
                    pass

        return jsonify({
            "code": main_code,
            "main_file": main_filename,
            "files": files
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500
