"""Persistent thread-safe JSON stores: DatabaseManager (airlift_db.json) and PrefsManager (airlift_prefs.json)."""
import json
import os
import re
import secrets
import threading
import time

from backend.config import DB_PATH, PREFS_PATH, WORKSPACE_AUTOSAVE_PATH
from backend import secrets as secret_store

_PROFILE_SECRET_KEYS = ("id_token", "refresh_token", "access_token")
GLOBAL_FLEET_ID = "DefaultFleet"
GLOBAL_FLEET_LABEL = "All Nodes"


def _safe_int(val, default=0):
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def normalize_fleet_id(fleet_name):
    raw = str(fleet_name or "").strip()
    if not raw or raw.lower() == GLOBAL_FLEET_LABEL.lower():
        return GLOBAL_FLEET_ID
    return raw


def display_fleet_name(fleet_name):
    return GLOBAL_FLEET_LABEL if (not fleet_name or fleet_name == GLOBAL_FLEET_ID) else str(fleet_name)

class DatabaseManager:
    def __init__(self, db_path):
        self.db_path = db_path
        self.lock = threading.RLock()
        self._data = {
            "user_profile": {
                "google_sub": "",
                "email": "",
                "id_token": "",
                "refresh_token": "",
                "token_expiry": 0,
                "picture": ""
            },
            "manifest": {},
            "devices": {},
            "max_allocated_build": 100,
            "access_requests": [],
            "outgoing_requests": [],
            "access_grants": [],
            "shared_with_me": [],
            "applied_mutations": []
        }
        self._dirty = False
        self._cloud_dirty = False
        self.load()
        threading.Thread(target=self._flush_loop, daemon=True).start()

    def _flush_loop(self):
        # Beacons/check-ins only mark the DB dirty; one writer flushes every few seconds instead of rewriting the file per packet
        while True:
            time.sleep(3)
            if self._dirty:
                self.save()

    def load(self):
        with self.lock:
            if os.path.exists(self.db_path):
                try:
                    with open(self.db_path, "r", encoding="utf-8") as f:
                        self._data = json.load(f)
                except Exception as e:
                    print(f"[DB] Error loading database: {e}")

            # Ensure user_profile top-level structure
            if "user_profile" not in self._data or not isinstance(self._data["user_profile"], dict):
                self._data["user_profile"] = {"google_sub": "", "email": "", "id_token": "", "refresh_token": "", "token_expiry": 0, "picture": ""}
            else:
                self._data["user_profile"].setdefault("google_sub", "")
                self._data["user_profile"].setdefault("email", "")
                self._data["user_profile"].setdefault("id_token", "")
                self._data["user_profile"].setdefault("refresh_token", "")
                self._data["user_profile"].setdefault("token_expiry", 0)
                self._data["user_profile"].setdefault("picture", "")

            if "manifest" not in self._data or not isinstance(self._data["manifest"], dict):
                self._data["manifest"] = {}
            if "devices" not in self._data or not isinstance(self._data["devices"], dict):
                self._data["devices"] = {}
            for _list_key in ("access_requests", "outgoing_requests", "access_grants", "shared_with_me", "applied_mutations"):
                if _list_key not in self._data or not isinstance(self._data[_list_key], list):
                    self._data[_list_key] = []

            # Schema migration for manifest (integer target_build and firmware_url)
            for fleet_name, fleet_data in list(self._data["manifest"].items()):
                if not isinstance(fleet_data, dict):
                    self._data["manifest"][fleet_name] = {"target_build": 100, "firmware_url": ""}
                    continue
                if "target_build" not in fleet_data:
                    # Migrate from old fleet_version if possible
                    fleet_data["target_build"] = 100
                else:
                    try:
                        fleet_data["target_build"] = int(fleet_data["target_build"])
                    except:
                        fleet_data["target_build"] = 100
                if "firmware_url" not in fleet_data:
                    fleet_data["firmware_url"] = ""

            # Schema migration for devices (integer current_build, device_token, custom overrides)
            for dev_id, dev_data in list(self._data["devices"].items()):
                if not isinstance(dev_data, dict):
                    continue
                dev_data.setdefault("fleet", "DefaultFleet")
                # Migrate auth_token -> device_token
                if "device_token" not in dev_data:
                    dev_data["device_token"] = dev_data.get("auth_token") or f"dt_{secrets.token_hex(8)}"
                # Migrate version -> current_build (integer)
                if "current_build" not in dev_data:
                    old_ver = dev_data.get("version", 100)
                    m = re.search(r'\d+', str(old_ver))
                    dev_data["current_build"] = int(m.group(0)) if m else 100
                else:
                    try:
                        dev_data["current_build"] = int(dev_data["current_build"])
                    except:
                        dev_data["current_build"] = 100
                dev_data.setdefault("last_seen", time.time())
                if "custom_build_override" not in dev_data:
                    dev_data["custom_build_override"] = None
                elif dev_data["custom_build_override"] is not None:
                    try:
                        dev_data["custom_build_override"] = int(dev_data["custom_build_override"])
                    except Exception:
                        dev_data["custom_build_override"] = None
                if "custom_firmware_url" not in dev_data:
                    dev_data["custom_firmware_url"] = None
                # 3-tier schema migration: every node stores target_build (floor 100)
                if "target_build" not in dev_data or dev_data.get("target_build") is None:
                    if dev_data.get("custom_build_override") is not None:
                        dev_data["target_build"] = max(100, _safe_int(dev_data["custom_build_override"], 100))
                    else:
                        dev_data["target_build"] = 100
                else:
                    dev_data["target_build"] = max(100, _safe_int(dev_data.get("target_build"), 100))

            # Ratchet strictly monotonic build allocator floor across all persisted tiers
            self._data["max_allocated_build"] = self._compute_max_allocated_locked()

            # Clear legacy persisted Offline Mode profile so startups always show the login choice screen
            prof_init = self._data.get("user_profile") or {}
            init_sub = str(prof_init.get("google_sub") or "").strip()
            init_email = str(prof_init.get("email") or "").strip().lower()
            if (
                prof_init.get("is_local")
                or init_sub == "local_workspace"
                or init_email in ("local@airlift.studio", "local@wifey.studio")
            ):
                prof_init.update({
                    "google_sub": "",
                    "email": "",
                    "id_token": "",
                    "refresh_token": "",
                    "token_expiry": 0,
                    "picture": "",
                    "is_local": False,
                })

            # Migrate any plaintext OAuth tokens out of airlift_db.json into encrypted secret storage
            prof = self._data.get("user_profile") or {}
            migrated_any = False
            for _sk in _PROFILE_SECRET_KEYS:
                _val = prof.get(_sk)
                if isinstance(_val, str) and _val.strip():
                    secret_store.set_secret(f"oauth_{_sk}", _val.strip())
                    prof[_sk] = ""
                    migrated_any = True
            if migrated_any:
                try:
                    tmp_path = self.db_path + ".tmp"
                    with open(tmp_path, "w", encoding="utf-8") as f:
                        json.dump(self._data, f, indent=4)
                    os.replace(tmp_path, self.db_path)
                    print("[Secrets] Migrated plaintext OAuth tokens out of airlift_db.json.")
                except Exception as _e:
                    print(f"[Secrets] Migration save warning: {_e}")

    def _strip_profile_secrets(self, data_copy):
        prof = data_copy.get("user_profile")
        if isinstance(prof, dict):
            for _sk in _PROFILE_SECRET_KEYS:
                if _sk in prof:
                    prof[_sk] = ""
        return data_copy

    def save(self, sync_cloud=True):
        with self.lock:
            self._dirty = False
            if sync_cloud:
                self._cloud_dirty = True
            tmp_path = self.db_path + ".tmp"
            try:
                disk_obj = self._strip_profile_secrets(json.loads(json.dumps(self._data)))
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(disk_obj, f, indent=4)
                os.replace(tmp_path, self.db_path)
            except Exception as e:
                print(f"[DB] Error saving database: {e}")
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except:
                        pass

    def get_all(self):
        with self.lock:
            out = json.loads(json.dumps(self._data))
            return self._strip_profile_secrets(out)

    def get_user_profile(self):
        with self.lock:
            prof = dict(self._data.get("user_profile", {}))
        for _sk in _PROFILE_SECRET_KEYS:
            val = secret_store.get_secret(f"oauth_{_sk}", "")
            if val:
                prof[_sk] = val
        return prof

    def set_user_profile(self, google_sub=None, email=None, id_token=None, picture=None, refresh_token=None, token_expiry=None, access_token=None):
        with self.lock:
            prof = self._data.setdefault("user_profile", {})
            if google_sub is not None: prof["google_sub"] = google_sub
            if email is not None: prof["email"] = email
            if picture is not None: prof["picture"] = picture
            if token_expiry is not None: prof["token_expiry"] = float(token_expiry)
            if id_token is not None:
                secret_store.set_secret("oauth_id_token", id_token)
                prof["id_token"] = ""
            if refresh_token is not None and refresh_token != "":
                secret_store.set_secret("oauth_refresh_token", refresh_token)
                prof["refresh_token"] = ""
            if access_token is not None:
                secret_store.set_secret("oauth_access_token", access_token)
                prof["access_token"] = ""
        self.save()

    def clear_user_profile(self):
        with self.lock:
            self._data["user_profile"] = {
                "google_sub": "",
                "email": "",
                "id_token": "",
                "refresh_token": "",
                "access_token": "",
                "token_expiry": 0,
                "picture": ""
            }
        for _sk in _PROFILE_SECRET_KEYS:
            secret_store.delete_secret(f"oauth_{_sk}")
        self.save()

    def get_device(self, device_id):
        with self.lock:
            return self._data.get("devices", {}).get(device_id)

    def is_valid_device_token(self, device_id, device_token):
        with self.lock:
            dev = self._data.get("devices", {}).get(device_id)
            if dev and dev.get("device_token") == device_token:
                return True
            return False

    def get_all_device_tokens(self):
        with self.lock:
            return {d.get("device_token") for d in self._data.get("devices", {}).values() if d.get("device_token")}

    def _compute_max_allocated_locked(self):
        vals = [100, _safe_int(self._data.get("max_allocated_build"), 100)]
        for fl_data in (self._data.get("manifest") or {}).values():
            if isinstance(fl_data, dict):
                vals.append(_safe_int(fl_data.get("target_build"), 100))
        for d in (self._data.get("devices") or {}).values():
            if isinstance(d, dict):
                vals.append(_safe_int(d.get("current_build"), 100))
                vals.append(_safe_int(d.get("target_build"), 100))
                vals.append(_safe_int(d.get("custom_build_override"), 0))
        return max(vals)

    def get_max_allocated_build(self):
        with self.lock:
            m = self._compute_max_allocated_locked()
            self._data["max_allocated_build"] = m
            return m

    def bump_max_allocated_build(self, build_num):
        b = _safe_int(build_num, 100)
        with self.lock:
            cur = max(100, _safe_int(self._data.get("max_allocated_build"), 100))
            if b > cur:
                self._data["max_allocated_build"] = b
                self.save()
                return b
            return cur

    def register_or_update_device(self, device_id, fleet, device_token=None, current_build=None):
        with self.lock:
            # Ratchet max_allocated_build from any existing device state BEFORE resetting/updating
            prev_max = self._compute_max_allocated_locked()
            now = time.time()
            if device_id not in self._data["devices"]:
                self._data["devices"][device_id] = {
                    "fleet": normalize_fleet_id(fleet),
                    "device_token": device_token or f"dt_{secrets.token_hex(8)}",
                    "current_build": int(current_build) if current_build is not None else 100,
                    "target_build": 100,
                    "last_seen": now,
                    "custom_build_override": None,
                    "custom_firmware_url": None
                }
            else:
                dev = self._data["devices"][device_id]
                prev_max = max(
                    prev_max,
                    _safe_int(dev.get("current_build"), 100),
                    _safe_int(dev.get("target_build"), 100),
                    _safe_int(dev.get("custom_build_override"), 0),
                )
                if fleet:
                    dev["fleet"] = fleet
                dev["last_seen"] = now
                if device_token:
                    dev["device_token"] = device_token
                if current_build is not None:
                    dev["current_build"] = int(current_build)
            self._data["max_allocated_build"] = max(prev_max, _safe_int(current_build, 100))
            
            if fleet and fleet not in self._data["manifest"]:
                self._data["manifest"][fleet] = {"target_build": 100, "firmware_url": ""}
        self.save()

    def register_device_token(self, device_id, device_token):
        with self.lock:
            if device_id in self._data["devices"]:
                self._data["devices"][device_id]["device_token"] = device_token
            else:
                self._data["devices"][device_id] = {
                    "fleet": GLOBAL_FLEET_ID,
                    "device_token": device_token,
                    "current_build": 100,
                    "target_build": 100,
                    "last_seen": time.time(),
                    "custom_build_override": None,
                    "custom_firmware_url": None
                }
        self.save()

    def update_device_seen(self, device_id, current_build=None):
        with self.lock:
            if device_id in self._data["devices"]:
                self._data["devices"][device_id]["last_seen"] = time.time()
                if current_build is not None:
                    self._data["devices"][device_id]["current_build"] = int(current_build)
                self._dirty = True   # flushed by the background writer

    def delete_fleet(self, fleet_name, move_to=GLOBAL_FLEET_ID):
        """Removes a fleet; its nodes are moved to move_to. Returns the ids of the moved nodes."""
        if not fleet_name or fleet_name == GLOBAL_FLEET_ID or str(fleet_name).strip().lower() == GLOBAL_FLEET_LABEL.lower():
            return []
        moved = []
        with self.lock:
            self._data["manifest"].pop(fleet_name, None)
            for dev_id, dev in self._data["devices"].items():
                if isinstance(dev, dict) and dev.get("fleet") == fleet_name:
                    dev["fleet"] = move_to
                    moved.append(dev_id)
            if moved:
                self._data["manifest"].setdefault(move_to, {"target_build": 100, "firmware_url": ""})
        self.save()
        return moved

    def delete_device(self, device_id):
        with self.lock:
            if device_id in self._data["devices"]:
                del self._data["devices"][device_id]
        self.save()

    def create_fleet(self, fleet_name, target_build=100, firmware_url=""):
        with self.lock:
            if fleet_name not in self._data["manifest"]:
                self._data["manifest"][fleet_name] = {
                    "target_build": int(target_build),
                    "firmware_url": firmware_url
                }
        self.save()

    def set_fleet_target_build(self, fleet_name, target_build, firmware_url=None):
        with self.lock:
            if fleet_name not in self._data["manifest"]:
                self._data["manifest"][fleet_name] = {
                    "target_build": int(target_build),
                    "firmware_url": firmware_url or ""
                }
            else:
                self._data["manifest"][fleet_name]["target_build"] = int(target_build)
                if firmware_url is not None:
                    self._data["manifest"][fleet_name]["firmware_url"] = firmware_url
        self.save()

    def resolve_effective_target(self, fleet_id=None, device_id=None):
        """Resolves winning (target_build, firmware_url, winner_tier) using strict '>' tie-break: All Nodes > Fleet > Node."""
        with self.lock:
            dev = self._data.get("devices", {}).get(device_id) if device_id else None
            if isinstance(dev, dict):
                eff_fleet = normalize_fleet_id(dev.get("fleet") or fleet_id)
            else:
                eff_fleet = normalize_fleet_id(fleet_id)

            manifest = self._data.get("manifest", {})
            global_fl = manifest.get(GLOBAL_FLEET_ID) or {}
            best_build = max(100, _safe_int(global_fl.get("target_build"), 100))
            best_url = global_fl.get("firmware_url") or ""
            winner = "all_nodes"

            if eff_fleet and eff_fleet != GLOBAL_FLEET_ID:
                fl = manifest.get(eff_fleet) or {}
                fl_build = _safe_int(fl.get("target_build"), 100)
                if fl_build > best_build:
                    best_build = fl_build
                    best_url = fl.get("firmware_url") or ""
                    winner = "fleet"

            if isinstance(dev, dict):
                node_tb = _safe_int(dev.get("target_build"), 100)
                node_ov = _safe_int(dev.get("custom_build_override"), 0)
                node_build = max(node_tb, node_ov)
                if node_build > best_build:
                    best_build = node_build
                    best_url = dev.get("custom_firmware_url") or ""
                    winner = "node"

            return int(best_build), best_url, winner

    def get_target_build(self, fleet_id, device_id):
        build, url, _winner = self.resolve_effective_target(fleet_id, device_id)
        return build, url

    def set_node_override(self, device_id, build_num, url=None):
        with self.lock:
            if device_id in self._data.get("devices", {}):
                val = int(build_num) if build_num is not None else None
                self._data["devices"][device_id]["custom_build_override"] = val
                self._data["devices"][device_id]["target_build"] = max(100, val) if val is not None else 100
                self._data["devices"][device_id]["custom_firmware_url"] = url
        self.save()

    def apply_node_deploy(self, device_id, build_num, url=None):
        """Updates a single node's target_build (and override mirror) without touching fleets or All Nodes."""
        b = max(100, int(build_num))
        with self.lock:
            if device_id in self._data.get("devices", {}):
                d = self._data["devices"][device_id]
                d["target_build"] = b
                d["custom_build_override"] = b
                d["custom_firmware_url"] = url
        self.save()

    def clear_node_override(self, device_id):
        with self.lock:
            if device_id in self._data.get("devices", {}):
                self._data["devices"][device_id]["custom_build_override"] = None
                self._data["devices"][device_id]["custom_firmware_url"] = None
                self._data["devices"][device_id]["target_build"] = 100
        self.save()

    def cascade_fleet_deploy(self, fleet_name, build_num, firmware_url=""):
        """Cascades a deploy to All Nodes (all fleets & nodes) or a custom fleet (that fleet & member nodes).

        Returns (updated_fleets, updated_devices).
        """
        eff = normalize_fleet_id(fleet_name)
        b = max(100, int(build_num))
        url = firmware_url or ""
        updated_fleets = []
        updated_devices = []
        with self.lock:
            manifest = self._data.setdefault("manifest", {})
            if eff == GLOBAL_FLEET_ID:
                manifest[GLOBAL_FLEET_ID] = {"target_build": b, "firmware_url": url}
                updated_fleets.append(GLOBAL_FLEET_ID)
                for fname in list(manifest.keys()):
                    if fname != GLOBAL_FLEET_ID:
                        manifest[fname] = {"target_build": b, "firmware_url": url}
                        updated_fleets.append(fname)
                for dev_id, d in self._data.get("devices", {}).items():
                    if not isinstance(d, dict):
                        continue
                    d["target_build"] = b
                    d["custom_firmware_url"] = url
                    d["custom_build_override"] = None
                    updated_devices.append(dev_id)
            else:
                manifest[eff] = {"target_build": b, "firmware_url": url}
                updated_fleets.append(eff)
                for dev_id, d in self._data.get("devices", {}).items():
                    if not isinstance(d, dict) or d.get("fleet") != eff:
                        continue
                    d["target_build"] = b
                    d["custom_firmware_url"] = url
                    d["custom_build_override"] = None
                    updated_devices.append(dev_id)
        self.save()
        return updated_fleets, updated_devices

    def clear_superseded_overrides(self, fleet_name, build_num):
        """Clears custom_build_override < build_num for all devices in fleet_name. Returns cleared device IDs."""
        cleared = []
        try:
            target = int(build_num)
        except (TypeError, ValueError):
            return cleared
        with self.lock:
            for dev_id, d in self._data.get("devices", {}).items():
                if not isinstance(d, dict) or d.get("fleet") != fleet_name:
                    continue
                ov = d.get("custom_build_override")
                if ov is None or isinstance(ov, bool):
                    continue
                try:
                    ov_int = int(ov)
                except (TypeError, ValueError):
                    continue
                if ov_int < target:
                    d["custom_build_override"] = None
                    d["custom_firmware_url"] = None
                    if _safe_int(d.get("target_build"), 100) < target:
                        d["target_build"] = 100
                    cleared.append(dev_id)
        if cleared:
            self.save()
        return cleared

    def reassign_fleet(self, device_id, new_fleet):
        eff = normalize_fleet_id(new_fleet)
        with self.lock:
            if device_id in self._data.get("devices", {}):
                self._data["devices"][device_id]["fleet"] = eff
                if eff not in self._data.get("manifest", {}):
                    self._data.setdefault("manifest", {})[eff] = {
                        "target_build": 100,
                        "firmware_url": ""
                    }
        self.save()

    def get_next_build_number(self, fleet_name):
        eff = normalize_fleet_id(fleet_name)
        with self.lock:
            manifest = self._data.get("manifest", {})
            global_tb = _safe_int((manifest.get(GLOBAL_FLEET_ID) or {}).get("target_build"), 100)
            builds = [100, global_tb, self._compute_max_allocated_locked()]
            if eff == GLOBAL_FLEET_ID:
                for fl_data in manifest.values():
                    if isinstance(fl_data, dict):
                        builds.append(_safe_int(fl_data.get("target_build"), 100))
                for d in self._data.get("devices", {}).values():
                    if isinstance(d, dict):
                        builds.append(_safe_int(d.get("current_build"), 100))
                        builds.append(_safe_int(d.get("target_build"), 100))
                        builds.append(_safe_int(d.get("custom_build_override"), 0))
            else:
                fl_tb = _safe_int((manifest.get(eff) or {}).get("target_build"), 100)
                builds.append(fl_tb)
                for d in self._data.get("devices", {}).values():
                    if isinstance(d, dict) and d.get("fleet") == eff:
                        builds.append(_safe_int(d.get("current_build"), 100))
                        builds.append(_safe_int(d.get("target_build"), 100))
                        builds.append(_safe_int(d.get("custom_build_override"), 0))
            return max(builds) + 1

    def get_active_shared_grants(self):
        now = time.time()
        with self.lock:
            grants = list(self._data.get("shared_with_me", []))
        active = []
        for g in grants:
            if not isinstance(g, dict):
                continue
            if g.get("status", "approved") != "approved":
                continue
            exp = float(g.get("expires_at", 0) or 0)
            if exp > now:
                active.append(dict(g))
        return active

    def get_all_accessible_devices(self):
        """Returns combined dictionary of own devices + currently active shared devices."""
        with self.lock:
            own = {k: dict(v) for k, v in self._data.get("devices", {}).items() if isinstance(v, dict)}
        for g in self.get_active_shared_grants():
            owner_email = g.get("owner_email", "")
            s_devs = g.get("devices", {}) or {}
            for dev_id, d in s_devs.items():
                if dev_id not in own and isinstance(d, dict):
                    merged = dict(d)
                    merged["shared"] = True
                    merged["owner_email"] = owner_email
                    merged["owner_sub"] = g.get("owner_sub", "")
                    merged["grant_id"] = g.get("grant_id", "")
                    merged["expires_at"] = float(g.get("expires_at", 0) or 0)
                    own[dev_id] = merged
        return own

    def reset_workspace_for_account_switch(self):
        with self.lock:
            self._data = {
                "user_profile": {
                    "google_sub": "",
                    "email": "",
                    "id_token": "",
                    "picture": ""
                },
                "manifest": {},
                "devices": {},
                "access_requests": [],
                "outgoing_requests": [],
                "access_grants": [],
                "shared_with_me": [],
                "applied_mutations": []
            }
        self.save(sync_cloud=False)

db = DatabaseManager(DB_PATH)

# --- LOCAL PREFERENCES (remembered Wi-Fi, bin folder, OTA options) ---
class PrefsManager:
    DEFAULTS = {
        "wifi_ssid": "",
        "wifi_pass": "",
        "bin_dir": "",
        "poll_seconds": 30,
        "net_mode": "auto",
        "ap_window_min": 10,
        "serial_mirror": True,
        "sync_mode": "cloud",
        "window_bounds": None,
        "runtime_config": None,
    }
    NET_MODES = ("auto", "sta", "ap_sta", "ota_ap")
    SYNC_MODES = ("cloud", "lan")

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self._data = dict(self.DEFAULTS)
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self._data.update({k: v for k, v in loaded.items() if k in self.DEFAULTS})
        except Exception as e:
            print(f"[Prefs] Error loading preferences: {e}")

        # Migrate plaintext wifi_pass out of airlift_prefs.json into encrypted secret store
        plain_pw = self._data.get("wifi_pass", "")
        if isinstance(plain_pw, str) and plain_pw:
            secret_store.set_secret("wifi_pass", plain_pw)
            self._data["wifi_pass"] = ""
            self._write_disk()
            print("[Secrets] Migrated plaintext wifi_pass out of airlift_prefs.json.")

    def _write_disk(self):
        disk_obj = dict(self._data)
        disk_obj["wifi_pass"] = ""  # Never write Wi-Fi password plaintext to JSON
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(disk_obj, f, indent=2)
            os.replace(tmp, self.path)
        except Exception as e:
            print(f"[Prefs] Error saving preferences: {e}")

    def get(self, key, default=None):
        if key == "wifi_pass":
            return secret_store.get_secret("wifi_pass", "" if default is None else default)
        with self.lock:
            return self._data.get(key, self.DEFAULTS.get(key, default))

    def all(self):
        with self.lock:
            out = dict(self._data)
        out["wifi_pass"] = secret_store.get_secret("wifi_pass", "")
        return out

    def update(self, values):
        clean = {}
        new_wifi_pass = None
        for key, val in (values or {}).items():
            if key not in self.DEFAULTS:
                continue
            if key == "wifi_pass":
                new_wifi_pass = "" if val is None else str(val)
                clean[key] = ""
            elif key == "wifi_ssid":
                clean[key] = "" if val is None else str(val)
            elif key == "bin_dir":
                clean[key] = os.path.expanduser(str(val or "").strip())
            elif key == "poll_seconds":
                clean[key] = max(0, min(3600, int(val)))
            elif key == "ap_window_min":
                clean[key] = max(0, min(1440, int(val)))
            elif key == "net_mode":
                v = str(val or "auto").lower()
                clean[key] = v if v in self.NET_MODES else "auto"
            elif key == "sync_mode":
                v = str(val or "cloud").lower()
                clean[key] = v if v in self.SYNC_MODES else "cloud"
            elif key == "serial_mirror":
                clean[key] = (str(val).strip().lower() in ("1", "true", "yes", "on")) if isinstance(val, str) else bool(val)
            elif key == "window_bounds":
                if isinstance(val, dict):
                    try:
                        clean[key] = {
                            "width": max(960, min(7680, int(val.get("width", 1280)))),
                            "height": max(620, min(4320, int(val.get("height", 820)))),
                            "x": int(val["x"]) if val.get("x") is not None else None,
                            "y": int(val["y"]) if val.get("y") is not None else None,
                            "maximized": bool(val.get("maximized", False)),
                        }
                    except Exception:
                        pass
                elif val is None:
                    clean[key] = None
            elif key == "runtime_config":
                if isinstance(val, dict):
                    clean[key] = val
                elif val is None:
                    clean[key] = None
        if new_wifi_pass is not None:
            secret_store.set_secret("wifi_pass", new_wifi_pass)
        with self.lock:
            self._data.update(clean)
            self._write_disk()
            out = dict(self._data)
        out["wifi_pass"] = secret_store.get_secret("wifi_pass", "")
        return out

prefs = PrefsManager(PREFS_PATH)


def get_sync_mode():
    forced = (os.environ.get("AIRLIFT_FORCE_SYNC_MODE") or "").strip().lower()
    if forced in ("cloud", "lan"):
        return forced
    from backend import state as _state
    if getattr(_state, "OFFLINE_SESSION_ACTIVE", False):
        return "lan"
    m = str(prefs.get("sync_mode", "cloud") or "cloud").lower()
    return m if m in ("cloud", "lan") else "cloud"


# --- WORKSPACE AUTO-SAVE (last written sketch tabs, active file, cursor & board) ---
MAX_WORKSPACE_FILES = 50
MAX_WORKSPACE_BYTES = 5 * 1024 * 1024  # 5 MB total payload cap


def _sanitize_sketch_filename(name):
    raw = str(name or "").strip()
    if not raw or "\x00" in raw or "/" in raw or "\\" in raw or ".." in raw:
        return ""
    if raw in (".", ".."):
        return ""
    return raw


class WorkspaceAutosaveManager:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def load(self):
        with self.lock:
            if not os.path.isfile(self.path):
                return None
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    return None
                files = data.get("files")
                if not isinstance(files, dict) or not files:
                    return None
                return data
            except Exception as e:
                print(f"[Workspace] Error loading autosave: {e}")
                return None

    def save(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Workspace payload must be a JSON object.")
        raw_files = payload.get("files")
        if not isinstance(raw_files, dict) or len(raw_files) == 0:
            raise ValueError("Workspace 'files' must be a non-empty object.")
        if len(raw_files) > MAX_WORKSPACE_FILES:
            raise ValueError(f"Too many sketch files (max {MAX_WORKSPACE_FILES}).")

        clean_files = {}
        total_bytes = 0
        for fname, content in raw_files.items():
            safe_name = _sanitize_sketch_filename(fname)
            if not safe_name:
                raise ValueError(f"Invalid sketch filename: {fname!r}")
            text = content if isinstance(content, str) else str(content if content is not None else "")
            total_bytes += len(text.encode("utf-8"))
            if total_bytes > MAX_WORKSPACE_BYTES:
                raise ValueError("Workspace payload exceeds 5 MB limit.")
            clean_files[safe_name] = text

        edited_preview = payload.get("edited_preview_code", "")
        edited_preview = edited_preview if isinstance(edited_preview, str) else str(edited_preview or "")
        total_bytes += len(edited_preview.encode("utf-8"))
        if total_bytes > MAX_WORKSPACE_BYTES:
            raise ValueError("Workspace payload exceeds 5 MB limit.")

        primary_file = _sanitize_sketch_filename(payload.get("primary_file"))
        if primary_file not in clean_files:
            ino_match = next((k for k in clean_files if k.lower().endswith((".ino", ".pde"))), None)
            primary_file = ino_match or next(iter(clean_files))

        active_file = _sanitize_sketch_filename(payload.get("active_file"))
        if active_file not in clean_files:
            active_file = primary_file

        active_tab = str(payload.get("active_editor_tab") or "tab-code").strip()
        if active_tab not in ("tab-code", "tab-wrap"):
            active_tab = "tab-code"

        raw_cur = payload.get("cursor") if isinstance(payload.get("cursor"), dict) else {}
        try:
            cur_line = max(0, int(raw_cur.get("line", 0)))
        except (TypeError, ValueError):
            cur_line = 0
        try:
            cur_ch = max(0, int(raw_cur.get("ch", 0)))
        except (TypeError, ValueError):
            cur_ch = 0

        now_ts = int(time.time())
        doc = {
            "version": 1,
            "updated_at": now_ts,
            "project_name": str(payload.get("project_name") or "AirLiftSketch").strip()[:120] or "AirLiftSketch",
            "project_path": str(payload.get("project_path") or "").strip()[:1024],
            "primary_file": primary_file,
            "active_file": active_file,
            "active_editor_tab": active_tab,
            "files": clean_files,
            "use_edited_preview": bool(payload.get("use_edited_preview", False)),
            "edited_preview_code": edited_preview,
            "board_fqbn": str(payload.get("board_fqbn") or "esp32:esp32:esp32").strip()[:160] or "esp32:esp32:esp32",
            "cursor": {"line": cur_line, "ch": cur_ch},
            "runtime_config": payload.get("runtime_config") if isinstance(payload.get("runtime_config"), dict) else None,
        }

        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        return doc


workspace_autosave = WorkspaceAutosaveManager(WORKSPACE_AUTOSAVE_PATH)
