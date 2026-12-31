"""Arduino CLI discovery/bootstrap, background warm-up, compilation cache, binary validation, and libraries."""
import http.client
import json
import os
import platform
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

from backend.config import (
    APP_DIR,
    CREATE_NO_WINDOW,
    DATA_DIR,
    DEFAULT_FQBN,
    OUTPUT_DIR,
    SKETCH_DIR,
    SKETCH_FILE,
    VERIFIED_DIR,
)

_ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub('', text or '')
from backend.ota_templates import WARMUP_FALLBACK_CODE, WARMUP_USER_CODE
from backend.platform_utils import find_arduino_cli as _platform_find_arduino_cli, get_os_arch_label, subprocess_kwargs
from backend import state as _state
from backend.state import BUILD_LOCK, LAST_BUILD, LAST_BUILD_FILE, SETUP_LOCK, SETUP_STATE, WARMUP_STATE
from backend.storage import prefs
from backend.wrapper import apply_ota_partition, generate_wrapped_code, get_board_build_dir

ESP32_INDEX_URL = "https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json"
ESP8266_INDEX_URL = "https://arduino.esp8266.com/stable/package_esp8266com_index.json"
BOARD_MANAGER_URLS = (ESP32_INDEX_URL, ESP8266_INDEX_URL)
_BOARD_URLS_CHECKED = False


def repair_arduino_cli_board_urls(cli_executable=None, config_path=None, run_update_index=True, force=False):
    """Repairs legacy comma-joined board_manager.additional_urls in arduino-cli.yaml (idempotent)."""
    global _BOARD_URLS_CHECKED
    if not force and config_path is None and _BOARD_URLS_CHECKED:
        return False

    yaml_path = config_path or os.path.expanduser("~/.arduino15/arduino-cli.yaml")
    if not os.path.isfile(yaml_path):
        if config_path is None:
            _BOARD_URLS_CHECKED = True
        return False
    try:
        with open(yaml_path, "r", encoding="utf-8") as f:
            content = f.read()
    except OSError:
        return False

    if not re.search(r"https?://[^\s'\",]+,https?://", content):
        if config_path is None:
            _BOARD_URLS_CHECKED = True
        return False

    cli = cli_executable or find_arduino_cli()
    if not cli:
        return False
    try:
        res = subprocess.run(
            [cli, "config", "set", "board_manager.additional_urls", *BOARD_MANAGER_URLS],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            **subprocess_kwargs(),
        )
        if res.returncode != 0:
            return False
        if run_update_index:
            subprocess.run(
                [cli, "core", "update-index"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                **subprocess_kwargs(),
            )
        if config_path is None:
            _BOARD_URLS_CHECKED = True
        return True
    except Exception:
        return False

def find_arduino_cli():
    env_cli = (os.environ.get("AIRLIFT_ARDUINO_CLI") or "").strip()
    if env_cli and os.path.isfile(env_cli) and os.access(env_cli, os.X_OK):
        return env_cli

    exe_name = "arduino-cli.exe" if os.name == "nt" else "arduino-cli"
    candidates = [os.path.join(DATA_DIR, "bin", exe_name)]
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(os.path.join(local_app, "AirLiftStudio", "bin", exe_name))
    else:
        candidates.append(os.path.expanduser("~/.local/share/AirLiftStudio/bin/arduino-cli"))

    for cand in candidates:
        if cand and os.path.isfile(cand) and (os.name == "nt" or os.access(cand, os.X_OK)):
            return cand

    which_cli = shutil.which("arduino-cli")
    if which_cli and os.path.isfile(which_cli):
        return which_cli

    return _platform_find_arduino_cli(extra_dirs=[APP_DIR, os.path.join(DATA_DIR, "bin")])


def create_windows_shortcuts():
    if os.name != 'nt' or not getattr(sys, 'frozen', False):
        return
    exe_path = sys.executable
    vbs_script = f"""
    Set oWS = WScript.CreateObject("WScript.Shell")
    sDesktop = oWS.SpecialFolders("Desktop")
    sPrograms = oWS.SpecialFolders("Programs")
    
    Set oLink = oWS.CreateShortcut(sDesktop & "\\AirLift Studio.lnk")
    oLink.TargetPath = "{exe_path}"
    oLink.WorkingDirectory = "{os.path.dirname(exe_path)}"
    oLink.Description = "AirLift Studio OTA Compiler"
    oLink.Save
    
    Set oLink2 = oWS.CreateShortcut(sPrograms & "\\AirLift Studio.lnk")
    oLink2.TargetPath = "{exe_path}"
    oLink2.WorkingDirectory = "{os.path.dirname(exe_path)}"
    oLink2.Description = "AirLift Studio OTA Compiler"
    oLink2.Save
    """
    vbs_path = os.path.join(os.environ.get('TEMP', os.getcwd()), 'create_airlift_shortcut.vbs')
    try:
        with open(vbs_path, 'w', encoding='utf-8') as f:
            f.write(vbs_script)
        subprocess.run(['cscript.exe', '//Nologo', vbs_path], **subprocess_kwargs())
        os.remove(vbs_path)
    except:
        pass

class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that resolves strictly over IPv4 while keeping full TLS verification and SNI."""

    def connect(self):
        addrs = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
        last_err = None
        for af, socktype, proto, _canonname, sa in addrs:
            sock = None
            try:
                sock = socket.socket(af, socktype, proto)
                sock.settimeout(self.timeout)
                if self.source_address:
                    sock.bind(self.source_address)
                sock.connect(sa)
                self.sock = sock
                break
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        else:
            raise last_err or OSError(f"No IPv4 address resolved for {self.host}")
        server_hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(self.sock, server_hostname=server_hostname)


class _IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, context):
        super().__init__(context=context)

    def https_open(self, req):
        return self.do_open(_IPv4HTTPSConnection, req, context=self._context)


def _is_tls_or_timeout_error(err: BaseException) -> bool:
    txt = str(err or "").lower()
    return (
        isinstance(err, (TimeoutError, socket.timeout, ssl.SSLError))
        or "handshake" in txt
        or "timed out" in txt
        or "timeout" in txt
    )


def _download_via_curl_ipv4(url: str, part_path: str) -> None:
    """Verified-TLS IPv4 fallback download via system curl (never uses -k / --insecure)."""
    curl_bin = shutil.which("curl")
    if not curl_bin:
        raise RuntimeError("curl is not available for IPv4 fallback.")
    cmd = [
        curl_bin,
        "-4",
        "-fsSL",
        "--connect-timeout", "20",
        "--max-time", "180",
        "--retry", "2",
        "--retry-delay", "2",
        "-A", "AirLift-Studio/4",
        "-o", part_path,
        url,
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **subprocess_kwargs(),
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"curl fallback failed (exit {res.returncode}): {detail or 'network error'}")


def _remove_part_file(part_path: str) -> None:
    try:
        if os.path.exists(part_path):
            os.remove(part_path)
    except OSError:
        pass


def download_file_with_progress(
    url,
    dest,
    max_attempts: int = 3,
    timeout: int = 45,
    backoffs=(2, 4),
    opener_factory=None,
    use_curl_fallback: bool = True,
):
    """Downloads url to dest with strict TLS verification, .part staging, retry backoff, and IPv4 fallback."""
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={"User-Agent": "AirLift-Studio/4"})
    part_path = f"{dest}.part"
    last_err = None

    for attempt in range(1, max_attempts + 1):
        _remove_part_file(part_path)
        force_ipv4 = attempt >= 2
        try:
            if opener_factory is not None:
                resp_ctx = opener_factory(req, context=ctx, timeout=timeout, force_ipv4=force_ipv4)
            elif force_ipv4:
                opener = urllib.request.build_opener(_IPv4HTTPSHandler(ctx))
                resp_ctx = opener.open(req, timeout=timeout)
            else:
                resp_ctx = urllib.request.urlopen(req, context=ctx, timeout=timeout)

            with resp_ctx as response, open(part_path, "wb") as out_file:
                total_size = int(response.headers.get("Content-Length", 0) or 0)
                downloaded = 0
                block_size = 8192
                while True:
                    buffer = response.read(block_size)
                    if not buffer:
                        break
                    out_file.write(buffer)
                    downloaded += len(buffer)
                    if total_size > 0:
                        SETUP_STATE["progress"] = min(100, int((downloaded * 100) / total_size))
            os.replace(part_path, dest)
            return
        except (urllib.error.URLError, TimeoutError, socket.timeout, ssl.SSLError, http.client.IncompleteRead, OSError) as exc:
            last_err = exc
            _remove_part_file(part_path)
            if attempt < max_attempts:
                delay = backoffs[attempt - 1] if (attempt - 1) < len(backoffs) else backoffs[-1]
                if _is_tls_or_timeout_error(exc):
                    SETUP_STATE["log"] += (
                        f"TLS handshake/connection timed out — retrying over IPv4 "
                        f"(attempt {attempt + 1}/{max_attempts})...\n"
                    )
                else:
                    SETUP_STATE["log"] += (
                        f"Download failed ({exc}) — retrying over IPv4 "
                        f"(attempt {attempt + 1}/{max_attempts})...\n"
                    )
                if delay > 0:
                    time.sleep(delay)

    if use_curl_fallback and shutil.which("curl"):
        _remove_part_file(part_path)
        SETUP_STATE["log"] += "Retrying download via curl over IPv4 (verified TLS)...\n"
        try:
            _download_via_curl_ipv4(url, part_path)
            os.replace(part_path, dest)
            SETUP_STATE["progress"] = 100
            return
        except Exception as curl_exc:
            _remove_part_file(part_path)
            last_err = curl_exc

    _remove_part_file(part_path)
    raise last_err or RuntimeError(f"Failed to download {url}")


def start_setup_thread(reset: bool = False) -> bool:
    """Starts setup_environment_thread cleanly without allowing duplicate concurrent runs."""
    with SETUP_LOCK:
        if _state.SETUP_RUNNING:
            return False
        _state.SETUP_RUNNING = True
        if reset:
            SETUP_STATE.update({
                "done": False,
                "error": False,
                "progress": 5,
                "stage": "Retrying setup...",
                "status": "Retrying setup...",
                "log": "Retrying toolchain setup...\n",
            })
        threading.Thread(target=setup_environment_thread, daemon=True).start()
        return True


def setup_environment_thread():
    with SETUP_LOCK:
        _state.SETUP_RUNNING = True
    try:
        SETUP_STATE["stage"] = "Checking for Arduino CLI..."
        cli_executable = find_arduino_cli()
        
        LOCAL_APP_DIR = os.path.join(DATA_DIR, "bin")
        os.makedirs(LOCAL_APP_DIR, exist_ok=True)
        
        system_os = platform.system()
        cli_ext = ".exe" if system_os == "Windows" else ""
        LOCAL_CLI_PATH = os.path.join(LOCAL_APP_DIR, f'arduino-cli{cli_ext}')
        
        if cli_executable:
            SETUP_STATE["log"] += f"Found Arduino CLI at: {cli_executable}\n"
        else:
            SETUP_STATE["stage"] = "Downloading Arduino CLI..."
            _, arch_lbl = get_os_arch_label()
            if system_os == "Windows":
                SETUP_STATE["log"] += "Downloading official Windows 64-bit release...\n"
                archive_url = "https://downloads.arduino.cc/arduino-cli/arduino-cli_latest_Windows_64bit.zip"
                archive_path = os.path.join(LOCAL_APP_DIR, "cli.zip")
            elif system_os == "Linux":
                SETUP_STATE["log"] += f"Downloading official Linux ({arch_lbl}) release...\n"
                linux_arch = "ARM64" if arch_lbl == "arm64" else "64bit"
                archive_url = f"https://downloads.arduino.cc/arduino-cli/arduino-cli_latest_Linux_{linux_arch}.tar.gz"
                archive_path = os.path.join(LOCAL_APP_DIR, "cli.tar.gz")
            elif system_os == "Darwin":
                SETUP_STATE["log"] += f"Downloading official macOS ({arch_lbl}) release...\n"
                mac_arch = "ARM64" if arch_lbl == "arm64" else "64bit"
                archive_url = f"https://downloads.arduino.cc/arduino-cli/arduino-cli_latest_macOS_{mac_arch}.tar.gz"
                archive_path = os.path.join(LOCAL_APP_DIR, "cli.tar.gz")
            
            download_file_with_progress(archive_url, archive_path)
            
            SETUP_STATE["stage"] = "Extracting files..."
            SETUP_STATE["progress"] = 0
            
            if archive_path.endswith('.zip'):
                with zipfile.ZipFile(archive_path, 'r') as zip_ref:
                    zip_ref.extractall(LOCAL_APP_DIR)
            else:
                import tarfile
                with tarfile.open(archive_path, 'r:gz') as tar_ref:
                    tar_ref.extractall(LOCAL_APP_DIR)
                    
            os.remove(archive_path)
            cli_executable = LOCAL_CLI_PATH
            
            # Grant execution permissions on Linux/macOS
            if system_os in ["Linux", "Darwin"]:
                st = os.stat(cli_executable)
                os.chmod(cli_executable, st.st_mode | stat.S_IEXEC)
                
            SETUP_STATE["log"] += "Extraction complete.\n"
            
        SETUP_STATE["cli_path"] = cli_executable
        # Check CLI version
        try:
            ver_res = subprocess.run([cli_executable, "version"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
            if ver_res.returncode == 0:
                SETUP_STATE["cli_version"] = ver_res.stdout.strip()
        except:
            pass

        # Fast-track check
        check_core = subprocess.run([cli_executable, "core", "list"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
        check_lib = subprocess.run([cli_executable, "lib", "list"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())

        has_esp32 = "esp32:esp32" in check_core.stdout
        has_json = "ArduinoJson" in check_lib.stdout
        
        if has_esp32 and has_json:
            SETUP_STATE["stage"] = "Toolchain Ready!"
            SETUP_STATE["progress"] = 100
            SETUP_STATE["log"] += "ESP32 Core & ArduinoJson verified. Launching AirLift Studio...\n"
            create_windows_shortcuts()
            time.sleep(0.5)
            SETUP_STATE["done"] = True
            start_warmup()
            return

        # Configure ESP32 & ESP8266 Board Managers (separate args — never comma-joined)
        SETUP_STATE["stage"] = "Configuring Board Managers..."
        subprocess.run([cli_executable, "config", "init"], capture_output=True, **subprocess_kwargs())
        subprocess.run(
            [cli_executable, "config", "set", "board_manager.additional_urls", *BOARD_MANAGER_URLS],
            capture_output=True, **subprocess_kwargs(),
        )
        repair_arduino_cli_board_urls(cli_executable=cli_executable, run_update_index=False, force=True)
        
        SETUP_STATE["stage"] = "Updating Arduino Core Index..."
        idx_res = subprocess.run([cli_executable, "core", "update-index"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
        if idx_res.returncode != 0:
            idx_err = (idx_res.stderr or idx_res.stdout or "").strip()
            SETUP_STATE["log"] += f"Index update warning ({idx_err or 'network error'}) — retrying once...\n"
            time.sleep(2)
            subprocess.run([cli_executable, "core", "update-index"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
        
        if not has_esp32:
            SETUP_STATE["stage"] = "Installing ESP32 Core..."
            SETUP_STATE["log"] += "Downloading Xtensa toolchains and ESP32 board files...\n"
            process = subprocess.Popen([cli_executable, "core", "install", "--no-color", "esp32:esp32"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
            for line in process.stdout:
                SETUP_STATE["log"] += _strip_ansi(line)
            process.wait()

        # Check and Install ESP8266 Core
        check_esp82 = subprocess.run([cli_executable, "core", "list"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
        if "esp8266:esp8266" not in check_esp82.stdout:
            SETUP_STATE["stage"] = "Installing ESP8266 Core..."
            SETUP_STATE["log"] += "Downloading ESP8266 toolchains (this takes a moment)...\n"
            process = subprocess.Popen([cli_executable, "core", "install", "--no-color", "esp8266:esp8266"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
            for line in process.stdout:
                SETUP_STATE["log"] += _strip_ansi(line)
            process.wait()
            
        if not has_json:
            SETUP_STATE["stage"] = "Installing ArduinoJson..."
            SETUP_STATE["log"] += "Fetching ArduinoJson library...\n"
            process = subprocess.Popen([cli_executable, "lib", "install", "--no-color", "ArduinoJson"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
            for line in process.stdout:
                SETUP_STATE["log"] += _strip_ansi(line)
            process.wait()
            
        SETUP_STATE["stage"] = "Creating App Shortcuts..."
        create_windows_shortcuts()
        
        SETUP_STATE["stage"] = "Setup Complete!"
        SETUP_STATE["progress"] = 100
        SETUP_STATE["log"] += "\nAll dependencies verified! Launching AirLift Studio...\n"
        time.sleep(1.0)
        SETUP_STATE["done"] = True
        start_warmup()
        
    except Exception as e:
        SETUP_STATE["error"] = True
        SETUP_STATE["log"] += f"\nERROR: {str(e)}\n"
    finally:
        with SETUP_LOCK:
            _state.SETUP_RUNNING = False


def write_sketch_if_changed(code, extra_files=None):
    """Writes AirLiftSketch.ino and any companion .h/.cpp/.c files into SKETCH_DIR."""
    os.makedirs(SKETCH_DIR, exist_ok=True)
    extra_files = extra_files if isinstance(extra_files, dict) else {}

    valid_aux_names = set()
    for fname, content in extra_files.items():
        clean_name = os.path.basename(str(fname or "").strip())
        if not clean_name or clean_name in ("Sketch.ino", "AirLiftSketch.ino", "WiFeYSketch.ino"):
            continue
        if clean_name.lower().endswith((".h", ".hpp", ".cpp", ".c", ".ino")):
            valid_aux_names.add(clean_name)
            aux_path = os.path.join(SKETCH_DIR, clean_name)
            try:
                old_c = open(aux_path, "r", encoding="utf-8").read() if os.path.exists(aux_path) else None
                if old_c != str(content):
                    with open(aux_path, "w", encoding="utf-8", newline="\n") as af:
                        af.write(str(content))
            except Exception as e:
                print(f"[Sketch Aux Write] {clean_name}: {e}")

    for existing in os.listdir(SKETCH_DIR):
        if existing in ("AirLiftSketch.ino", "WiFeYSketch.ino"):
            continue
        if existing.lower().endswith((".h", ".hpp", ".cpp", ".c", ".ino")) and existing not in valid_aux_names:
            try:
                os.remove(os.path.join(SKETCH_DIR, existing))
            except OSError:
                pass

    try:
        with open(SKETCH_FILE, "r", encoding="utf-8") as f:
            if f.read() == code:
                return False
    except FileNotFoundError:
        pass
    with open(SKETCH_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write(code)
    return True

def warmup_toolchain():
    """Compiles the wrapper (and the popular AP/web libraries) once in the background, so the core and every
    wrapper library are already built in the shared build path when the first real Verify/Deploy runs."""
    cli = SETUP_STATE.get("cli_path") or find_arduino_cli()
    if not cli:
        WARMUP_STATE.update(state="error", message="Arduino CLI not found", finished=time.time())
        return
    WARMUP_STATE.update(state="running", message="Preloading ESP32 core & wrapper libraries...", started=time.time())
    with BUILD_LOCK:
        ok = False
        for user_code in (WARMUP_USER_CODE, WARMUP_FALLBACK_CODE):
            try:
                code = generate_wrapped_code("", "", "http://127.0.0.1:5050", "", user_code, build_num=0)
                write_sketch_if_changed(code)
                fqbn_warm = apply_ota_partition(DEFAULT_FQBN)
                res = subprocess.run(
                    [cli, "compile", "--fqbn", fqbn_warm, "--build-path", get_board_build_dir(fqbn_warm), "-j", "0", SKETCH_FILE],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
                if res.returncode == 0:
                    ok = True
                    break
            except Exception as e:
                print(f"[Warm-up] {e}")
    if ok:
        WARMUP_STATE.update(state="done", message="Compiler warm - libraries preloaded", finished=time.time())
    else:
        WARMUP_STATE.update(state="error", message="Warm-up failed (builds still work, first one is just slower)", finished=time.time())

def start_warmup():
    if WARMUP_STATE["state"] == "running":
        return
    threading.Thread(target=warmup_toolchain, daemon=True).start()

def prune_verified(keep=8):
    try:
        files = sorted((os.path.join(VERIFIED_DIR, f) for f in os.listdir(VERIFIED_DIR) if f.endswith(".bin")),
                       key=os.path.getmtime, reverse=True)
        for old in files[keep:]:
            if old != LAST_BUILD.get("path"):
                try:
                    os.remove(old)
                except OSError:
                    pass
    except Exception:
        pass

def register_verified(build_hash, src_bin):
    dst = os.path.join(VERIFIED_DIR, build_hash + ".bin")
    
    # Re-create the folder in case arduino-cli wiped it during compilation
    os.makedirs(VERIFIED_DIR, exist_ok=True)
    
    if os.path.abspath(src_bin) != os.path.abspath(dst):
        shutil.copyfile(src_bin, dst)
    LAST_BUILD.update(hash=build_hash, path=dst, size=os.path.getsize(dst), time=time.time())
    try:
        with open(LAST_BUILD_FILE, "w", encoding="utf-8") as f:
            json.dump(LAST_BUILD, f)
    except Exception:
        pass
    prune_verified()
    return dst

def autosave_bin_copy(src):
    """Copies a freshly verified binary into the user's chosen .bin folder (Settings > bin folder)."""
    folder = prefs.get("bin_dir")
    if not folder:
        return None
    try:
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, time.strftime("AirLift_%Y%m%d-%H%M%S") + ".bin")
        shutil.copyfile(src, dest)
        return dest
    except Exception as e:
        print(f"[Bin Folder] Could not save copy: {e}")
        return None

def get_current_binary():
    """(bytes, source_path) of the newest verified/compiled firmware, or (None, '')."""
    src = LAST_BUILD.get("path")
    if not (src and os.path.exists(src)):
        src = os.path.join(OUTPUT_DIR, "AirLiftSketch.ino.bin")
        if not os.path.exists(src):
            src = os.path.join(OUTPUT_DIR, "WiFeYSketch.ino.bin")
        if not os.path.exists(src):
            return None, ""
    with open(src, "rb") as f:
        return f.read(), src

def validate_firmware_image(data):
    """OTA needs an ESP32/ESP8266 app image (starts with 0xE9 magic or 0x1F 0x8B GZIP magic)."""
    if not data or len(data) < 4096:
        return "That file is too small to be a valid ESP32/ESP8266 firmware image."
    is_esp_bin = (data[0] == 0xE9)
    is_gzip_bin = (len(data) > 2 and data[0] == 0x1F and data[1] == 0x8B)
    if not (is_esp_bin or is_gzip_bin):
        return ("This does not look like an OTA app image (ESP app images start with byte 0xE9 or GZIP 0x1F8B). "
                "Use the app-only .bin (e.g. Sketch.ino.bin), not a .merged.bin / full flash image.")
    return ""


def get_user_libraries():
    """Gets user-installed libraries using arduino-cli to guarantee accurate paths."""
    libraries = {}
    cli_path = SETUP_STATE.get("cli_path") or find_arduino_cli()
    if cli_path:
        try:
            # Ask arduino-cli for the definitive list of installed user libraries
            res = subprocess.run([cli_path, "lib", "list", "--format", "json"], capture_output=True, text=True, encoding='utf-8', errors='replace', **subprocess_kwargs())
            if res.returncode == 0:
                data = json.loads(res.stdout or "{}")
                for lib in data.get("installed_libraries", []):
                    lib_info = lib.get("library", {})
                    name = lib_info.get("name")
                    install_dir = lib_info.get("install_dir")
                    version = lib_info.get("version", "Custom")
                    if name and install_dir:
                        libraries[name] = {
                            "name": name, 
                            "version": version, 
                            "path": install_dir, 
                            "deletable": True
                        }
        except Exception:
            pass

    # Manual Fallback if CLI fails or returns nothing (handles OneDrive and standard setups)
    if not libraries:
        user_home = os.path.expanduser("~")
        possible_paths = [
            os.path.join(user_home, "Documents", "Arduino", "libraries"),
            os.path.join(user_home, "OneDrive", "Documents", "Arduino", "libraries"),
            os.path.join(user_home, "Arduino", "libraries")
        ]
        for user_lib_dir in possible_paths:
            if os.path.exists(user_lib_dir):
                for folder in os.listdir(user_lib_dir):
                    full_path = os.path.join(user_lib_dir, folder)
                    if os.path.isdir(full_path) and not folder.startswith('.'):
                        libraries[folder] = {"name": folder, "version": "Custom", "path": full_path, "deletable": True}
                break # Stop after finding the first valid libraries folder

    return libraries

def get_core_libraries():
    """Gets ESP32 core default libraries which are bundled with the hardware package."""
    libraries = {}
    core_lib_dir = ""
    
    if os.name == 'nt': 
        local_app = os.environ.get("LOCALAPPDATA", "")
        esp32_root = os.path.join(local_app, "Arduino15", "packages", "esp32", "hardware", "esp32")
    else: 
        user_home = os.path.expanduser("~")
        esp32_root = os.path.join(user_home, ".arduino15", "packages", "esp32", "hardware", "esp32")

    if os.path.exists(esp32_root):
        try:
            versions = [v for v in os.listdir(esp32_root) if os.path.isdir(os.path.join(esp32_root, v))]
            if versions:
                versions.sort(reverse=True)
                core_lib_dir = os.path.join(esp32_root, versions[0], "libraries")
        except Exception:
            pass

    if core_lib_dir and os.path.exists(core_lib_dir):
        for folder in os.listdir(core_lib_dir):
            full_path = os.path.join(core_lib_dir, folder)
            if os.path.isdir(full_path) and not folder.startswith('.'):
                libraries[folder] = {"name": folder, "version": "ESP32 Core Default", "path": full_path, "deletable": False}
                
    return libraries
