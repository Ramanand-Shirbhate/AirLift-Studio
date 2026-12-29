"""On-demand, crash-proof Pinggy WAN Serial & Live Status bridge (dedicated ports 5055/5056).

Security:
- Never exposes Flask port 5050.
- Dedicated local TCP bridges (5055 primary / 5056 rollover) run reverse HMAC-SHA256
  AIRLIFT_WAN_CHALLENGE / AIRLIFT_WAN_AUTH authentication before forwarding any bytes.
- Stale PID cleanup on startup and before any new tunnel launch.
- 3-tier tunnel fallback: OS OpenSSH -> auto-downloaded Pinggy CLI -> tcp@free.pinggy.io.
- 10-minute expiring Cloudflare leases refreshed every 5 minutes + 52-minute make-before-break rollover.
"""
import atexit
import collections
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.request
import uuid

import requests

from backend import config
from backend.auth import build_cloud_headers, get_active_cloud_slot
from backend.config import (
    BIN_DIR,
    PINGGY_PID_PATH,
    PINGGY_SSH_KEY_PATH,
    WAN_BRIDGE_PORT_PRIMARY,
    WAN_BRIDGE_PORT_ROLLOVER,
)
from backend.platform_utils import is_linux, is_macos, is_windows, subprocess_kwargs
from backend.state import emit_ui_log

_PINGGY_ADDR_RE = re.compile(r"(?:tcp|tls|tlstcp)://([a-zA-Z0-9.-]+\.(?:pinggy\.link|pinggy\.io)):(\d{1,5})")
_PINGGY_HOSTPORT_RE = re.compile(r"\b([a-zA-Z0-9.-]+\.(?:pinggy\.link|pinggy\.io)):(\d{1,5})\b")

WAN_LEASE_SECONDS = 600           # 10-minute expiring cloud lease
WAN_HEARTBEAT_SECONDS = 300       # Refresh every 5 minutes
WAN_ROLLOVER_SECONDS = 52 * 60    # Make-before-break rollover at minute 52


def compute_wan_auth(device_token: str, nonce: str) -> str:
    return hmac.new(
        str(device_token or "").encode("utf-8"),
        f"wan:{nonce}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_wan_auth(device_token: str, nonce: str, supplied_sig: str) -> bool:
    if not device_token or not nonce or not supplied_sig:
        return False
    expected = compute_wan_auth(device_token, nonce)
    return hmac.compare_digest(expected, str(supplied_sig).strip().lower())


def compute_migrate_sig(device_token: str, host: str, port: int, nonce: str) -> str:
    msg = f"migrate|{host}|{int(port)}|{nonce}".encode("utf-8")
    return hmac.new(str(device_token or "").encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_migrate_sig(device_token: str, host: str, port: int, nonce: str, supplied_sig: str) -> bool:
    if not device_token or not host or not nonce or not supplied_sig:
        return False
    expected = compute_migrate_sig(device_token, host, port, nonce)
    return hmac.compare_digest(expected, str(supplied_sig).strip().lower())


def build_migrate_line(device_token: str, host: str, port: int) -> str:
    nonce = secrets.token_hex(8)
    sig = compute_migrate_sig(device_token, host, port, nonce)
    return f"AIRLIFT_MIGRATE {host} {int(port)} {nonce} {sig}\n"


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if is_windows():
        try:
            r = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=4, **subprocess_kwargs()
            )
            return str(pid) in (r.stdout or "")
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_pid(pid: int):
    if pid <= 0:
        return
    try:
        if is_windows():
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=5, **subprocess_kwargs())
        else:
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


def cleanup_stale_pinggy_pids(pid_path: str = PINGGY_PID_PATH) -> int:
    """Terminates any orphaned ssh/pinggy tunnel processes left from a previous crash."""
    killed = 0
    if not os.path.isfile(pid_path):
        return 0
    try:
        with open(pid_path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
        pids = json.loads(raw) if raw.startswith("[") else [int(x) for x in raw.splitlines() if x.strip().isdigit()]
    except Exception:
        pids = []
    for p in pids:
        try:
            pid = int(p)
            if pid > 0 and _pid_is_alive(pid):
                _kill_pid(pid)
                killed += 1
        except Exception:
            pass
    try:
        os.remove(pid_path)
    except OSError:
        pass
    return killed


def _record_pids(pids, pid_path: str = PINGGY_PID_PATH):
    try:
        os.makedirs(os.path.dirname(pid_path), exist_ok=True)
        clean = [int(p) for p in pids if p and int(p) > 0]
        if not clean:
            if os.path.isfile(pid_path):
                os.remove(pid_path)
            return
        with open(pid_path, "w", encoding="utf-8") as f:
            json.dump(clean, f)
    except Exception:
        pass


def _ensure_ssh_key(key_path: str = PINGGY_SSH_KEY_PATH) -> str:
    """Creates a dedicated passphrase-less Ed25519 key so OpenSSH never prompts interactively."""
    if os.path.isfile(key_path):
        return key_path
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    keygen = shutil.which("ssh-keygen")
    if not keygen:
        return ""
    res = subprocess.run(
        [keygen, "-t", "ed25519", "-N", "", "-f", key_path, "-q"],
        capture_output=True, text=True, timeout=15, **subprocess_kwargs()
    )
    if res.returncode == 0 and os.path.isfile(key_path):
        if not is_windows():
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
        return key_path
    return ""


def _parse_pinggy_endpoint(text: str):
    m = _PINGGY_ADDR_RE.search(text or "")
    if not m:
        m = _PINGGY_HOSTPORT_RE.search(text or "")
    if not m:
        return (None, None)
    host = m.group(1).lower()
    port = int(m.group(2))
    if 1 <= port <= 65535:
        return (host, port)
    return (None, None)


def _download_pinggy_cli() -> str:
    """Downloads standalone pinggy CLI helper into DATA_DIR/bin/ as Tier 2 fallback."""
    os.makedirs(BIN_DIR, exist_ok=True)
    exe_name = "pinggy.exe" if is_windows() else "pinggy"
    dest = os.path.join(BIN_DIR, exe_name)
    if os.path.isfile(dest) and os.path.getsize(dest) > 100_000:
        return dest
    import platform
    mach = platform.machine().lower()
    if is_windows():
        url = "https://s3.ap-south-1.amazonaws.com/public.pinggy.binaries/windows/pinggy.exe"
    elif is_macos():
        arch = "arm64" if "arm" in mach or "aarch" in mach else "amd64"
        url = f"https://s3.ap-south-1.amazonaws.com/public.pinggy.binaries/darwin/{arch}/pinggy"
    elif is_linux():
        arch = "arm64" if "arm" in mach or "aarch" in mach else "amd64"
        url = f"https://s3.ap-south-1.amazonaws.com/public.pinggy.binaries/linux/{arch}/pinggy"
    else:
        return ""
    try:
        tmp = dest + ".part"
        urllib.request.urlretrieve(url, tmp)
        if os.path.getsize(tmp) < 100_000:
            os.remove(tmp)
            return ""
        os.replace(tmp, dest)
        if not is_windows():
            os.chmod(dest, 0o755)
        return dest
    except Exception:
        return ""


def _recv_line(sock, timeout=3.5, max_bytes=320) -> str:
    sock.settimeout(timeout)
    buf = bytearray()
    while len(buf) < max_bytes:
        chunk = sock.recv(1)
        if not chunk:
            break
        if chunk == b"\n":
            break
        if chunk != b"\r":
            buf.extend(chunk)
    return buf.decode("utf-8", errors="ignore").strip()


def _publish_wan_session(device_id, action, session_id="", host="", port=0, tls=True, expires_at=0):
    slot = get_active_cloud_slot()
    if not slot or not config.WORKER_BASE_URL:
        return False, "Sign in with Google to use WAN Serial (Pinggy)."
    url = f"{config.WORKER_BASE_URL}/users/{slot}/api/wan/session"
    payload = {
        "device_id": device_id,
        "action": action,
        "session_id": session_id,
        "host": host,
        "port": int(port or 0),
        "tls": bool(tls),
        "expires_at": int(expires_at or (time.time() + WAN_LEASE_SECONDS) * 1000),
    }
    try:
        resp = requests.post(url, json=payload, headers=build_cloud_headers(), timeout=10)
        if resp.status_code == 200:
            return True, ""
        return False, f"Cloud Worker rejected WAN session ({resp.status_code})."
    except Exception as e:
        return False, f"Failed publishing WAN session: {e}"


class _LocalBridgeServer:
    """Dedicated localhost TCP listener (5055 / 5056) authenticating inbound boards via HMAC."""
    def __init__(self, port: int, target_device_id: str, device_token: str, on_data, on_authed, on_closed):
        self.port = port
        self.target_device_id = target_device_id
        self.device_token = device_token
        self.on_data = on_data
        self.on_authed = on_authed
        self.on_closed = on_closed
        self.srv = None
        self.client = None
        self.running = False
        self.authed = False

    def start(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", self.port))
        self.srv.listen(2)
        self.srv.settimeout(1.0)
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        while self.running:
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn):
        try:
            nonce = secrets.token_hex(8)
            conn.sendall(f"AIRLIFT_WAN_CHALLENGE {nonce}\n".encode("utf-8"))
            reply = _recv_line(conn, timeout=3.5)
            # Expected: AIRLIFT_WAN_AUTH <device_id> <hmac>
            parts = reply.split()
            if len(parts) != 3 or parts[0] != "AIRLIFT_WAN_AUTH":
                conn.sendall(b"AIRLIFT_WAN_ERR expected_auth\n")
                conn.close()
                return
            dev_id, sig = parts[1], parts[2]
            if dev_id != self.target_device_id or not verify_wan_auth(self.device_token, nonce, sig):
                conn.sendall(b"AIRLIFT_WAN_ERR bad_auth\n")
                conn.close()
                return
            conn.sendall(b"AIRLIFT_WAN_OK\n")
            if self.client:
                try:
                    self.client.close()
                except Exception:
                    pass
            self.client = conn
            self.authed = True
            self.on_authed(self.port)

            conn.settimeout(1.0)
            while self.running:
                try:
                    chunk = conn.recv(2048)
                    if not chunk:
                        break
                    self.on_data(chunk.decode("utf-8", errors="replace"))
                except socket.timeout:
                    continue
                except OSError:
                    break
        except Exception:
            pass
        finally:
            if self.client is conn:
                self.client = None
                self.authed = False
                self.on_closed(self.port)
            try:
                conn.close()
            except Exception:
                pass

    def send(self, text: str):
        if self.client and self.authed:
            self.client.sendall(text.encode("utf-8"))

    def stop(self):
        self.running = False
        self.authed = False
        for s in (self.client, self.srv):
            if s:
                try:
                    s.close()
                except Exception:
                    pass
        self.client = None
        self.srv = None


class PinggyWanSession:
    """Manages one active on-demand WAN Serial session with 3-tier fallback & 52-min rollover."""
    def __init__(self, device_id: str, device_token: str, use_tls: bool = True):
        self.device_id = device_id
        self.device_token = device_token
        self.use_tls = bool(use_tls)
        self.session_id = uuid.uuid4().hex[:16]
        self.alive = False
        self.state = "starting"  # starting | publishing | waiting | connected | rollover | error | closed
        self.status_message = "Opening secure Pinggy tunnel..."
        self.host = ""
        self.port = 0
        self.tier_used = ""
        self.active_local_port = WAN_BRIDGE_PORT_PRIMARY
        self.tunnel_proc = None
        self.rollover_proc = None
        self.bridge = None
        self.rollover_bridge = None
        self.started_at = time.time()
        self.seq = 0
        self.buf = collections.deque(maxlen=3000)
        self.cond = threading.Condition()
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()

    def _push(self, text: str):
        with self.cond:
            self.seq += 1
            self.buf.append((self.seq, text))
            self.cond.notify_all()

    def _set_state(self, st: str, msg: str):
        self.state = st
        self.status_message = msg
        with self.cond:
            self.cond.notify_all()

    def _open_tunnel(self, local_port: int, want_tls: bool):
        """3-tier automatic tunnel waterfall: OS ssh -> pinggy CLI -> tcp@free.pinggy.io."""
        modes = ["tlstcp@free.pinggy.io", "tcp@free.pinggy.io"] if want_tls else ["tcp@free.pinggy.io"]
        ssh_bin = shutil.which("ssh")
        key_path = _ensure_ssh_key() if ssh_bin else ""
        null_hosts = "NUL" if is_windows() else "/dev/null"

        for target in modes:
            if ssh_bin and key_path:
                cmd = [
                    ssh_bin, "-p", "443",
                    "-o", "StrictHostKeyChecking=no",
                    "-o", f"UserKnownHostsFile={null_hosts}",
                    "-o", "BatchMode=yes",
                    "-o", "ServerAliveInterval=15",
                    "-o", "ServerAliveCountMax=3",
                    "-o", "ExitOnForwardFailure=yes",
                    "-i", key_path,
                    "-N", "-R", f"0:127.0.0.1:{local_port}",
                    target,
                ]
                proc, host, port = self._spawn_and_parse(cmd, timeout_s=12.0)
                if proc and host and port:
                    return proc, host, port, (target.startswith("tlstcp")), f"ssh:{target.split('@')[0]}"

        # Tier 2: Auto-download standalone pinggy CLI helper
        self._set_state("starting", "SSH unavailable — setting up Pinggy helper...")
        cli_bin = _download_pinggy_cli()
        if cli_bin:
            mode_arg = "tlstcp" if want_tls else "tcp"
            cmd = [cli_bin, "-p", "443", "-R", f"0:127.0.0.1:{local_port}", f"{mode_arg}@free.pinggy.io"]
            proc, host, port = self._spawn_and_parse(cmd, timeout_s=15.0)
            if proc and host and port:
                return proc, host, port, want_tls, f"cli:{mode_arg}"

        return None, None, None, want_tls, ""

    def _spawn_and_parse(self, cmd, timeout_s=12.0):
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                **subprocess_kwargs(),
            )
            found = {"host": None, "port": None}
            done_evt = threading.Event()

            def _reader():
                try:
                    for line in iter(proc.stdout.readline, ""):
                        h, p = _parse_pinggy_endpoint(line)
                        if h and p and not found["host"]:
                            found["host"] = h
                            found["port"] = p
                            done_evt.set()
                            return
                except Exception:
                    pass
                done_evt.set()

            threading.Thread(target=_reader, daemon=True).start()
            done_evt.wait(timeout=timeout_s)
            if found["host"] and found["port"] and proc.poll() is None:
                return proc, found["host"], found["port"]
        except Exception:
            pass
        if proc and proc.poll() is None:
            _kill_pid(proc.pid)
        return None, None, None

    def start(self):
        cleanup_stale_pinggy_pids()
        self.alive = True
        threading.Thread(target=self._run_lifecycle, daemon=True).start()

    def _on_board_authed(self, local_port: int):
        self._set_state("connected", "WAN Live (Auto-Rollover Active)")
        self._push(f"[*] WAN Serial authenticated for {self.device_id} via bridge :{local_port}\n")
        emit_ui_log(f"[WAN Serial] '{self.device_id}' connected via Pinggy ({self.tier_used}).")

    def _on_board_closed(self, local_port: int):
        if self.alive and local_port == self.active_local_port and self.state == "connected":
            self._set_state("waiting", f"Waiting for {self.device_id} to reconnect...")
            self._push("\n[*] Remote board disconnected — waiting for check-in.\n")

    def _run_lifecycle(self):
        try:
            self._set_state("starting", "Opening secure Pinggy tunnel... (~3–5s)")
            self.bridge = _LocalBridgeServer(
                self.active_local_port, self.device_id, self.device_token,
                on_data=self._push,
                on_authed=self._on_board_authed,
                on_closed=self._on_board_closed,
            )
            self.bridge.start()

            proc, host, port, actual_tls, tier = self._open_tunnel(self.active_local_port, self.use_tls)
            if not proc or not host:
                self._set_state("error", "Could not open Pinggy tunnel (check internet/firewall).")
                self.close()
                return

            self.tunnel_proc = proc
            self.host, self.port, self.use_tls, self.tier_used = host, port, actual_tls, tier
            _record_pids([proc.pid])

            self._set_state("publishing", "Publishing session to Cloud...")
            exp_ms = int((time.time() + WAN_LEASE_SECONDS) * 1000)
            ok, err = _publish_wan_session(
                self.device_id, "start", self.session_id, host, port, actual_tls, exp_ms
            )
            if not ok:
                self._set_state("error", err)
                self.close()
                return

            self.started_at = time.time()
            self._set_state("waiting", f"Waiting for {self.device_id} to check in...")
            self._push(f"[*] Pinggy WAN tunnel ready ({host}:{port}, {tier}). Waiting for board check-in...\n")

            last_hb = time.time()
            while not self._stop_evt.wait(2.0):
                if self.tunnel_proc and self.tunnel_proc.poll() is not None:
                    self._set_state("error", "Pinggy tunnel closed unexpectedly.")
                    break
                now = time.time()
                if now - last_hb >= WAN_HEARTBEAT_SECONDS:
                    last_hb = now
                    _publish_wan_session(
                        self.device_id, "heartbeat", self.session_id,
                        self.host, self.port, self.use_tls, int((now + WAN_LEASE_SECONDS) * 1000)
                    )
                if now - self.started_at >= WAN_ROLLOVER_SECONDS:
                    self._perform_rollover()
                    last_hb = time.time()
        except Exception as e:
            self._set_state("error", f"WAN Serial error: {e}")
        finally:
            self.close()

    def _perform_rollover(self):
        next_port = WAN_BRIDGE_PORT_ROLLOVER if self.active_local_port == WAN_BRIDGE_PORT_PRIMARY else WAN_BRIDGE_PORT_PRIMARY
        self._set_state("rollover", "Refreshing Pinggy tunnel (make-before-break)...")
        alt_bridge = _LocalBridgeServer(
            next_port, self.device_id, self.device_token,
            on_data=self._push,
            on_authed=self._on_board_authed,
            on_closed=self._on_board_closed,
        )
        try:
            alt_bridge.start()
            new_proc, new_host, new_port, new_tls, new_tier = self._open_tunnel(next_port, self.use_tls)
            if not new_proc or not new_host:
                alt_bridge.stop()
                return
            self.rollover_proc = new_proc
            self.rollover_bridge = alt_bridge
            _record_pids([self.tunnel_proc.pid if self.tunnel_proc else 0, new_proc.pid])

            new_sid = uuid.uuid4().hex[:16]
            _publish_wan_session(
                self.device_id, "heartbeat", new_sid, new_host, new_port, new_tls,
                int((time.time() + WAN_LEASE_SECONDS) * 1000)
            )
            if self.bridge and self.bridge.authed:
                try:
                    self.bridge.send(build_migrate_line(self.device_token, new_host, new_port))
                except Exception:
                    pass
                deadline = time.time() + 15.0
                while time.time() < deadline and not alt_bridge.authed and not self._stop_evt.is_set():
                    time.sleep(0.3)

            old_proc, old_bridge = self.tunnel_proc, self.bridge
            self.tunnel_proc, self.bridge = new_proc, alt_bridge
            self.rollover_proc, self.rollover_bridge = None, None
            self.active_local_port = next_port
            self.host, self.port, self.use_tls, self.tier_used = new_host, new_port, new_tls, new_tier
            self.session_id = new_sid
            self.started_at = time.time()
            _record_pids([new_proc.pid])

            if old_bridge:
                old_bridge.stop()
            if old_proc and old_proc.poll() is None:
                _kill_pid(old_proc.pid)
            self._set_state("connected" if alt_bridge.authed else "waiting",
                            "WAN Live (Auto-Rollover Active)" if alt_bridge.authed else f"Waiting for {self.device_id} to check in...")
        except Exception:
            alt_bridge.stop()

    def send(self, text: str):
        if not self.bridge or not self.bridge.authed:
            raise OSError("Board is not connected to the WAN tunnel yet.")
        self.bridge.send(text)

    def status_dict(self):
        return {
            "alive": self.alive,
            "state": self.state,
            "message": self.status_message,
            "device_id": self.device_id,
            "session_id": self.session_id,
            "host": self.host,
            "port": self.port,
            "tier": self.tier_used,
            "connected": bool(self.bridge and self.bridge.authed),
            "uptime_sec": int(max(0, time.time() - self.started_at)),
        }

    def close(self):
        with self._lock:
            if not self.alive and self.state == "closed":
                return
            self.alive = False
            self._stop_evt.set()
            if self.state != "error":
                self._set_state("closed", "WAN Serial stopped.")
        try:
            _publish_wan_session(self.device_id, "stop", self.session_id)
        except Exception:
            pass
        for b in (self.bridge, self.rollover_bridge):
            if b:
                b.stop()
        for p in (self.tunnel_proc, self.rollover_proc):
            if p and p.poll() is None:
                _kill_pid(p.pid)
        _record_pids([])
        with self.cond:
            self.cond.notify_all()


_WAN_LOCK = threading.Lock()
_ACTIVE_WAN_SESSION: PinggyWanSession | None = None


def start_wan_session(device_id: str, device_token: str, use_tls: bool = True) -> PinggyWanSession:
    global _ACTIVE_WAN_SESSION
    with _WAN_LOCK:
        old = _ACTIVE_WAN_SESSION
        _ACTIVE_WAN_SESSION = None
    if old:
        old.close()
    sess = PinggyWanSession(device_id, device_token, use_tls=use_tls)
    with _WAN_LOCK:
        _ACTIVE_WAN_SESSION = sess
    sess.start()
    return sess


def get_active_wan_session() -> PinggyWanSession | None:
    with _WAN_LOCK:
        return _ACTIVE_WAN_SESSION


def stop_active_wan_session():
    global _ACTIVE_WAN_SESSION
    with _WAN_LOCK:
        old = _ACTIVE_WAN_SESSION
        _ACTIVE_WAN_SESSION = None
    if old:
        old.close()


atexit.register(stop_active_wan_session)
