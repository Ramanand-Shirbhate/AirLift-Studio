"""USB pyserial session management and v4 challenge-response WirelessSerialSession (TCP :2323)."""
import collections
import socket
import threading

from backend.config import WSERIAL_PORT
from backend.security import compute_wserial_auth
from backend.state import SERIAL_LOCK, SERIAL_STATE, WSERIAL_LOCK, WSERIAL_SESSIONS


def _recv_line(sock, max_bytes=256):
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


class WirelessSerialSession:
    """Client side of the ESP32/ESP8266 v4 LAN serial bridge (TCP :2323) with HMAC challenge-response."""
    def __init__(self, key, ip, port=WSERIAL_PORT, device_token=""):
        self.key, self.ip, self.port = key, ip, int(port)
        self.device_token = str(device_token or "").strip()
        self.sock = None
        self.alive = False
        self.seq = 0
        self.buf = collections.deque(maxlen=3000)
        self.cond = threading.Condition()

    def connect(self):
        if not self.device_token:
            raise PermissionError("Wireless serial requires a registered device token for v4 authentication.")
        sock = socket.create_connection((self.ip, self.port), timeout=5)
        try:
            sock.settimeout(3.5)
            challenge_line = _recv_line(sock)
            if not challenge_line.startswith("AIRLIFT_CHALLENGE "):
                raise PermissionError("Node did not send a valid v4 AIRLIFT_CHALLENGE header.")
            nonce = challenge_line[len("AIRLIFT_CHALLENGE "):].strip()
            if not nonce or len(nonce) < 8:
                raise PermissionError("Node sent an invalid challenge nonce.")

            sig = compute_wserial_auth(self.device_token, nonce)
            sock.sendall(f"AIRLIFT_AUTH {sig}\n".encode("utf-8"))

            reply = _recv_line(sock)
            if reply != "AIRLIFT_OK":
                raise PermissionError("Wireless serial authentication failed (device token mismatch).")
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            raise

        self.sock = sock
        self.sock.settimeout(1.0)
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()

    def _push(self, text):
        with self.cond:
            self.seq += 1
            self.buf.append((self.seq, text))
            self.cond.notify_all()

    def _reader(self):
        while self.alive:
            try:
                data = self.sock.recv(2048)
                if not data:
                    break
                self._push(data.decode("utf-8", errors="replace"))
            except socket.timeout:
                continue
            except OSError:
                break
        self.alive = False
        self._push("\n[*] Wireless serial connection closed by the node.\n")
        try:
            self.sock.close()
        except Exception:
            pass
        with self.cond:
            self.cond.notify_all()

    def send(self, text):
        if not self.alive:
            raise OSError("Wireless serial is not connected.")
        self.sock.sendall(text.encode("utf-8"))

    def close(self):
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
        with self.cond:
            self.cond.notify_all()


def close_serial_connection():
    with SERIAL_LOCK:
        SERIAL_STATE["is_running"] = False
        if SERIAL_STATE["serial_obj"]:
            try:
                if SERIAL_STATE["serial_obj"].is_open:
                    SERIAL_STATE["serial_obj"].setDTR(False)
                    SERIAL_STATE["serial_obj"].setRTS(False)
                    SERIAL_STATE["serial_obj"].close()
            except Exception:
                pass
            SERIAL_STATE["serial_obj"] = None
