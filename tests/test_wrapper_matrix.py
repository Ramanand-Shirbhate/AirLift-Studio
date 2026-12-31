"""Matrix tests for generate_wrapped_code() and analyze_wrapper_config() across ESP32 & ESP8266 presets."""
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="airlift_wrap_test_")
os.environ["AIRLIFT_DATA_DIR"] = _TEST_DATA_DIR

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import wrapper

SAMPLE_SKETCH = """
void setup() {
  Serial.begin(115200);
  pinMode(2, OUTPUT);
}
void loop() {
  digitalWrite(2, HIGH);
  delay(500);
  digitalWrite(2, LOW);
  delay(500);
}
"""

ONLINE_SKETCH = """
#include <WiFi.h>
void setup() {
  WiFi.begin("ssid", "pass");
}
void loop() {}
"""

PRESETS = {
    "provisioning": {
        "provision": True,
        "code": SAMPLE_SKETCH,
        "cfg": {"connectivity_mode": "offline", "offline_boot_mode": "instant", "enable_lan_ota": True, "enable_cloud_ota": True},
        "expect": {"AIRLIFT_OFFLINE_PROJECT": "0", "AIRLIFT_FORCE_IDENTITY": "1"},
    },
    "online": {
        "provision": False,
        "code": ONLINE_SKETCH,
        "cfg": {"connectivity_mode": "online", "enable_lan_ota": True, "enable_cloud_ota": True, "ping_mode": "interval", "ping_value": 30, "ping_unit": "seconds"},
        "expect": {"AIRLIFT_OFFLINE_PROJECT": "0", "AIRLIFT_ENABLE_LAN": "1", "AIRLIFT_ENABLE_CLOUD": "1"},
    },
    "offline_max_ram": {
        "provision": False,
        "code": SAMPLE_SKETCH,
        "cfg": {"connectivity_mode": "offline", "offline_boot_mode": "max_ram", "enable_lan_ota": True, "enable_cloud_ota": True, "ping_mode": "interval", "ping_value": 1, "ping_unit": "hours"},
        "expect": {"AIRLIFT_OFFLINE_PROJECT": "1", "AIRLIFT_INSTANT_BOOT": "0", "AIRLIFT_PING_ENABLED": "1", "AIRLIFT_PING_INTERVAL_SEC": "3600ULL"},
    },
    "offline_instant_boot": {
        "provision": False,
        "code": SAMPLE_SKETCH,
        "cfg": {"connectivity_mode": "offline", "offline_boot_mode": "instant", "enable_lan_ota": True, "enable_cloud_ota": True},
        "expect": {"AIRLIFT_OFFLINE_PROJECT": "1", "AIRLIFT_INSTANT_BOOT": "1"},
    },
    "deep_sleep": {
        "provision": False,
        "code": SAMPLE_SKETCH,
        "cfg": {"connectivity_mode": "offline", "deep_sleep": True, "enable_lan_ota": False, "enable_cloud_ota": True, "ping_mode": "interval", "ping_value": 1, "ping_unit": "days"},
        "expect": {"AIRLIFT_DEEP_SLEEP": "1", "AIRLIFT_ENABLE_LAN": "0", "AIRLIFT_ENABLE_CLOUD": "1", "AIRLIFT_PING_INTERVAL_SEC": "86400ULL"},
    },
    "lan_only": {
        "provision": False,
        "code": SAMPLE_SKETCH,
        "cfg": {"connectivity_mode": "online", "enable_lan_ota": True, "enable_cloud_ota": False, "enable_lan_serial": True, "enable_wan_serial": False},
        "expect": {"AIRLIFT_ENABLE_LAN": "1", "AIRLIFT_ENABLE_CLOUD": "0", "AIRLIFT_ENABLE_LAN_SERIAL": "1", "AIRLIFT_ENABLE_WAN_SERIAL": "0"},
    },
    "cloud_only": {
        "provision": False,
        "code": SAMPLE_SKETCH,
        "cfg": {"connectivity_mode": "online", "enable_lan_ota": False, "enable_cloud_ota": True, "enable_lan_serial": False, "enable_wan_serial": True},
        "expect": {"AIRLIFT_ENABLE_LAN": "0", "AIRLIFT_ENABLE_CLOUD": "1", "AIRLIFT_ENABLE_LAN_SERIAL": "0", "AIRLIFT_ENABLE_WAN_SERIAL": "1"},
    },
}

TARGETS = [
    ("esp32", "esp32:esp32:esp32"),
    ("esp8266", "esp8266:esp8266:nodemcuv2"),
]


def tearDownModule():
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


def _mock_tiers(fleet_id, device_id=None, **kw):
    g = "https://worker.example.com/users/sub1/DefaultFleet/manifest.json"
    f = "" if (not fleet_id or fleet_id == "DefaultFleet") else f"https://worker.example.com/users/sub1/{fleet_id}/manifest.json"
    d = f"https://worker.example.com/users/sub1/devices/{device_id}/manifest.json" if device_id else ""
    return g, f, d


class TestWrapperMatrix(unittest.TestCase):
    def _assert_define(self, code, name, expected):
        m = re.search(rf'#define\s+{re.escape(name)}\s+(\S+)', code)
        if m:
            self.assertEqual(m.group(1), expected, f"{name} mismatch")
        else:
            m2 = re.search(rf'static const int\s+{re.escape(name)}\s*=\s*(\S+);', code)
            self.assertIsNotNone(m2, f"Missing {name} define/const")
            self.assertEqual(m2.group(1), expected, f"{name} mismatch")

    def test_matrix_all_modes_esp32_and_esp8266(self):
        with patch.object(wrapper, "_build_cloud_manifest_tiers", side_effect=_mock_tiers):
            for arch, fqbn in TARGETS:
                for preset_name, spec in PRESETS.items():
                    with self.subTest(arch=arch, preset=preset_name):
                        out = wrapper.generate_wrapped_code(
                            "MyWiFi", "SecretPass", "http://192.168.1.5:5050",
                            "FleetA/devices/esp_1/update", spec["code"],
                            build_num=105, device_token="dt_test1234",
                            provision=spec["provision"], device_id="esp_1", fleet_id="FleetA",
                            fqbn=fqbn, runtime_config=spec["cfg"],
                        )
                        for k, v in spec["expect"].items():
                            self._assert_define(out, k, v)

                        # Security invariants & LAN fallback polling
                        self.assertNotIn("setInsecure(", out)
                        self.assertIn('http.setTimeout(url.startsWith("https://") ? 8000 : 3000);', out)
                        self.assertIn("::Serial.print(airlift_running_build());", out)
                        if arch == "esp32":
                            self.assertIn("WIFEY_ROOT_CA_BUNDLE", out)
                            self.assertIn("ESP_OTA_IMG_PENDING_VERIFY", out)
                            self.assertIn('g_cloud_global = "";\n    g_prefs.putString("cloud_global", "");', out)
                            self.assertIn('g_cloud_fl = "";\n    g_prefs.putString("cloud_fl", "");', out)
                            self.assertIn('g_cloud_dev = "";\n    g_prefs.putString("cloud_dev", "");', out)
                            self.assertIn("String lan_base = server_override.length() ? server_override : g_api_base;", out)
                            self.assertIn('if (lan_base.startsWith("http://") || lan_base.startsWith("https://"))', out)
                            self.assertIn('url_labels[url_count] = "All Nodes"; urls[url_count++] = g_cloud_global;', out)
                            self.assertLess(out.index("urls[url_count++] = g_cloud_global;"), out.index("urls[url_count++] = g_cloud_fl;"))
                            self.assertLess(out.index("urls[url_count++] = g_cloud_fl;"), out.index("urls[url_count++] = g_cloud_dev;"))
                        else:
                            self.assertIn("setTrustAnchors", out)
                            self.assertIn("g_ee.pending_build > 0 ? g_ee.pending_build", out)
                            self.assertIn("else if (AIRLIFT_FORCE_IDENTITY) { g_ee.cloud_global[0] = '\\0'; dirty = true; }", out)
                            self.assertIn("else if (AIRLIFT_FORCE_IDENTITY) { g_ee.cloud_fl[0] = '\\0'; dirty = true; }", out)
                            self.assertIn("else if (AIRLIFT_FORCE_IDENTITY) { g_ee.cloud_dev[0] = '\\0'; dirty = true; }", out)
                            self.assertIn("String lan_base = server_override.length() ? server_override : String(g_ee.api_base);", out)
                            self.assertIn('if (lan_base.startsWith("http://") || lan_base.startsWith("https://"))', out)
                            self.assertIn('url_labels[uc] = "All Nodes"; urls[uc++] = String(g_ee.cloud_global);', out)
                            self.assertLess(out.index("urls[uc++] = String(g_ee.cloud_global);"), out.index("urls[uc++] = String(g_ee.cloud_fl);"))
                            self.assertLess(out.index("urls[uc++] = String(g_ee.cloud_fl);"), out.index("urls[uc++] = String(g_ee.cloud_dev);"))

                        # Strict '>' tie-breaker check (never '>=')
                        self.assertIn("if (tb > best_tb)", out)
                        self.assertIn("if (best_tb > current_ref)", out)

                        # 3-tier manifest constants populated
                        self.assertIn('AIRLIFT_CFG_CLOUD_GLOBAL  = "https://worker.example.com/users/sub1/DefaultFleet/manifest.json"', out)
                        self.assertIn('AIRLIFT_CFG_CLOUD_FL      = "https://worker.example.com/users/sub1/FleetA/manifest.json"', out)
                        self.assertIn('AIRLIFT_CFG_CLOUD_DEV     = "https://worker.example.com/users/sub1/devices/esp_1/manifest.json"', out)

    def test_default_fleet_emits_empty_custom_fleet_url(self):
        with patch.object(wrapper, "_build_cloud_manifest_tiers", side_effect=_mock_tiers):
            for arch, fqbn in TARGETS:
                out = wrapper.generate_wrapped_code(
                    "MyWiFi", "SecretPass", "http://192.168.1.5:5050",
                    "DefaultFleet/devices/solo/update", SAMPLE_SKETCH,
                    build_num=100, device_token="dt_solo",
                    provision=True, device_id="solo", fleet_id="DefaultFleet", fqbn=fqbn,
                )
                self.assertIn('AIRLIFT_CFG_CLOUD_GLOBAL  = "https://worker.example.com/users/sub1/DefaultFleet/manifest.json"', out)
                self.assertIn('AIRLIFT_CFG_CLOUD_FL      = ""', out)
                self.assertIn('AIRLIFT_CFG_CLOUD_DEV     = "https://worker.example.com/users/sub1/devices/solo/manifest.json"', out)

    def test_preflight_warnings(self):
        # Cloud OTA disabled while Studio is in Cloud Sync mode
        r1 = wrapper.analyze_wrapper_config(
            SAMPLE_SKETCH,
            runtime_config={"connectivity_mode": "online", "enable_lan_ota": True, "enable_cloud_ota": False},
            sync_mode="cloud",
        )
        self.assertTrue(any("Cloud OTA is disabled" in w for w in r1["warnings"]), f"warnings: {r1['warnings']}")

        # No false Cloud warning in LAN sync mode
        r2 = wrapper.analyze_wrapper_config(
            SAMPLE_SKETCH,
            runtime_config={"connectivity_mode": "online", "enable_lan_ota": True, "enable_cloud_ota": False},
            sync_mode="lan",
        )
        self.assertFalse(any("Cloud OTA is disabled" in w for w in r2["warnings"]), f"unexpected warning: {r2['warnings']}")

        # Offline project with periodic check disabled (ping_mode == 'none')
        r3 = wrapper.analyze_wrapper_config(
            SAMPLE_SKETCH,
            runtime_config={"connectivity_mode": "offline", "ping_mode": "none", "enable_lan_ota": True, "enable_cloud_ota": True},
            sync_mode="cloud",
        )
        self.assertTrue(any("Periodic check is off" in w for w in r3["warnings"]), f"warnings: {r3['warnings']}")


if __name__ == "__main__":
    unittest.main()
