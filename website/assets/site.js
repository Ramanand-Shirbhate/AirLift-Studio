/* AirLift Studio — Client-side site logic (zero dependencies) */
(function () {
  'use strict';

  const THEME_KEY = 'airlift-site-theme';

  /* -----------------------------------------------------------------------
   * 1. Theme Toggle (Light-first default, persisted in localStorage)
   * ----------------------------------------------------------------------- */
  function getStoredTheme() {
    try {
      const v = localStorage.getItem(THEME_KEY);
      return v === 'dark' || v === 'light' ? v : 'light';
    } catch {
      return 'light';
    }
  }

  function applyTheme(theme) {
    const resolved = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', resolved);
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.setAttribute('content', resolved);
    document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
      btn.setAttribute(
        'aria-label',
        resolved === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'
      );
      btn.setAttribute('aria-pressed', String(resolved === 'dark'));
    });
  }

  applyTheme(getStoredTheme());

  document.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-theme-toggle]');
    if (!btn) return;
    const current =
      document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    const next = current === 'dark' ? 'light' : 'dark';
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch {
      /* ignore storage errors */
    }
    applyTheme(next);
  });

  window.addEventListener('storage', (event) => {
    if (event.key === THEME_KEY) {
      applyTheme(event.newValue === 'dark' ? 'dark' : 'light');
    }
  });

  /* -----------------------------------------------------------------------
   * 2. Mobile Navigation Drawer
   * ----------------------------------------------------------------------- */
  const mobileBtn = document.querySelector('[data-mobile-nav-toggle]');
  const navLinks = document.getElementById('primary-nav-links');
  if (mobileBtn && navLinks) {
    mobileBtn.addEventListener('click', () => {
      const open = navLinks.classList.toggle('is-open');
      mobileBtn.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && navLinks.classList.contains('is-open')) {
        navLinks.classList.remove('is-open');
        mobileBtn.setAttribute('aria-expanded', 'false');
        mobileBtn.focus();
      }
    });
  }

  /* -----------------------------------------------------------------------
   * 3. Accessible Copy Button (Invoker Commands + click fallback)
   * ----------------------------------------------------------------------- */
  const copyTimers = new WeakMap();
  let lastAnnouncement = '';

  function legacyCopy(text) {
    const previousFocus = document.activeElement;
    const field = document.createElement('textarea');
    field.value = text;
    field.setAttribute('readonly', '');
    field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0';
    document.body.append(field);
    field.select();
    try {
      return document.execCommand('copy');
    } finally {
      field.remove();
      if (previousFocus && typeof previousFocus.focus === 'function') {
        previousFocus.focus({ preventScroll: true });
      }
    }
  }

  function reportCopy(button, ok) {
    const tip = button.nextElementSibling;
    clearTimeout(copyTimers.get(button));
    button.removeAttribute('data-copied');
    button.removeAttribute('data-failed');

    let message = ok ? 'Copied' : 'Copy failed';
    if (message === lastAnnouncement) message += '\u00A0';
    lastAnnouncement = message;

    if (tip) tip.textContent = '';
    void button.offsetWidth;
    button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
    if (tip) {
      requestAnimationFrame(() => {
        tip.textContent = message;
      });
    }
    copyTimers.set(
      button,
      setTimeout(() => {
        button.removeAttribute('data-copied');
        button.removeAttribute('data-failed');
        if (tip) tip.textContent = '';
      }, 2000)
    );
  }

  async function copyFromTarget(button, target) {
    const text = target.matches('input, textarea')
      ? target.value
      : (target.textContent || '').trim();
    if (!text) return;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(text);
      } else if (!legacyCopy(text)) {
        throw new Error('Clipboard unavailable');
      }
      reportCopy(button, true);
    } catch {
      if (legacyCopy(text)) {
        reportCopy(button, true);
      } else {
        reportCopy(button, false);
      }
    }
  }

  if ('CommandEvent' in window) {
    document.addEventListener(
      'command',
      (event) => {
        if (event.command === '--copy' && event.source && event.target) {
          copyFromTarget(event.source, event.target);
        }
      },
      true
    );
  } else {
    document.addEventListener('click', (event) => {
      if (event.defaultPrevented) return;
      const button = event.target.closest('button[command="--copy"]');
      if (!button) return;
      const target = document.getElementById(button.getAttribute('commandfor'));
      if (target) copyFromTarget(button, target);
    });
  }

  /* -----------------------------------------------------------------------
   * 4. Auto-OS Detection & Install Widget Switcher (index.html)
   * ----------------------------------------------------------------------- */
  const OS_DATA = {
    windows: {
      label: 'Windows',
      prompt: 'PS>',
      cmd: 'irm https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.ps1 | iex',
      hintHtml:
        'Paste in PowerShell. Downloads the SHA-256 verified binary or builds from source automatically — puts AirLift Studio on your Desktop.'
    },
    macos: {
      label: 'macOS',
      prompt: '$',
      cmd: 'curl -fsSL https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.sh | bash',
      hintHtml:
        'Paste in Terminal. Installs <code>AirLift Studio.app</code> into Applications with SHA-256 verification (falls back to source if needed).'
    },
    linux: {
      label: 'Linux',
      prompt: '$',
      cmd: 'curl -fsSL https://raw.githubusercontent.com/Ramanand-Shirbhate/AirLift-Studio/main/install.sh | bash',
      hintHtml:
        'Paste in Terminal. For USB flashing, add your user to <code>dialout</code> (<code>sudo usermod -aG dialout $USER</code>).'
    }
  };

  function detectVisitorOS() {
    const uad = navigator.userAgentData && navigator.userAgentData.platform;
    const raw = String(uad || navigator.platform || navigator.userAgent || '').toLowerCase();
    if (raw.includes('win')) return 'windows';
    if (raw.includes('mac') || raw.includes('darwin')) return 'macos';
    if (raw.includes('linux') || raw.includes('x11') || raw.includes('cros')) return 'linux';
    return null;
  }

  const installWidget = document.getElementById('install-widget');
  if (installWidget) {
    const tabs = installWidget.querySelectorAll('[data-os-tab]');
    const cmdEl = document.getElementById('install-command');
    const promptEl = document.getElementById('install-prompt');
    const hintEl = document.getElementById('install-hint');
    const detectedEl = document.getElementById('os-detected-pill');

    const selectOS = (osKey) => {
      const cfg = OS_DATA[osKey] || OS_DATA.windows;
      tabs.forEach((t) => {
        t.setAttribute('aria-selected', String(t.dataset.osTab === osKey));
      });
      if (cmdEl) cmdEl.textContent = cfg.cmd;
      if (promptEl) promptEl.textContent = cfg.prompt;
      if (hintEl) hintEl.innerHTML = cfg.hintHtml;
    };

    const detected = detectVisitorOS();
    if (detected && OS_DATA[detected]) {
      selectOS(detected);
      if (detectedEl) {
        detectedEl.textContent = `Detected: ${OS_DATA[detected].label}`;
        detectedEl.hidden = false;
      }
    } else {
      selectOS('windows');
      if (detectedEl) detectedEl.hidden = true;
    }

    tabs.forEach((tab) => {
      tab.addEventListener('click', () => {
        selectOS(tab.dataset.osTab);
      });
    });
  }

  /* -----------------------------------------------------------------------
   * 5. Interactive 5-Slot Modular Runtime Preview (index.html)
   * ----------------------------------------------------------------------- */
  const PRESETS = {
    max_ram_offline: {
      title: 'Max RAM Offline',
      tier: 'Featherweight',
      desc: 'Checks OTA once at boot before setup() runs, then tears down Wi-Fi completely (WiFi.disconnect(true) + WIFI_OFF) so your sketch owns maximum free heap.',
      tags: [
        ['TLS / Root CAs stripped', false],
        ['NTP stripped', false],
        ['Periodic timers stripped', false],
        ['LAN OTA enabled', true],
        ['LED status enabled', true]
      ],
      defines: [
        ['AIRLIFT_OFFLINE_PROJECT', '1', ''],
        ['AIRLIFT_INSTANT_BOOT', '0', 'check before setup()'],
        ['AIRLIFT_PING_ENABLED', '0', 'boot / manual only'],
        ['AIRLIFT_PING_INTERVAL_SEC', '0', ''],
        ['AIRLIFT_DEEP_SLEEP', '0', ''],
        ['AIRLIFT_ENABLE_LAN', '1', 'UDP :53535 + HTTP'],
        ['AIRLIFT_ENABLE_CLOUD', '0', 'stripped'],
        ['AIRLIFT_ENABLE_LAN_SERIAL', '0', 'stripped'],
        ['AIRLIFT_ENABLE_WAN_SERIAL', '0', 'stripped'],
        ['AIRLIFT_HAS_TLS', '0', 'Root CAs excluded'],
        ['AIRLIFT_LED_ENABLED', '1', 'auto safe pin']
      ]
    },
    deep_sleep_monthly: {
      title: 'Deep Sleep Monthly',
      tier: 'Balanced',
      desc: 'Tracks sleep duration in RTC memory so normal timer wakeups skip Wi-Fi in under 1 ms. Connects over pinned HTTPS once every 30 days (or on BOOT button hold).',
      tags: [
        ['RTC sleep tracker active', true],
        ['Cloud HTTPS + Root CAs', true],
        ['64-bit interval timer', true],
        ['LAN / Serial stripped', false],
        ['Core 0 / instant wake', true]
      ],
      defines: [
        ['AIRLIFT_OFFLINE_PROJECT', '1', ''],
        ['AIRLIFT_INSTANT_BOOT', '1', 'Core 0 on dual-core'],
        ['AIRLIFT_PING_ENABLED', '1', ''],
        ['AIRLIFT_PING_INTERVAL_SEC', '2592000', '30 days'],
        ['AIRLIFT_DEEP_SLEEP', '1', 'RTC_DATA_ATTR'],
        ['AIRLIFT_ENABLE_LAN', '0', 'stripped'],
        ['AIRLIFT_ENABLE_CLOUD', '1', 'HTTPS + SHA-256'],
        ['AIRLIFT_ENABLE_LAN_SERIAL', '0', 'stripped'],
        ['AIRLIFT_ENABLE_WAN_SERIAL', '0', 'stripped'],
        ['AIRLIFT_HAS_TLS', '1', 'GTS / ISRG / DigiCert'],
        ['AIRLIFT_LED_ENABLED', '1', 'auto safe pin']
      ]
    },
    lan_workshop: {
      title: 'LAN Workshop',
      tier: 'Balanced',
      desc: 'Always-on local Wi-Fi node with HMAC-signed UDP nudges and challenge-response Wireless Serial on TCP :2323 — zero internet or TLS overhead.',
      tags: [
        ['TLS / Root CAs stripped', false],
        ['LAN OTA (:5050 / :53535)', true],
        ['LAN Serial (:2323)', true],
        ['15s polling interval', true],
        ['Zero cloud required', true]
      ],
      defines: [
        ['AIRLIFT_OFFLINE_PROJECT', '0', 'always-on Wi-Fi'],
        ['AIRLIFT_INSTANT_BOOT', '1', ''],
        ['AIRLIFT_PING_ENABLED', '1', ''],
        ['AIRLIFT_PING_INTERVAL_SEC', '15', '15 seconds'],
        ['AIRLIFT_DEEP_SLEEP', '0', ''],
        ['AIRLIFT_ENABLE_LAN', '1', 'UDP :53535 + HTTP'],
        ['AIRLIFT_ENABLE_CLOUD', '0', 'stripped'],
        ['AIRLIFT_ENABLE_LAN_SERIAL', '1', 'TCP :2323 HMAC'],
        ['AIRLIFT_ENABLE_WAN_SERIAL', '0', 'stripped'],
        ['AIRLIFT_HAS_TLS', '0', 'Root CAs excluded'],
        ['AIRLIFT_LED_ENABLED', '1', 'auto safe pin']
      ]
    },
    wan_live_studio: {
      title: 'WAN Live Studio',
      tier: 'Full',
      desc: 'Enables every wireless slot: LAN OTA, Cloud HTTPS OTA, LAN Serial (:2323), and on-demand Pinggy WAN Serial with 52-minute make-before-break rollover.',
      tags: [
        ['LAN + Cloud OTA', true],
        ['LAN Serial (:2323)', true],
        ['Pinggy WAN (:5055/:5056)', true],
        ['TLS Root CAs + NTP', true],
        ['10-min expiring lease', true]
      ],
      defines: [
        ['AIRLIFT_OFFLINE_PROJECT', '0', 'always-on Wi-Fi'],
        ['AIRLIFT_INSTANT_BOOT', '1', ''],
        ['AIRLIFT_PING_ENABLED', '1', ''],
        ['AIRLIFT_PING_INTERVAL_SEC', '30', '30 seconds'],
        ['AIRLIFT_DEEP_SLEEP', '0', ''],
        ['AIRLIFT_ENABLE_LAN', '1', 'UDP :53535 + HTTP'],
        ['AIRLIFT_ENABLE_CLOUD', '1', 'HTTPS + SHA-256'],
        ['AIRLIFT_ENABLE_LAN_SERIAL', '1', 'TCP :2323 HMAC'],
        ['AIRLIFT_ENABLE_WAN_SERIAL', '1', 'Pinggy rollover'],
        ['AIRLIFT_HAS_TLS', '1', 'GTS / ISRG / DigiCert'],
        ['AIRLIFT_LED_ENABLED', '1', 'auto safe pin']
      ]
    }
  };

  const runtimeRoot = document.getElementById('runtime-showcase');
  if (runtimeRoot) {
    const btns = runtimeRoot.querySelectorAll('[data-preset]');
    const titleEl = document.getElementById('preset-title');
    const descEl = document.getElementById('preset-desc');
    const tagsEl = document.getElementById('preset-tags');
    const tierEl = document.getElementById('preset-tier');
    const codeEl = document.getElementById('preset-code');

    const renderPreset = (key) => {
      const p = PRESETS[key];
      if (!p) return;
      btns.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.preset === key)));
      if (titleEl) titleEl.textContent = p.title;
      if (descEl) descEl.textContent = p.desc;
      if (tierEl) tierEl.textContent = p.tier;
      if (tagsEl) {
        tagsEl.innerHTML = p.tags
          .map(
            ([label, active]) =>
              `<span class="strip-tag${active ? ' strip-tag--on' : ''}">${label}</span>`
          )
          .join('');
      }
      if (codeEl) {
        const lines = p.defines.map(([name, val, comment]) => {
          const padName = name.padEnd(26, ' ');
          const valClass = val === '0' ? 'tok-off' : 'tok-on';
          const padVal = val.padEnd(9, ' ');
          const cmt = comment ? `<span class="tok-cmt">// ${comment}</span>` : '';
          return `<span class="tok-dir">#define</span> <span class="tok-mac">${padName}</span><span class="${valClass}">${padVal}</span>${cmt}`;
        });
        codeEl.innerHTML = lines.join('\n');
      }
    };

    btns.forEach((btn) => {
      btn.addEventListener('click', () => renderPreset(btn.dataset.preset));
    });
    renderPreset('max_ram_offline');
  }
})();
