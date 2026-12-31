"""Virtual ESP32 end-to-end OTA lifecycle test using Flask's test_client()."""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="airlift_vesp32_test_")
os.environ["AIRLIFT_DATA_DIR"] = _TEST_DATA_DIR

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import app as app_mod
from backend import config, state
from backend.routes import ota_routes
from backend.storage import GLOBAL_FLEET_ID, db


def tearDownModule():
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


class VirtualESP32:
    """Simulates AirLift v5 ESP32 OTA polling (Global > Fleet > Node), SHA-256 verification, and boot notify."""

    def __init__(self, client, device_id, fleet, token, current_build=100):
        self.client = client
        self.device_id = device_id
        self.fleet = fleet
        self.token = token
        self.current_build = current_build

    def _auth(self):
        return {"Authorization": f"Bearer {self.token}"}

    def check_and_flash(self, corrupt_bytes=False):
        with self.client.get(
            f"/api/manifest?fleet={self.fleet}&device={self.device_id}&build={self.current_build}",
            headers=self._auth(),
            environ_overrides={"REMOTE_ADDR": "192.168.1.44"},
        ) as r:
            if r.status_code != 200:
                return False, f"manifest_http_{r.status_code}", r.get_json()
            man = r.get_json()
        tb = int(man.get("target_build", 0))
        if tb <= self.current_build:
            return False, "up_to_date", man

        dl_url = man.get("download_url", "")
        dl_path = dl_url[dl_url.index("/api/lan/firmware/"):] if "/api/lan/firmware/" in dl_url else dl_url
        with self.client.get(dl_path, headers=self._auth(), environ_overrides={"REMOTE_ADDR": "192.168.1.44"}) as rfw:
            if rfw.status_code != 200:
                return False, f"fw_http_{rfw.status_code}", man
            fw_bytes = rfw.data

        payload = fw_bytes + (b"\x00" if corrupt_bytes else b"")
        expected_sha = man.get("sha256", "")
        actual_sha = hashlib.sha256(payload).hexdigest()
        if expected_sha and actual_sha != expected_sha:
            return False, "sha256_mismatch", man

        self.current_build = tb
        with self.client.post(
            "/api/device/notify_flash",
            json={"device_id": self.device_id, "new_build": tb, "status": "SUCCESS"},
            headers=self._auth(),
            environ_overrides={"REMOTE_ADDR": "192.168.1.44"},
        ) as rn:
            if rn.status_code != 200:
                return False, f"notify_http_{rn.status_code}", man
        return True, "flashed", man


class TestVirtualESP32(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = app_mod.app.test_client()
        cls.dev_id = "vesp_1"
        cls.dev_token = "dt_virtual01234567"
        os.makedirs(config.LAN_FIRMWARE_DIR, exist_ok=True)
        db.create_fleet("LabFleet", target_build=103, firmware_url="")
        db.set_fleet_target_build(GLOBAL_FLEET_ID, 102, "")
        db.register_or_update_device(cls.dev_id, "LabFleet", device_token=cls.dev_token, current_build=100)

    def _stage_bin(self, fleet, build, content=b"\xe9\x04\x02\x20AIRLIFT_TEST_FW"):
        fname = f"{config.safe_name(fleet)}_build_{int(build)}.bin"
        fpath = os.path.join(config.LAN_FIRMWARE_DIR, fname)
        with open(fpath, "wb") as f:
            f.write(content)
        return f"http://127.0.0.1:5050/api/lan/firmware/{fname}", hashlib.sha256(content).hexdigest()

    def test_auth_sha256_reject_and_full_ota_lifecycle(self):
        url_104, sha_104 = self._stage_bin("LabFleet", 104, b"\xe9\x04\x02\x20BUILD_104")
        db.cascade_fleet_deploy("LabFleet", 104, url_104)

        # Wrong Bearer token must be rejected
        bad_node = VirtualESP32(self.client, self.dev_id, "LabFleet", "dt_wrong", current_build=100)
        ok, status, _ = bad_node.check_and_flash()
        self.assertFalse(ok)
        self.assertEqual(status, "manifest_http_401")

        # Corrupted binary must fail SHA-256 verification and NOT bump current_build
        node = VirtualESP32(self.client, self.dev_id, "LabFleet", self.dev_token, current_build=100)
        ok_bad, status_bad, man = node.check_and_flash(corrupt_bytes=True)
        self.assertFalse(ok_bad)
        self.assertEqual(status_bad, "sha256_mismatch")
        self.assertEqual(node.current_build, 100)
        self.assertEqual(man["sha256"], sha_104)
        self.assertEqual(man["effective_tier"], "fleet")
        self.assertIn("cloud_global_manifest_url", man)
        self.assertIn("cloud_fleet_manifest_url", man)
        self.assertIn("cloud_device_manifest_url", man)

        # Clean flash succeeds, updates current_build, posts notify_flash
        ok_good, status_good, _ = node.check_and_flash(corrupt_bytes=False)
        self.assertTrue(ok_good)
        self.assertEqual(status_good, "flashed")
        self.assertEqual(node.current_build, 104)
        self.assertEqual(db.get_device(self.dev_id)["current_build"], 104)

        # Re-polling reports up_to_date
        ok_noop, status_noop, _ = node.check_and_flash()
        self.assertFalse(ok_noop)
        self.assertEqual(status_noop, "up_to_date")

    def test_manifest_tie_break_via_http(self):
        url_g, _ = self._stage_bin(GLOBAL_FLEET_ID, 108, b"\xe9\x04\x02\x20GLOBAL_108")
        url_f, _ = self._stage_bin("LabFleet", 108, b"\xe9\x04\x02\x20FLEET_108")
        url_n, _ = self._stage_bin("LabFleet", 108, b"\xe9\x04\x02\x20NODE_108")
        db.set_fleet_target_build(GLOBAL_FLEET_ID, 108, url_g)
        db.set_fleet_target_build("LabFleet", 108, url_f)
        db.apply_node_deploy(self.dev_id, 108, url_n)

        r = self.client.get(
            f"/api/manifest?fleet=LabFleet&device={self.dev_id}&build=104",
            headers={"Authorization": f"Bearer {self.dev_token}"},
            environ_overrides={"REMOTE_ADDR": "192.168.1.44"},
        )
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body["target_build"], 108)
        self.assertEqual(body["effective_tier"], "all_nodes")

    def test_manifest_rewrites_lan_firmware_url_to_request_host(self):
        self._stage_bin("LabFleet", 109, b"\xe9\x04\x02\x20LAN_PORT_TEST")
        db.cascade_fleet_deploy("LabFleet", 109, "http://127.0.0.1:5050/api/lan/firmware/LabFleet_build_109.bin")
        with self.client.get(
            f"/api/manifest?fleet=LabFleet&device={self.dev_id}&build=104",
            headers={"Authorization": f"Bearer {self.dev_token}", "Host": "192.168.43.114:5059"},
            environ_overrides={"REMOTE_ADDR": "192.168.43.99"},
        ) as r:
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertEqual(
                body["download_url"],
                "http://192.168.43.114:5059/api/lan/firmware/LabFleet_build_109.bin",
            )

    def test_deploy_compiled_emits_no_duplicate_ui_log(self):
        emitted = []
        with patch.object(ota_routes, "get_current_binary", return_value=(b"\xe9\x04\x02\x20" + b"\x00" * 64, "dummy.bin")), \
             patch.object(ota_routes, "validate_firmware_image", return_value=None), \
             patch.object(ota_routes, "upload_firmware_to_cloud", return_value="https://example.com/DefaultFleet/120.bin"), \
             patch.object(ota_routes, "push_cloud_manifest_update", return_value=True), \
             patch.object(ota_routes, "nudge_devices", return_value=0), \
             patch.object(ota_routes, "sync_account_to_cloud", return_value=None), \
             patch.object(ota_routes, "emit_ui_log", side_effect=lambda msg: emitted.append(msg)):
            r = self.client.post(
                "/api/deploy_compiled",
                json={"topic": "LabFleet/fleet/update"},
                headers={"X-AirLift-Token": state.SESSION_TOKEN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertFalse(body["error"])
            self.assertIn("SUCCESS! Deployed build #", body["logs"])
            # Frontend logs body["logs"] directly, so backend route must NOT duplicate it via emit_ui_log
            self.assertFalse(any("SUCCESS! Deployed build #" in m for m in emitted), f"duplicate emitted: {emitted}")


if __name__ == "__main__":
    unittest.main()
