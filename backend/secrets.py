"""Encrypted cross-platform secret storage using OS keyring with DPAPI / chmod-0600 fallback."""
import base64
import ctypes
import ctypes.wintypes
import json
import os
import threading

from backend.config import DATA_DIR
from backend.platform_utils import is_windows

SERVICE_NAME = "AirLiftStudio"
_LOCK = threading.RLock()
_KEYRING_OK = None

_FALLBACK_WIN_PATH = os.path.join(DATA_DIR, "secrets.bin")
_FALLBACK_POSIX_PATH = os.path.join(DATA_DIR, "secrets.json")


def _try_keyring():
    global _KEYRING_OK
    if _KEYRING_OK is False:
        return None
    try:
        import keyring
        backend = keyring.get_keyring()
        # Reject null/fail keyring backends so secrets always persist safely
        mod_name = type(backend).__module__ + "." + type(backend).__name__
        if "fail" in mod_name.lower() or "null" in mod_name.lower():
            _KEYRING_OK = False
            return None
        _KEYRING_OK = True
        return keyring
    except Exception:
        _KEYRING_OK = False
        return None


# --- Windows DPAPI fallback (ctypes CryptProtectData / CryptUnprotectData) ---
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_encrypt(raw_bytes: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
    blob_in = _DATA_BLOB(len(raw_bytes), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(blob_in), "AirLiftStudio", None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_decrypt(enc_bytes: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(enc_bytes, len(enc_bytes))
    blob_in = _DATA_BLOB(len(enc_bytes), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _load_fallback_store() -> dict:
    try:
        if is_windows():
            if not os.path.isfile(_FALLBACK_WIN_PATH):
                return {}
            with open(_FALLBACK_WIN_PATH, "rb") as fh:
                raw = fh.read()
            if not raw:
                return {}
            data = json.loads(_dpapi_decrypt(raw).decode("utf-8"))
            return data if isinstance(data, dict) else {}
        else:
            if not os.path.isfile(_FALLBACK_POSIX_PATH):
                return {}
            with open(_FALLBACK_POSIX_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_fallback_store(store: dict):
    os.makedirs(DATA_DIR, exist_ok=True)
    payload = json.dumps(store, indent=2).encode("utf-8")
    if is_windows():
        enc = _dpapi_encrypt(payload)
        tmp = _FALLBACK_WIN_PATH + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(enc)
        os.replace(tmp, _FALLBACK_WIN_PATH)
    else:
        tmp = _FALLBACK_POSIX_PATH + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(payload)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, _FALLBACK_POSIX_PATH)
        try:
            os.chmod(_FALLBACK_POSIX_PATH, 0o600)
        except OSError:
            pass


def get_secret(key: str, default: str = "") -> str:
    k = str(key or "").strip()
    if not k:
        return default
    with _LOCK:
        kr = _try_keyring()
        if kr is not None:
            try:
                val = kr.get_password(SERVICE_NAME, k)
                if val is not None:
                    return val
            except Exception:
                pass
        return str(_load_fallback_store().get(k, default))


def set_secret(key: str, value: str) -> bool:
    k = str(key or "").strip()
    v = "" if value is None else str(value)
    if not k:
        return False
    with _LOCK:
        if v == "":
            delete_secret(k)
            return True
        kr = _try_keyring()
        if kr is not None:
            try:
                kr.set_password(SERVICE_NAME, k, v)
                # Ensure stale fallback entry is removed
                store = _load_fallback_store()
                if k in store:
                    store.pop(k, None)
                    _save_fallback_store(store)
                return True
            except Exception:
                pass
        store = _load_fallback_store()
        store[k] = v
        _save_fallback_store(store)
        return True


def delete_secret(key: str):
    k = str(key or "").strip()
    if not k:
        return
    with _LOCK:
        kr = _try_keyring()
        if kr is not None:
            try:
                kr.delete_password(SERVICE_NAME, k)
            except Exception:
                pass
        store = _load_fallback_store()
        if k in store:
            store.pop(k, None)
            _save_fallback_store(store)
