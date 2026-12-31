"""Compile matrix tests using arduino-cli against generated ESP32 sketches for core presets."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="airlift_compile_test_")
os.environ["AIRLIFT_DATA_DIR"] = _TEST_DATA_DIR

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import toolchain, wrapper

SAMPLE_SKETCH = """
void setup() {
  Serial.begin(115200);
  pinMode(2, OUTPUT);
}
void loop() {
  digitalWrite(2, HIGH);
  delay(250);
  digitalWrite(2, LOW);
  delay(250);
}
"""

CORE_PRESETS = {
    "provisioning": (True, {"connectivity_mode": "offline", "offline_boot_mode": "instant", "enable_lan_ota": True, "enable_cloud_ota": True}),
    "online": (False, {"connectivity_mode": "online", "enable_lan_ota": True, "enable_cloud_ota": True}),
    "offline_max_ram": (False, {"connectivity_mode": "offline", "offline_boot_mode": "max_ram", "enable_lan_ota": True, "enable_cloud_ota": True, "ping_mode": "interval", "ping_value": 1, "ping_unit": "hours"}),
    "offline_instant_boot": (False, {"connectivity_mode": "offline", "offline_boot_mode": "instant", "enable_lan_ota": True, "enable_cloud_ota": True}),
}


def tearDownModule():
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


def _find_arduino_cli():
    cand = toolchain.find_arduino_cli()
    if cand and os.path.isfile(cand):
        return cand
    cli = shutil.which("arduino-cli")
    if cli:
        return cli
    local_cli = os.path.expanduser("~/.local/share/AirLiftStudio/bin/arduino-cli")
    return local_cli if os.path.isfile(local_cli) else None


def _mock_tiers(fleet_id, device_id=None, **kw):
    return (
        "https://worker.example.com/users/sub1/DefaultFleet/manifest.json",
        "" if fleet_id == "DefaultFleet" else f"https://worker.example.com/users/sub1/{fleet_id}/manifest.json",
        f"https://worker.example.com/users/sub1/devices/{device_id}/manifest.json" if device_id else "",
    )


class TestCompileMatrix(unittest.TestCase):
    def test_find_arduino_cli_with_empty_temp_data_dir(self):
        empty_dir = tempfile.mkdtemp(prefix="airlift_empty_data_")
        fake_bin_dir = tempfile.mkdtemp(prefix="airlift_fake_cli_")
        fake_cli = os.path.join(fake_bin_dir, "arduino-cli")
        with open(fake_cli, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(fake_cli, 0o755)
        try:
            with patch.object(toolchain, "DATA_DIR", empty_dir), \
                 patch.dict(os.environ, {"AIRLIFT_ARDUINO_CLI": fake_cli}, clear=False):
                self.assertEqual(toolchain.find_arduino_cli(), fake_cli)

            with patch.object(toolchain, "DATA_DIR", empty_dir), \
                 patch.dict(os.environ, {"AIRLIFT_ARDUINO_CLI": ""}, clear=False), \
                 patch("os.path.expanduser", return_value=fake_cli), \
                 patch.object(shutil, "which", return_value=None):
                self.assertEqual(toolchain.find_arduino_cli(), fake_cli)
        finally:
            shutil.rmtree(empty_dir, ignore_errors=True)
            shutil.rmtree(fake_bin_dir, ignore_errors=True)

    def test_repair_arduino_cli_board_urls_splits_comma_joined(self):
        self.assertEqual(len(toolchain.BOARD_MANAGER_URLS), 2)
        for url in toolchain.BOARD_MANAGER_URLS:
            self.assertNotIn(",", url)

        tmp = tempfile.mkdtemp(prefix="airlift_yaml_test_")
        bad_yaml = os.path.join(tmp, "arduino-cli.yaml")
        good_yaml = os.path.join(tmp, "arduino-cli-ok.yaml")
        try:
            with open(bad_yaml, "w", encoding="utf-8") as f:
                f.write(
                    "board_manager:\n"
                    "  additional_urls:\n"
                    f"    - {toolchain.ESP32_INDEX_URL},{toolchain.ESP8266_INDEX_URL}\n"
                )
            with open(good_yaml, "w", encoding="utf-8") as f:
                f.write(
                    "board_manager:\n"
                    "  additional_urls:\n"
                    f"    - {toolchain.ESP32_INDEX_URL}\n"
                    f"    - {toolchain.ESP8266_INDEX_URL}\n"
                )
            calls = []
            fake_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
            with patch.object(toolchain.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or fake_res):
                self.assertFalse(toolchain.repair_arduino_cli_board_urls(cli_executable="/bin/arduino-cli", config_path=good_yaml, force=True))
                self.assertEqual(calls, [])
                self.assertTrue(toolchain.repair_arduino_cli_board_urls(cli_executable="/bin/arduino-cli", config_path=bad_yaml, force=True))
            self.assertEqual(len(calls), 2)
            self.assertEqual(
                calls[0],
                ["/bin/arduino-cli", "config", "set", "board_manager.additional_urls", toolchain.ESP32_INDEX_URL, toolchain.ESP8266_INDEX_URL],
            )
            self.assertEqual(calls[1], ["/bin/arduino-cli", "core", "update-index"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_compile_esp32_presets(self):
        cli = _find_arduino_cli()
        if not cli:
            self.skipTest("arduino-cli not installed in this environment")

        fqbn = "esp32:esp32:esp32:PartitionScheme=min_spiffs"
        work_root = tempfile.mkdtemp(prefix="airlift_ino_matrix_")
        try:
            with patch.object(wrapper, "_build_cloud_manifest_tiers", side_effect=_mock_tiers):
                for name, (prov, cfg) in CORE_PRESETS.items():
                    with self.subTest(preset=name):
                        sketch_dir = os.path.join(work_root, f"sketch_{name}")
                        os.makedirs(sketch_dir, exist_ok=True)
                        ino_path = os.path.join(sketch_dir, f"sketch_{name}.ino")
                        code = wrapper.generate_wrapped_code(
                            "TestSSID", "TestPass", "http://192.168.1.5:5050",
                            "FleetA/devices/esp_1/update", SAMPLE_SKETCH,
                            build_num=105, device_token="dt_compilecheck",
                            provision=prov, device_id="esp_1", fleet_id="FleetA",
                            fqbn=fqbn, runtime_config=cfg,
                        )
                        with open(ino_path, "w", encoding="utf-8") as f:
                            f.write(code)
                        res = subprocess.run(
                            [cli, "compile", "--fqbn", fqbn, sketch_dir],
                            capture_output=True, text=True, timeout=300,
                        )
                        self.assertEqual(res.returncode, 0, f"{name} compile failed:\n{res.stdout[-800:]}\n{res.stderr[-800:]}")
        finally:
            shutil.rmtree(work_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
