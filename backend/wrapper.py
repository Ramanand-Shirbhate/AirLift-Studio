"""AirLift Studio v5 OTA wrapper engine: 5-slot runtime config, auto-detection, LED map & compile-time flags."""
import hashlib
import json
import os
import re
import secrets

from backend.config import (
    BUILD_CACHE_DIR,
    DEFAULT_FQBN,
    NET_MODE_IDS,
    NET_MODE_LABELS,
    TEMPLATE_VERSION,
)
from backend.ota_templates import ESP8266_CPP_TEMPLATE, MASTER_CPP_TEMPLATE
from backend.storage import get_sync_mode, normalize_fleet_id, prefs


def _build_cloud_manifest_tiers(fleet_id, device_id=None, owner_slot=None, owner_email=None):
    from backend.cloud import build_cloud_manifest_tiers
    return build_cloud_manifest_tiers(fleet_id, device_id=device_id, owner_slot=owner_slot, owner_email=owner_email)


def _build_cloud_manifest_urls(fleet_id, device_id=None, owner_slot=None, owner_email=None):
    from backend.cloud import build_cloud_manifest_urls
    return build_cloud_manifest_urls(fleet_id, device_id=device_id, owner_slot=owner_slot, owner_email=owner_email)


def _resolve_api_url(api_url):
    from backend.cloud import resolve_api_url
    return resolve_api_url(api_url)


# --- 5-SLOT MODULAR RUNTIME CONFIGURATION SCHEMA (v5) ---
DEFAULT_RUNTIME_CONFIG = {
    "connectivity_mode": "auto",       # "auto" | "offline" | "online"
    "offline_boot_mode": "instant",    # "instant" | "max_ram"
    "ping_mode": "interval",           # "none" | "interval"
    "ping_value": 30,                  # positive integer
    "ping_unit": "seconds",            # "seconds" | "minutes" | "hours" | "days" | "months"
    "deep_sleep": False,               # bool
    "enable_lan_ota": True,            # bool (UDP :53535 + HMAC nudges + LAN HTTP OTA)
    "enable_cloud_ota": True,          # bool (HTTPS + Root CAs + NTP)
    "enable_lan_serial": False,        # bool (TCP :2323 challenge-response)
    "enable_wan_serial": False,        # bool (Pinggy outbound WAN serial + status)
    "led_enabled": True,               # bool
    "led_pin": "auto",                 # "auto" or integer GPIO string
    "led_active_low": "auto",          # "auto" | "high" | "low"
}

PING_UNIT_SECONDS = {
    "seconds": 1,
    "minutes": 60,
    "hours": 3600,
    "days": 86400,
    "months": 2592000,  # 30 days
}


def _to_bool(val, default=False):
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
    return bool(default)


def normalize_runtime_config(raw=None):
    """Validates and normalizes a 5-slot runtime_config dictionary against defaults."""
    base = dict(DEFAULT_RUNTIME_CONFIG)
    if not isinstance(raw, dict):
        return base

    cm = str(raw.get("connectivity_mode", base["connectivity_mode"]) or "auto").strip().lower()
    base["connectivity_mode"] = cm if cm in ("auto", "offline", "online") else "auto"

    obm = str(raw.get("offline_boot_mode", base["offline_boot_mode"]) or "instant").strip().lower()
    base["offline_boot_mode"] = obm if obm in ("instant", "max_ram") else "instant"

    pm = str(raw.get("ping_mode", base["ping_mode"]) or "interval").strip().lower()
    base["ping_mode"] = pm if pm in ("none", "interval") else "interval"

    try:
        pv = int(raw.get("ping_value", base["ping_value"]))
    except (TypeError, ValueError):
        pv = 30
    base["ping_value"] = max(1, min(9999, pv))

    pu = str(raw.get("ping_unit", base["ping_unit"]) or "seconds").strip().lower()
    base["ping_unit"] = pu if pu in PING_UNIT_SECONDS else "seconds"

    base["deep_sleep"] = _to_bool(raw.get("deep_sleep"), False)
    base["enable_lan_ota"] = _to_bool(raw.get("enable_lan_ota"), True)
    base["enable_cloud_ota"] = _to_bool(raw.get("enable_cloud_ota"), True)
    base["enable_lan_serial"] = _to_bool(raw.get("enable_lan_serial"), False)
    base["enable_wan_serial"] = _to_bool(raw.get("enable_wan_serial"), False)
    base["led_enabled"] = _to_bool(raw.get("led_enabled"), True)

    lp = str(raw.get("led_pin", "auto") if raw.get("led_pin") is not None else "auto").strip().lower()
    if lp == "auto" or lp == "":
        base["led_pin"] = "auto"
    else:
        try:
            pin_num = int(lp)
            base["led_pin"] = str(pin_num) if 0 <= pin_num <= 48 else "auto"
        except (TypeError, ValueError):
            base["led_pin"] = "auto"

    lal = str(raw.get("led_active_low", "auto") or "auto").strip().lower()
    base["led_active_low"] = lal if lal in ("auto", "high", "low") else "auto"
    return base


def compute_ping_interval_seconds(cfg):
    """Returns uint64-safe interval seconds (0 when ping_mode == 'none')."""
    if cfg.get("ping_mode") == "none":
        return 0
    mult = PING_UNIT_SECONDS.get(cfg.get("ping_unit", "seconds"), 1)
    return max(5, int(cfg.get("ping_value", 30)) * mult)


def resolve_led_config(cfg, fqbn):
    """Board-aware safe LED pin mapping (ESP32-CAM uses GPIO 33 active LOW — NEVER GPIO 4 flash!)."""
    if not cfg.get("led_enabled", True):
        return (-1, 0, 0)
    fq = str(fqbn or DEFAULT_FQBN).lower()
    pin = -1
    active_low = 0
    use_rgb = 0

    if "esp32cam" in fq:
        pin = 33
        active_low = 1
    elif "esp8266" in fq:
        pin = 2
        active_low = 1
    elif any(k in fq for k in ("esp32s3", "esp32c3", "esp32s2")):
        pin = -1  # Resolved at compile time via #ifdef RGB_BUILTIN / LED_BUILTIN
        active_low = 0
        use_rgb = 1
    else:
        # Standard esp32:esp32:esp32 DevKit
        pin = 2
        active_low = 0

    raw_pin = str(cfg.get("led_pin", "auto")).strip().lower()
    if raw_pin != "auto":
        try:
            pin = int(raw_pin)
            use_rgb = 0
        except (TypeError, ValueError):
            pass

    raw_al = str(cfg.get("led_active_low", "auto")).strip().lower()
    if raw_al == "low":
        active_low = 1
    elif raw_al == "high":
        active_low = 0

    return (pin, active_low, use_rgb)


def resolve_boot_button_pin(fqbn):
    fq = str(fqbn or DEFAULT_FQBN).lower()
    if "esp32c3" in fq:
        return 9
    return 0


def apply_ota_partition(fqbn):
    """Ensures OTA-compatible partition / flash layout for ESP32, ESP32-CAM, and ESP8266 boards."""
    fqbn = (fqbn or DEFAULT_FQBN).strip()
    if "esp32:esp32:" in fqbn and "PartitionScheme" not in fqbn:
        return fqbn + ":PartitionScheme=min_spiffs"
    if "esp8266:esp8266:nodemcuv2" in fqbn and "eesz" not in fqbn:
        return fqbn + ":eesz=4M2M"
    if "esp8266:esp8266:generic" in fqbn and "eesz" not in fqbn:
        return fqbn + ":eesz=1M64"
    return fqbn


def get_board_build_dir(fqbn):
    """Returns a dedicated build cache directory per board FQBN so switching boards never wipes cached cores."""
    clean = re.sub(r'[^A-Za-z0-9_.-]', '_', str(fqbn or DEFAULT_FQBN))[:64]
    path = os.path.join(BUILD_CACHE_DIR, clean)
    os.makedirs(path, exist_ok=True)
    return path


RE_INCLUDES = re.compile(
    r'#include\s*[<"](WiFi\.h|ESP8266WiFi\.h|WiFiUdp\.h|WiFiClientSecure\.h|PubSubClient\.h|'
    r'HTTPClient\.h|ESP8266HTTPClient\.h|HTTPUpdate\.h|ESP8266httpUpdate\.h|ArduinoJson\.h)[>"]'
)
RE_CONFIGS = re.compile(
    r'^\s*(const\s+)?(char\s*\*|int|String)\s*'
    r'(ssid|password|api_url|api_base_url|auth_token|device_token|device_id|fleet_id|current_version|CURRENT_BUILD)\s*=.*;',
    re.MULTILINE,
)
RE_WIFI_BEGIN = re.compile(r'^\s*WiFi\.begin\(.*\);', re.MULTILINE)
RE_WIFI_MODE = re.compile(r'^\s*WiFi\.mode\(.*\);', re.MULTILINE)
RE_SERIAL_BEGIN = re.compile(r'^\s*Serial\.begin\(.*\);', re.MULTILINE)
RE_DELAY = re.compile(r'\bdelay\s*\(')
RE_WIFI_MODE_STA = re.compile(r'^\s*WiFi\.mode\(\s*WIFI_STA\s*\)\s*;', re.MULTILINE)

_NET_INCLUDE_RE = re.compile(
    r'#\s*include\s*[<"]('
    r'WiFi\.h|ESP8266WiFi\.h|WiFiClient[^>"]*|HTTPClient\.h|ESP8266HTTPClient\.h|'
    r'WebServer\.h|ESPAsyncWebServer\.h|PubSubClient\.h|Blynk[^>"]*|'
    r'ThingSpeak\.h|Firebase[^>"]*|esp_wifi\.h|WiFiMulti\.h|ESP8266WiFiMulti\.h|'
    r'WiFiUdp\.h|WiFiServer\.h|ESPmDNS\.h|ESP8266mDNS\.h'
    r')[>"]',
    re.IGNORECASE,
)
_NET_CALL_RE = re.compile(
    r'\b(WiFi|WiFiMulti|HTTPClient|WebServer|AsyncWebServer|PubSubClient|WiFiUDP|WiFiServer|MDNS)\s*[\.:]'
)


def strip_cpp_comments(code):
    code = re.sub(r'/\*.*?\*/', '', code, flags=re.DOTALL)
    return re.sub(r'//[^\n]*', '', code)


def detect_project_connectivity(user_code, extra_files=None, connectivity_mode="auto"):
    """Scans main sketch + companion files (comments stripped) for Wi-Fi / network usage."""
    sources = [("Sketch.ino", user_code or "")]
    if isinstance(extra_files, dict):
        for fname, content in extra_files.items():
            if str(fname).lower().endswith((".ino", ".pde", ".h", ".hpp", ".cpp", ".c")):
                sources.append((str(fname), str(content or "")))

    reasons = []
    seen = set()
    for fname, raw in sources:
        clean = strip_cpp_comments(raw)
        for m in _NET_INCLUDE_RE.finditer(clean):
            key = f"{fname}: #include <{m.group(1)}>"
            if key not in seen:
                seen.add(key)
                reasons.append(key)
        for m in _NET_CALL_RE.finditer(clean):
            key = f"{fname}: {m.group(1)} usage"
            if key not in seen:
                seen.add(key)
                reasons.append(key)

    detected = "online" if reasons else "offline"
    mode = str(connectivity_mode or "auto").strip().lower()
    if mode in ("offline", "online"):
        effective = mode
    else:
        effective = detected
    return {"detected": detected, "effective": effective, "reasons": reasons[:8]}


def analyze_wrapper_config(user_code, extra_files=None, runtime_config=None, fqbn=DEFAULT_FQBN, sync_mode=None):
    """Returns auto-detection, resolved #define flags, overlap warnings, and footprint tier."""
    cfg = normalize_runtime_config(runtime_config)
    active_sync_mode = str(sync_mode or get_sync_mode() or "cloud").lower()
    conn = detect_project_connectivity(user_code, extra_files, cfg["connectivity_mode"])
    is_offline = (conn["effective"] == "offline")
    ping_sec = compute_ping_interval_seconds(cfg)
    ping_enabled = 1 if (cfg["ping_mode"] == "interval" and ping_sec > 0) else 0
    led_pin, led_active_low, led_use_rgb = resolve_led_config(cfg, fqbn)

    flags = {
        "AIRLIFT_OFFLINE_PROJECT": 1 if is_offline else 0,
        "AIRLIFT_INSTANT_BOOT": 1 if cfg["offline_boot_mode"] == "instant" else 0,
        "AIRLIFT_PING_ENABLED": ping_enabled,
        "AIRLIFT_PING_INTERVAL_SEC": ping_sec,
        "AIRLIFT_DEEP_SLEEP": 1 if cfg["deep_sleep"] else 0,
        "AIRLIFT_ENABLE_LAN": 1 if cfg["enable_lan_ota"] else 0,
        "AIRLIFT_ENABLE_CLOUD": 1 if cfg["enable_cloud_ota"] else 0,
        "AIRLIFT_ENABLE_LAN_SERIAL": 1 if cfg["enable_lan_serial"] else 0,
        "AIRLIFT_ENABLE_WAN_SERIAL": 1 if cfg["enable_wan_serial"] else 0,
        "AIRLIFT_LED_ENABLED": 1 if cfg["led_enabled"] else 0,
        "AIRLIFT_LED_PIN": led_pin,
        "AIRLIFT_LED_ACTIVE_LOW": led_active_low,
        "AIRLIFT_LED_USE_RGB": led_use_rgb,
    }

    warnings = []
    if cfg["deep_sleep"] and (cfg["enable_lan_serial"] or cfg["enable_wan_serial"]):
        warnings.append("Deep Sleep is enabled — Live Serial only connects during awake Wi-Fi windows.")
    if is_offline and cfg["enable_lan_serial"]:
        warnings.append("Offline project shuts Wi-Fi off after OTA checks — LAN Serial (:2323) stays active only during the awake check window.")
    if is_offline and cfg["enable_wan_serial"]:
        warnings.append("Offline project shuts Wi-Fi off after OTA checks — WAN Serial (Pinggy) connects only when checking in.")
    if not cfg["enable_lan_ota"] and not cfg["enable_cloud_ota"]:
        warnings.append("Both LAN OTA and Cloud OTA are disabled — board won't pull updates unless WAN Serial triggers a check.")
    if not cfg["enable_cloud_ota"] and active_sync_mode == "cloud":
        warnings.append("Cloud OTA is disabled — boards won't pull Cloud builds.")
    if is_offline and cfg["ping_mode"] == "none":
        warnings.append("Periodic check is off — boards will only check for updates on power-cycle/reset.")
    if cfg["enable_wan_serial"] and not cfg["enable_cloud_ota"]:
        warnings.append("WAN Serial requires HTTPS/Root CAs to discover Pinggy sessions from Cloud Worker (TLS will be compiled in).")
    if cfg["deep_sleep"] and ping_sec > 0 and ping_sec < 60:
        warnings.append(f"Very short ping interval ({ping_sec}s) with Deep Sleep may drain battery quickly.")

    has_tls = bool(cfg["enable_cloud_ota"] or cfg["enable_wan_serial"])
    has_serial = bool(cfg["enable_lan_serial"] or cfg["enable_wan_serial"])
    if not has_tls and not has_serial and not cfg["enable_wan_serial"]:
        tier = "Featherweight"
    elif cfg["enable_wan_serial"] or (has_tls and cfg["enable_lan_ota"] and has_serial):
        tier = "Full"
    else:
        tier = "Balanced"

    return {
        "runtime_config": cfg,
        "connectivity": conn,
        "flags": flags,
        "warnings": warnings,
        "tier": tier,
    }


def extract_block(code, func_name):
    pattern = rf'void\s+{func_name}\s*\(\s*(void)?\s*\)\s*\{{'
    match = re.search(pattern, code)
    if not match:
        return "", code
    start_idx = match.end() - 1
    brace_count = 0
    end_idx = -1
    for i in range(start_idx, len(code)):
        if code[i] == '{':
            brace_count += 1
        elif code[i] == '}':
            brace_count -= 1
            if brace_count == 0:
                end_idx = i
                break
    if end_idx != -1:
        body = code[start_idx + 1:end_idx].strip()
        remaining = code[:match.start()] + code[end_idx + 1:]
        return body, remaining
    return "", code


def clean_duplicates_and_delays(code, net_mode=0):
    code = RE_INCLUDES.sub('', code)
    code = RE_CONFIGS.sub('// Removed duplicate config', code)
    code = RE_WIFI_BEGIN.sub('// WiFi.begin handled by template', code)
    if net_mode == 0:
        code = RE_WIFI_MODE.sub('// WiFi.mode handled by template', code)
    else:
        code = RE_WIFI_MODE_STA.sub('// WiFi.mode(WIFI_STA) handled by template', code)
    code = RE_SERIAL_BEGIN.sub('// Serial.begin handled by template', code)
    code = RE_DELAY.sub('smartDelay(', code)
    return code.strip()


def hoist_includes(code):
    """Moves top-level #include lines above the Serial->LAN/WAN mirror macro so library headers see the real Serial."""
    includes, rest, depth = [], [], 0
    for line in code.splitlines():
        s = line.strip()
        if re.match(r'#\s*(if|ifdef|ifndef)\b', s):
            depth += 1
        elif re.match(r'#\s*endif\b', s):
            depth = max(0, depth - 1)
        if depth == 0 and re.match(r'#\s*include\s*[<"][^>"\n]+[>"]\s*(//.*)?$', s):
            includes.append(s)
        else:
            rest.append(line)
    return "\n".join(dict.fromkeys(includes)), "\n".join(rest).strip()


def detect_net_mode(user_code, requested="auto"):
    """0 = Wi-Fi client, 1 = STA+AP together, 2 = OTA check at boot then AP only."""
    requested = (requested or "auto").lower()
    if requested in NET_MODE_IDS:
        return NET_MODE_IDS[requested]
    code = strip_cpp_comments(user_code or "")
    uses_softap = bool(re.search(r'WiFi\s*\.\s*softAP\s*\(', code)) or bool(re.search(r'WiFi\s*\.\s*mode\s*\(\s*WIFI_AP\s*\)', code))
    if not uses_softap:
        return 0
    wants_sta_too = bool(re.search(r'WIFI_AP_STA|WiFi\s*\.\s*begin\s*\(|HTTPClient|WiFiClient|WL_CONNECTED', code))
    return 1 if wants_sta_too else 2


def cpp_str(value):
    s = str(value if value is not None else "")
    s = s.replace('\\', '\\\\').replace('"', '\\"').replace('\r', '\\r').replace('\n', '\\n')
    return s


def get_wrapper_options(data=None):
    data = data or {}

    def pick(key):
        v = data.get(key)
        return prefs.get(key) if v in (None, "") else v

    def to_int(v, lo, hi, dflt):
        try:
            return max(lo, min(hi, int(v)))
        except Exception:
            return dflt

    mirror = pick("serial_mirror")
    if isinstance(mirror, str):
        mirror = mirror.strip().lower() in ("1", "true", "yes", "on")
    rc = data.get("runtime_config")
    if not isinstance(rc, dict):
        saved_rc = prefs.get("runtime_config")
        rc = dict(saved_rc) if isinstance(saved_rc, dict) else dict(DEFAULT_RUNTIME_CONFIG)
        # Honor legacy top-level overrides if caller didn't pass runtime_config
        if data.get("poll_seconds") not in (None, ""):
            ps = to_int(data.get("poll_seconds"), 0, 3600, 30)
            rc["ping_mode"] = "none" if ps == 0 else "interval"
            rc["ping_value"] = max(5, ps) if ps > 0 else 30
            rc["ping_unit"] = "seconds"
        if data.get("serial_mirror") not in (None, ""):
            rc["enable_lan_serial"] = bool(mirror)
    return {
        "poll_seconds": to_int(pick("poll_seconds"), 0, 3600, 30),
        "ap_window_min": to_int(pick("ap_window_min"), 0, 1440, 10),
        "net_mode": str(pick("net_mode") or "auto").lower(),
        "serial_mirror": bool(mirror),
        "runtime_config": normalize_runtime_config(rc),
    }


def generate_wrapped_code(ssid, passw, api_url, topic, user_code, build_num=0, device_token=None,
                          opts=None, provision=False, device_id=None, fleet_id=None, fqbn=DEFAULT_FQBN,
                          update_wifi=None, runtime_config=None, extra_files=None):
    """Builds the final v5 modular .ino with compile-time #if feature stripping."""
    opts = opts or get_wrapper_options()
    cfg = normalize_runtime_config(runtime_config if isinstance(runtime_config, dict) else opts.get("runtime_config"))
    if provision:
        # Provisioning bootloader must always stay online for LAN discovery/nudges and Cloud polling
        cfg["connectivity_mode"] = "online"
    user_code = user_code or ""
    net_mode = detect_net_mode(user_code, opts.get("net_mode"))
    conn = detect_project_connectivity(user_code, extra_files, cfg["connectivity_mode"])
    is_offline = (not provision) and (conn["effective"] == "offline") and (net_mode == 0)

    ping_sec = compute_ping_interval_seconds(cfg)
    ping_enabled = 1 if (cfg["ping_mode"] == "interval" and ping_sec > 0) else 0
    led_pin, led_active_low, led_use_rgb = resolve_led_config(cfg, fqbn)
    boot_btn_pin = resolve_boot_button_pin(fqbn)

    user_loop, remaining = extract_block(user_code, "loop")
    user_setup, user_globals = extract_block(remaining, "setup")
    user_globals = clean_duplicates_and_delays(user_globals, net_mode)
    user_setup = clean_duplicates_and_delays(user_setup, net_mode)
    user_loop = clean_duplicates_and_delays(user_loop, net_mode)
    user_includes, user_globals = hoist_includes(user_globals)

    if provision:
        ident_fleet = fleet_id or "DefaultFleet"
        ident_device = device_id or "node_1"
        ident_token = device_token or f"dt_{secrets.token_hex(8)}"
        should_update_wifi = True
    else:
        ident_fleet, ident_device, ident_token = "", "", ""
        should_update_wifi = bool(update_wifi) if update_wifi is not None else False

    embed_ssid = ssid if should_update_wifi else ""
    embed_pass = passw if should_update_wifi else ""

    target_fleet_for_cloud = normalize_fleet_id(ident_fleet or (topic.split("/")[0] if topic and "/" in topic else "DefaultFleet"))
    target_device_for_cloud = ident_device or (topic.split("/")[2] if topic and "/devices/" in topic else None)
    cloud_global_manifest, cloud_fleet_manifest, cloud_dev_manifest = _build_cloud_manifest_tiers(
        target_fleet_for_cloud, target_device_for_cloud
    )

    values = {
        "AIRLIFT_OFFLINE_PROJECT": "1" if is_offline else "0",
        "AIRLIFT_INSTANT_BOOT": "1" if cfg["offline_boot_mode"] == "instant" else "0",
        "AIRLIFT_PING_ENABLED": str(ping_enabled),
        "AIRLIFT_PING_INTERVAL_SEC": str(ping_sec),
        "AIRLIFT_DEEP_SLEEP": "1" if cfg["deep_sleep"] else "0",
        "AIRLIFT_ENABLE_LAN": "1" if cfg["enable_lan_ota"] else "0",
        "AIRLIFT_ENABLE_CLOUD": "1" if cfg["enable_cloud_ota"] else "0",
        "AIRLIFT_ENABLE_LAN_SERIAL": "1" if cfg["enable_lan_serial"] else "0",
        "AIRLIFT_ENABLE_WAN_SERIAL": "1" if cfg["enable_wan_serial"] else "0",
        "AIRLIFT_LED_ENABLED": "1" if cfg["led_enabled"] else "0",
        "AIRLIFT_LED_PIN": str(led_pin),
        "AIRLIFT_LED_ACTIVE_LOW": str(led_active_low),
        "AIRLIFT_LED_USE_RGB": str(led_use_rgb),
        "AIRLIFT_BOOT_BTN_PIN": str(boot_btn_pin),
        "WIFI_SSID": cpp_str(embed_ssid),
        "WIFI_PASS": cpp_str(embed_pass),
        "UPDATE_WIFI": "1" if should_update_wifi else "0",
        "API_BASE_URL": cpp_str(_resolve_api_url(api_url)),
        "CLOUD_GLOBAL_MANIFEST_URL": cpp_str(cloud_global_manifest),
        "CLOUD_MANIFEST_URL": cpp_str(cloud_fleet_manifest),
        "CLOUD_DEVICE_MANIFEST_URL": cpp_str(cloud_dev_manifest),
        "FLEET_ID": cpp_str(ident_fleet),
        "DEVICE_ID": cpp_str(ident_device),
        "DEVICE_TOKEN": cpp_str(ident_token),
        "CURRENT_BUILD": str(int(build_num)),
        "FORCE_IDENTITY": "1" if provision else "0",
        "NET_MODE": str(net_mode),
        "AP_WINDOW_MIN": str(int(opts.get("ap_window_min", 10))),
        "WIFI_ATTEMPTS": "27" if net_mode == 0 else "20",
        "USER_INCLUDES": user_includes,
        "USER_GLOBALS": user_globals,
        "USER_SETUP": user_setup,
        "USER_LOOP": user_loop,
    }

    active_template = ESP8266_CPP_TEMPLATE if "esp8266" in str(fqbn).lower() else MASTER_CPP_TEMPLATE
    return re.sub(r'\{([A-Z0-9_]+)\}', lambda m: str(values.get(m.group(1), m.group(0))), active_template)


def build_firmware_source(data):
    """Returns (code, hash, info) including custom-edited preview code, runtime_config, or companion files."""
    data = data or {}
    fqbn = apply_ota_partition(data.get('fqbn', DEFAULT_FQBN))
    opts = get_wrapper_options(data)
    cfg = opts["runtime_config"]
    extra_files = data.get('extra_files') if isinstance(data.get('extra_files'), dict) else {}
    use_custom = bool(data.get('use_custom_wrapped'))
    wrapped_override = data.get('wrapped_code')
    if use_custom and isinstance(wrapped_override, str) and wrapped_override.strip():
        code = wrapped_override
        extra_blob = json.dumps(extra_files, sort_keys=True)
        digest = hashlib.sha256(("CUSTOM|" + fqbn + "|" + code + "|" + extra_blob).encode("utf-8")).hexdigest()
        return code, digest, {
            "net_mode": detect_net_mode(code, opts.get("net_mode")),
            "auto": False,
            "opts": opts,
            "fqbn": fqbn,
            "extra_files": extra_files,
            "custom_wrapped": True,
            "runtime_config": cfg,
        }
    update_wifi_raw = data.get("update_wifi")
    if isinstance(update_wifi_raw, str):
        update_wifi = update_wifi_raw.strip().lower() in ("1", "true", "yes", "on")
    else:
        update_wifi = bool(update_wifi_raw) if update_wifi_raw is not None else False
    code = generate_wrapped_code(
        data.get('ssid'), data.get('pass'), data.get('api_url'), data.get('topic'),
        data.get('code'), build_num=0, opts=opts, fqbn=fqbn,
        update_wifi=update_wifi, runtime_config=cfg, extra_files=extra_files,
    )
    extra_blob = json.dumps(extra_files, sort_keys=True)
    cfg_blob = json.dumps(cfg, sort_keys=True)
    digest = hashlib.sha256((TEMPLATE_VERSION + "|" + fqbn + "|" + cfg_blob + "|" + code + "|" + extra_blob).encode("utf-8")).hexdigest()
    net_mode = detect_net_mode(data.get('code') or "", opts.get("net_mode"))
    return code, digest, {
        "net_mode": net_mode,
        "auto": (opts.get("net_mode") or "auto") == "auto",
        "opts": opts,
        "fqbn": fqbn,
        "extra_files": extra_files,
        "custom_wrapped": False,
        "runtime_config": cfg,
    }
