<div align="center">

<img src="frontend/static/icons/airlift.svg" width="96" height="96" alt="AirLift Studio Logo">

# AirLift Studio

Cross-platform desktop IDE for **ESP32** and **ESP8266** with a compile-time modular Pull-OTA runtime, LAN/Cloud fleet deployment, deep-sleep scheduling, and on-demand wireless serial.

[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-009FA2)](#quick-install)
[![Hardware](https://img.shields.io/badge/Hardware-ESP32%20%26%20ESP8266-0f766e)](#supported-boards)
[![License](https://img.shields.io/badge/License-GNU%20AGPL--3.0-blue)](LICENSE)
[![Offline Ready](https://img.shields.io/badge/UI%20%26%20LAN-100%25%20Offline%20Ready-334155)](#core-ide-capabilities)

**[Website & Install](https://airlift-studio.vercel.app)** · **[User Guide](https://airlift-studio.vercel.app/guide)** · **[Privacy Policy](https://airlift-studio.vercel.app/privacy)** · **[Terms](https://airlift-studio.vercel.app/terms)**

<p>
  <a href="#quick-install">Quick Install</a> &middot;
  <a href="#first-flash-in-3-steps">First Flash (3 Steps)</a> &middot;
  <a href="#the-5-slot-modular-ota-runtime-v5">Modular OTA</a> &middot;
  <a href="#led-status-signals">LED Signals</a> &middot;
  <a href="#security-highlights">Security</a> &middot;
  <a href="ARCHITECTURE.md">Architecture</a> &middot;
  <a href="CONTRIBUTING.md">Contributing</a> &middot;
  <a href="LICENSE">License</a>
</p>

</div>

---

## Quick Install

Install **AirLift Studio** in one command — no `git` or manual archive extraction required.

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.ps1 | iex
```

**Linux & macOS (Terminal):**

```bash
curl -fsSL https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.sh | bash
```

Downloads the latest published release and verifies `SHA256SUMS.txt` (or builds automatically from source if no release binary exists yet), creates Desktop and App Launcher shortcuts, and preserves all saved fleets, settings, and encrypted secrets across updates.

<details>
<summary><strong>More Install Options, Uninstall &amp; Linux USB Setup</strong></summary>

### Build From Source (One-Liner)

- **Windows (PowerShell):**
  ```powershell
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.ps1))) -FromSource
  ```
- **Linux & macOS (Terminal):**
  ```bash
  curl -fsSL https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.sh | bash -s -- --from-source
  ```

### Uninstall (Keeps User Data by Default)

- **Linux (Offline):**
  ```bash
  airlift-uninstall
  ```
  *(Installed automatically at `~/.local/bin/airlift-uninstall`; supports `--yes` and `--purge-data`.)*
- **Windows (PowerShell):**
  ```powershell
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.ps1))) -Uninstall
  ```
  *(Pass `-PurgeData` to also remove saved devices, preferences, and local secrets.)*
- **Linux & macOS (Terminal):**
  ```bash
  curl -fsSL https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.sh | bash -s -- --uninstall
  ```
  *(Pass `--purge-data` to also delete `$XDG_DATA_HOME/AirLiftStudio` or `~/Library/Application Support/AirLiftStudio`.)*

Add `-NoLaunch` (PowerShell) or `--no-launch` (Bash) to skip launching immediately after install, or `--skip-deps` on Linux to skip automatic system package checks.

### Linux One-Time Prerequisites

- **WebKitGTK runtime (auto-installed by `install.sh` when missing):**
  `install.sh` detects and installs GTK3 + WebKit2GTK automatically on **Ubuntu / Debian / Mint / Pop!_OS**, **Fedora / Nobara**, **Arch**, and **openSUSE** (only prompting for `sudo` if missing; pass `--skip-deps` to skip). Manual commands if needed:
  - Debian / Ubuntu: `sudo apt install -y python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1`
  - Fedora / Nobara: `sudo dnf install -y python3-gobject gtk3 webkit2gtk4.1`
  - Arch: `sudo pacman -S --needed python-gobject gtk3 webkit2gtk-4.1`
  - openSUSE: `sudo zypper install -y python3-gobject typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1`
- **Serial port access (for USB provisioning):**
  ```bash
  sudo usermod -aG dialout "$USER"   # Use 'uucp' instead of 'dialout' on Arch
  ```
  Log out and back in for the group change to take effect.

### GUI Setup Wizard (Source Installs)

If you cloned the repository and prefer a classic desktop wizard (Install, Update, or Uninstall):

```bash
python AirLift-Installer.py
```

</details>

---

## First Flash in 3 Steps

1. **Launch & Pick Your Mode** — On first start, AirLift Studio automatically installs `arduino-cli`, the ESP32/ESP8266 cores, and `ArduinoJson`. Choose **Continue Offline (LAN Mode)** for local-only Wi-Fi operation, or **Sign in with Google** for Cloudflare Worker/R2 sync across PCs and team collaboration.
2. **One-Time USB Provisioning** — Connect your board over USB once, open **Direct USB Provisioning**, pick your COM/serial port, board variant, Fleet, Device ID, and Wi-Fi credentials, then click **Compile & Provision via USB**. Identity (`device_token`, `device_id`, `fleet_id`) and Wi-Fi credentials are stored safely in ESP32 NVS / ESP8266 EEPROM.
3. **Code & Deploy Wirelessly (`Ctrl+U`)** — Unplug the USB cable, edit your sketch, optionally adjust your **Runtime Profile** in the toolbar, and press **`Ctrl+U`** (or click **Deploy OTA**). Updates ship over LAN or Cloud with streaming SHA-256 verification and automatic post-reboot confirmation.

---

## The 5-Slot Modular OTA Runtime (`v5`)

AirLift Studio does not force one bloated wrapper onto every microcontroller. The **Runtime Profile** popover in the toolbar exposes 5 independent, overlapping slots that emit compile-time `#define` flags — unused TLS stacks, Root CA bundles, NTP sync, UDP listeners, Wireless Serial servers, and LED routines are completely stripped out by the C++ preprocessor before linking.

1. **Auto Offline / Online Detection + Boot Mode**
   - Automatically scans your main sketch and companion `.h`/`.hpp`/`.cpp`/`.c`/`.ino` files (with comments stripped) for Wi-Fi and networking APIs (`Auto`, with manual `Force Offline` / `Force Online` override).
   - For **Offline** projects, choose between:
     - **Instant Boot (0 ms lag):** Runs a temporary FreeRTOS check task on **Core 0** on dual-core ESP32 chips (non-blocking state machine on single-core targets) so `setup()` and `loop()` start immediately, then shuts Wi-Fi off and frees RAM.
     - **100% Max RAM:** Performs a fast BSSID/channel resume check before line 1 of `setup()`, then runs full `WiFi.disconnect(true)` + `WiFi.mode(WIFI_OFF)` teardown before handing the chip to your code.
2. **Flexible Update Ping Frequency**
   - Choose **Boot / Manual Only** (zero periodic timers compiled in) or any interval in **Seconds, Minutes, Hours, Days, or Months** backed by overflow-safe 64-bit timers (`esp_timer_get_time()` on ESP32; 64-bit millis accumulator on ESP8266).
3. **Deep Sleep Ready**
   - Tracks elapsed sleep time in `RTC_DATA_ATTR` (ESP32) or RTC user memory + EEPROM (ESP8266) so normal timer wakeups skip Wi-Fi in `< 1 ms` until the scheduled check window arrives.
   - Exposes a global `AirLift` helper in every wrapped sketch: `AirLift.deepSleep(seconds)`, `AirLift.checkNow()`, and `AirLift.isWifiActive()`.
   - Built-in **`BOOT` button escape hatch** (`GPIO 0`, or `GPIO 9` on ESP32-C3): hold LOW for `> 300 ms` during reset to force an immediate OTA check even in boot-only or deep-sleep builds.
4. **Overlapping Wireless & Live Tools**
   - Freely combine **LAN OTA & Discovery** (`UDP :53535`), **Cloud OTA (HTTPS)** (Cloudflare Worker + R2), **LAN Wireless Serial** (`TCP :2323`), and **On-Demand Pinggy WAN Serial & Status** (zero signup, automatic OS `ssh` → standalone `pinggy` CLI → low-RAM `tcp` fallback, live check-in countdown, **52-minute make-before-break rollover**, and **10-minute expiring cloud leases**).
5. **Board-Aware Built-in LED Feedback**
   - Automatically selects safe board pins (including **ESP32-CAM GPIO `33` active-low** — never the blinding GPIO `4` flash — and dim `RGB_BUILTIN` NeoPixel support on S2/S3/C3) with optional custom GPIO override. Releases the pin after offline Wi-Fi shutdown so your sketch can reuse it.

> **Quick Presets in the Toolbar:** `Max RAM Offline` &middot; `Deep Sleep Monthly` &middot; `LAN Workshop` &middot; `WAN Live Studio`

### LED Status Signals

| Pattern | Meaning |
| --- | --- |
| Slow blink (`500 ms` on/off) | Connecting to Wi-Fi (tries fast BSSID/channel resume first) |
| Solid ON (`1.2 s`), then OFF | Wi-Fi connected |
| 2 quick double-blinks (`120 ms`) | OTA update available — preparing flash |
| Rapid flicker (`80 ms`) | Downloading & flashing firmware chunks |
| 3 long pulses (`350 ms` on / `200 ms` off) | Post-reboot update verified & reported to IDE |
| 5 rapid flashes (`70 ms`) | Error, Wi-Fi timeout, or SHA-256 mismatch |

---

## Core IDE Capabilities

- **100% Offline-Bundled UI:** CodeMirror 5, Tailwind CSS runtime, Phosphor Bold icons, Inter & JetBrains Mono `.woff2` fonts, and the transparent `airlift.svg` logo are all served locally from `/static/` — zero CDN dependency.
- **Native Desktop Experience:** Standard OS window frame on Windows, Linux, and macOS (with Win32 DWM dark/light title bar sync on Windows), DPI-sharp multi-resolution icons (`16`–`256 px`), window geometry persistence, and **Dark / Light / High Contrast / Follow System** themes.
- **Seamless Auto-Save & Multi-File Editing:** Automatic atomic workspace persistence (`workspace_autosave.json`) restores your last code, open `.ino`/`.h`/`.cpp` tabs, active `OTA_Wrapped.ino` preview state, cursor position, selected board, and 5-slot `runtime_config` on reopen. Also supports **Open / Save Project Folder** from the `File` menu.
- **Multi-PC & Offline Fleet Transfer:** Dynamic-IP LAN nudges, per-deploy `UPDATE_WIFI` checkbox (prevents PC 2 from wiping Wi-Fi saved by PC 1), Google Cloud sync, and passphrase-encrypted **AES-256-GCM `.airlift-backup`** export/import for offline LAN setups.
- **Embedded Tooling:** Online Arduino Library search, hardened `.zip` library import, multi-file example loader, **USB / LAN / WAN Serial Monitor**, multi-channel **Canvas Serial Plotter**, **Team Collaboration** with time-limited grants, and SHA-256 verified in-app **Check for Updates**.

### Supported Boards

| Board Name | FQBN | Auto OTA Partition / Flash Layout | Default Auto LED |
| --- | --- | --- | --- |
| ESP32 Dev Module | `esp32:esp32:esp32` | `PartitionScheme=min_spiffs` | GPIO `2` (active high) |
| ESP32-CAM (AI Thinker) | `esp32:esp32:esp32cam` | `PartitionScheme=min_spiffs` | GPIO `33` (active low) |
| ESP32-S2 | `esp32:esp32:esp32s2` | `PartitionScheme=min_spiffs` | `RGB_BUILTIN` / `LED_BUILTIN` |
| ESP32-S3 | `esp32:esp32:esp32s3` | `PartitionScheme=min_spiffs` | `RGB_BUILTIN` / `LED_BUILTIN` |
| ESP32-C3 | `esp32:esp32:esp32c3` | `PartitionScheme=min_spiffs` | `RGB_BUILTIN` / `LED_BUILTIN` |
| NodeMCU 1.0 (ESP-12E) | `esp8266:esp8266:nodemcuv2` | `eesz=4M2M` | GPIO `2` (active low) |
| Generic ESP8266 | `esp8266:esp8266:generic` | `eesz=1M64` | GPIO `2` (active low) |

### Essential Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+K` / `Ctrl+Shift+P` | Open Command Palette |
| `Ctrl+R` | Verify / Compile Sketch |
| `Ctrl+U` | Compile & Deploy OTA Update |
| `Ctrl+T` | Auto Format Code |
| `Ctrl+F` | Find in Active File |
| `Ctrl+Shift+F` | Search & Replace Across Sketch |
| `Ctrl+Shift+M` | Open Serial Monitor |
| `Ctrl+Shift+L` | Open Serial Plotter |
| `Ctrl+B` | Open Library Manager |
| `Ctrl+J` | Toggle Bottom Panel |
| `Ctrl+,` | Open Preferences & Cloud Settings |
| `Alt+Z` | Toggle Word Wrap |

---

## Security Highlights

- **Zero `setInsecure()`:** Cloud HTTPS OTA and WAN sessions verify TLS using pinned Root CAs (`GTS Root R4`, `ISRG Root X1`, `DigiCert Global Root G2`) with NTP clock sync, streaming SHA-256 firmware integrity checks, and ESP32 rollback cancellation (`esp_ota_mark_app_valid_cancel_rollback()`).
- **Zero Plaintext Tokens on Wi-Fi:** UDP `:53535` beacons carry only SHA-256 token fingerprints; LAN nudges require HMAC-SHA256 signatures, 8-nonce replay filtering, and RFC1918 IP validation; Wireless Serial (`TCP :2323` and Pinggy WAN bridges on dedicated ports `5055`/`5056`) enforces constant-time HMAC challenge-response auth.
- **Locked-Down Desktop & Cloud Gateway:** Flask port `5050` admin routes are locked to loopback (`127.0.0.1` / `::1`) plus a per-launch `SESSION_TOKEN`; Pinggy never exposes port `5050`. Cloudflare Worker/R2 `.bin` and `manifest.json` downloads require a valid Google JWT or registered `device_token` (`dt_*`), with zero wildcard CORS.
- **Encrypted Local Secrets:** Google OAuth tokens and Wi-Fi passwords are stored via OS Keyring (with DPAPI on Windows and `chmod 0600` fallback on POSIX). Wi-Fi passwords are never uploaded to Cloudflare R2.
- **Hardened Archive & Update Safety:** Library `.zip` uploads reject path traversal, symlinks, executables, and zip bombs; in-app updates verify GitHub origin and PE/SHA-256 integrity before replacement.

For full architecture diagrams, API tables, protocol flows, and contributor guides, read [**ARCHITECTURE.md**](ARCHITECTURE.md), or browse the online [**User Guide**](https://airlift-studio.vercel.app/guide).

---

## Running From Source & Self-Hosting

```bash
git clone https://github.com/Ramanand-Shirbhate/AirLift-Studio.git
cd AirLift-Studio
python -m venv venv
# Windows: venv\Scripts\activate   |   Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python app.py
```

**Run the automated test suite:**

```bash
python tests/test_security_and_transfer.py
```

**Optional self-hosting (Cloudflare Worker + R2):** Copy [`.env.example`](.env.example) to `.env` if you want to deploy your own gateway, configure `wrangler.toml` and Google OAuth secrets (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`), then run `npx wrangler deploy` to publish `index.js`.

---

## Contributing, License & Trademarks

Contributions, bug reports, and feature ideas are warmly welcome! Open an issue or submit a Pull Request following [**CONTRIBUTING.md**](CONTRIBUTING.md).

- **Source Code License:** AirLift Studio is licensed under the **GNU Affero General Public License v3.0 (GNU AGPL-3.0)** — see [**LICENSE**](LICENSE) and [**NOTICE**](NOTICE). Any redistributed, forked, or hosted/networked modified version (including deployments of the `index.js` Cloudflare Worker gateway) must preserve original copyright notices, clearly state modifications, and share its complete corresponding source code under AGPL-3.0.
- **Brand & Logo Policy:** The **AirLift Studio** name, logo, and icon assets are protected under [**TRADEMARKS.md**](TRADEMARKS.md) and are not granted for reuse on forks, clones, or unofficial builds.
- **Website & Policies:** [airlift-studio.vercel.app](https://airlift-studio.vercel.app) · [Privacy Policy](https://airlift-studio.vercel.app/privacy) · [Terms of Service](https://airlift-studio.vercel.app/terms)
- **Maintainer:** **Ramanand Shirbhate** — `mr.ramanand.no.1@gmail.com`
