#!/usr/bin/env bash
# Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
# SPDX-License-Identifier: AGPL-3.0-or-later
set -euo pipefail

# --- Repository Configuration ---
REPO_OWNER="Ramanand-Shirbhate"
REPO_NAME="AirLift-Studio"
REPO_BRANCH="main"
REPO_SLUG="${REPO_OWNER}/${REPO_NAME}"

# --- Flags ---
FROM_SOURCE=0
PREBUILT=0
UNINSTALL=0
PURGE_DATA=0
NO_LAUNCH=0
SKIP_DEPS=0

for arg in "$@"; do
  case "$arg" in
    --from-source) FROM_SOURCE=1 ;;
    --prebuilt)    PREBUILT=1 ;;
    --uninstall)   UNINSTALL=1 ;;
    --purge-data)  PURGE_DATA=1 ;;
    --no-launch)   NO_LAUNCH=1 ;;
    --skip-deps)   SKIP_DEPS=1 ;;
    -h|--help)
      echo "Usage: install.sh [--from-source] [--prebuilt] [--uninstall] [--purge-data] [--no-launch] [--skip-deps]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

# --- Colors (disabled cleanly if non-TTY) ---
if [[ -t 1 ]]; then
  C_CYAN="\033[0;36m"
  C_GREEN="\033[0;32m"
  C_YELLOW="\033[0;33m"
  C_RED="\033[0;31m"
  C_DIM="\033[0;90m"
  C_BOLD="\033[1m"
  C_RESET="\033[0m"
else
  C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_DIM=""; C_BOLD=""; C_RESET=""
fi

step() { printf "\n${C_CYAN}[%s/%s]${C_RESET} ${C_BOLD}%s${C_RESET}\n" "$1" "$2" "$3"; }
ok()   { printf "  ${C_GREEN}[OK]${C_RESET} %s\n" "$1"; }
info() { printf "  ${C_CYAN}[i]${C_RESET}  %s\n" "$1"; }
warn() { printf "  ${C_YELLOW}[!]${C_RESET}  %s\n" "$1"; }
fail() { printf "  ${C_RED}[X]${C_RESET}  %s\n" "$1" >&2; }

# --- OS & Arch Detection ---
OS_RAW="$(uname -s)"
ARCH_RAW="$(uname -m)"

case "$OS_RAW" in
  Linux)  OS_KIND="linux" ;;
  Darwin) OS_KIND="macos" ;;
  *)
    fail "Unsupported operating system: $OS_RAW"
    exit 1
    ;;
esac

case "$ARCH_RAW" in
  x86_64|amd64)  ARCH_KIND="x64" ;;
  arm64|aarch64) ARCH_KIND="arm64" ;;
  *)             ARCH_KIND="$ARCH_RAW" ;;
esac

# --- Standard Paths ---
if [[ "$OS_KIND" == "linux" ]]; then
  DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/AirLiftStudio"
  APP_DIR="${DATA_DIR}/app"
  SRC_DIR="${DATA_DIR}/src"
  BIN_LINK="${HOME}/.local/bin/airlift-studio"
  UNINSTALL_SCRIPT="${DATA_DIR}/uninstall.sh"
  UNINSTALL_BIN_LINK="${HOME}/.local/bin/airlift-uninstall"
  DESKTOP_APPS_DIR="${HOME}/.local/share/applications"
  DESKTOP_ENTRY="${DESKTOP_APPS_DIR}/airlift-studio.desktop"
  ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
  ICON_PATH="${ICON_DIR}/airlift-studio.svg"
  ICON_PNG_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"
  ICON_PNG_PATH="${ICON_PNG_DIR}/airlift-studio.png"
  USER_DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "${HOME}/Desktop")"
  [[ -z "$USER_DESKTOP_DIR" ]] && USER_DESKTOP_DIR="${HOME}/Desktop"
  DESKTOP_SHORTCUT="${USER_DESKTOP_DIR}/AirLift Studio.desktop"
else
  DATA_DIR="${HOME}/Library/Application Support/AirLiftStudio"
  APP_DIR="/Applications"
  if [[ ! -w "$APP_DIR" ]]; then
    APP_DIR="${HOME}/Applications"
    mkdir -p "$APP_DIR"
  fi
  SRC_DIR="${DATA_DIR}/src"
  MAC_APP_BUNDLE="${APP_DIR}/AirLift Studio.app"
  MAC_DESKTOP_ALIAS="${HOME}/Desktop/AirLift Studio"
fi

stop_running() {
  if command -v pkill >/dev/null 2>&1; then
    if [[ "$OS_KIND" == "linux" ]]; then
      pkill -x "AirLift_Studio" >/dev/null 2>&1 || true
      pkill -f "${APP_DIR}/AirLift_Studio" >/dev/null 2>&1 || true
      pkill -f "${APP_DIR}/src/app.py" >/dev/null 2>&1 || true
    else
      pkill -f "AirLift Studio.app" >/dev/null 2>&1 || true
    fi
  fi
  sleep 0.5
}

sha256_file() {
  local target="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$target" | awk '{print tolower($1)}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$target" | awk '{print tolower($1)}'
  else
    echo ""
  fi
}

lookup_expected_sha256() {
  local sums_file="$1"
  local asset_name="$2"
  local target_low
  target_low="$(printf '%s' "$asset_name" | tr '[:upper:]' '[:lower:]')"
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line//$'\r'/}"
    [[ -z "$line" ]] && continue
    local digest fname base
    digest="$(printf '%s' "$line" | awk '{print tolower($1)}')"
    fname="$(printf '%s' "$line" | awk '{$1=""; sub(/^[ \t*]+/, ""); print}')"
    base="$(basename "$fname" | tr '[:upper:]' '[:lower:]')"
    if [[ "$digest" =~ ^[0-9a-f]{64}$ && "$base" == "$target_low" ]]; then
      echo "$digest"
      return 0
    fi
  done < "$sums_file"
  echo ""
}

verify_checksum_if_present() {
  local file_path="$1"
  local asset_name="$2"
  local sums_url="$3"
  if [[ -z "$sums_url" ]]; then
    return 0
  fi
  local sums_tmp
  sums_tmp="$(mktemp)"
  if curl -fsSL -H "User-Agent: AirLift-Installer" --max-time 15 "$sums_url" -o "$sums_tmp"; then
    local expected actual
    expected="$(lookup_expected_sha256 "$sums_tmp" "$asset_name")"
    rm -f "$sums_tmp"
    if [[ -n "$expected" ]]; then
      actual="$(sha256_file "$file_path")"
      if [[ -n "$actual" && "$actual" != "$expected" ]]; then
        fail "SHA-256 checksum mismatch for ${asset_name}!"
        fail "Expected: $expected"
        fail "Got:      $actual"
        return 1
      fi
      ok "SHA-256 checksum verified."
    fi
  else
    rm -f "$sums_tmp"
    warn "Could not download SHA256SUMS.txt — continuing."
  fi
  return 0
}

parse_release_assets() {
  local json_file="$1"
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$json_file" "$OS_KIND" "$ARCH_KIND" <<'PYEOF'
import json, sys
json_path, os_kind, arch_kind = sys.argv[1], sys.argv[2], sys.argv[3]
data = json.load(open(json_path, "r", encoding="utf-8"))
tag = data.get("tag_name") or ""
assets = data.get("assets") or []
by_name = {str(a.get("name", "")).lower(): a for a in assets if isinstance(a, dict)}

def pick():
    if os_kind == "linux":
        for nm in ("airlift_studio-linux-x64.tar.gz",):
            if nm in by_name:
                return by_name[nm]
        for nm, a in by_name.items():
            if nm.endswith((".tar.gz", ".appimage")) and "macos" not in nm:
                return a
    else:
        prefs = (
            ("airlift_studio-macos-arm64.zip", "airlift_studio-macos-x64.zip")
            if arch_kind == "arm64"
            else ("airlift_studio-macos-x64.zip", "airlift_studio-macos-arm64.zip")
        )
        for nm in prefs:
            if nm in by_name:
                return by_name[nm]
        for nm, a in by_name.items():
            if "macos" in nm and nm.endswith((".zip", ".dmg")):
                return a
    return None

picked = pick()
sums = by_name.get("sha256sums.txt")
print(tag)
print((picked or {}).get("name", ""))
print((picked or {}).get("browser_download_url", ""))
print((sums or {}).get("browser_download_url", ""))
PYEOF
  else
    # Lightweight fallback without jq or python3
    local tag url name sums
    tag="$(grep -m1 '"tag_name"' "$json_file" | sed -E 's/.*"tag_name":[[:space:]]*"([^"]+)".*/\1/' || true)"
    if [[ "$OS_KIND" == "linux" ]]; then
      url="$(grep -oE 'https://[^"]+linux[^"]+\.tar\.gz' "$json_file" | head -n1 || true)"
    else
      url="$(grep -oE 'https://[^"]+macos[^"]+\.zip' "$json_file" | head -n1 || true)"
    fi
    name="${url##*/}"
    sums="$(grep -oE 'https://[^"]+SHA256SUMS\.txt' "$json_file" | head -n1 || true)"
    printf "%s\n%s\n%s\n%s\n" "$tag" "$name" "$url" "$sums"
  fi
}

check_python310() {
  if ! command -v python3 >/dev/null 2>&1; then
    return 1
  fi
  python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

install_from_prebuilt() {
  local api_url="https://api.github.com/repos/${REPO_SLUG}/releases/latest"
  local rel_json
  rel_json="$(mktemp)"
  local http_code
  http_code="$(curl -sSL -H "User-Agent: AirLift-Installer" -H "Accept: application/vnd.github+json" --max-time 12 -o "$rel_json" -w "%{http_code}" "$api_url" || echo "000")"

  if [[ "$http_code" == "404" ]]; then
    rm -f "$rel_json"
    warn "No prebuilt release found yet — building automatically from source..."
    return 1
  fi
  if [[ "$http_code" != "200" ]]; then
    rm -f "$rel_json"
    warn "Could not reach release metadata (HTTP $http_code) — falling back to source build..."
    return 1
  fi

  local parsed tag asset_name asset_url sums_url
  parsed="$(parse_release_assets "$rel_json")"
  rm -f "$rel_json"

  tag="$(printf '%s\n' "$parsed" | sed -n '1p')"
  asset_name="$(printf '%s\n' "$parsed" | sed -n '2p')"
  asset_url="$(printf '%s\n' "$parsed" | sed -n '3p')"
  sums_url="$(printf '%s\n' "$parsed" | sed -n '4p')"

  if [[ -z "$asset_url" || -z "$asset_name" ]]; then
    warn "No matching ${OS_KIND}/${ARCH_KIND} asset in latest release — building automatically from source..."
    return 1
  fi

  local dl_tmp
  dl_tmp="$(mktemp)"
  info "Downloading ${asset_name} (${tag})..."
  if ! curl -fSL -H "User-Agent: AirLift-Installer" --max-time 180 "$asset_url" -o "$dl_tmp"; then
    rm -f "$dl_tmp"
    warn "Download failed — falling back to source build..."
    return 1
  fi

  if ! verify_checksum_if_present "$dl_tmp" "$asset_name" "$sums_url"; then
    rm -f "$dl_tmp"
    exit 1
  fi

  if [[ "$OS_KIND" == "linux" ]]; then
    rm -rf "$APP_DIR"
    mkdir -p "$APP_DIR" "$(dirname "$BIN_LINK")"
    tar -xzf "$dl_tmp" -C "$APP_DIR"
    rm -f "$dl_tmp"
    local exe_file
    exe_file="$(find "$APP_DIR" -maxdepth 3 -type f -name "AirLift_Studio" | head -n1 || true)"
    if [[ -z "$exe_file" ]]; then
      fail "Extracted archive did not contain AirLift_Studio executable."
      return 1
    fi
    chmod +x "$exe_file"
    ln -sf "$exe_file" "$BIN_LINK"
    INSTALLED_BIN="$exe_file"
  else
    local unzip_tmp
    unzip_tmp="$(mktemp -d)"
    unzip -q "$dl_tmp" -d "$unzip_tmp"
    rm -f "$dl_tmp"
    local app_found
    app_found="$(find "$unzip_tmp" -maxdepth 2 -type d -name "AirLift Studio.app" | head -n1 || true)"
    if [[ -z "$app_found" ]]; then
      rm -rf "$unzip_tmp"
      fail "Extracted archive did not contain AirLift Studio.app."
      return 1
    fi
    rm -rf "$MAC_APP_BUNDLE"
    mv "$app_found" "$MAC_APP_BUNDLE"
    rm -rf "$unzip_tmp"
    INSTALLED_BIN="$MAC_APP_BUNDLE"
  fi

  ok "Installed prebuilt ${asset_name} (${tag})."
  return 0
}

install_from_source() {
  if ! check_python310; then
    fail "Python 3.10 or newer is required to build AirLift Studio from source."
    if [[ "$OS_KIND" == "macos" ]]; then
      info "Install it with: brew install python"
    else
      info "Install it with: sudo apt install python3 python3-pip python3-venv"
    fi
    exit 1
  fi

  local tar_url="https://github.com/${REPO_SLUG}/archive/refs/heads/${REPO_BRANCH}.tar.gz"
  local tmp_tar tmp_ext inner_dir
  tmp_tar="$(mktemp)"
  tmp_ext="$(mktemp -d)"

  info "Downloading source archive from GitHub (${REPO_BRANCH})..."
  curl -fSL -H "User-Agent: AirLift-Installer" --max-time 180 "$tar_url" -o "$tmp_tar"

  info "Extracting source archive..."
  tar -xzf "$tmp_tar" -C "$tmp_ext"
  rm -f "$tmp_tar"

  inner_dir="$(find "$tmp_ext" -mindepth 1 -maxdepth 1 -type d | head -n1 || true)"
  if [[ -z "$inner_dir" ]]; then
    rm -rf "$tmp_ext"
    fail "Source archive was empty."
    exit 1
  fi

  mkdir -p "$DATA_DIR"
  if [[ -d "${SRC_DIR}/venv" ]]; then
    mv "${SRC_DIR}/venv" "${DATA_DIR}/_venv_keep"
  fi
  rm -rf "$SRC_DIR"
  mkdir -p "$SRC_DIR"
  cp -a "${inner_dir}/." "$SRC_DIR/"
  rm -rf "$tmp_ext"
  if [[ -d "${DATA_DIR}/_venv_keep" ]]; then
    mv "${DATA_DIR}/_venv_keep" "${SRC_DIR}/venv"
  fi

  if [[ ! -x "${SRC_DIR}/venv/bin/python" ]]; then
    info "Creating Python virtual environment..."
    python3 -m venv --system-site-packages "${SRC_DIR}/venv"
  fi

  info "Installing Python dependencies (this may take 1-2 minutes)..."
  "${SRC_DIR}/venv/bin/pip" install --upgrade pip --quiet
  "${SRC_DIR}/venv/bin/pip" install -r "${SRC_DIR}/requirements.txt" --quiet

  info "Building AirLift Studio with PyInstaller..."
  (cd "$SRC_DIR" && "${SRC_DIR}/venv/bin/pyinstaller" --clean --noconfirm AirLift_Studio.spec)

  if [[ "$OS_KIND" == "linux" ]]; then
    rm -rf "$APP_DIR"
    mkdir -p "$APP_DIR" "$(dirname "$BIN_LINK")"
    cp -a "${SRC_DIR}/dist/AirLift_Studio" "${APP_DIR}/AirLift_Studio"
    chmod +x "${APP_DIR}/AirLift_Studio"
    ln -sf "${APP_DIR}/AirLift_Studio" "$BIN_LINK"
    INSTALLED_BIN="${APP_DIR}/AirLift_Studio"
    if [[ -f "${SRC_DIR}/frontend/static/icons/airlift-desktop.svg" ]]; then
      mkdir -p "$ICON_DIR"
      cp -f "${SRC_DIR}/frontend/static/icons/airlift-desktop.svg" "$ICON_PATH"
    elif [[ -f "${SRC_DIR}/frontend/static/icons/airlift.svg" ]]; then
      mkdir -p "$ICON_DIR"
      cp -f "${SRC_DIR}/frontend/static/icons/airlift.svg" "$ICON_PATH"
    fi
    if [[ -f "${SRC_DIR}/frontend/static/icons/airlift-desktop-256.png" ]]; then
      mkdir -p "$ICON_PNG_DIR"
      cp -f "${SRC_DIR}/frontend/static/icons/airlift-desktop-256.png" "$ICON_PNG_PATH"
    elif [[ -f "${SRC_DIR}/frontend/static/icons/favicon.png" ]]; then
      mkdir -p "$ICON_PNG_DIR"
      cp -f "${SRC_DIR}/frontend/static/icons/favicon.png" "$ICON_PNG_PATH"
    fi
  else
    rm -rf "$MAC_APP_BUNDLE"
    cp -R "${SRC_DIR}/dist/AirLift Studio.app" "$MAC_APP_BUNDLE"
    INSTALLED_BIN="$MAC_APP_BUNDLE"
  fi

  ok "Built and installed AirLift Studio from source."
}

install_linux_native() {
  if ! check_python310; then
    fail "Python 3.10 or newer is required to run AirLift Studio."
    if command -v apt-get >/dev/null 2>&1; then
      info "Install it with: sudo apt install -y python3 python3-venv python3-pip"
    elif command -v dnf >/dev/null 2>&1; then
      info "Install it with: sudo dnf install -y python3 python3-pip"
    elif command -v pacman >/dev/null 2>&1; then
      info "Install it with: sudo pacman -S --needed python python-pip"
    fi
    exit 1
  fi

  local tag=""
  local tar_url=""
  local label="$REPO_BRANCH"

  if [[ "$FROM_SOURCE" -eq 0 ]]; then
    local api_url="https://api.github.com/repos/${REPO_SLUG}/releases/latest"
    local rel_json http_code
    rel_json="$(mktemp)"
    http_code="$(curl -sSL -H "User-Agent: AirLift-Installer" -H "Accept: application/vnd.github+json" --max-time 12 -o "$rel_json" -w "%{http_code}" "$api_url" || echo "000")"
    if [[ "$http_code" == "200" ]]; then
      tag="$(parse_release_assets "$rel_json" | sed -n '1p')"
    fi
    rm -f "$rel_json"
  fi

  local tmp_tar tmp_ext inner_dir
  tmp_tar="$(mktemp)"
  tmp_ext="$(mktemp -d)"

  if [[ -n "$tag" ]]; then
    tar_url="https://github.com/${REPO_SLUG}/archive/refs/tags/${tag}.tar.gz"
    label="$tag"
    info "Downloading AirLift Studio (${tag})..."
    if ! curl -fsSL -H "User-Agent: AirLift-Installer" --max-time 180 "$tar_url" -o "$tmp_tar"; then
      warn "Could not download tag ${tag} — falling back to ${REPO_BRANCH}..."
      tar_url="https://github.com/${REPO_SLUG}/archive/refs/heads/${REPO_BRANCH}.tar.gz"
      label="$REPO_BRANCH"
      curl -fSL -H "User-Agent: AirLift-Installer" --max-time 180 "$tar_url" -o "$tmp_tar"
    fi
  else
    tar_url="https://github.com/${REPO_SLUG}/archive/refs/heads/${REPO_BRANCH}.tar.gz"
    info "Downloading AirLift Studio (${REPO_BRANCH})..."
    curl -fSL -H "User-Agent: AirLift-Installer" --max-time 180 "$tar_url" -o "$tmp_tar"
  fi

  info "Extracting application files..."
  tar -xzf "$tmp_tar" -C "$tmp_ext"
  rm -f "$tmp_tar"

  inner_dir="$(find "$tmp_ext" -mindepth 1 -maxdepth 1 -type d | head -n1 || true)"
  if [[ -z "$inner_dir" ]]; then
    rm -rf "$tmp_ext"
    fail "Source archive was empty."
    exit 1
  fi

  local app_src="${APP_DIR}/src"
  local app_venv="${APP_DIR}/venv"
  mkdir -p "$APP_DIR" "$(dirname "$BIN_LINK")"
  rm -rf "$app_src" "$SRC_DIR"
  mkdir -p "$app_src"
  cp -a "${inner_dir}/." "$app_src/"
  rm -rf "$tmp_ext"

  # Reuse existing venv on updates if it still has system GI access; otherwise create fresh
  local recreate_venv=0
  if [[ ! -x "${app_venv}/bin/python" ]]; then
    recreate_venv=1
  elif ! "${app_venv}/bin/python" -c "import gi; gi.require_version('Gtk', '3.0'); gi.require_version('WebKit2', '4.1')" >/dev/null 2>&1 \
    && ! "${app_venv}/bin/python" -c "import gi; gi.require_version('Gtk', '3.0'); gi.require_version('WebKit2', '4.0')" >/dev/null 2>&1; then
    recreate_venv=1
  fi

  if [[ "$recreate_venv" -eq 1 ]]; then
    rm -rf "$app_venv"
    info "Creating native Python environment (--system-site-packages)..."
    python3 -m venv --system-site-packages "$app_venv"
  else
    ok "Reusing existing Python environment."
  fi

  info "Installing Python runtime dependencies..."
  "${app_venv}/bin/pip" install --quiet --upgrade pip
  local runtime_req
  runtime_req="$(mktemp)"
  grep -viE '^[[:space:]]*pyinstaller([[:space:]]|[<>=!~]|$)' "${app_src}/requirements.txt" > "$runtime_req" || cp -f "${app_src}/requirements.txt" "$runtime_req"
  "${app_venv}/bin/pip" install --quiet -r "$runtime_req"
  rm -f "$runtime_req"

  cat > "${APP_DIR}/AirLift_Studio" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/AirLiftStudio/app"
cd "$APP_ROOT/src"
exec "$APP_ROOT/venv/bin/python" "$APP_ROOT/src/app.py" "$@"
EOF
  chmod +x "${APP_DIR}/AirLift_Studio"
  ln -sf "${APP_DIR}/AirLift_Studio" "$BIN_LINK"
  INSTALLED_BIN="${APP_DIR}/AirLift_Studio"

  ok "Installed AirLift Studio (${label}) native Linux runtime."
}

linux_has_gui_deps() {
  local ldconfig_bin=""
  if command -v ldconfig >/dev/null 2>&1; then
    ldconfig_bin="ldconfig"
  elif [[ -x /sbin/ldconfig ]]; then
    ldconfig_bin="/sbin/ldconfig"
  fi
  if [[ -n "$ldconfig_bin" ]]; then
    if ! "$ldconfig_bin" -p 2>/dev/null | grep -E 'libwebkit2gtk-4\.(1|0)\.so' >/dev/null; then
      return 1
    fi
  fi
  command -v python3 >/dev/null 2>&1 || return 1
  python3 - "$PREBUILT" <<'PYEOF' >/dev/null 2>&1
import sys
prebuilt = sys.argv[1] == "1"
if not prebuilt:
    import venv, ensurepip  # noqa: F401
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
for ver in ("4.1", "4.0"):
    try:
        gi.require_version("WebKit2", ver)
        from gi.repository import Gdk, Gtk, WebKit2  # noqa: F401
        raise SystemExit(0)
    except Exception:
        continue
raise SystemExit(1)
PYEOF
}

linux_manual_deps_cmd() {
  if command -v apt-get >/dev/null 2>&1; then
    echo "sudo apt install -y python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1"
  elif command -v dnf >/dev/null 2>&1; then
    echo "sudo dnf install -y python3-gobject gtk3 webkit2gtk4.1"
  elif command -v pacman >/dev/null 2>&1; then
    echo "sudo pacman -S --needed python-gobject gtk3 webkit2gtk-4.1"
  elif command -v zypper >/dev/null 2>&1; then
    echo "sudo zypper install -y python3-gobject typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1"
  else
    echo "Install python3-venv, GTK 3, PyGObject (gi), and WebKit2GTK (4.1 or 4.0) using your distro package manager"
  fi
}

run_as_root() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
    return $?
  fi

  if command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
    sudo -n "$@"
    return $?
  fi

  local has_gui=0
  if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
    has_gui=1
  fi

  if [[ "$has_gui" -eq 1 ]] && command -v pkexec >/dev/null 2>&1; then
    local pk_rc=0
    pkexec "$@" || pk_rc=$?
    if [[ "$pk_rc" -eq 126 ]]; then
      warn "Authentication cancelled."
      return 126
    fi
    if [[ "$pk_rc" -ne 127 ]]; then
      return "$pk_rc"
    fi
  fi

  if command -v sudo >/dev/null 2>&1; then
    if [[ "$has_gui" -eq 1 ]] && command -v zenity >/dev/null 2>&1; then
      local askpass
      askpass="$(mktemp)"
      cat > "$askpass" <<'APEOF'
#!/usr/bin/env bash
exec zenity --password --title="AirLift Studio Setup"
APEOF
      chmod 700 "$askpass"
      local z_rc=0
      SUDO_ASKPASS="$askpass" sudo -A "$@" || z_rc=$?
      rm -f "$askpass"
      return "$z_rc"
    fi
    if [[ "$has_gui" -eq 1 ]] && command -v kdialog >/dev/null 2>&1; then
      local askpass
      askpass="$(mktemp)"
      cat > "$askpass" <<'APEOF'
#!/usr/bin/env bash
exec kdialog --password "AirLift Studio needs administrator privileges to install GTK3/WebKit2GTK."
APEOF
      chmod 700 "$askpass"
      local k_rc=0
      SUDO_ASKPASS="$askpass" sudo -A "$@" || k_rc=$?
      rm -f "$askpass"
      return "$k_rc"
    fi
    if [[ -e /dev/tty ]]; then
      sudo "$@" </dev/tty
      return $?
    fi
    sudo "$@"
    return $?
  fi

  return 1
}

can_continue_root() {
  [[ "$(id -u)" -eq 0 ]] || (command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1)
}

linux_install_gui_deps() {
  if [[ "$SKIP_DEPS" -eq 1 ]]; then
    info "Skipping Linux GUI runtime dependency check (--skip-deps)."
    return 0
  fi

  if linux_has_gui_deps; then
    ok "GTK3 + WebKit2GTK runtime already installed."
    return 0
  fi

  local manual_cmd
  manual_cmd="$(linux_manual_deps_cmd)"

  if [[ "$(id -u)" -ne 0 ]] && ! command -v pkexec >/dev/null 2>&1 && ! command -v sudo >/dev/null 2>&1; then
    warn "GTK3 / WebKit2GTK runtime is missing and neither 'pkexec' nor 'sudo' is available."
    info "Install manually with: ${manual_cmd}"
    return 0
  fi

  info "Installing GTK3 + WebKit2GTK runtime required for the desktop window (graphical password prompt may appear)..."

  local elev_rc=0
  if command -v apt-get >/dev/null 2>&1; then
    local webkit_pkg="gir1.2-webkit2-4.1"
    if command -v apt-cache >/dev/null 2>&1; then
      if ! apt-cache show gir1.2-webkit2-4.1 >/dev/null 2>&1 && apt-cache show gir1.2-webkit2-4.0 >/dev/null 2>&1; then
        webkit_pkg="gir1.2-webkit2-4.0"
      fi
    fi
    run_as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 "$webkit_pkg" || elev_rc=$?
    if [[ "$elev_rc" -ne 126 ]] && ! linux_has_gui_deps && [[ "$webkit_pkg" == "gir1.2-webkit2-4.1" ]] && can_continue_root; then
      run_as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.0 || elev_rc=$?
    fi
  elif command -v dnf >/dev/null 2>&1; then
    run_as_root dnf install -y python3-gobject gtk3 webkit2gtk4.1 || elev_rc=$?
    if [[ "$elev_rc" -ne 126 ]] && ! linux_has_gui_deps && can_continue_root; then
      run_as_root dnf install -y python3-gobject gtk3 webkit2gtk4.0 || elev_rc=$?
    fi
  elif command -v pacman >/dev/null 2>&1; then
    run_as_root pacman -S --needed --noconfirm python-gobject gtk3 webkit2gtk-4.1 || elev_rc=$?
    if [[ "$elev_rc" -ne 126 ]] && ! linux_has_gui_deps && can_continue_root; then
      run_as_root pacman -S --needed --noconfirm python-gobject gtk3 webkit2gtk || elev_rc=$?
    fi
  elif command -v zypper >/dev/null 2>&1; then
    run_as_root zypper --non-interactive install python3-gobject typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1 || elev_rc=$?
    if [[ "$elev_rc" -ne 126 ]] && ! linux_has_gui_deps && can_continue_root; then
      run_as_root zypper --non-interactive install python3-gobject typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_0 || elev_rc=$?
    fi
  else
    warn "Unrecognized Linux package manager; could not auto-install GTK3 / WebKit2GTK."
    info "${manual_cmd}"
    return 0
  fi

  if [[ "$elev_rc" -eq 126 ]]; then
    warn "Skipped automatic package install because authentication was cancelled."
    info "Install manually with: ${manual_cmd}"
    return 0
  fi

  if linux_has_gui_deps; then
    ok "GTK3 + WebKit2GTK runtime installed."
  else
    warn "GTK3 / WebKit2GTK runtime still appears missing — continuing install."
    info "Install manually with: ${manual_cmd}"
  fi
}

linux_check_serial_group() {
  local cur_user="${USER:-$(id -un 2>/dev/null || echo "")}"
  if [[ -n "$cur_user" ]] && ! id -nG "$cur_user" 2>/dev/null | grep -E '\b(dialout|uucp)\b' >/dev/null; then
    local serial_grp="dialout"
    if command -v pacman >/dev/null 2>&1 && ! getent group dialout >/dev/null 2>&1; then
      serial_grp="uucp"
    fi
    warn "Your user is not in the '${serial_grp}' serial port group."
    info "For USB ESP32/ESP8266 flashing, run: sudo usermod -aG ${serial_grp} \"${cur_user}\"  (then log out & back in)"
  fi
}

desktop_escape_exec() {
  local p="$1"
  p="${p//\\/\\\\}"
  p="${p//\"/\\\"}"
  p="${p//\$/\\\$}"
  p="${p//\`/\\\`}"
  printf '"%s"' "$p"
}

write_linux_uninstaller() {
  mkdir -p "$DATA_DIR" "$(dirname "$UNINSTALL_BIN_LINK")"
  cat > "$UNINSTALL_SCRIPT" <<'EOF'
#!/usr/bin/env bash
# Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
# SPDX-License-Identifier: AGPL-3.0-or-later
set -euo pipefail

AUTO_YES=0
PURGE_DATA=0

for arg in "$@"; do
  case "$arg" in
    -y|--yes)     AUTO_YES=1 ;;
    --purge-data) PURGE_DATA=1 ;;
    -h|--help)
      echo "Usage: airlift-uninstall [--yes] [--purge-data]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/AirLiftStudio"
APP_DIR="${DATA_DIR}/app"
SRC_DIR="${DATA_DIR}/src"
BIN_LINK="${HOME}/.local/bin/airlift-studio"
UNINSTALL_SCRIPT="${DATA_DIR}/uninstall.sh"
UNINSTALL_BIN_LINK="${HOME}/.local/bin/airlift-uninstall"
DESKTOP_APPS_DIR="${HOME}/.local/share/applications"
DESKTOP_ENTRY="${DESKTOP_APPS_DIR}/airlift-studio.desktop"
ICON_PATH="${HOME}/.local/share/icons/hicolor/scalable/apps/airlift-studio.svg"
ICON_PNG_PATH="${HOME}/.local/share/icons/hicolor/256x256/apps/airlift-studio.png"
USER_DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "${HOME}/Desktop")"
[[ -z "$USER_DESKTOP_DIR" ]] && USER_DESKTOP_DIR="${HOME}/Desktop"

if [[ "$AUTO_YES" -eq 0 && "$PURGE_DATA" -eq 0 ]]; then
  printf "Keep your saved sketches/settings? [Y/n] "
  if IFS= read -r reply; then
    case "$reply" in
      [nN]|[nN][oO]) PURGE_DATA=1 ;;
      *) PURGE_DATA=0 ;;
    esac
  else
    PURGE_DATA=0
  fi
fi

if command -v pgrep >/dev/null 2>&1; then
  if pgrep -x "AirLift_Studio" >/dev/null 2>&1 || pgrep -f "${APP_DIR}/AirLift_Studio" >/dev/null 2>&1 || pgrep -f "${APP_DIR}/src/app.py" >/dev/null 2>&1; then
    echo "[i] Stopping running AirLift Studio..."
    if command -v pkill >/dev/null 2>&1; then
      pkill -x "AirLift_Studio" >/dev/null 2>&1 || true
      pkill -f "${APP_DIR}/AirLift_Studio" >/dev/null 2>&1 || true
      pkill -f "${APP_DIR}/src/app.py" >/dev/null 2>&1 || true
    fi
    sleep 0.5
  fi
fi

rm -rf "$APP_DIR" "$SRC_DIR"
rm -f "$BIN_LINK" "$UNINSTALL_BIN_LINK" "$DESKTOP_ENTRY" "$ICON_PATH" "$ICON_PNG_PATH"

for desktop_dir in "$USER_DESKTOP_DIR" "${HOME}/Desktop"; do
  rm -f \
    "${desktop_dir}/AirLift Studio.desktop" \
    "${desktop_dir}/airlift-studio.desktop" \
    "${desktop_dir}/airlift studio.desktop" \
    "${desktop_dir}/AirLift_Studio.desktop"
done

if command -v update-desktop-database >/dev/null 2>&1 && [[ -d "$DESKTOP_APPS_DIR" ]]; then
  update-desktop-database "$DESKTOP_APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1 && [[ -d "${HOME}/.local/share/icons/hicolor" ]]; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

if [[ "$PURGE_DATA" -eq 1 ]]; then
  case "$DATA_DIR" in
    */AirLiftStudio)
      rm -rf "$DATA_DIR"
      echo "[OK] Removed AirLift Studio and all saved user data at ${DATA_DIR}."
      ;;
    *)
      rm -f "$UNINSTALL_SCRIPT"
      echo "[!] Refused unsafe DATA_DIR deletion: ${DATA_DIR}" >&2
      exit 1
      ;;
  esac
else
  rm -f "$UNINSTALL_SCRIPT"
  echo "[OK] AirLift Studio removed. Saved sketches and settings kept in ${DATA_DIR}."
fi
EOF
  chmod +x "$UNINSTALL_SCRIPT"
  ln -sf "$UNINSTALL_SCRIPT" "$UNINSTALL_BIN_LINK"
}

linux_remove_artifacts() {
  rm -rf "$APP_DIR" "$SRC_DIR"
  rm -f "$BIN_LINK" "$UNINSTALL_BIN_LINK" "$UNINSTALL_SCRIPT" "$DESKTOP_ENTRY" "$ICON_PATH" "$ICON_PNG_PATH"
  local desktop_dir
  for desktop_dir in "$USER_DESKTOP_DIR" "${HOME}/Desktop"; do
    rm -f \
      "${desktop_dir}/AirLift Studio.desktop" \
      "${desktop_dir}/airlift-studio.desktop" \
      "${desktop_dir}/airlift studio.desktop" \
      "${desktop_dir}/AirLift_Studio.desktop"
  done
  if command -v update-desktop-database >/dev/null 2>&1 && [[ -d "$DESKTOP_APPS_DIR" ]]; then
    update-desktop-database "$DESKTOP_APPS_DIR" >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1 && [[ -d "${HOME}/.local/share/icons/hicolor" ]]; then
    gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
  fi
}

launch_installed_app() {
  info "Launching AirLift Studio..."
  if [[ "$OS_KIND" == "macos" ]]; then
    open -a "$MAC_APP_BUNDLE" >/dev/null 2>&1 || true
    return 0
  fi

  local launch_pid=""
  local startup_log="${DATA_DIR}/startup.log"
  nohup "$INSTALLED_BIN" > "$startup_log" 2>&1 &
  launch_pid=$!
  sleep 2
  if ! kill -0 "$launch_pid" >/dev/null 2>&1; then
    warn "AirLift Studio exited shortly after launch."
    if [[ -s "$startup_log" ]]; then
      info "Last lines of ${startup_log}:"
      tail -n 20 "$startup_log" >&2 || true
    fi
    if ! linux_has_gui_deps; then
      warn "GTK3 / WebKit2GTK runtime appears missing."
      info "Install it with: $(linux_manual_deps_cmd)"
    fi
  else
    ok "AirLift Studio is running."
  fi
}

# =====================================================================
# Banner
# =====================================================================
printf "\n${C_CYAN}=====================================================${C_RESET}\n"
printf "${C_CYAN}              AirLift Studio Installer               ${C_RESET}\n"
printf "${C_CYAN}=====================================================${C_RESET}\n"
info "Detected platform: ${OS_KIND} (${ARCH_KIND})"

# =====================================================================
# Uninstall Mode
# =====================================================================
if [[ "$UNINSTALL" -eq 1 ]]; then
  step 1 3 "Stopping running AirLift Studio processes..."
  stop_running
  ok "Processes stopped."

  step 2 3 "Removing application files and shortcuts..."
  if [[ "$OS_KIND" == "linux" ]]; then
    linux_remove_artifacts
  else
    rm -rf "/Applications/AirLift Studio.app" "${HOME}/Applications/AirLift Studio.app" "$MAC_DESKTOP_ALIAS" "$SRC_DIR"
  fi
  ok "Application files removed."

  step 3 3 "User data cleanup..."
  if [[ "$PURGE_DATA" -eq 1 ]]; then
    case "$DATA_DIR" in
      */AirLiftStudio)
        rm -rf "$DATA_DIR"
        ok "Deleted all user data at $DATA_DIR"
        ;;
      *)
        fail "Refused unsafe DATA_DIR deletion: $DATA_DIR"
        exit 1
        ;;
    esac
  else
    ok "Preserved user data (airlift_db.json, airlift_prefs.json, secrets.json) in $DATA_DIR"
    info "Tip: Pass --purge-data to also delete saved devices and settings."
  fi

  printf "\n${C_GREEN}AirLift Studio has been uninstalled.${C_RESET}\n"
  exit 0
fi

# =====================================================================
# Install / Update Mode
# =====================================================================
INSTALLED_BIN=""

step 1 4 "Preparing environment & checking runtime prerequisites..."
stop_running
mkdir -p "$DATA_DIR"
ok "Data directory: $DATA_DIR"
if [[ "$OS_KIND" == "linux" ]]; then
  linux_install_gui_deps
fi

step 2 4 "Fetching AirLift Studio..."
if [[ "$OS_KIND" == "linux" ]]; then
  if [[ "$PREBUILT" -eq 1 ]]; then
    if ! install_from_prebuilt; then
      install_linux_native
    fi
  else
    install_linux_native
  fi
else
  if [[ "$FROM_SOURCE" -eq 1 ]] || ! install_from_prebuilt; then
    install_from_source
  fi
fi

install_linux_icons() {
  mkdir -p "$ICON_PNG_DIR" "$ICON_DIR"
  local found_png=""
  local found_svg=""

  found_png="$(find "$APP_DIR" -maxdepth 5 -name "airlift-desktop-256.png" 2>/dev/null | head -n1 || true)"
  if [[ -n "$found_png" ]]; then
    cp -f "$found_png" "$ICON_PNG_PATH"
  elif command -v curl >/dev/null 2>&1; then
    curl -fsSL -H "User-Agent: AirLift-Installer" --max-time 15 \
      "https://raw.githubusercontent.com/${REPO_SLUG}/${REPO_BRANCH}/frontend/static/icons/airlift-desktop-256.png" \
      -o "$ICON_PNG_PATH" 2>/dev/null || rm -f "$ICON_PNG_PATH"
  fi

  found_svg="$(find "$APP_DIR" -maxdepth 5 -name "airlift.svg" 2>/dev/null | head -n1 || true)"
  if [[ -z "$found_svg" ]]; then
    found_svg="$(find "$APP_DIR" -maxdepth 5 -name "airlift-desktop.svg" 2>/dev/null | head -n1 || true)"
  fi
  if [[ -n "$found_svg" ]]; then
    cp -f "$found_svg" "$ICON_PATH"
  elif command -v curl >/dev/null 2>&1; then
    curl -fsSL -H "User-Agent: AirLift-Installer" --max-time 15 \
      "https://raw.githubusercontent.com/${REPO_SLUG}/${REPO_BRANCH}/frontend/static/icons/airlift.svg" \
      -o "$ICON_PATH" 2>/dev/null || rm -f "$ICON_PATH"
  fi

  if [[ -s "$ICON_PNG_PATH" ]]; then
    ICON_FIELD="$ICON_PNG_PATH"
  elif [[ -s "$ICON_PATH" ]]; then
    ICON_FIELD="$ICON_PATH"
  else
    ICON_FIELD="airlift-studio"
  fi

  if command -v gtk-update-icon-cache >/dev/null 2>&1 && [[ -d "${HOME}/.local/share/icons/hicolor" ]]; then
    gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
  fi
}

step 3 4 "Creating application launcher, desktop shortcut & local uninstaller..."
if [[ "$OS_KIND" == "linux" ]]; then
  mkdir -p "$DESKTOP_APPS_DIR" "$USER_DESKTOP_DIR"
  install_linux_icons

  EXEC_ESCAPED="$(desktop_escape_exec "$INSTALLED_BIN")"
  cat > "$DESKTOP_ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=AirLift Studio
Comment=ESP32 & ESP8266 OTA IDE and Fleet Manager
Exec=${EXEC_ESCAPED}
Icon=${ICON_FIELD}
Terminal=false
Categories=Development;IDE;Electronics;
StartupWMClass=airlift-studio
StartupNotify=true
EOF
  chmod +x "$DESKTOP_ENTRY"
  cp -f "$DESKTOP_ENTRY" "$DESKTOP_SHORTCUT"
  chmod +x "$DESKTOP_SHORTCUT"
  if command -v gio >/dev/null 2>&1; then
    gio set "$DESKTOP_SHORTCUT" metadata::trusted true >/dev/null 2>&1 || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DESKTOP_APPS_DIR" >/dev/null 2>&1 || true
  fi
  write_linux_uninstaller
  ok "App menu entry: $DESKTOP_ENTRY"
  ok "Desktop shortcut: $DESKTOP_SHORTCUT"
  ok "Offline uninstaller: $UNINSTALL_BIN_LINK"
  linux_check_serial_group
else
  # Best-effort Finder alias on macOS Desktop
  if [[ -d "$MAC_APP_BUNDLE" ]]; then
    osascript -e "tell application \"Finder\" to make alias file to POSIX file \"${MAC_APP_BUNDLE}\" at POSIX file \"${HOME}/Desktop\" with properties {name:\"AirLift Studio\"}" >/dev/null 2>&1 || true
    ok "Installed app: $MAC_APP_BUNDLE"
  fi
fi

step 4 4 "Finishing installation..."
printf "\n${C_GREEN}=====================================================${C_RESET}\n"
printf "${C_GREEN}   AirLift Studio installed successfully!            ${C_RESET}\n"
printf "${C_GREEN}=====================================================${C_RESET}\n"
printf "  ${C_DIM}Installed at :${C_RESET} %s\n" "$INSTALLED_BIN"
printf "  ${C_DIM}User Data    :${C_RESET} %s\n" "$DATA_DIR"
if [[ "$OS_KIND" == "linux" ]]; then
  printf "  ${C_DIM}Uninstall    :${C_RESET} %s\n" "airlift-uninstall"
fi
echo ""

if [[ "$NO_LAUNCH" -eq 0 ]]; then
  launch_installed_app
fi
