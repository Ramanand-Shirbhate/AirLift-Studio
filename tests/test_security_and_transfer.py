"""Automated security, gatekeeper, ZIP hardening, offline backup, and v4 protocol tests for AirLift Studio."""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Isolate test data directory so running tests never mutates real user databases
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="airlift_v4_test_")
os.environ["AIRLIFT_DATA_DIR"] = _TEST_DATA_DIR

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import app as app_mod
from backend import config, network_lan, security, state, updater
from backend.routes.ota_routes import decrypt_device_backup, encrypt_device_backup
from backend.storage import db


class TestAirLiftV4Security(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = app_mod.app.test_client()
        cls.dev_id = "test_node_v4"
        cls.dev_token = "dt_0123456789abcdef"
        db.create_fleet("TestFleet", target_build=105, firmware_url="")
        db.register_or_update_device(cls.dev_id, "TestFleet", device_token=cls.dev_token, current_build=100)

    def _tok_headers(self):
        return {"X-AirLift-Token": state.SESSION_TOKEN}

    # --- 1. Port 5050 Flask before_request gatekeeper ---
    def test_gatekeeper_blocks_remote_admin_settings(self):
        r = self.client.get("/api/settings", environ_overrides={"REMOTE_ADDR": "192.168.1.50"})
        self.assertEqual(r.status_code, 403)

    def test_gatekeeper_blocks_remote_admin_db(self):
        r = self.client.get("/api/db", environ_overrides={"REMOTE_ADDR": "10.0.0.22"})
        self.assertEqual(r.status_code, 403)

    def test_gatekeeper_blocks_remote_even_with_token(self):
        r = self.client.get(
            "/api/db",
            headers=self._tok_headers(),
            environ_overrides={"REMOTE_ADDR": "192.168.1.50"},
        )
        self.assertEqual(r.status_code, 403)

    def test_gatekeeper_blocks_localhost_without_session_token(self):
        self.assertEqual(
            self.client.get("/api/settings", environ_overrides={"REMOTE_ADDR": "127.0.0.1"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/db", environ_overrides={"REMOTE_ADDR": "127.0.0.1"}).status_code,
            403,
        )

    def test_gatekeeper_allows_localhost_with_session_token(self):
        r_db = self.client.get(
            "/api/db",
            headers=self._tok_headers(),
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_db.status_code, 200)
        r_settings = self.client.get(
            "/api/settings",
            headers=self._tok_headers(),
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_settings.status_code, 200)

    def test_manifest_allows_lan_with_valid_device_token(self):
        r = self.client.get(
            f"/api/manifest?fleet=TestFleet&device={self.dev_id}&build=100",
            headers={"Authorization": f"Bearer {self.dev_token}"},
            environ_overrides={"REMOTE_ADDR": "192.168.1.77"},
        )
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body["target_build"], 105)
        self.assertIn("sha256", body)

    def test_manifest_blocks_lan_without_or_wrong_device_token(self):
        r_none = self.client.get(
            f"/api/manifest?fleet=TestFleet&device={self.dev_id}&build=100",
            environ_overrides={"REMOTE_ADDR": "192.168.1.77"},
        )
        self.assertEqual(r_none.status_code, 401)
        r_bad = self.client.get(
            f"/api/manifest?fleet=TestFleet&device={self.dev_id}&build=100",
            headers={"Authorization": "Bearer dt_wrongwrongwrong"},
            environ_overrides={"REMOTE_ADDR": "192.168.1.77"},
        )
        self.assertEqual(r_bad.status_code, 401)

    def test_lan_firmware_requires_bearer_token(self):
        r = self.client.get(
            "/api/lan/firmware/missing.bin",
            environ_overrides={"REMOTE_ADDR": "192.168.1.77"},
        )
        self.assertEqual(r.status_code, 401)

    # --- 2. Encrypted .airlift-backup export / import round-trip ---
    def test_encrypted_backup_round_trip_and_wrong_passphrase(self):
        payload = {
            "fleets": {"LabFleet": {"target_build": 112, "firmware_url": ""}},
            "devices": {"esp_lab_1": {"fleet": "LabFleet", "device_token": "dt_abcdef0123456789", "current_build": 111}},
        }
        env = encrypt_device_backup(payload, "CorrectHorse99!")
        self.assertEqual(env["format"], "airlift-device-backup")
        self.assertEqual(env["version"], 1)
        self.assertNotIn("dt_abcdef0123456789", json.dumps(env))

        dec = decrypt_device_backup(env, "CorrectHorse99!")
        self.assertEqual(dec["devices"]["esp_lab_1"]["device_token"], "dt_abcdef0123456789")

        with self.assertRaises(Exception):
            decrypt_device_backup(env, "WrongPassphrase!")

    def test_backup_endpoints_round_trip(self):
        r_exp = self.client.post(
            "/api/devices/export",
            json={"passphrase": "StrongPassword!"},
            headers=self._tok_headers(),
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_exp.status_code, 200)
        exp_data = r_exp.get_json()
        self.assertTrue(exp_data["ok"])
        envelope = exp_data["backup"]

        r_bad = self.client.post(
            "/api/devices/import",
            json={"backup": envelope, "passphrase": "nope"},
            headers=self._tok_headers(),
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_bad.status_code, 400)

        r_ok = self.client.post(
            "/api/devices/import",
            json={"backup": envelope, "passphrase": "StrongPassword!"},
            headers=self._tok_headers(),
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(r_ok.get_json()["ok"])

    # --- 3. ZIP library validator ---
    def test_zip_validator_blocks_traversal(self):
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            zp = tf.name
        try:
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("../evil.txt", "pwned")
            ok, err = security.safe_zip_inspect(zp)
            self.assertFalse(ok)
            self.assertIn("traversal", err.lower())
        finally:
            os.remove(zp)

    def test_zip_validator_blocks_executable(self):
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            zp = tf.name
        try:
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("MyLib/installer.exe", b"MZ123")
            ok, err = security.safe_zip_inspect(zp)
            self.assertFalse(ok)
            self.assertIn("executable", err.lower())
        finally:
            os.remove(zp)

    def test_zip_validator_allows_valid_arduino_library(self):
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            zp = tf.name
        try:
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("CoolSensor/library.properties", "name=CoolSensor\nversion=1.0.0\n")
                zf.writestr("CoolSensor/src/CoolSensor.h", "#pragma once\n")
            ok, err = security.safe_zip_inspect(zp)
            self.assertTrue(ok, msg=err)
        finally:
            os.remove(zp)

    # --- 4. v4 Cryptographic Protocol Helpers (Beacon Hash, HMAC Nudge, Wireless Serial Auth) ---
    def test_hashed_beacon_matching_contains_no_raw_token(self):
        th = security.hash_beacon_token(self.dev_token)
        self.assertEqual(th, hashlib.sha256(f"beacon:{self.dev_token}".encode("utf-8")).hexdigest())
        self.assertNotIn(self.dev_token, th)
        reg = network_lan._find_device_by_beacon_hash(self.dev_id, th)
        self.assertIsNotNone(reg)
        self.assertIsNone(network_lan._find_device_by_beacon_hash(self.dev_id, "0" * 64))

    def test_hmac_udp_nudge_sign_and_verify(self):
        pkt = security.build_signed_udp_nudge_packet(self.dev_token, self.dev_id, "http://192.168.1.10:5050")
        self.assertEqual(pkt["v"], 4)
        self.assertTrue(security.verify_udp_nudge(self.dev_token, pkt["device_id"], pkt["server"], pkt["nonce"], pkt["sig"]))
        # Tampered server URL fails verification
        self.assertFalse(security.verify_udp_nudge(self.dev_token, pkt["device_id"], "http://evil.com:5050", pkt["nonce"], pkt["sig"]))
        # Wrong device token fails verification
        self.assertFalse(security.verify_udp_nudge("dt_wrong", pkt["device_id"], pkt["server"], pkt["nonce"], pkt["sig"]))
        # RFC1918 LAN IP validator
        self.assertTrue(security.is_private_lan_ipv4("192.168.1.10"))
        self.assertTrue(security.is_private_lan_ipv4("10.0.0.5"))
        self.assertTrue(security.is_private_lan_ipv4("172.16.4.2"))
        self.assertFalse(security.is_private_lan_ipv4("8.8.8.8"))

    def test_wserial_challenge_response_hmac(self):
        nonce = "deadbeefcafebabe"
        resp = security.compute_wserial_auth(self.dev_token, nonce)
        self.assertTrue(security.verify_wserial_auth(self.dev_token, nonce, resp))
        self.assertFalse(security.verify_wserial_auth("dt_other", nonce, resp))
        self.assertFalse(security.verify_wserial_auth(self.dev_token, "0000000000000000", resp))

    # --- 5. Config & Template v4 sanity checks ---
    def test_template_version_and_no_setinsecure(self):
        self.assertEqual(config.TEMPLATE_VERSION, "5")
        tpl_path = os.path.join(ROOT, "backend", "ota_templates.py")
        with open(tpl_path, "r", encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("setInsecure", src)
        self.assertIn("esp_ota_mark_app_valid_cancel_rollback", src)
        self.assertIn("AIRLIFT_CHALLENGE ", src)

    def test_updater_sha256sums_parser_and_platform_assets(self):
        sample = (
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa  AirLift_Studio-windows-x64.exe\n"
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb  AirLift_Studio-linux-x64.tar.gz\n"
        )
        self.assertEqual(updater.parse_sha256sums(sample, "AirLift_Studio-windows-x64.exe"), "a" * 64)
        self.assertEqual(updater.parse_sha256sums(sample, "missing.bin"), "")
        assets = [
            {"name": "AirLift_Studio-windows-x64.exe", "size": 10},
            {"name": "AirLift_Studio-linux-x64.tar.gz", "size": 10},
            {"name": "AirLift_Studio-macos-arm64.zip", "size": 10},
        ]
        self.assertEqual(updater._select_platform_asset(assets, "windows", "x64")["name"], "AirLift_Studio-windows-x64.exe")
        self.assertEqual(updater._select_platform_asset(assets, "linux", "x64")["name"], "AirLift_Studio-linux-x64.tar.gz")
        self.assertEqual(updater._select_platform_asset(assets, "macos", "arm64")["name"], "AirLift_Studio-macos-arm64.zip")

    def test_workspace_autosave_round_trip_and_limits(self):
        # Requires SESSION_TOKEN on localhost
        r_no_tok = self.client.get("/api/workspace/autosave", environ_base={"REMOTE_ADDR": "127.0.0.1"})
        self.assertEqual(r_no_tok.status_code, 403)
        r_post_no_tok = self.client.post(
            "/api/workspace/autosave",
            json={"files": {"Sketch.ino": "void setup(){}"}},
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_post_no_tok.status_code, 403)

        headers = {"X-AirLift-Token": state.SESSION_TOKEN}
        # Save multi-file sketch + active tab + board + cursor
        payload = {
            "project_name": "SensorNode",
            "primary_file": "SensorNode.ino",
            "active_file": "config.h",
            "active_editor_tab": "tab-wrap",
            "files": {
                "SensorNode.ino": '#include "config.h"\nvoid setup(){}\nvoid loop(){}\n',
                "config.h": "#define WIFI_TIMEOUT 10000\n",
            },
            "use_edited_preview": True,
            "edited_preview_code": "// custom wrapped\n",
            "board_fqbn": "esp32:esp32:esp32s3",
            "cursor": {"line": 1, "ch": 8},
        }
        r_save = self.client.post(
            "/api/workspace/autosave",
            json=payload,
            headers=headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_save.status_code, 200)
        self.assertTrue(r_save.get_json().get("ok"))

        # Retrieve and verify every field persisted
        r_get = self.client.get(
            "/api/workspace/autosave",
            headers=headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_get.status_code, 200)
        body = r_get.get_json()
        self.assertTrue(body.get("exists"))
        ws = body["workspace"]
        self.assertEqual(ws["primary_file"], "SensorNode.ino")
        self.assertEqual(ws["active_file"], "config.h")
        self.assertEqual(ws["active_editor_tab"], "tab-wrap")
        self.assertEqual(ws["board_fqbn"], "esp32:esp32:esp32s3")
        self.assertTrue(ws["use_edited_preview"])
        self.assertEqual(ws["cursor"], {"line": 1, "ch": 8})
        self.assertIn("config.h", ws["files"])

        # Reject > 50 files
        too_many = {f"f{i}.h": "//" for i in range(51)}
        r_many = self.client.post(
            "/api/workspace/autosave",
            json={"files": too_many},
            headers=headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_many.status_code, 400)

        # Reject > 5 MB total payload
        big = {"Sketch.ino": "A" * (5 * 1024 * 1024 + 1024)}
        r_big = self.client.post(
            "/api/workspace/autosave",
            json={"files": big},
            headers=headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_big.status_code, 400)

        # Reject path traversal filename
        r_trav = self.client.post(
            "/api/workspace/autosave",
            json={"files": {"../evil.ino": "bad"}},
            headers=headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r_trav.status_code, 400)

    def test_desktop_ico_9_dpi_sizes_and_transparent_inapp_svg(self):
        import io
        import struct
        from PIL import Image

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        icons_dir = os.path.join(repo_root, "frontend", "static", "icons")
        ico_path = os.path.join(icons_dir, "airlift.ico")
        svg_path = os.path.join(icons_dir, "airlift.svg")
        self.assertTrue(os.path.isfile(ico_path))
        self.assertTrue(os.path.isfile(svg_path))

        with open(ico_path, "rb") as f:
            data = f.read()
        reserved, ico_type, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual(reserved, 0)
        self.assertEqual(ico_type, 1)
        expected_sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
        self.assertEqual(count, len(expected_sizes))

        found_sizes = []
        img_256 = None
        for i in range(count):
            bw, bh, _, _, _, bpp, img_len, img_off = struct.unpack_from("<BBBBHHII", data, 6 + i * 16)
            w = 256 if bw == 0 else bw
            h = 256 if bh == 0 else bh
            self.assertEqual(w, h)
            self.assertEqual(bpp, 32)
            found_sizes.append(w)
            frame_bytes = data[img_off:img_off + img_len]
            self.assertEqual(frame_bytes[:8], b"\x89PNG\r\n\x1a\n")
            if w == 256:
                img_256 = Image.open(io.BytesIO(frame_bytes)).convert("RGBA")
        self.assertEqual(sorted(found_sizes), expected_sizes)
        self.assertIsNotNone(img_256)
        # Outer corner transparent
        self.assertEqual(img_256.getpixel((0, 0))[3], 0)
        # Backdrop region uses soft bright ice-blue #E8F1F8 gradient hues (high R, G, B with B >= G >= R)
        tr, tg, tb, ta = img_256.getpixel((64, 16))
        self.assertEqual(ta, 255)
        self.assertGreater(tr, 210)
        self.assertGreater(tg, 220)
        self.assertGreater(tb, 230)
        self.assertGreaterEqual(tb, tg)
        self.assertGreaterEqual(tg, tr)

        # In-app airlift.svg stays 100% transparent (no background rect or desktop backdrop)
        with open(svg_path, "r", encoding="utf-8") as f:
            svg_txt = f.read()
        self.assertNotIn("<rect", svg_txt.lower())
        self.assertNotIn("#e8f1f8", svg_txt.lower())

    def test_wrapper_never_emits_break_in_wifi_fail_if(self):
        from backend.wrapper import generate_wrapped_code

        blink = "void setup() { pinMode(2, OUTPUT); }\nvoid loop() { delay(500); }\n"
        ap_sketch = 'void setup() { WiFi.softAP("TestAP"); }\nvoid loop() {}\n'
        for fqbn in ("esp32:esp32:esp32", "esp8266:esp8266:nodemcuv2"):
            for sample in (blink, ap_sketch):
                wrapped = generate_wrapped_code("S", "P", "http://127.0.0.1:5050", "F/fleet", sample, fqbn=fqbn)
                self.assertNotIn("break; // Offline fallback", wrapped)
                self.assertNotIn("break; // keep going", wrapped)
                setup_part = wrapped.split("void setup() {", 1)[1].split("void loop() {", 1)[0]
                self.assertNotIn("break;", setup_part)

    def test_v5_connectivity_autodetect_and_stripping_and_led_map(self):
        from backend.wrapper import analyze_wrapper_config, detect_project_connectivity, generate_wrapped_code, resolve_led_config

        blink = "void setup() { pinMode(2, OUTPUT); }\nvoid loop() { delay(1000); }\n"
        commented_wifi = "// WiFi.begin(\"a\", \"b\");\n/* HTTPClient http; */\nvoid setup() {}\nvoid loop() {}\n"
        real_wifi = "#include <WiFi.h>\nvoid setup() { WiFi.begin(\"a\", \"b\"); }\nvoid loop() {}\n"

        self.assertEqual(detect_project_connectivity(blink)["detected"], "offline")
        self.assertEqual(detect_project_connectivity(commented_wifi)["detected"], "offline")
        self.assertEqual(detect_project_connectivity(real_wifi)["detected"], "online")

        # Companion file triggers online detection
        extra_online = {"net.h": "#include <HTTPClient.h>\n"}
        self.assertEqual(detect_project_connectivity(blink, extra_files=extra_online)["detected"], "online")

        # ESP32-CAM MUST map to GPIO 33 active LOW (NEVER GPIO 4 flash!)
        pin, active_low, _ = resolve_led_config({"led_enabled": True, "led_pin": "auto"}, "esp32:esp32:esp32cam")
        self.assertEqual(pin, 33)
        self.assertEqual(active_low, 1)
        self.assertNotEqual(pin, 4)

        # Featherweight LAN-only offline profile excludes TLS/Root CA guard activation
        fw_cfg = {
            "connectivity_mode": "offline", "offline_boot_mode": "max_ram",
            "ping_mode": "none", "enable_lan_ota": True, "enable_cloud_ota": False,
            "enable_lan_serial": False, "enable_wan_serial": False, "led_enabled": True,
        }
        code_fw = generate_wrapped_code("S", "P", "http://127.0.0.1:5050", "F/fleet", blink, runtime_config=fw_cfg)
        self.assertIn("#define AIRLIFT_OFFLINE_PROJECT    1", code_fw)
        self.assertIn("#define AIRLIFT_INSTANT_BOOT       0", code_fw)
        self.assertIn("#define AIRLIFT_PING_ENABLED       0", code_fw)
        self.assertIn("#define AIRLIFT_ENABLE_CLOUD       0", code_fw)
        self.assertIn("#define AIRLIFT_ENABLE_WAN_SERIAL  0", code_fw)
        self.assertIn("#define AIRLIFT_ENABLE_LAN_SERIAL  0", code_fw)
        self.assertIn("#if AIRLIFT_HAS_TLS", code_fw)

        # Overlap warning when deep sleep + live serial are both enabled
        an = analyze_wrapper_config(blink, runtime_config={"deep_sleep": True, "enable_wan_serial": True})
        self.assertTrue(any("Deep Sleep" in w for w in an["warnings"]))

    def test_v5_pinggy_hmac_migrate_and_stale_pid_cleanup(self):
        from backend.pinggy_mgr import (
            build_migrate_line,
            cleanup_stale_pinggy_pids,
            compute_wan_auth,
            verify_migrate_sig,
            verify_wan_auth,
        )

        tok = "dt_0123456789abcdef"
        nonce = "deadbeefcafebabe"
        sig = compute_wan_auth(tok, nonce)
        self.assertTrue(verify_wan_auth(tok, nonce, sig))
        self.assertFalse(verify_wan_auth("dt_wrong", nonce, sig))

        mig_line = build_migrate_line(tok, "abc.a.free.pinggy.link", 44321).strip()
        parts = mig_line.split()
        self.assertEqual(parts[0], "AIRLIFT_MIGRATE")
        self.assertTrue(verify_migrate_sig(tok, parts[1], int(parts[2]), parts[3], parts[4]))
        self.assertFalse(verify_migrate_sig(tok, "evil.example.com", int(parts[2]), parts[3], parts[4]))

        # Stale PID file with bogus dead PID gets cleaned up cleanly
        with tempfile.TemporaryDirectory() as td:
            pid_file = os.path.join(td, "test_pinggy.pid")
            with open(pid_file, "w", encoding="utf-8") as f:
                f.write("[99999999]")
            cleanup_stale_pinggy_pids(pid_file)
            self.assertFalse(os.path.exists(pid_file))

    def test_workspace_autosave_persists_runtime_config(self):
        headers = {"X-AirLift-Token": state.SESSION_TOKEN}
        rt = {
            "connectivity_mode": "offline",
            "offline_boot_mode": "max_ram",
            "ping_mode": "interval",
            "ping_value": 1,
            "ping_unit": "months",
            "deep_sleep": True,
            "enable_lan_ota": False,
            "enable_cloud_ota": True,
            "enable_lan_serial": False,
            "enable_wan_serial": False,
            "led_enabled": True,
            "led_pin": "auto",
            "led_active_low": "auto",
        }
        r = self.client.post(
            "/api/workspace/autosave",
            json={"files": {"Sketch.ino": "void setup(){}\nvoid loop(){}\n"}, "runtime_config": rt},
            headers=headers,
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(r.status_code, 200)
        g = self.client.get("/api/workspace/autosave", headers=headers, environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_json()
        self.assertTrue(g["exists"])
        self.assertEqual(g["workspace"]["runtime_config"]["ping_unit"], "months")
        self.assertTrue(g["workspace"]["runtime_config"]["deep_sleep"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
