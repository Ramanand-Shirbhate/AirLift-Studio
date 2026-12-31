#!/usr/bin/env python3
"""Hands-free ESP32 Hardware-in-the-Loop (HIL) OTA test runner for AirLift Studio.

Runs end-to-end verification over a real USB serial port (/dev/ttyUSB* or /dev/ttyACM*):
  Stage 1: USB Provisioning (#100) -> waits for [AirLift] WiFi connected (build #100)
  Stage 2: Online OTA cutover & 3-tier cascade (Node -> Fleet)
  Stage 3: Offline 100% Max RAM heap-starvation self-reboot + automatic recovery

Security & isolation:
  - In default --mode lan, starts an isolated Flask server backed by a temporary AIRLIFT_DATA_DIR.
  - Never modifies ~/.local/share/AirLiftStudio/airlift_db.json or airlift_prefs.json.
  - Redacts Wi-Fi passwords and device tokens from all terminal output and saved logs.
"""
import argparse
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TOKEN_REDACT_RE = re.compile(r"\bdt_[0-9a-fA-F]+\b")
CRASH_PATTERNS = [
    ("Guru Meditation Error", re.compile(r"Guru Meditation Error", re.I)),
    ("Brownout detector triggered", re.compile(r"Brownout detector was triggered", re.I)),
    ("Invalid firmware magic byte", re.compile(r"invalid magic byte", re.I)),
    ("Unbootable OTA partition", re.compile(r"OTA app partition slot .* is not bootable", re.I)),
]
OTA_START_RE = re.compile(r"\[AirLift\]\s+Starting OTA update", re.I)
POWERON_RESET_RE = re.compile(r"rst:0x1\s*\(POWERON_RESET\)", re.I)
BOOT_HEAP_RE = re.compile(r"Boot FreeHeap[:\s=]+(\d+)", re.I)
REM_HEAP_RE = re.compile(r"Remaining FreeHeap[:\s=]+(\d+)", re.I)
WIFI_BUILD_RE = re.compile(r"\[AirLift\]\s+WiFi connected:.*\(build #(\d+)\)", re.I)

STAGE2_NODE_SKETCH = """
unsigned long lastBeat = 0;
void setup() {
  Serial.begin(115200);
  pinMode(2, OUTPUT);
  Serial.println("[HIL-STAGE-2-NODE] Booted");
}
void loop() {
  if (millis() - lastBeat >= 2000) {
    lastBeat = millis();
    digitalWrite(2, !digitalRead(2));
    Serial.println("[HIL-STAGE-2-NODE] Alive");
  }
}
"""

STAGE2_FLEET_SKETCH = """
unsigned long lastBeat = 0;
void setup() {
  Serial.begin(115200);
  pinMode(2, OUTPUT);
  Serial.println("[HIL-STAGE-2-FLEET] Booted");
}
void loop() {
  if (millis() - lastBeat >= 2000) {
    lastBeat = millis();
    digitalWrite(2, !digitalRead(2));
    Serial.println("[HIL-STAGE-2-FLEET] Alive");
  }
}
"""

STAGE2_ALL_SKETCH = """
unsigned long lastBeat = 0;
void setup() {
  Serial.begin(115200);
  pinMode(2, OUTPUT);
  Serial.println("[HIL-STAGE-2-ALL] Booted");
}
void loop() {
  if (millis() - lastBeat >= 2000) {
    lastBeat = millis();
    digitalWrite(2, !digitalRead(2));
    Serial.println("[HIL-STAGE-2-ALL] Alive");
  }
}
"""

STAGE3_TEMPLATE = """
#define HOG_RAM {hog_ram}
static uint8_t* g_hog_blocks[64];
static int g_hog_count = 0;
unsigned long lastBeat = 0;

void setup() {
  Serial.begin(115200);
  Serial.print("Boot FreeHeap: ");
  Serial.println(ESP.getFreeHeap());
#if HOG_RAM
  while (g_hog_count < 64 && ESP.getFreeHeap() > 28000) {
    uint8_t* p = (uint8_t*)malloc(4096);
    if (!p) break;
    memset(p, 0xA5, 4096);
    g_hog_blocks[g_hog_count++] = p;
  }
#endif
  Serial.print("Remaining FreeHeap: ");
  Serial.println(ESP.getFreeHeap());
  Serial.println("[{tag}] Booted");
}
void loop() {
  if (millis() - lastBeat >= 3000) {
    lastBeat = millis();
    Serial.print("[{tag}] Alive FreeHeap=");
    Serial.println(ESP.getFreeHeap());
  }
}
"""


def redact(text, wifi_pass=""):
    if not text:
        return text
    out = TOKEN_REDACT_RE.sub("dt_<REDACTED>", str(text))
    if wifi_pass:
        out = out.replace(wifi_pass, "<REDACTED>")
    return out


def detect_serial_port(explicit_port=None):
    if explicit_port:
        return explicit_port
    candidates = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    return candidates[0] if candidates else None


def detect_lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        s.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def find_free_port(preferred=5059):
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred


def read_live_wifi_readonly(cli_ssid="", cli_pass=""):
    """Reads Wi-Fi SSID/password from CLI args or read-only from ~/.local/share/AirLiftStudio."""
    ssid = (cli_ssid or "").strip()
    pw = cli_pass or ""
    live_dir = os.path.expanduser("~/.local/share/AirLiftStudio")
    prefs_path = os.path.join(live_dir, "airlift_prefs.json")

    if (not ssid) and os.path.isfile(prefs_path):
        try:
            with open(prefs_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            ssid = str(data.get("wifi_ssid") or "").strip()
            if not pw:
                pw = str(data.get("wifi_pass") or "")
        except Exception:
            pass

    if not pw and os.path.isdir(live_dir):
        # Read encrypted secret in a child subprocess so backend.config is NEVER imported
        # in this process before AIRLIFT_DATA_DIR is set to the isolated temp directory.
        try:
            env = dict(os.environ)
            env["AIRLIFT_DATA_DIR"] = live_dir
            code = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "from backend import secrets as s; "
                "sys.stdout.write(s.get_secret('wifi_pass', '') or '')"
            )
            proc = subprocess.run(
                [sys.executable, "-c", code, ROOT],
                capture_output=True, text=True, env=env, timeout=10,
            )
            if proc.returncode == 0 and proc.stdout:
                pw = proc.stdout
        except Exception:
            pass

    return ssid, pw


def find_arduino_cli_local():
    cli = shutil.which("arduino-cli")
    if cli:
        return cli
    cand = os.path.expanduser("~/.local/share/AirLiftStudio/bin/arduino-cli")
    return cand if os.path.isfile(cand) else None


class SerialMonitor:
    """Thread-safe serial monitor with live log capture, brownout & crash detection."""

    def __init__(self, port, baud, log_file, wifi_pass=""):
        self.port = port
        self.baud = int(baud)
        self.log_file = log_file
        self.wifi_pass = wifi_pass
        self._ser = None
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.lines = []
        self.fatal_error = None
        self.saw_ota_start_at = 0.0
        self.boot_free_heap = None
        self.remaining_free_heap = None

    def open(self):
        import serial  # pyserial
        self.close()
        self._stop.clear()
        self._ser = serial.Serial(self.port, self.baud, timeout=0.25)
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def _record_line(self, raw_line):
        clean = redact(raw_line.rstrip("\r\n"), self.wifi_pass)
        if not clean:
            return
        now = time.time()
        with self._lock:
            self.lines.append((now, clean))
            try:
                self.log_file.write(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {clean}\n")
                self.log_file.flush()
            except Exception:
                pass
            if "[AirLift]" in clean:
                print(f"    [serial] {clean}", flush=True)
            if OTA_START_RE.search(clean):
                self.saw_ota_start_at = now
            if POWERON_RESET_RE.search(clean) and self.saw_ota_start_at and (now - self.saw_ota_start_at) < 20.0:
                self.fatal_error = (
                    "Hardware Power Brownout: ESP32 experienced POWERON_RESET right after OTA started. "
                    "Check USB cable quality and 5V rail current capacity."
                )
            for label, pat in CRASH_PATTERNS:
                if pat.search(clean):
                    self.fatal_error = f"Crash / Corruption detected ({label}): {clean}"
            mb = BOOT_HEAP_RE.search(clean)
            if mb:
                self.boot_free_heap = int(mb.group(1))
            mr = REM_HEAP_RE.search(clean)
            if mr:
                self.remaining_free_heap = int(mr.group(1))

    def _reader_loop(self):
        import serial
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self._ser.read(512)
                if not chunk:
                    continue
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._record_line(line.decode("utf-8", errors="replace"))
            except serial.SerialException as exc:
                msg = f"Serial disconnect on {self.port}: {exc}"
                if self.saw_ota_start_at and (time.time() - self.saw_ota_start_at) < 30.0:
                    msg = (
                        f"Hardware Power Brownout: {msg} right after OTA started. "
                        "Check USB cable quality and 5V power supply."
                    )
                with self._lock:
                    self.fatal_error = self.fatal_error or msg
                self._stop.set()
                break
            except Exception:
                time.sleep(0.05)

    def mark(self):
        with self._lock:
            return len(self.lines)

    def wait_for(self, pattern, timeout=90, since_idx=0, desc="pattern"):
        rx = re.compile(pattern) if isinstance(pattern, str) else pattern
        deadline = time.time() + timeout
        idx = since_idx
        while time.time() < deadline:
            with self._lock:
                fatal = self.fatal_error
                snapshot = self.lines[idx:]
                idx = len(self.lines)
            if fatal:
                raise RuntimeError(fatal)
            for _ts, line in snapshot:
                m = rx.search(line)
                if m:
                    return m, line
            time.sleep(0.15)
        raise TimeoutError(f"Timed out after {timeout}s waiting for {desc}")


def _stream_post(url, payload, headers, wifi_pass="", label="task"):
    import requests
    out_lines = []
    with requests.post(url, json=payload, headers=headers, stream=True, timeout=(10, 360)) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"{label} HTTP {resp.status_code}: {redact(resp.text[:240], wifi_pass)}")
        for raw in resp.iter_lines(decode_unicode=True):
            if not raw:
                continue
            safe = redact(raw, wifi_pass)
            out_lines.append(safe)
            print(f"    {safe}")
    joined = "\n".join(out_lines)
    if "[ERROR]" in joined:
        raise RuntimeError(f"{label} reported error (see output above)")
    return joined


def _deploy_compiled(base_url, topic, device_ids, headers, wifi_pass="", mode="lan"):
    import requests
    body = {"topic": topic}
    if device_ids:
        body["device_ids"] = device_ids
    r = requests.post(f"{base_url}/api/deploy_compiled", json=body, headers=headers, timeout=210)
    data = r.json()
    safe_logs = redact(data.get("logs", ""), wifi_pass)
    print(f"    {safe_logs}")
    if data.get("error"):
        raise RuntimeError(f"Deploy failed: {safe_logs}")
    if mode == "cloud" and "Cloud upload was unavailable" in safe_logs:
        raise RuntimeError("Aborting --mode cloud deploy: Cloud upload was unavailable (Worker did not receive the new build).")
    return int(data["target_build"])


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Hands-free real ESP32 Hardware-in-the-Loop (HIL) OTA test runner for AirLift Studio."
    )
    p.add_argument("--port", default=None, help="Serial port (default: auto-detect first /dev/ttyUSB* or /dev/ttyACM*)")
    p.add_argument("--baud", type=int, default=115200, help="Serial baud rate (default: 115200)")
    p.add_argument("--fqbn", default="esp32:esp32:esp32", help="Board FQBN (default: esp32:esp32:esp32)")
    p.add_argument("--device-id", default="esp_1", help="Target device ID (default: esp_1)")
    p.add_argument("--fleet", default=None, help="Custom fleet name (defaults to device's existing fleet in --mode cloud, else HilFleet)")
    p.add_argument("--mode", choices=("lan", "cloud"), default="lan", help="OTA mode: isolated 'lan' (default) or live 'cloud'")
    p.add_argument("--ssid", default="", help="Wi-Fi SSID (defaults to read-only lookup from airlift_prefs.json)")
    p.add_argument("--password", default="", help="Wi-Fi password (defaults to read-only lookup from secret store)")
    p.add_argument("--skip-provision", action="store_true", help="Skip Stage 1 USB provisioning if board is already online")
    p.add_argument(
        "--include-all-nodes",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run Stage 2c All Nodes (DefaultFleet) cascade test (default: True in lan mode, False in cloud mode)",
    )
    p.add_argument("--timeout", type=int, default=None, help="Per-step serial wait timeout in seconds (default: 90 for lan, 300 for cloud)")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.timeout is None:
        args.timeout = 300 if args.mode == "cloud" else 90
    if args.include_all_nodes is None:
        args.include_all_nodes = (args.mode == "lan")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"/tmp/airlift_hil_{ts}.log"

    # Read Wi-Fi credentials read-only BEFORE redirecting AIRLIFT_DATA_DIR
    wifi_ssid, wifi_pass = read_live_wifi_readonly(args.ssid, args.password)

    print("=" * 72)
    print(f"AirLift Studio HIL Runner | mode={args.mode} | device={args.device_id} | fqbn={args.fqbn}")
    print(f"Serial transcript: {log_path}")
    print("=" * 72)

    # --- Preflight ---
    port = detect_serial_port(args.port)
    if not port or not os.path.exists(port):
        print(f"[FAIL] Preflight: serial port not found ({port or 'no /dev/ttyUSB* or /dev/ttyACM* detected'}).")
        return 1
    try:
        import serial  # noqa: F401
    except ImportError:
        print("[FAIL] Preflight: pyserial is not installed in the active Python environment.")
        return 1
    cli_path = find_arduino_cli_local()
    if not cli_path:
        print("[FAIL] Preflight: arduino-cli not found on PATH or ~/.local/share/AirLiftStudio/bin/arduino-cli.")
        return 1
    if not wifi_ssid and not args.skip_provision:
        print("[FAIL] Preflight: Wi-Fi SSID missing. Pass --ssid/--password or configure it in AirLift Studio.")
        return 1

    print(f"[OK] Preflight: port={port} baud={args.baud} cli={cli_path} ssid={wifi_ssid or '<existing>'}")
    os.environ["AIRLIFT_ARDUINO_CLI"] = cli_path

    # --- Configure isolated LAN server or live cloud mode ---
    tmp_dir = None
    if args.mode == "lan":
        tmp_dir = tempfile.mkdtemp(prefix="airlift_hil_data_")
        os.environ["AIRLIFT_DATA_DIR"] = tmp_dir
        lan_ip = detect_lan_ip()
        listen_port = find_free_port(5059)
        api_base_url = f"http://{lan_ip}:{listen_port}"
    else:
        api_base_url = ""
        listen_port = find_free_port(5059)

    # Override sync_mode and active server port in-memory without mutating live prefs
    os.environ["AIRLIFT_FORCE_SYNC_MODE"] = args.mode
    os.environ["AIRLIFT_PORT"] = str(listen_port)

    import app as app_mod
    from backend import cloud as app_cloud, config as app_config, state
    from backend.storage import db, get_sync_mode, prefs
    from flask import request as flask_request
    from werkzeug.serving import make_server

    app_config.APP_PORT = int(listen_port)

    if get_sync_mode() != args.mode:
        print(f"[FAIL] Sync mode override failed: expected '{args.mode}', got '{get_sync_mode()}'")
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return 1

    board_http_hits = {"count": 0}

    @app_mod.app.before_request
    def _hil_track_board_requests():
        if flask_request.path in ("/api/manifest", "/api/device/notify_flash") or flask_request.path.startswith("/api/lan/firmware/"):
            board_http_hits["count"] += 1

    if args.mode == "lan":
        if os.path.realpath(app_config.DATA_DIR) != os.path.realpath(tmp_dir):
            print(f"[FAIL] Isolation check failed: DATA_DIR={app_config.DATA_DIR} != {tmp_dir}")
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return 1
        prefs.update({"sync_mode": "lan", "poll_seconds": 10})
        if not args.fleet:
            args.fleet = "HilFleet"
    else:
        print("[WARN] --mode cloud uses your configured live Cloudflare Worker sync state.")
        # Back up live airlift_db.json before running cloud Stage 1
        live_db_path = os.path.join(app_config.DATA_DIR, "airlift_db.json")
        if os.path.isfile(live_db_path):
            backup_path = f"/tmp/airlift_db_backup_{ts}.json"
            shutil.copy2(live_db_path, backup_path)
            print(f"[OK] Backed up live airlift_db.json -> {backup_path}")
        if not args.fleet:
            existing_dev = db.get_device(args.device_id)
            args.fleet = (existing_dev or {}).get("fleet") or "HilFleet"
            print(f"[OK] Using fleet '{args.fleet}' for device '{args.device_id}'")
        api_base_url = f"http://{detect_lan_ip()}:{listen_port}"

    headers = {"X-AirLift-Token": state.SESSION_TOKEN, "Content-Type": "application/json"}
    local_base = f"http://127.0.0.1:{listen_port}"

    server = make_server("0.0.0.0", listen_port, app_mod.app, threaded=True)
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    print(f"[OK] Background AirLift server running at {api_base_url} (local={local_base})")

    if args.mode == "cloud":
        try:
            app_cloud.activate_cloud_sync_now("hil_startup")
        except Exception as exc:
            print(f"[FAIL] Cloud Sync activation error: {redact(str(exc), wifi_pass)}")
            server.shutdown()
            return 1
        prof = app_cloud.db.get_user_profile()
        id_tok = app_cloud.get_valid_id_token()
        if not app_config.WORKER_BASE_URL:
            print("[FAIL] Cloud preflight failed: WORKER_BASE_URL is not configured.")
            server.shutdown()
            return 1
        if not id_tok:
            print("[FAIL] Cloud preflight failed: no valid cloud OAuth ID token found (sign in via AirLift Studio first).")
            server.shutdown()
            return 1
        if not prof.get("google_sub"):
            print("[FAIL] Cloud preflight failed: missing signed-in cloud user identity (google_sub).")
            server.shutdown()
            return 1
        print("[OK] Cloud Sync active and upload prerequisites verified.")

    results = []
    metrics = {"boot_free_heap": "n/a", "remaining_free_heap": "n/a", "builds": []}
    enable_lan = (args.mode == "lan")
    enable_cloud = (args.mode == "cloud")
    monitor = None
    overall_ok = True

    def record(stage, ok, elapsed, detail):
        nonlocal overall_ok
        results.append((stage, "PASS" if ok else "FAIL", f"{elapsed:.1f}s", detail))
        if not ok:
            overall_ok = False
        print(f"[{'PASS' if ok else 'FAIL'}] {stage} ({elapsed:.1f}s) — {detail}")

    with open(log_path, "w", encoding="utf-8") as log_f:
        monitor = SerialMonitor(port, args.baud, log_f, wifi_pass=wifi_pass)
        try:
            # Ensure target fleet exists
            db.create_fleet(args.fleet, target_build=100, firmware_url="")

            # Compute Stage 1 baseline build so --mode cloud avoids racing stale Worker builds
            initial_build = 100
            if args.mode == "cloud":
                baseline = max(100, db.get_max_allocated_build())
                try:
                    import requests as _rq
                    g_u, f_u, d_u = app_cloud.build_cloud_manifest_tiers(args.fleet, args.device_id)
                    tok = app_cloud.get_valid_id_token()
                    hdrs = app_cloud.build_cloud_headers(tok)
                    for mu in (g_u, f_u, d_u):
                        if not mu:
                            continue
                        try:
                            rm = _rq.get(mu, headers=hdrs, timeout=8)
                            if rm.status_code == 200:
                                mj = rm.json()
                                tb = int(mj.get("target_build") or mj.get("version") or 0)
                                if tb > baseline:
                                    baseline = tb
                        except Exception:
                            pass
                except Exception:
                    pass
                initial_build = max(100, baseline)
                db.bump_max_allocated_build(initial_build)
                print(f"[OK] Cloud HIL baseline initial_build=#{initial_build}")

            # --- Stage 1: USB Provisioning ---
            t0 = time.time()
            if args.skip_provision:
                monitor.open()
                record(f"Stage 1: USB Provision (#{initial_build})", True, time.time() - t0, "skipped (--skip-provision)")
            else:
                try:
                    monitor.close()
                    print(f"\n--- Stage 1: USB Provisioning (#{initial_build}) ---")
                    _stream_post(
                        f"{local_base}/flash/stream",
                        {
                            "port": port,
                            "baud": str(args.baud),
                            "fqbn": args.fqbn,
                            "fleet_id": args.fleet,
                            "device_id": args.device_id,
                            "ssid": wifi_ssid,
                            "pass": wifi_pass,
                            "api_url": api_base_url,
                            "initial_build": initial_build,
                        },
                        headers,
                        wifi_pass=wifi_pass,
                        label="Stage 1 Provision",
                    )
                    monitor.open()
                    m, line = monitor.wait_for(
                        WIFI_BUILD_RE, timeout=args.timeout, since_idx=0, desc=f"[AirLift] WiFi connected (build #{initial_build})"
                    )
                    bnum = int(m.group(1))
                    metrics["builds"].append(f"prov:#{bnum}")
                    if bnum != initial_build:
                        raise AssertionError(f"Expected initial build #{initial_build}, saw #{bnum} ({line})")
                    if args.mode == "cloud":
                        app_cloud.sync_account_to_cloud(force=True)
                        print("    [OK] Pushed provisioned device token & manifest state to cloud.")
                    record(f"Stage 1: USB Provision (#{initial_build})", True, time.time() - t0, f"connected build #{bnum}")
                except Exception as exc:
                    record(f"Stage 1: USB Provision (#{initial_build})", False, time.time() - t0, str(exc))
                    raise

            # --- Stage 2: Online OTA Cutover + 3-Tier Cascade (Node -> Fleet) ---
            t0 = time.time()
            try:
                print("\n--- Stage 2a: Online Node OTA (HIL-STAGE-2-NODE) ---")
                mark = monitor.mark()
                rc_online = {
                    "connectivity_mode": "online",
                    "ping_mode": "interval",
                    "ping_value": 10,
                    "ping_unit": "seconds",
                    "enable_lan_ota": enable_lan,
                    "enable_cloud_ota": enable_cloud,
                    "enable_lan_serial": False,
                    "enable_wan_serial": False,
                }
                _stream_post(
                    f"{local_base}/api/compile/stream",
                    {
                        "code": STAGE2_NODE_SKETCH,
                        "fqbn": args.fqbn,
                        "topic": f"{args.fleet}/devices/{args.device_id}/update",
                        "api_url": api_base_url,
                        "runtime_config": rc_online,
                    },
                    headers,
                    wifi_pass=wifi_pass,
                    label="Stage 2a Compile",
                )
                hits_before = board_http_hits["count"]
                node_build = _deploy_compiled(
                    local_base, f"{args.fleet}/devices/{args.device_id}/update", [args.device_id], headers, wifi_pass, mode=args.mode
                )
                try:
                    monitor.wait_for(r"\[HIL-STAGE-2-NODE\]", timeout=args.timeout, since_idx=mark, desc="HIL-STAGE-2-NODE")
                except TimeoutError:
                    if args.mode == "lan" and board_http_hits["count"] == hits_before:
                        print("    [HINT] Zero HTTP requests reached this LAN server from the ESP32.")
                        print("    [HINT] Check mobile hotspot AP/Client Isolation or firewall on port", listen_port, "— or re-run with --mode cloud.")
                    raise
                metrics["builds"].append(f"node:#{node_build}")
                record("Stage 2a: Node OTA", True, time.time() - t0, f"build #{node_build} live")

                t1 = time.time()
                print("\n--- Stage 2b: Online Fleet OTA Cascade (HIL-STAGE-2-FLEET) ---")
                mark = monitor.mark()
                _stream_post(
                    f"{local_base}/api/compile/stream",
                    {
                        "code": STAGE2_FLEET_SKETCH,
                        "fqbn": args.fqbn,
                        "topic": f"{args.fleet}/fleet/update",
                        "api_url": api_base_url,
                        "runtime_config": rc_online,
                    },
                    headers,
                    wifi_pass=wifi_pass,
                    label="Stage 2b Compile",
                )
                fleet_build = _deploy_compiled(local_base, f"{args.fleet}/fleet/update", None, headers, wifi_pass, mode=args.mode)
                if fleet_build <= node_build:
                    raise AssertionError(f"Expected fleet build ({fleet_build}) > node build ({node_build})")
                monitor.wait_for(r"\[HIL-STAGE-2-FLEET\]", timeout=args.timeout, since_idx=mark, desc="HIL-STAGE-2-FLEET")
                metrics["builds"].append(f"fleet:#{fleet_build}")
                record("Stage 2b: Fleet OTA Cascade", True, time.time() - t1, f"build #{fleet_build} > #{node_build}")

                if args.include_all_nodes:
                    t2 = time.time()
                    print("\n--- Stage 2c: Online All Nodes OTA Cascade (HIL-STAGE-2-ALL) ---")
                    mark = monitor.mark()
                    _stream_post(
                        f"{local_base}/api/compile/stream",
                        {
                            "code": STAGE2_ALL_SKETCH,
                            "fqbn": args.fqbn,
                            "topic": "DefaultFleet/fleet/update",
                            "api_url": api_base_url,
                            "runtime_config": rc_online,
                        },
                        headers,
                        wifi_pass=wifi_pass,
                        label="Stage 2c Compile",
                    )
                    all_build = _deploy_compiled(local_base, "DefaultFleet/fleet/update", None, headers, wifi_pass, mode=args.mode)
                    if all_build <= fleet_build:
                        raise AssertionError(f"Expected All Nodes build ({all_build}) > fleet build ({fleet_build})")
                    monitor.wait_for(r"\[HIL-STAGE-2-ALL\]", timeout=args.timeout, since_idx=mark, desc="HIL-STAGE-2-ALL")
                    metrics["builds"].append(f"all:#{all_build}")
                    record("Stage 2c: All Nodes Cascade", True, time.time() - t2, f"build #{all_build} > #{fleet_build}")
            except Exception as exc:
                record("Stage 2: Online OTA Cascade", False, time.time() - t0, str(exc))
                raise

            # --- Stage 3: Offline 100% Max RAM + Heap Starvation Recovery ---
            t0 = time.time()
            try:
                print("\n--- Stage 3a: Offline Max RAM Heap Starvation ---")
                mark = monitor.mark()
                rc_max_ram = {
                    "connectivity_mode": "offline",
                    "offline_boot_mode": "max_ram",
                    "ping_mode": "interval",
                    "ping_value": 25,
                    "ping_unit": "seconds",
                    "deep_sleep": False,
                    "enable_lan_ota": enable_lan,
                    "enable_cloud_ota": enable_cloud,
                    "enable_lan_serial": False,
                    "enable_wan_serial": False,
                }
                starved_code = STAGE3_TEMPLATE.replace("{hog_ram}", "1").replace("{tag}", "HIL-STAGE-3-STARVED")
                _stream_post(
                    f"{local_base}/api/compile/stream",
                    {
                        "code": starved_code,
                        "fqbn": args.fqbn,
                        "topic": f"{args.fleet}/fleet/update",
                        "api_url": api_base_url,
                        "runtime_config": rc_max_ram,
                    },
                    headers,
                    wifi_pass=wifi_pass,
                    label="Stage 3a Compile",
                )
                starved_build = _deploy_compiled(local_base, f"{args.fleet}/fleet/update", None, headers, wifi_pass, mode=args.mode)
                monitor.wait_for(r"\[HIL-STAGE-3-STARVED\] Booted", timeout=args.timeout, since_idx=mark, desc="HIL-STAGE-3-STARVED boot #1")
                metrics["builds"].append(f"starved:#{starved_build}")
                metrics["boot_free_heap"] = str(monitor.boot_free_heap) if monitor.boot_free_heap is not None else "n/a"
                metrics["remaining_free_heap"] = str(monitor.remaining_free_heap) if monitor.remaining_free_heap is not None else "n/a"

                # Confirm at least one clean ~25s self-reboot occurs with zero crashes
                mark_rb = monitor.mark()
                monitor.wait_for(r"\[HIL-STAGE-3-STARVED\] Booted", timeout=max(args.timeout, 50), since_idx=mark_rb, desc="~25s self-reboot")
                record(
                    "Stage 3a: Max RAM Starvation",
                    True,
                    time.time() - t0,
                    f"build #{starved_build}, BootHeap={metrics['boot_free_heap']}, RemHeap={metrics['remaining_free_heap']}",
                )

                t1 = time.time()
                print("\n--- Stage 3b: Heap Starvation Auto-Recovery ---")
                mark_rec = monitor.mark()
                recovered_code = STAGE3_TEMPLATE.replace("{hog_ram}", "0").replace("{tag}", "HIL-STAGE-3-RECOVERED")
                _stream_post(
                    f"{local_base}/api/compile/stream",
                    {
                        "code": recovered_code,
                        "fqbn": args.fqbn,
                        "topic": f"{args.fleet}/fleet/update",
                        "api_url": api_base_url,
                        "runtime_config": rc_max_ram,
                    },
                    headers,
                    wifi_pass=wifi_pass,
                    label="Stage 3b Compile",
                )
                rec_build = _deploy_compiled(local_base, f"{args.fleet}/fleet/update", None, headers, wifi_pass, mode=args.mode)
                monitor.wait_for(r"\[HIL-STAGE-3-RECOVERED\] Booted", timeout=max(args.timeout, 120), since_idx=mark_rec, desc="HIL-STAGE-3-RECOVERED")
                metrics["builds"].append(f"recovered:#{rec_build}")
                record("Stage 3b: Auto-Recovery", True, time.time() - t1, f"build #{rec_build} recovered")
            except Exception as exc:
                record("Stage 3: Max RAM & Recovery", False, time.time() - t0, str(exc))
                raise

        except Exception as exc:
            print(f"\n[ABORT] HIL run stopped: {redact(str(exc), wifi_pass)}")
        finally:
            if monitor:
                monitor.close()
            try:
                server.shutdown()
            except Exception:
                pass
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    # --- Summary Table ---
    print("\n" + "=" * 72)
    print("HIL SUMMARY")
    print("=" * 72)
    print(f"{'Stage':<34} {'Result':<8} {'Time':<9} Detail")
    print("-" * 72)
    for stage, status, elapsed, detail in results:
        print(f"{stage:<34} {status:<8} {elapsed:<9} {detail}")
    print("-" * 72)
    print(f"Boot FreeHeap:      {metrics['boot_free_heap']} bytes")
    print(f"Remaining FreeHeap: {metrics['remaining_free_heap']} bytes")
    print(f"Builds Observed:    {', '.join(metrics['builds']) or 'none'}")
    print(f"Serial Log:         {log_path}")
    print("=" * 72)
    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
