# AirLift Studio — Architecture & Contributor Guide

> **Current Release:** `AirLift Studio v2.0.3` &middot; **Firmware Runtime:** `TEMPLATE_VERSION = "5"` &middot; **License:** GNU AGPL-3.0 (`LICENSE`, `NOTICE`, `TRADEMARKS.md`)
>
> Welcome, contributor! This document is the single source of truth for how **AirLift Studio** is structured, how its **v5 modular Pull-OTA runtime** and **Pinggy WAN Serial bridge** work under the hood, and exactly which files to edit for common tasks.

---

## Table of Contents

1. [Quick Contributor Onboarding (Start Here)](#1-quick-contributor-onboarding-start-here)
2. ["Where to Edit" Task-to-File Map](#2-where-to-edit-task-to-file-map)
3. [Executive Overview & Key Facts](#3-executive-overview--key-facts)
4. [Visual System Architecture & Module Dependencies](#4-visual-system-architecture--module-dependencies)
5. [Repository Structure](#5-repository-structure)
6. [The 5-Slot Modular Firmware Runtime (Template `v5`)](#6-the-5-slot-modular-firmware-runtime-template-v5)
7. [3-Tier Cascading Versioning & Monotonic Build Allocator](#7-3-tier-cascading-versioning--monotonic-build-allocator)
8. [Pinggy WAN Serial & Live Status Bridge](#8-pinggy-wan-serial--live-status-bridge)
9. [OTA Protocol, LAN Discovery & Wireless Serial Security](#9-ota-protocol-lan-discovery--wireless-serial-security)
10. [Complete Backend API Inventory (Flask — 73 URL Rules)](#10-complete-backend-api-inventory-flask--73-url-rules)
11. [Complete Cloudflare Worker Route Inventory (`index.js`)](#11-complete-cloudflare-worker-route-inventory-indexjs)
12. [Storage, Secrets & Offline-Bundled Frontend](#12-storage-secrets--offline-bundled-frontend)
13. [Security Invariants Contributors Must Never Break](#13-security-invariants-contributors-must-never-break)
14. [Automated Test Suite & HIL Hardware Verification](#14-automated-test-suite--hil-hardware-verification)
15. [Packaging, Releases & Troubleshooting](#15-packaging-releases--troubleshooting)
16. [Project Glossary](#16-project-glossary)

---

## 1. Quick Contributor Onboarding (Start Here)

You can get AirLift Studio running from source and verify the full test suite in under 5 minutes.

### Prerequisites
- **Python 3.10+** (tested with 3.12 / 3.13)
- **Node.js 18+** *(only needed for `node --check index.js` or `wrangler deploy`)*
- **Linux desktop dependencies** *(only if launching the GUI on Linux)*:
  - Debian/Ubuntu: `sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1`
  - Fedora: `sudo dnf install python3-gobject gtk3 webkit2gtk4.1`
  - Arch: `sudo pacman -S python-gobject gtk3 webkit2gtk-4.1`

### 5-Minute Local Setup

```bash
git clone https://github.com/Ramanand-Shirbhate/AirLift-Studio.git
cd AirLift-Studio

python -m venv venv
# Windows (PowerShell):  venv\Scripts\Activate.ps1
# Windows (CMD):         venv\Scripts\activate.bat
# Linux / macOS:         source venv/bin/activate

pip install -r requirements.txt
```

### Run From Source (Isolated Dev Data)

By default, AirLift Studio writes mutable user data (databases, preferences, build caches, `webview_data/`, encrypted fallback vault) to your OS-standard **`DATA_DIR`**:
- **Windows:** `%LOCALAPPDATA%\AirLiftStudio`
- **macOS:** `~/Library/Application Support/AirLiftStudio`
- **Linux:** `$XDG_DATA_HOME/AirLiftStudio` (or `~/.local/share/AirLiftStudio`)

To avoid touching your real fleets/settings while hacking, set **`AIRLIFT_DATA_DIR`** to a scratch directory:

```bash
# Linux / macOS
AIRLIFT_DATA_DIR="$(mktemp -d)" python app.py

# Windows (PowerShell)
$env:AIRLIFT_DATA_DIR = "$env:TEMP\airlift_dev"; python app.py
```

### Run Syntax Checks & Test Suite

`tests/test_security_and_transfer.py` automatically isolates itself into a fresh temporary `AIRLIFT_DATA_DIR` before importing `app`, so running tests never mutates your real user databases.

```bash
./run_tests.sh         # py_compile + security, 3-tier version hierarchy, wrapper matrix & Virtual ESP32
./run_tests.sh --full  # adds arduino-cli compile matrix for core ESP32 presets
./run_tests.sh --hil   # hands-free real ESP32 Hardware-in-the-Loop runner (LAN default or --mode cloud)
```

*(On Windows without an activated venv, run `venv\Scripts\python.exe tests\test_security_and_transfer.py`.)*

---

## 2. "Where to Edit" Task-to-File Map

| Contributor Task | Exact Files to Edit | Notes / Verification |
| --- | --- | --- |
| **Add a new ESP32 / ESP8266 board target** | 1. `frontend/templates/partials/bottom_panel.html` (`#board-selector`)<br>2. `frontend/templates/partials/view_usb.html` (`#prov_board_selector`)<br>3. `backend/wrapper.py` (`apply_ota_partition()`, `resolve_led_config()`, `resolve_boot_button_pin()`) | Add `<option value="vendor:arch:board">Label</option>` in both selectors; verify partition scheme gives dual OTA slots and safe LED pin. |
| **Add a new compile-time `#if` toggle to the 5-slot firmware runtime** | 1. `backend/wrapper.py` (`DEFAULT_RUNTIME_CONFIG`, `normalize_runtime_config()`, `analyze_wrapper_config()`, `generate_wrapped_code()`)<br>2. `backend/ota_templates.py` (`MASTER_CPP_TEMPLATE` for ESP32 & `ESP8266_CPP_TEMPLATE` for ESP8266)<br>3. `frontend/templates/partials/toolbar.html` (Runtime Profile popover)<br>4. `frontend/static/js/editor.js` (payload & UI bindings) | Guard unused code with `#if AIRLIFT_<FLAG>` in both templates. Add unit test assertions in `tests/test_security_and_transfer.py`. |
| **Add a new Flask API route** | 1. Appropriate Blueprint in `backend/routes/*.py` (or add new file and register it in `backend/routes/__init__.py`) | **Automatic security:** Every new route automatically inherits the `backend/security.py` `@before_request` gatekeeper (loopback-only + `X-AirLift-Token` / `?token=`). Do **not** add routes to `_LAN_DEVICE_ROUTES` unless they strictly authenticate `Authorization: Bearer dt_*`. |
| **Add a new frontend panel, modal, or Command Palette action** | 1. Panel/modal HTML: `frontend/templates/partials/modals.html` or new `view_*.html` included from `frontend/templates/index.html`<br>2. Navigation button: `frontend/templates/partials/sidebar.html`<br>3. JS logic: relevant module in `frontend/static/js/*.js` (use `core.js` `fetch()` wrapper so `X-AirLift-Token` is injected automatically)<br>4. Command Palette entry: `frontend/static/js/theme_menu.js` (`COMMANDS` list — currently 33 items)<br>5. Styles: `frontend/static/css/{tokens,layout,components}.css` | All icons come from local Phosphor Bold (`ph-bold ph-*`). Keep `data-theme` CSS tokens working in Dark, Light, and High Contrast modes. |
| **Modify the Cloudflare Worker (`index.js`)** | 1. `index.js`<br>2. `wrangler.toml` (only if R2 bucket/bindings change)<br>3. `backend/cloud.py` (client requests) | Run `node --check index.js` and preserve owner/grant authorization, magic-byte validation, and zero wildcard CORS. Deploy with `npx wrangler deploy`. |
| **Modify the Pinggy WAN Serial bridge** | 1. `backend/pinggy_mgr.py` (3-tier waterfall, ports `5055`/`5056`, rollover, leases)<br>2. `backend/routes/serial_routes.py` (`/api/wan_serial/*`)<br>3. `backend/ota_templates.py` (`AIRLIFT_WAN_CHALLENGE` / `AIRLIFT_MIGRATE` handling)<br>4. `index.js` (`POST /*/api/wan/session`) | **Never** forward port `5050` through Pinggy. Keep `build_migrate_line()` HMAC-signed and run stale PID cleanup tests. |
| **Update icons or cross-platform packaging** | 1. Icons: `frontend/static/icons/{airlift.svg,airlift.ico,airlift.icns,favicon.png}` (plus `docs/assets/{airlift.svg,favicon.png}` if brand art changes)<br>2. PyInstaller bundle: `AirLift_Studio.spec` (bump `CFBundleShortVersionString` / `CFBundleVersion` on releases)<br>3. One-line installers: `install.ps1` (CRLF) & `install.sh` (LF)<br>4. CI release matrix: `.github/workflows/release.yml` | `.gitattributes` enforces LF on `*.sh` and CRLF on `*.ps1`. Run `test_desktop_ico_9_dpi_sizes_and_transparent_inapp_svg` when touching icons. |
| **Bump application version** | 1. `backend/config.py` (`APP_VERSION`)<br>2. `AirLift-Installer.py` (`APP_VERSION`)<br>3. `AirLift_Studio.spec` (`CFBundleShortVersionString` / `CFBundleVersion`)<br>4. `frontend/static/js/updater.js` (fallback string only; templates dynamically inject `{{ app_version }}` from Flask) | Do **not** change `TEMPLATE_VERSION` unless the firmware template/protocol itself changes (changing it invalidates `verified_bins` build cache). |

---

## 3. Executive Overview & Key Facts

**AirLift Studio** is a cross-platform desktop IDE and OTA fleet manager for **ESP32**, **ESP32-CAM**, **ESP32-S2/S3/C3**, and **ESP8266** microcontrollers. After a one-time USB bootstrap flash, boards pull authenticated, SHA-256-verified firmware updates over **local LAN** (`:5050` HTTP + HMAC-SHA256 signed UDP `:53535` nudges) or **Cloudflare Worker + R2** (global HTTPS with pinned Root CAs), and support optional **LAN Wireless Serial** (`TCP :2323`) and **on-demand Pinggy WAN Serial** (dedicated ports `5055`/`5056`).

| Fact | Verified Value (from source) |
| --- | --- |
| **App Version** | `2.0.3` (`backend/config.py`, `AirLift-Installer.py`, `AirLift_Studio.spec`) |
| **Firmware Template Version** | `5` (`TEMPLATE_VERSION = "5"` in `backend/config.py`) |
| **License** | GNU AGPL-3.0 (`LICENSE`, `NOTICE`, `TRADEMARKS.md`) |
| **GitHub Repository** | `Ramanand-Shirbhate/AirLift-Studio` (`main`; overridable via `AIRLIFT_GITHUB_REPO`) |
| **Target OSes** | Windows 10/11 (x64), Linux (GTK3/WebKit2GTK), macOS (Apple Silicon / Intel) |
| **Supported Boards (7)** | `esp32`, `esp32cam`, `esp32s2`, `esp32s3`, `esp32c3`, `nodemcuv2`, `generic` (ESP8266) |
| **Desktop Shell** | `pywebview` (`frameless=False, resizable=True, zoomable=False`) with Win32 DWM dark/light title bar sync & saved window bounds |
| **Backend** | Python 3.10+ / Flask (**`73` URL rules** across 9 Blueprints + `/static`) |
| **Frontend** | **100% offline-bundled** Jinja2 (`12` HTML), `3` CSS, `12` classic JS, CodeMirror 5, Tailwind CSS, Phosphor Bold, Inter & JetBrains Mono `.woff2`, transparent `airlift.svg` |
| **Compiler Toolchain** | Managed `arduino-cli` (`esp32:esp32`, `esp8266:esp8266`, `ArduinoJson`) |
| **Cloud Gateway** | Cloudflare Worker `airlift-gateway` (`index.js`, `wrangler.toml`) + R2 bucket `wifey-firmware` |
| **Local Admin Auth** | Loopback-only (`127.0.0.1` / `::1`) + per-launch `SESSION_TOKEN` (`X-AirLift-Token` / `?token=`) |
| **Secret Storage** | OS `keyring` (`"AirLiftStudio"`) → Windows DPAPI `secrets.bin` / POSIX `chmod 0600` `secrets.json` |
| **LocalStorage Secrets** | **None.** `settings_auth.js` explicitly deletes legacy `wifey_pass` from `localStorage`. |
| **Writable Data Dir** | Win: `%LOCALAPPDATA%\AirLiftStudio` • macOS: `~/Library/Application Support/AirLiftStudio` • Linux: `$XDG_DATA_HOME/AirLiftStudio` |
| **Automated Tests** | `./run_tests.sh` (`test_security_and_transfer`, `test_version_hierarchy`, `test_wrapper_matrix`, `test_virtual_esp32`), `--full` (`test_compile_matrix`), `--hil` (`hil_runner.py`) |

---

## 4. Visual System Architecture & Module Dependencies

### 4.1 High-Level System Architecture

```mermaid
flowchart TB
    subgraph UI["Desktop UI Layer (pywebview Native OS Frame, 100% Offline Assets)"]
        Shell["index.html + 11 Jinja2 Partials"]
        JS["12 Classic JS Modules + Token-Injecting fetch()"]
        Vendor["Local CodeMirror 5, Tailwind, Phosphor Bold, WOFF2 Fonts"]
    end

    subgraph API["Flask API Layer (0.0.0.0:5050)"]
        Gate["backend/security.py (@before_request Gatekeeper)"]
        BPs["9 Blueprints (73 URL Rules)"]
        SSE["SSE Streams (/api/events, /serial, /wserial, /wan_serial)"]
    end

    subgraph Core["Backend Services (backend/)"]
        Cfg["config.py + platform_utils.py + secrets.py"]
        Store["storage.py (DatabaseManager, PrefsManager, Autosave)"]
        Wrap["wrapper.py + ota_templates.py (v5 5-Slot Stripping)"]
        TC["toolchain.py (arduino-cli + per-FQBN build_cache)"]
        LAN["network_lan.py (UDP :53535)"]
        Ser["serial_mgr.py (pyserial + TCP :2323)"]
        Pinggy["pinggy_mgr.py (Ports 5055/5056 + 52m Rollover)"]
        Upd["updater.py (GitHub Releases + SHA-256)"]
        Cloud["cloud.py + auth.py (PKCE OAuth + Worker)"]
    end

    subgraph Data["Persistence & Vault"]
        Dir["DATA_DIR (airlift_db.json, airlift_prefs.json, workspace_autosave.json)"]
        Vault["OS keyring / DPAPI secrets.bin / chmod 0600 secrets.json"]
        Bins["firmware_storage/ (output, verified_bins, lan_firmware)"]
    end

    subgraph Ext["External Services & Hardware"]
        Worker["Cloudflare Worker (airlift-gateway) + R2"]
        Google["Google OAuth 2.0 (PKCE)"]
        GH["GitHub Releases (SHA256SUMS.txt)"]
        Tunnel["Pinggy Relay (SSH tlstcp -> tcp -> CLI)"]
        MCU["ESP32 / ESP8266 Node (NVS airlift_prefs / EEPROM AL40)"]
    end

    UI -->|"X-AirLift-Token / ?token="| Gate
    Gate --> BPs
    BPs --> Core
    Core --> Data
    Cloud -->|"HTTPS + Bearer JWT"| Worker
    Cloud -->|"PKCE via Worker"| Google
    Upd -->|"HTTPS 5s timeout"| GH
    Pinggy <-->|"Reverse TCP 5055/5056 (NEVER 5050)"| Tunnel
    Tunnel <-->|"AIRLIFT_WAN_CHALLENGE / AIRLIFT_MIGRATE"| MCU
    TC -->|"subprocess_kwargs()"| MCU
    LAN <-->|"UDP :53535 hashed beacon / HMAC nudge"| MCU
    Ser <-->|"TCP :2323 AIRLIFT_CHALLENGE"| MCU
    MCU -->|"HTTPS + Bearer dt_* + Root CAs"| Worker
    MCU -->|"LAN HTTP + Bearer dt_*"| Gate
```

### 4.2 Module Dependency Graph

```mermaid
graph LR
    appPy["app.py"] --> config["backend/config.py"]
    appPy --> security["backend/security.py"]
    appPy --> routesInit["backend/routes/__init__.py"]
    appPy --> desktopApi["backend/desktop_api.py"]
    appPy --> networkLan["backend/network_lan.py"]
    appPy --> pinggyMgr["backend/pinggy_mgr.py"]
    appPy --> cloud["backend/cloud.py"]
    appPy --> toolchain["backend/toolchain.py"]

    config --> platformUtils["backend/platform_utils.py"]
    storage["backend/storage.py"] --> secrets["backend/secrets.py"]
    storage --> config
    security --> state["backend/state.py"]
    updater["backend/updater.py"] --> platformUtils
    updater --> storage
    wrapper["backend/wrapper.py"] --> otaTpl["backend/ota_templates.py"]
    wrapper --> storage
    networkLan --> security
    networkLan --> platformUtils
    serialMgr["backend/serial_mgr.py"] --> security
    pinggyMgr --> auth["backend/auth.py"]
    pinggyMgr --> platformUtils
    auth --> storage
    cloud --> auth
    cloud --> networkLan

    routesInit --> rPages["pages.py"]
    routesInit --> rAuth["auth_routes.py"]
    routesInit --> rBuild["build_routes.py"]
    routesInit --> rOta["ota_routes.py"]
    routesInit --> rSer["serial_routes.py"]
    routesInit --> rLib["library_routes.py"]
    routesInit --> rCollab["collab_routes.py"]
    routesInit --> rSet["settings_routes.py"]
    routesInit --> rUpd["update_routes.py"]
```

### 4.3 Annotated UI Layout Wireframe

![UI Layout Map](docs/assets/ui-layout-map.svg)

---

## 5. Repository Structure

```text
AirLift-Studio/
├── app.py                                Entry point: create_app(), gatekeeper, daemon threads, native pywebview window
├── AirLift_Studio.spec                   Cross-platform PyInstaller spec (Windows .exe, macOS .app, Linux binary)
├── AirLift-Installer.py                  Cross-platform Tkinter Setup Wizard (Install, Update, Uninstall, --update, --cli)
├── install.ps1                           Windows 1-command PowerShell installer (CRLF; SHA-256 + source fallback)
├── install.sh                            Linux & macOS 1-command Bash installer (LF; SHA-256 + source fallback)
├── index.js                              Hardened Cloudflare Worker gateway (airlift-gateway)
├── wrangler.toml                         Cloudflare Worker R2 binding (bucket_name = "wifey-firmware")
├── requirements.txt                      Python dependencies (incl. keyring, cryptography, pywebview, pyserial, boto3)
├── .env.example                          Optional self-hosting & AIRLIFT_GITHUB_REPO overrides
├── .gitattributes                        Enforces LF for *.sh and CRLF for *.ps1
├── .gitignore                            Hardened ignore list (venvs, secrets, DBs, build caches, runtime dirs)
├── LICENSE                               GNU AGPL-3.0 License
├── NOTICE                                Required copyright & AGPL notice
├── TRADEMARKS.md                         AirLift Studio name & logo policy
├── CONTRIBUTING.md                       PR workflow & contributor guidelines
├── README.md                             Project overview & quick-install guide
├── ARCHITECTURE.md                       This architecture & contributor manual
├── .github/workflows/release.yml         Tag-only (v*.*.*) GitHub Actions matrix (Win/Linux/macOS + SHA256SUMS.txt)
├── tests/
│   └── test_security_and_transfer.py     Automated security, crypto, wrapper v5, Pinggy HMAC, autosave & icon tests
├── backend/
│   ├── __init__.py                       Package marker
│   ├── config.py                         APP_VERSION="2.0.3", TEMPLATE_VERSION="5", DATA_DIR migration, semver, port constants
│   ├── platform_utils.py                 OS paths, subprocess_kwargs(), file manager reveal, LAN IP, serial hints
│   ├── secrets.py                        Encrypted vault (OS keyring -> DPAPI secrets.bin / POSIX chmod 0600 secrets.json)
│   ├── security.py                       @before_request gatekeeper, safe_zip_inspect(), RFC1918, beacon hash, HMAC helpers
│   ├── state.py                          SESSION_TOKEN, thread locks, live queues, SETUP/WARMUP/UPDATE state dicts
│   ├── storage.py                        DatabaseManager (strips OAuth), PrefsManager (strips wifi_pass), autosave helpers
│   ├── auth.py                           Google PKCE client_id fetch, token refresh, build_cloud_headers()
│   ├── cloud.py                          Cloudflare Worker client, R2 fallback, optional Ngrok, 60s collab sync loop
│   ├── ota_templates.py                  v5 ESP32 & ESP8266 C++ templates (compile-time stripping, pinned Root CAs, 0 setInsecure())
│   ├── wrapper.py                        5-slot schema, connectivity auto-detect, LED auto-pin map, build cache SHA-256 digest
│   ├── toolchain.py                      Verified TLS arduino-cli bootstrap, warm-up, verified_bins, library management
│   ├── network_lan.py                    UDP :53535 hashed beacon listener, online monitor, HMAC nudge sender
│   ├── serial_mgr.py                     USB pyserial lifecycle + v4/v5 TCP :2323 challenge-response WirelessSerialSession
│   ├── pinggy_mgr.py                     On-demand Pinggy WAN Serial bridge (5055/5056, 3-tier waterfall, 52m rollover)
│   ├── desktop_api.py                    pywebview JS bridge: file/folder dialogs, open_url, Win32 DWM theme, window bounds
│   ├── updater.py                        GitHub Releases updater (OS/arch match, SHA256SUMS.txt, PE MZ swap / manual reveal)
│   └── routes/
│       ├── __init__.py                   Registers all 9 Flask Blueprints
│       ├── pages.py                      /, /api/health, /api/setup_status, /api/events/stream, JSON error handlers
│       ├── auth_routes.py                /api/auth/* (Google PKCE, local_bypass, callback, status, signout)
│       ├── build_routes.py               /preview, /api/wrapper/analyze, /api/compile/stream, /api/bin/*, /flash/stream
│       ├── ota_routes.py                 /api/manifest, /api/device/*, /api/deploy*, /api/fleet*, /api/lan/*, /api/devices/export|import
│       ├── serial_routes.py              /api/ports, /api/serial/*, /api/wserial/*, /api/wan_serial/*
│       ├── library_routes.py             /api/lib/* (list, search, install, uninstall, hardened ZIP upload, examples)
│       ├── collab_routes.py              /api/cloud/sync, /api/account/recover, /api/collab/*
│       ├── settings_routes.py            /api/db, /api/live, /api/prefs, /api/settings, /api/network/mode, /api/workspace/*
│       └── update_routes.py              /api/app/update/{check,status,apply}
├── frontend/
│   ├── templates/
│   │   ├── index.html                    Master Jinja2 shell (airlift-token meta, local vendor assets, ordered JS tags)
│   │   └── partials/                     11 modular partials (menu_bar, toolbar, sidebar, 6 views, bottom_panel, modals)
│   └── static/
│       ├── css/                          tokens.css, layout.css, components.css (Dark/Light/High Contrast/System themes)
│       ├── js/                           12 ordered classic JS modules (core, theme_menu, editor, build_deploy, usb_prov, libraries, fleets, collab, serial_plotter, settings_auth, updater, init)
│       ├── icons/                        airlift.svg (transparent), airlift.ico (9 DPI sizes), airlift.icns, favicon.png, banner + sources
│       └── vendor/                       Offline-bundled CodeMirror 5, Tailwind CSS, Phosphor Bold, Inter & JetBrains Mono WOFF2
└── docs/
    ├── {index,guide,install,query}.html  Static documentation pages
    └── assets/                           airlift.svg, favicon.png, ui-layout-map.svg, ota-packet-flow.svg, data-storage-map.svg, styles.css, site.js
```

---

## 6. The 5-Slot Modular Firmware Runtime (Template `v5`)

`backend/wrapper.py` and `backend/ota_templates.py` emit compile-time `#define` flags so unused stacks (TLS, Root CAs, NTP, UDP listeners, Wireless Serial servers, LED helpers) are stripped completely by the C++ preprocessor before linking.

### Compile-Time `#define` Flag Breakdown

| Slot | `#define` Macro | Values | Effect When `0` / `1` |
| --- | --- | --- | --- |
| **1. Connectivity & Boot** | `AIRLIFT_OFFLINE_PROJECT` | `0` \| `1` | Computed from `connectivity_mode` (`auto` scans main sketch + companion `.ino`/`.pde`/`.h`/`.hpp`/`.cpp`/`.c` files with comments stripped) when `net_mode == 0`. When `1`, Wi-Fi shuts down after OTA checks to save RAM/power. |
| **1. Boot Mode** | `AIRLIFT_INSTANT_BOOT` | `0` \| `1` | When `AIRLIFT_OFFLINE_PROJECT == 1`: `1` runs a temporary FreeRTOS check task on **Core 0** on dual-core ESP32 targets (`portNUM_PROCESSORS > 1`) so `setup()`/`loop()` start with 0 ms lag (non-blocking state machine on single-core targets). `0` (**Max RAM**) checks OTA before `setup()` line 1, then calls `WiFi.disconnect(true)` + `WiFi.mode(WIFI_OFF)`. |
| **2. Ping Schedule** | `AIRLIFT_PING_ENABLED` | `0` \| `1` | `0` compiles out periodic check timers (**Boot / Manual Only**). `1` enables overflow-safe 64-bit timers (`esp_timer_get_time()` on ESP32; 64-bit millis accumulator on ESP8266). |
| **2. Ping Interval** | `AIRLIFT_PING_INTERVAL_SEC` | `uint64` (`0` or `>= 5`) | Computed from `ping_value` × `ping_unit` (`seconds=1`, `minutes=60`, `hours=3600`, `days=86400`, `months=2592000`). |
| **3. Deep Sleep** | `AIRLIFT_DEEP_SLEEP` | `0` \| `1` | Tracks elapsed sleep time in `RTC_DATA_ATTR` (ESP32) or RTC user memory + EEPROM (ESP8266) so normal wakeups skip Wi-Fi in `< 1 ms` until the scheduled check window arrives. Provides `AirLift.deepSleep(sec)`, `AirLift.checkNow()`, `AirLift.isWifiActive()`. |
| **4. LAN OTA** | `AIRLIFT_ENABLE_LAN` | `0` \| `1` | Enables UDP `:53535` hashed beacons, HMAC-SHA256 nudges, and LAN HTTP pulls. |
| **4. Cloud OTA** | `AIRLIFT_ENABLE_CLOUD` | `0` \| `1` | Enables HTTPS pulls from Cloudflare Worker + R2. |
| **4. LAN Serial** | `AIRLIFT_ENABLE_LAN_SERIAL` | `0` \| `1` | Enables TCP `:2323` challenge-response Wireless Serial bridge. |
| **4. WAN Serial** | `AIRLIFT_ENABLE_WAN_SERIAL` | `0` \| `1` | Enables outbound Pinggy WAN Serial discovery & live status. |
| **Derived TLS Gate** | `AIRLIFT_HAS_TLS` | `(CLOUD \|\| WAN_SERIAL)` | Automatically compiles in Root CA bundle (`GTS Root R4`, `ISRG Root X1`, `DigiCert Global Root G2`), `WiFiClientSecure`/`BearSSL`, and NTP time sync **only** when Cloud OTA or WAN Serial is enabled. |
| **5. LED Feedback** | `AIRLIFT_LED_ENABLED` | `0` \| `1` | Enables non-blocking status patterns; releases pin after offline Wi-Fi shutdown. |
| **5. LED Pin** | `AIRLIFT_LED_PIN` / `ACTIVE_LOW` / `USE_RGB` | integer / `0\|1` / `0\|1` | Board-aware safe defaults (overridable via `led_pin` & `led_active_low`). |
| **Escape Hatch** | `AIRLIFT_BOOT_BTN_PIN` | `0` or `9` | `GPIO 9` on ESP32-C3; `GPIO 0` elsewhere. Hold LOW `> 300 ms` on reset to force an OTA check even in boot-only or deep-sleep builds. |

### Board Partition & Auto LED Pin Map (`backend/wrapper.py`)

| Board | FQBN | Auto OTA Partition / Flash | Auto LED Pin | Polarity / Type | Boot Button |
| --- | --- | --- | --- | --- | --- |
| ESP32 Dev Module | `esp32:esp32:esp32` | `PartitionScheme=min_spiffs` | GPIO `2` | Active High | GPIO `0` |
| **ESP32-CAM (AI Thinker)** | `esp32:esp32:esp32cam` | `PartitionScheme=min_spiffs` | **GPIO `33`** *(never GPIO 4 flash!)* | **Active Low** | GPIO `0` |
| ESP32-S2 | `esp32:esp32:esp32s2` | `PartitionScheme=min_spiffs` | `RGB_BUILTIN` / `LED_BUILTIN` | RGB / Active High | GPIO `0` |
| ESP32-S3 | `esp32:esp32:esp32s3` | `PartitionScheme=min_spiffs` | `RGB_BUILTIN` / `LED_BUILTIN` | RGB / Active High | GPIO `0` |
| ESP32-C3 | `esp32:esp32:esp32c3` | `PartitionScheme=min_spiffs` | `RGB_BUILTIN` / `LED_BUILTIN` | RGB / Active High | **GPIO `9`** |
| NodeMCU 1.0 (ESP-12E) | `esp8266:esp8266:nodemcuv2` | `eesz=4M2M` | GPIO `2` | Active Low | GPIO `0` |
| Generic ESP8266 | `esp8266:esp8266:generic` | `eesz=1M64` | GPIO `2` | Active Low | GPIO `0` |

### Build Cache & Partition Rules
`build_firmware_source()` computes a SHA-256 digest over `(TEMPLATE_VERSION | fqbn | runtime_config_json | wrapped_code | extra_files_json)`. Unchanged builds reuse cached binaries from `DATA_DIR/firmware_storage/verified_bins/`. Custom edits in the `OTA_Wrapped.ino` tab hash with `"CUSTOM|"` prefix instead.

---

## 7. 3-Tier Cascading Versioning & Monotonic Build Allocator

AirLift Studio resolves OTA firmware targets across three tiers while preserving `"DefaultFleet"` as the internal storage key and Cloudflare Worker path segment for zero-downtime compatibility:

| Tier | Display Label | Internal Key / Manifest Path | Cascade Scope on Deploy |
| --- | --- | --- | --- |
| **1. Global** | **All Nodes** | `DefaultFleet` (`/users/<slot>/DefaultFleet/manifest.json`) | Updates **All Nodes**, **every custom fleet**, and **every node** (and syncs their cloud manifests). |
| **2. Fleet** | `<FleetName>` | `<FleetName>` (`/users/<slot>/<FleetName>/manifest.json`) | Updates **this fleet** and **every node in this fleet**. Leaves `All Nodes` and other fleets untouched. |
| **3. Node** | `<device_id>` | `/users/<slot>/devices/<device_id>/manifest.json` | Updates **only the targeted node(s)**. Leaves `All Nodes` and fleets untouched. |

### Effective Target Resolution & Tie-Breaking
- **Rule:** Highest build integer wins. On a tie for highest, the broader tier wins: **`All Nodes > Fleet > Node`**.
- **Backend:** `DatabaseManager.resolve_effective_target(fleet_id, device_id)` evaluates `All Nodes -> Custom Fleet -> Node` and replaces the winner only on strict `candidate_build > best_build`.
- **Firmware (ESP32 & ESP8266):** `airlift_check_ota()` polls in strict order **LAN (`server_override` or stored `g_api_base`/`g_ee.api_base`, 3s timeout) → All Nodes (`cloud_global`, 8s) → Fleet (`cloud_fl`, 8s) → Node (`cloud_dev`, 8s)**, replacing the winner only on strict `tb > best_tb`.
- **Stale Manifest Prevention:** `AIRLIFT_FORCE_IDENTITY` clears `cloud_global`, `cloud_fl`, and `cloud_dev` in NVS/EEPROM whenever provisioning emits empty URLs (such as LAN-only mode or `DefaultFleet`).

### Strictly Monotonic `max_allocated_build` Allocator
- `airlift_db.json` tracks a monotonic integer `max_allocated_build` (floor `100`), preserved across cloud state recovery and ratcheted on load from all fleet `target_build`s and device `current_build` / `target_build` / `custom_build_override` values.
- Re-provisioning a board (`register_or_update_device()`) ratchets `max_allocated_build` **before** resetting that node's build, and every deploy includes `max_allocated_build + 1` and bumps `max_allocated_build` immediately. Published build numbers and R2 binary keys (`firmware_b<N>.bin`) are never overwritten.

### Offline 100% Max RAM & Instant Boot Modes
- **Instant Boot (`AIRLIFT_INSTANT_BOOT = 1`):** Dual-core ESP32 targets spawn a temporary FreeRTOS check task on **Core 0** (`12 KB` stack) so user `setup()`/`loop()` begin with zero Wi-Fi lag.
- **100% Max RAM (`AIRLIFT_INSTANT_BOOT = 0`):** Runs the OTA check cleanly at fresh-boot peak heap before `setup()` line 1, uses a safe `1024`-byte stack buffer during `airlift_flash_with_sha256()`, and shuts Wi-Fi off completely after the check so 100% of user runtime RAM stays free.

---

## 8. Pinggy WAN Serial & Live Status Bridge

`backend/pinggy_mgr.py` provides zero-signup outbound WAN Serial and live status monitoring **without ever exposing Flask port `5050`**.

### Key Architectural Parameters
- **Dedicated Local TCP Bridges:** `WAN_BRIDGE_PORT_PRIMARY = 5055`, `WAN_BRIDGE_PORT_ROLLOVER = 5056` bound strictly to `127.0.0.1`.
- **Crash-Proof PID Cleanup:** Tracked in `DATA_DIR/pinggy.pid`; `cleanup_stale_pinggy_pids()` runs on app startup and before every new tunnel launch to reap orphaned `ssh` / `pinggy` processes.
- **Dedicated Ed25519 SSH Key:** `DATA_DIR/ssh/airlift_pinggy_ed25519` (passphrase-less, `BatchMode=yes`) so OpenSSH never prompts interactively.
- **3-Tier Tunnel Waterfall (`PinggyWanSession._open_tunnel()`):**
  1. **OS OpenSSH (`tlstcp@free.pinggy.io:443`)** — preferred TLS-wrapped tunnel.
  2. **OS OpenSSH (`tcp@free.pinggy.io:443`)** — automatic fallback if TLS mode fails or `use_tls=False`.
  3. **Standalone Pinggy CLI (`_download_pinggy_cli()`)** — auto-downloaded helper into `DATA_DIR/bin/` if OpenSSH is unavailable.
- **10-Minute Expiring Cloud Lease:** `WAN_LEASE_SECONDS = 600`, published to `POST /*/api/wan/session` with `action: "start" | "heartbeat" | "stop"`. Refreshed every `WAN_HEARTBEAT_SECONDS = 300` (5 minutes) so crashed desktops auto-expire cleanly.
- **52-Minute Make-Before-Break Rollover:** At `WAN_ROLLOVER_SECONDS = 52 * 60`, before Pinggy's free-tier 60-minute tunnel limit expires, the desktop opens a second tunnel on the alternate bridge port (`5055` ↔ `5056`), publishes the new session heartbeat, sends an HMAC-signed `AIRLIFT_MIGRATE <host> <port> <nonce> <sig>\n` line over the active socket, waits up to 15s for the board to authenticate on the new bridge, swaps pointers atomically, and only then tears down the old tunnel.

### WAN Serial Handshake & Rollover Flow

```mermaid
sequenceDiagram
    participant IDE as "Desktop IDE (pinggy_mgr.py)"
    participant Worker as "Cloudflare Worker (/*/api/wan/session)"
    participant Tunnel as "Pinggy Relay (5055 / 5056)"
    participant MCU as "ESP32 / ESP8266 (v5)"

    IDE->>Tunnel: Open tunnel -> 127.0.0.1:5055 (SSH tlstcp -> tcp -> CLI)
    IDE->>Worker: POST action="start" (lease = 10 min)
    MCU->>Worker: Poll cloud session during check-in
    MCU->>Tunnel: Connect to host:port
    IDE->>MCU: AIRLIFT_WAN_CHALLENGE <16-hex nonce>
    MCU->>IDE: AIRLIFT_WAN_AUTH <device_id> <hmac("wan:" + nonce)>
    IDE->>MCU: AIRLIFT_WAN_OK
    Note over IDE,MCU: Full-duplex serial & live status active
    loop Every 5 min
        IDE->>Worker: POST action="heartbeat" (extend lease +10 min)
    end
    Note over IDE,Tunnel: Minute 52: Make-before-break rollover
    IDE->>Tunnel: Open alternate tunnel -> 127.0.0.1:5056
    IDE->>Worker: POST action="heartbeat" (new host:port)
    IDE->>MCU: AIRLIFT_MIGRATE <new_host> <new_port> <nonce> <hmac>
    MCU->>Tunnel: Authenticate on alternate bridge (:5056)
    IDE->>Tunnel: Close old tunnel (:5055)
```

---

## 9. OTA Protocol, LAN Discovery & Wireless Serial Security

![OTA Packet Flow](docs/assets/ota-packet-flow.svg)

- **Hashed UDP `:53535` Beacons:** Boards broadcast `{"v":5,"device_id":"...","token_hash":"<sha256('beacon:'+device_token)>","ip":"...","build":100,"tcp":2323}`. Raw `device_token` values **never** appear on Wi-Fi.
- **HMAC-SHA256 Signed Dynamic-IP Nudges:** `nudge_devices()` embeds the deploying PC's live LAN IP (`get_primary_lan_ip()`), a random 16-hex `nonce`, and `sig = hmac_sha256(device_token, "check_update|device_id|server|nonce")`. Boards verify in constant time, reject replayed nonces (8-entry ring buffer), verify `server` is `http://` targeting a private RFC1918 IPv4 (`10.*`, `172.16-31.*`, `192.168.*`), and pull immediately.
- **Periodic LAN Fallback (`g_api_base` / `g_ee.api_base`):** When UDP broadcasts are blocked by hotspot AP/client isolation, `airlift_check_ota()` falls back to the stored LAN server base URL (`3000 ms` timeout on `http://` LAN URLs, `8000 ms` on `https://` Cloud URLs) so remote boards fail over to Cloud manifests quickly.
- **Pinned TLS, Progress Diagnostics & Streaming SHA-256:** When `AIRLIFT_HAS_TLS == 1`, boards sync NTP (`pool.ntp.org`, `time.cloudflare.com`), pin `GTS Root R4`, `ISRG Root X1`, and `DigiCert Global Root G2` (`setCACert` on ESP32; `BearSSL::X509List` on ESP8266; zero `setInsecure()`), send `Authorization: Bearer <device_token>`, log labeled tier status and 25% download progress using a `1024`-byte stack buffer (`30s` HTTP timeout, `20s` read-stall timeout), and hash chunks on the fly during `Update.write()`. Any mismatch calls `Update.abort()` and skips reboot.
- **Rollback-Safe Boot Confirmation:** Verified flashes record `pending_build` in NVS (`"airlift_prefs"`) or EEPROM (`AL51` + `FNV-1a` checksum). `airlift_running_build()` inspects `esp_ota_get_state_partition()` on ESP32 (without marking the app valid prematurely): it reports `pending_build` while `ESP_OTA_IMG_PENDING_VERIFY` and clears failed `pending_build` if the bootloader rolled back to `ESP_OTA_IMG_VALID`. Only after Wi-Fi/boot confirmation does ESP32 call `esp_ota_mark_app_valid_cancel_rollback()` and post `POST /api/device/notify_flash`.
- **LAN Wireless Serial (`TCP :2323`):** Sends `AIRLIFT_CHALLENGE <16-hex nonce>\n`; client must respond within 3s with `AIRLIFT_AUTH <hmac_sha256(device_token, "wserial:" + nonce)>\n` to receive `AIRLIFT_OK\n`.

---

## 10. Complete Backend API Inventory (Flask — 73 URL Rules)

Every route is locked by `backend/security.py` (`@before_request`) unless noted as LAN Device-Facing or Loopback-Only Public.

| Blueprint (`backend/routes/`) | Method(s) | Route | Auth Tier |
| --- | --- | --- | --- |
| `static` (Flask built-in) | `GET` | `/static/<path:filename>` | Loopback only |
| `pages.py` | `GET` | `/` | Loopback only |
| `pages.py` | `GET` | `/api/health` | Loopback only |
| `pages.py` | `GET` | `/api/setup_status`, `/api/events/stream` | Loopback + `SESSION_TOKEN` |
| `auth_routes.py` | `GET` | `/api/auth/callback` | Loopback only (OAuth redirect) |
| `auth_routes.py` | `GET, POST` | `/api/auth/login`, `/api/auth/signout` | Loopback + `SESSION_TOKEN` |
| `auth_routes.py` | `POST` | `/api/auth/local_bypass` | Loopback + `SESSION_TOKEN` |
| `auth_routes.py` | `GET` | `/api/auth/status` | Loopback + `SESSION_TOKEN` |
| `build_routes.py` | `POST` | `/preview`, `/api/wrapper/analyze`, `/api/compile/stream`, `/flash/stream` | Loopback + `SESSION_TOKEN` |
| `build_routes.py` | `GET` | `/api/download_bin`, `/api/bin/info` | Loopback + `SESSION_TOKEN` |
| `build_routes.py` | `POST` | `/api/bin/inspect`, `/api/bin/save_as` | Loopback + `SESSION_TOKEN` |
| `ota_routes.py` | `GET` | `/api/manifest`, `/api/lan/firmware/<filename>` | **Any LAN IP; Bearer `device_token` required** |
| `ota_routes.py` | `POST` | `/api/device/notify_flash` | **Any LAN IP; Bearer `device_token` required** |
| `ota_routes.py` | `GET` | `/api/lan/devices` | Loopback + `SESSION_TOKEN` |
| `ota_routes.py` | `POST` | `/api/deploy`, `/api/deploy_compiled`, `/api/fleets/batch_update`, `/api/fleet/create`, `/api/fleet/delete`, `/api/device/delete`, `/api/device/override`, `/api/device/reassign_fleet`, `/api/devices/export`, `/api/devices/import` | Loopback + `SESSION_TOKEN` |
| `serial_routes.py` | `GET` | `/api/ports`, `/api/serial/stream`, `/api/wserial/stream`, `/api/wan_serial/status`, `/api/wan_serial/stream` | Loopback + `SESSION_TOKEN` |
| `serial_routes.py` | `POST` | `/api/serial/{connect,disconnect,send}`, `/api/wserial/{connect,disconnect,send}`, `/api/wan_serial/{connect,disconnect,send,trigger_ota}` | Loopback + `SESSION_TOKEN` |
| `library_routes.py` | `GET` | `/api/lib/list`, `/api/lib/search`, `/api/lib/examples` | Loopback + `SESSION_TOKEN` |
| `library_routes.py` | `POST` | `/api/lib/{install,uninstall,upload,example/content}` | Loopback + `SESSION_TOKEN` |
| `collab_routes.py` | `GET, POST` | `/api/cloud/sync` | Loopback + `SESSION_TOKEN` |
| `collab_routes.py` | `GET` | `/api/collab/state`, `/api/collab/catalog` | Loopback + `SESSION_TOKEN` |
| `collab_routes.py` | `POST` | `/api/account/recover`, `/api/collab/{request,respond,revoke,extend}` | Loopback + `SESSION_TOKEN` |
| `settings_routes.py` | `GET` | `/api/db`, `/api/live` | Loopback + `SESSION_TOKEN` |
| `settings_routes.py` | `GET, POST` | `/api/prefs`, `/api/settings`, `/api/network/mode`, `/api/workspace/autosave` | Loopback + `SESSION_TOKEN` |
| `settings_routes.py` | `POST` | `/api/workspace/{open_folder,save_folder}` | Loopback + `SESSION_TOKEN` |
| `update_routes.py` | `GET` | `/api/app/update/check`, `/api/app/update/status` | Loopback + `SESSION_TOKEN` |
| `update_routes.py` | `POST` | `/api/app/update/apply` | Loopback + `SESSION_TOKEN` |

---

## 11. Complete Cloudflare Worker Route Inventory (`index.js`)

| Route | Method(s) | Auth | Purpose |
| --- | --- | --- | --- |
| `/` | `GET` | Public | Minimal HTML gateway status page |
| `/privacy` | `GET` | Public | Concise Privacy Policy |
| `/api/health`, `/health` | `GET` | Public | Health + `oauth_ready` status |
| `/api/auth/config` | `GET` | Public | Returns public `GOOGLE_CLIENT_ID` (never secret) |
| `/api/auth/exchange` | `POST` | Public (PKCE + loopback URI regex) | Server-side Google OAuth code exchange |
| `/api/auth/refresh` | `POST` | Public (`refresh_token`) | Server-side Google ID token refresh |
| `/api/collab/catalog` | `GET` | Google JWT | Filtered non-sensitive owner catalog |
| `/api/collab/submit_request` | `POST` | Google JWT | Stamped collaborator access request |
| `/api/collab/shared_mutation` | `POST` | Google JWT + active grant | Verified shared fleet/node mutation |
| `/*/airlift_db.json` (fallback `wifey_db.json`) | `GET` / `PUT` / `POST` | Slot owner (filtered read on `*_collab`) | Multi-tenant cloud DB & mailbox sync |
| `/*/api/firmware/upload` | `POST` | Google JWT (owner or active grant) | Enforces `4096 B`–`6 MB`, `0xE9`/`0x1F8B`, writes `sha256` into `manifest.json` |
| `/*/api/manifest/update` | `POST` | Google JWT (owner or active grant) | Updates or clears static cloud manifests |
| `/*/api/wan/session` | `POST` | Google JWT | Publishes/refreshes/clears 10-minute Pinggy WAN Serial leases |
| `/users/<slot>/api/device/notify_flash` | `POST` | Registered `dt_*` Bearer token | Records post-reboot OTA confirmation from WAN/Cloud boards |
| `/*/*.bin`, `/*/manifest.json` | `GET` / `HEAD` | Google JWT or registered `dt_*` (60s cache) | Serves firmware with exact `Content-Length`, `X-Firmware-SHA256`, `no-store` |

---

## 12. Storage, Secrets & Offline-Bundled Frontend

![Data Storage Map](docs/assets/data-storage-map.svg)

- **Workspace Persistence:** `DATA_DIR/workspace_autosave.json` atomically saves open files (max 50 files / 5 MB, rejects traversal), active tab, `OTA_Wrapped.ino` edit state, cursor, selected board FQBN, and 5-slot `runtime_config`.
- **Browser `localStorage` Keys (Non-Sensitive UI Prefs Only):** `wifey_theme`, `wifey_ssid`, `wifey_sidebar_panel`, `wifey_sidebar_width`, `wifey_bottom_height`. Legacy `wifey_pass` is actively removed by `frontend/static/js/settings_auth.js` on read/write.
- **100% Offline Frontend Assets (`frontend/static/vendor/`):**
  - `codemirror/` — CodeMirror 5.65.13 + addons + Arduino C++ overlay
  - `tailwind/tailwindcss.min.js` — Local Tailwind CSS runtime
  - `phosphor/bold/` — `style.css` + `Phosphor-Bold.woff2`
  - `fonts/` — `fonts.css` + `inter-normal-400.woff2` + `jetbrains-mono-normal-400.woff2`
  - **Zero external CDN requests** are required to render the IDE UI.
- **Legacy Compatibility Notes:** `R2_BUCKET = "wifey-firmware"`, `wifey_*` `localStorage` UI preference keys, and automatic one-time migration from `wifey_db.json` / `wifey_prefs.json` are retained intentionally for seamless upgrades.

---

## 13. Security Invariants Contributors Must Never Break

1. **Zero `setInsecure()` anywhere in firmware templates:** Both `MASTER_CPP_TEMPLATE` and `ESP8266_CPP_TEMPLATE` must validate TLS certificates against `WIFEY_ROOT_CA_BUNDLE` with NTP sync. Enforced automatically by `test_template_version_and_no_setinsecure`.
2. **Zero wildcard CORS in `index.js`:** Never add `Access-Control-Allow-Origin: *` to Worker responses; desktop calls originate natively outside browser CORS.
3. **Zero exposure of Flask port `5050` through Pinggy:** Pinggy tunnels must only bind to dedicated localhost bridges (`5055` / `5056`) guarded by reverse HMAC-SHA256 `AIRLIFT_WAN_CHALLENGE` / `AIRLIFT_WAN_AUTH`.
4. **Zero plaintext secrets in JSON, R2, UDP, or `localStorage`:**
   - Never persist `oauth_id_token`, `oauth_refresh_token`, or `wifi_pass` into `airlift_db.json`, `airlift_prefs.json`, Cloudflare R2, or `localStorage`. Store them exclusively via `backend/secrets.py`.
   - Never transmit raw `device_token` values over UDP `:53535` (beacons send `sha256("beacon:" + token)` only).
5. **Loopback + `SESSION_TOKEN` gatekeeper:** All admin/build/serial/settings routes in Flask must remain behind `backend/security.py`'s `before_request` hook.
6. **Hardened archive & update verification:** Never bypass `safe_zip_inspect()` on library `.zip` uploads or `SHA256SUMS.txt` / GitHub HTTPS origin checks in `backend/updater.py`.

---

## 14. Automated Test Suite & HIL Hardware Verification

AirLift Studio ships a multi-layer automated test suite orchestrated by `./run_tests.sh` (auto-detects the active Python virtualenv and isolates data via temporary `AIRLIFT_DATA_DIR`):

| Layer | Suite / Command | What It Verifies |
| --- | --- | --- |
| **Static & Security** | `py_compile` + `tests/test_security_and_transfer.py` | Gatekeeper loopback + `SESSION_TOKEN`, ZIP traversal hardening, encrypted `.airlift-backup` round-trip, HMAC nudges, zero `setInsecure()`, desktop icon integrity |
| **3-Tier Versioning** | `tests/test_version_hierarchy.py` | `All Nodes > Fleet > Node` cascade & tie-breakers, legacy override migration, `max_allocated_build` monotonicity across re-provision resets, `AIRLIFT_FORCE_SYNC_MODE` override |
| **Wrapper Matrix** | `tests/test_wrapper_matrix.py` | ESP32 & ESP8266 code generation across Provisioning, Online, Offline Max RAM, Offline Instant Boot, Deep Sleep, LAN-only, Cloud-only; `cloud_*` clearing, `g_api_base` fallback, rollback-safe boot logging, pre-flight warnings |
| **Virtual ESP32** | `tests/test_virtual_esp32.py` | End-to-end Flask `test_client()` simulation of Bearer auth, manifest tie-breaks, non-loopback `Host` rewrite, SHA-256 rejection of corrupted binaries, and `/api/device/notify_flash` |
| **Compile Matrix** | `./run_tests.sh --full` (`tests/test_compile_matrix.py`) | Real `arduino-cli compile` on core ESP32 presets plus `find_arduino_cli()` and comma-joined `arduino-cli.yaml` repair tests |
| **Hardware-in-the-Loop** | `./run_tests.sh --hil` (`tests/hil_runner.py`) | Hands-free real ESP32 over USB serial: Stage 1 provision, Stage 2a/2b/2c (`Node -> Fleet -> All Nodes`, `--include-all-nodes`), Stage 3a/3b Offline 100% Max RAM heap starvation & auto-recovery, live `[AirLift]` streaming, brownout/crash detection, and redacted `/tmp/airlift_hil_*.log` capture |

---

## 15. Packaging, Releases & Troubleshooting

### Cross-Platform Release Pipeline (`.github/workflows/release.yml`)

```mermaid
flowchart LR
    Tag["git tag v2.0.3 && push"] --> Win["windows-latest -> AirLift_Studio-windows-x64.exe"]
    Tag --> Lin["ubuntu-latest -> AirLift_Studio-linux-x64.tar.gz"]
    Tag --> Mac["macos-latest -> AirLift_Studio-macos-arm64.zip"]
    Win --> Pub["publish job: SHA256SUMS.txt + softprops/action-gh-release@v2"]
    Lin --> Pub
    Mac --> Pub
```

- **Build local binary:** `pyinstaller --clean --noconfirm AirLift_Studio.spec`
- **One-line installers:** `install.ps1` (Windows PowerShell) and `install.sh` (Linux/macOS Bash) verify `SHA256SUMS.txt` when a release exists and fall back to building from source automatically.
- **Common Troubleshooting:**
  - *`Forbidden: missing or invalid AirLift session token`* → reload the desktop window so the `fetch()` wrapper sends the current launch's `SESSION_TOKEN`.
  - *`Unauthorized: invalid device token`* → re-provision via USB or import PC 1's encrypted `.airlift-backup`.
  - *Linux `PermissionError` on `/dev/ttyUSB0`* → run `sudo usermod -aG dialout $USER` (`uucp` on Arch) and re-login.
  - *`SHA-256 mismatch! Aborting update`* → MCU called `Update.abort()` safely; re-deploy after checking Wi-Fi stability.
  - *Worker `HTTP 413` / `400` on upload* → binary must be `4096 B`–`6 MB` with valid `0xE9` (ESP32/ESP8266) or `0x1F8B` (gzipped ESP8266) magic bytes.
  - *ESP32-CAM LED flash blinds you* → ensure `led_pin` is `"auto"` (maps to GPIO `33` active-low, never GPIO `4`).

---

## 16. Project Glossary

| Term | Meaning in AirLift Studio |
| --- | --- |
| **AirLift v5 Runtime** | Current firmware template generation (`TEMPLATE_VERSION = "5"`) featuring 5-slot compile-time `#if` stripping, Core 0 Instant Boot, 64-bit timers, Deep Sleep RTC tracking, board-aware LED signals, and Pinggy WAN Serial. |
| **`OTA_Wrapped.ino`** | Auto-generated editable preview merging user `setup()`/`loop()` with the stripped v5 ESP32/ESP8266 Pull-OTA runtime. |
| **`device_token` (`dt_<16hex>`)** | Per-device secret stored in NVS/EEPROM and DB; authenticates manifests, binaries, nudges, LAN `:2323` serial, and Pinggy WAN `:5055`/`:5056` bridges without ever broadcasting plaintext on Wi-Fi. |
| **`SESSION_TOKEN`** | Per-launch random token generated in `backend/state.py` locking localhost port `5050` admin APIs via `X-AirLift-Token` / `?token=`. |
| **`DATA_DIR`** | OS-standard writable data directory (overridable via `AIRLIFT_DATA_DIR` for isolated dev/test runs), separated from read-only `APP_DIR`/`_MEIPASS`. |
| **`.airlift-backup`** | `PBKDF2-SHA256` (200k iterations) + `AES-256-GCM` encrypted JSON bundle for offline multi-PC fleet/device transfer. |
| **`UPDATE_WIFI`** | Template flag (`0` default for OTA, `1` for USB provisioning) preserving existing NVS/EEPROM Wi-Fi credentials during multi-PC OTA deploys. |
| **Make-Before-Break Rollover** | Pinggy renewal strategy at minute 52 that opens and authenticates a replacement tunnel (`5055` ↔ `5056`) via signed `AIRLIFT_MIGRATE` before closing the old tunnel. |
