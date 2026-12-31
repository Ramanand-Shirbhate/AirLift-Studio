"""Automated tests for 3-tier cascading versioning (All Nodes > Fleet > Node) and LAN-mode cloud guard."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="airlift_tier_test_")
os.environ["AIRLIFT_DATA_DIR"] = _TEST_DATA_DIR

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import cloud, config
from backend.routes import ota_routes
from backend.storage import DatabaseManager, GLOBAL_FLEET_ID, GLOBAL_FLEET_LABEL, get_sync_mode, prefs


def tearDownModule():
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


class TestVersionHierarchy(unittest.TestCase):
    def setUp(self):
        self.db_path = os.path.join(_TEST_DATA_DIR, f"db_{self._testMethodName}.json")
        self.db = DatabaseManager(self.db_path)
        self.pushed_manifests = []

        self._orig_db = ota_routes.db
        self._orig_validate = ota_routes.validate_firmware_image
        self._orig_upload = ota_routes.upload_firmware_to_cloud
        self._orig_push = ota_routes.push_cloud_manifest_update
        self._orig_nudge = ota_routes.nudge_devices
        self._orig_sync = ota_routes.sync_account_to_cloud
        self._orig_shared_mut = ota_routes.push_shared_mutation_to_owner

        ota_routes.db = self.db
        ota_routes.validate_firmware_image = lambda b: None
        ota_routes.upload_firmware_to_cloud = lambda fleet, data, build, **kw: f"https://example.com/{fleet}/{build}.bin"
        ota_routes.push_cloud_manifest_update = (
            lambda fleet, target_build=0, download_url="", device_id=None, **kw: (
                self.pushed_manifests.append({
                    "fleet": fleet,
                    "target_build": target_build,
                    "download_url": download_url,
                    "device_id": device_id,
                    **kw,
                }) or True
            )
        )
        ota_routes.push_shared_mutation_to_owner = lambda *a, **kw: True
        ota_routes.nudge_devices = lambda **kw: 0
        ota_routes.sync_account_to_cloud = lambda **kw: None

    def tearDown(self):
        ota_routes.db = self._orig_db
        ota_routes.validate_firmware_image = self._orig_validate
        ota_routes.upload_firmware_to_cloud = self._orig_upload
        ota_routes.push_cloud_manifest_update = self._orig_push
        ota_routes.nudge_devices = self._orig_nudge
        ota_routes.sync_account_to_cloud = self._orig_sync
        ota_routes.push_shared_mutation_to_owner = self._orig_shared_mut

    def _seed_walkthrough(self):
        with self.db.lock:
            self.db._data["manifest"] = {
                GLOBAL_FLEET_ID: {"target_build": 103, "firmware_url": "https://example.com/DefaultFleet/103.bin"},
                "FleetA": {"target_build": 103, "firmware_url": "https://example.com/FleetA/103.bin"},
                "FleetB": {"target_build": 103, "firmware_url": "https://example.com/FleetB/103.bin"},
            }
            self.db._data["devices"] = {
                "esp_1": {"fleet": "FleetA", "device_token": "dt_1", "current_build": 103, "target_build": 103, "custom_build_override": None, "custom_firmware_url": None},
                "esp_2": {"fleet": "FleetA", "device_token": "dt_2", "current_build": 103, "target_build": 103, "custom_build_override": None, "custom_firmware_url": None},
                "esp_b": {"fleet": "FleetB", "device_token": "dt_b", "current_build": 103, "target_build": 103, "custom_build_override": None, "custom_firmware_url": None},
            }
        self.db.save()

    def test_full_three_tier_cascading_walkthrough(self):
        self._seed_walkthrough()

        # 1. Deploy to FleetA -> All Nodes stays 103, FleetA=104, esp_1=104, esp_2=104, FleetB/esp_b stay 103
        r1 = ota_routes.deploy_to_targets(b"\xe9fw", fleet="FleetA")
        self.assertEqual(r1["target_build"], 104)
        self.assertEqual(self.db._data["manifest"][GLOBAL_FLEET_ID]["target_build"], 103)
        self.assertEqual(self.db._data["manifest"]["FleetA"]["target_build"], 104)
        self.assertEqual(self.db._data["devices"]["esp_1"]["target_build"], 104)
        self.assertEqual(self.db._data["devices"]["esp_2"]["target_build"], 104)
        self.assertEqual(self.db._data["manifest"]["FleetB"]["target_build"], 103)
        self.assertEqual(self.db._data["devices"]["esp_b"]["target_build"], 103)

        # 2. Deploy to Node esp_1 -> All=103, FleetA=104, esp_1=105, esp_2 stays 104
        self.pushed_manifests.clear()
        r2 = ota_routes.deploy_to_targets(b"\xe9fw", fleet="FleetA", device_ids=["esp_1"])
        self.assertEqual(r2["target_build"], 105)
        self.assertEqual(self.db._data["manifest"][GLOBAL_FLEET_ID]["target_build"], 103)
        self.assertEqual(self.db._data["manifest"]["FleetA"]["target_build"], 104)
        self.assertEqual(self.db._data["devices"]["esp_1"]["target_build"], 105)
        self.assertEqual(self.db._data["devices"]["esp_2"]["target_build"], 104)

        # 3. Deploy to FleetA -> All=103, FleetA=106, esp_1=106, esp_2=106 (override cleared)
        self.pushed_manifests.clear()
        r3 = ota_routes.deploy_to_targets(b"\xe9fw", fleet="FleetA")
        self.assertEqual(r3["target_build"], 106)
        self.assertEqual(self.db._data["manifest"][GLOBAL_FLEET_ID]["target_build"], 103)
        self.assertEqual(self.db._data["manifest"]["FleetA"]["target_build"], 106)
        self.assertEqual(self.db._data["devices"]["esp_1"]["target_build"], 106)
        self.assertEqual(self.db._data["devices"]["esp_2"]["target_build"], 106)
        self.assertIsNone(self.db._data["devices"]["esp_1"]["custom_build_override"])
        pushed_ids = {p["device_id"] for p in self.pushed_manifests if p.get("device_id")}
        self.assertEqual(pushed_ids, {"esp_1", "esp_2"})
        self.assertEqual(self.db._data["manifest"]["FleetB"]["target_build"], 103)
        self.assertEqual(self.db._data["devices"]["esp_b"]["target_build"], 103)

        # 4. Deploy to All Nodes (DefaultFleet) -> 107 across EVERY fleet and node
        self.pushed_manifests.clear()
        r4 = ota_routes.deploy_to_targets(b"\xe9fw", fleet=GLOBAL_FLEET_ID)
        self.assertEqual(r4["target_build"], 107)
        for fname in (GLOBAL_FLEET_ID, "FleetA", "FleetB"):
            self.assertEqual(self.db._data["manifest"][fname]["target_build"], 107)
        for did in ("esp_1", "esp_2", "esp_b"):
            self.assertEqual(self.db._data["devices"][did]["target_build"], 107)
            self.assertIsNone(self.db._data["devices"][did]["custom_build_override"])
        pushed_fleets = {p["fleet"] for p in self.pushed_manifests if p.get("device_id") is None}
        self.assertEqual(pushed_fleets, {"FleetA", "FleetB"})
        pushed_devs = {p["device_id"] for p in self.pushed_manifests if p.get("device_id")}
        self.assertEqual(pushed_devs, {"esp_1", "esp_2", "esp_b"})

    def test_ungrouped_node_directly_under_all_nodes(self):
        with self.db.lock:
            self.db._data["manifest"] = {
                GLOBAL_FLEET_ID: {"target_build": 102, "firmware_url": "https://example.com/global/102.bin"},
            }
            self.db._data["devices"] = {
                "solo_1": {
                    "fleet": GLOBAL_FLEET_ID,
                    "device_token": "dt_solo",
                    "current_build": 102,
                    "target_build": 102,
                    "custom_build_override": None,
                    "custom_firmware_url": None,
                }
            }
        self.db.save()

        b, u, w = self.db.resolve_effective_target(GLOBAL_FLEET_ID, "solo_1")
        self.assertEqual((b, w), (102, "all_nodes"))

        r_node = ota_routes.deploy_to_targets(b"\xe9fw", fleet=GLOBAL_FLEET_ID, device_ids=["solo_1"])
        self.assertEqual(r_node["target_build"], 103)
        b, u, w = self.db.resolve_effective_target(GLOBAL_FLEET_ID, "solo_1")
        self.assertEqual((b, w), (103, "node"))
        self.assertEqual(self.db._data["manifest"][GLOBAL_FLEET_ID]["target_build"], 102)

        r_all = ota_routes.deploy_to_targets(b"\xe9fw", fleet=GLOBAL_FLEET_ID)
        self.assertEqual(r_all["target_build"], 104)
        b, u, w = self.db.resolve_effective_target(GLOBAL_FLEET_ID, "solo_1")
        self.assertEqual((b, w), (104, "all_nodes"))

    def test_tie_breaker_priority_all_nodes_gt_fleet_gt_node(self):
        # Case 1: Node (104) > Fleet (103) > All (101) -> Node
        with self.db.lock:
            self.db._data["manifest"] = {
                GLOBAL_FLEET_ID: {"target_build": 101, "firmware_url": "https://ex/g101.bin"},
                "Lab": {"target_build": 103, "firmware_url": "https://ex/f103.bin"},
            }
            self.db._data["devices"] = {
                "n1": {"fleet": "Lab", "current_build": 100, "target_build": 104, "custom_build_override": 104, "custom_firmware_url": "https://ex/n104.bin"},
            }
        self.assertEqual(self.db.resolve_effective_target("Lab", "n1"), (104, "https://ex/n104.bin", "node"))

        # Case 2: Fleet (105) == Node (105) > All (100) -> Fleet
        with self.db.lock:
            self.db._data["manifest"][GLOBAL_FLEET_ID] = {"target_build": 100, "firmware_url": "https://ex/g100.bin"}
            self.db._data["manifest"]["Lab"] = {"target_build": 105, "firmware_url": "https://ex/f105.bin"}
            self.db._data["devices"]["n1"].update({"target_build": 105, "custom_build_override": 105, "custom_firmware_url": "https://ex/n105.bin"})
        self.assertEqual(self.db.resolve_effective_target("Lab", "n1"), (105, "https://ex/f105.bin", "fleet"))

        # Case 3: All (106) == Fleet (106) == Node (106) -> All Nodes
        with self.db.lock:
            self.db._data["manifest"][GLOBAL_FLEET_ID] = {"target_build": 106, "firmware_url": "https://ex/g106.bin"}
            self.db._data["manifest"]["Lab"] = {"target_build": 106, "firmware_url": "https://ex/f106.bin"}
            self.db._data["devices"]["n1"].update({"target_build": 106, "custom_build_override": 106, "custom_firmware_url": "https://ex/n106.bin"})
        self.assertEqual(self.db.resolve_effective_target("Lab", "n1"), (106, "https://ex/g106.bin", "all_nodes"))

    def test_legacy_schema_migrates_override_to_target_build(self):
        legacy_path = os.path.join(_TEST_DATA_DIR, "legacy_db.json")
        with open(legacy_path, "w", encoding="utf-8") as f:
            json.dump({
                "manifest": {GLOBAL_FLEET_ID: {"target_build": 111, "firmware_url": ""}},
                "devices": {
                    "esp_legacy": {
                        "fleet": GLOBAL_FLEET_ID,
                        "current_build": 111,
                        "custom_build_override": 115,
                        "custom_firmware_url": "https://ex/115.bin",
                    }
                },
            }, f)
        migrated = DatabaseManager(legacy_path)
        dev = migrated.get_device("esp_legacy")
        self.assertEqual(dev["target_build"], 115)
        self.assertEqual(dev["custom_build_override"], 115)
        self.assertEqual(migrated.resolve_effective_target(GLOBAL_FLEET_ID, "esp_legacy")[0], 115)

    def test_all_nodes_cannot_be_deleted(self):
        self.db.create_fleet(GLOBAL_FLEET_ID)
        self.db.create_fleet("CustomFleet")
        self.assertEqual(self.db.delete_fleet(GLOBAL_FLEET_ID), [])
        self.assertEqual(self.db.delete_fleet(GLOBAL_FLEET_LABEL), [])
        self.assertIn(GLOBAL_FLEET_ID, self.db._data["manifest"])

    def test_push_cloud_manifest_update_lan_mode_no_crash(self):
        """Regression test for undefined lan_name crash when sync_mode == 'lan'."""
        orig_base = config.WORKER_BASE_URL
        config.WORKER_BASE_URL = "https://worker.example.com"
        try:
            with patch.object(cloud, "get_sync_mode", return_value="lan"):
                res = cloud.push_cloud_manifest_update("DefaultFleet", target_build=110, download_url="http://192.168.1.2/fw.bin", device_id="esp_1")
                self.assertFalse(res)
        finally:
            config.WORKER_BASE_URL = orig_base

    def test_cloud_manifest_tiers_order(self):
        orig_base = config.WORKER_BASE_URL
        config.WORKER_BASE_URL = "https://worker.example.com"
        try:
            with patch.object(cloud, "get_active_cloud_slot", return_value="sub123"):
                g_u, f_u, d_u = cloud.build_cloud_manifest_tiers("DefaultFleet", "esp_1")
                self.assertEqual(g_u, "https://worker.example.com/users/sub123/DefaultFleet/manifest.json")
                self.assertEqual(f_u, "")
                self.assertEqual(d_u, "https://worker.example.com/users/sub123/devices/esp_1/manifest.json")

                g_u2, f_u2, d_u2 = cloud.build_cloud_manifest_tiers("FleetA", "esp_1")
                self.assertEqual(g_u2, "https://worker.example.com/users/sub123/DefaultFleet/manifest.json")
                self.assertEqual(f_u2, "https://worker.example.com/users/sub123/FleetA/manifest.json")
                self.assertEqual(d_u2, "https://worker.example.com/users/sub123/devices/esp_1/manifest.json")
        finally:
            config.WORKER_BASE_URL = orig_base

    def test_force_sync_mode_env_override_without_mutating_prefs(self):
        orig_pref = prefs.get("sync_mode", "cloud")
        prefs.update({"sync_mode": "lan"})
        try:
            with patch.dict(os.environ, {"AIRLIFT_FORCE_SYNC_MODE": "cloud"}, clear=False):
                self.assertEqual(get_sync_mode(), "cloud")
                self.assertEqual(prefs.get("sync_mode"), "lan")

            with patch.dict(os.environ, {"AIRLIFT_FORCE_SYNC_MODE": ""}, clear=False):
                self.assertEqual(get_sync_mode(), "lan")

            # Explicit LAN mode should not emit misleading "Cloud upload was unavailable" for http:// LAN URLs
            self._seed_walkthrough()
            ota_routes.upload_firmware_to_cloud = lambda fleet, data, build, **kw: f"http://192.168.1.5:5050/api/lan/firmware/{fleet}_{build}.bin"
            with patch.dict(os.environ, {"AIRLIFT_FORCE_SYNC_MODE": "lan"}, clear=False):
                res_lan = ota_routes.deploy_to_targets(b"\xe9fw", fleet="FleetA")
                self.assertNotIn("Cloud upload was unavailable", res_lan["message"])
                self.assertIn("Serving firmware over LAN", res_lan["message"])

            with patch.dict(os.environ, {"AIRLIFT_FORCE_SYNC_MODE": "cloud"}, clear=False):
                res_cloud = ota_routes.deploy_to_targets(b"\xe9fw", fleet="FleetA")
                self.assertIn("Cloud upload was unavailable", res_cloud["message"])
        finally:
            prefs.update({"sync_mode": orig_pref})

    def test_monotonic_build_allocator_survives_reprovision_reset(self):
        with self.db.lock:
            self.db._data["manifest"] = {
                GLOBAL_FLEET_ID: {"target_build": 117, "firmware_url": "https://example.com/DefaultFleet/117.bin"},
            }
            self.db._data["devices"] = {
                "esp_1": {
                    "fleet": GLOBAL_FLEET_ID,
                    "device_token": "dt_old",
                    "current_build": 117,
                    "target_build": 117,
                    "custom_build_override": None,
                    "custom_firmware_url": None,
                }
            }
            self.db._data["max_allocated_build"] = 117
        self.db.save()

        r1 = ota_routes.deploy_to_targets(b"\xe9fw", fleet=GLOBAL_FLEET_ID, device_ids=["esp_1"])
        self.assertEqual(r1["target_build"], 118)
        self.assertEqual(self.db.get_max_allocated_build(), 118)

        # Simulate re-provisioning esp_1 back to #100 (resets current_build & clears override)
        self.db.register_or_update_device("esp_1", GLOBAL_FLEET_ID, device_token="dt_new", current_build=100)
        self.db.clear_node_override("esp_1")
        self.assertEqual(self.db.get_device("esp_1")["current_build"], 100)
        self.assertEqual(self.db.get_max_allocated_build(), 118)

        # Next deploy MUST allocate #119, never reusing #118
        r2 = ota_routes.deploy_to_targets(b"\xe9fw", fleet=GLOBAL_FLEET_ID, device_ids=["esp_1"])
        self.assertEqual(r2["target_build"], 119)
        self.assertEqual(self.db.get_max_allocated_build(), 119)


if __name__ == "__main__":
    unittest.main()
