        // --- SETTINGS VIEW ---
        function setHealthPill(id, label, ok) {
            const el = document.getElementById(id);
            if (!el) return;
            if (ok) {
                el.className = 'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-500/15 border border-emerald-500/35 text-emerald-300';
                el.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span> ${escHtml(label)} Ready`;
            } else {
                el.className = 'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-ardCard border border-ardBorder text-ardTextMuted';
                el.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-gray-500"></span> ${escHtml(label)} Not Set`;
            }
        }

        function loadSettings() {
            loadDeviceOptions();
            fetch('/api/settings').then(r => r.json()).then(data => {
                document.getElementById('cfg_r2_account').value = data.r2_account_id || '';
                document.getElementById('cfg_r2_access').value = data.r2_access_key || '';
                document.getElementById('cfg_r2_secret').value = data.r2_secret_key || '';
                document.getElementById('cfg_r2_bucket').value = data.r2_bucket || '';
                document.getElementById('cfg_ngrok_domain').value = data.ngrok_domain || '';
                document.getElementById('cfg_ngrok_token').value = data.ngrok_token || '';
                if (document.getElementById('cfg_worker_url')) {
                    document.getElementById('cfg_worker_url').value = data.worker_base_url || '';
                }
                if (document.getElementById('cfg_google_client_id')) {
                    document.getElementById('cfg_google_client_id').value = data.google_client_id || '';
                }
                if (document.getElementById('cfg_google_email')) {
                    document.getElementById('cfg_google_email').value = data.google_email || '';
                }
                if (document.getElementById('cfg_google_sub')) {
                    document.getElementById('cfg_google_sub').value = data.google_sub || '';
                }
                if (document.getElementById('cfg_google_id_token')) {
                    document.getElementById('cfg_google_id_token').value = data.google_id_token || '';
                }
                if (document.getElementById('cfg_google_client_secret')) {
                    document.getElementById('cfg_google_client_secret').value = data.google_client_secret || '';
                }
                const c = data.configured || {};
                setHealthPill('health-pill-cli', 'Arduino CLI', !!c.cli);
                setHealthPill('health-pill-r2', 'Cloudflare R2', !!c.r2);
                setHealthPill('health-pill-worker', 'Worker Gateway', !!c.worker);
                setHealthPill('health-pill-ngrok', 'Ngrok Tunnel', !!c.ngrok);
                setHealthPill('health-pill-oauth', 'Google OAuth', !!c.oauth);
            });
        }
        
        let prefsSaveTimer = null;
        function saveWifiConfig() {
            const ssid = document.getElementById('top-wifi-ssid').value;
            const pass = document.getElementById('top-wifi-pass').value;
            // Never store Wi-Fi passwords in localStorage; persist strictly via encrypted backend secrets store
            try { localStorage.setItem('wifey_ssid', ssid); localStorage.removeItem('wifey_pass'); } catch (e) {}
            clearTimeout(prefsSaveTimer);
            prefsSaveTimer = setTimeout(() => {
                fetch('/api/prefs', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({wifi_ssid: ssid, wifi_pass: pass})
                }).catch(() => {});
            }, 400);
        }

        // Wi-Fi password is stored exclusively in OS keyring / DPAPI via backend /api/prefs
        function loadWifiConfig() {
            const ssidEl = document.getElementById('top-wifi-ssid');
            const passEl = document.getElementById('top-wifi-pass');
            let lsSsid = null;
            try {
                lsSsid = localStorage.getItem('wifey_ssid');
                localStorage.removeItem('wifey_pass');
            } catch (e) {}
            fetch('/api/prefs').then(r => r.json()).then(p => {
                if (p.wifi_ssid || p.wifi_pass) {
                    ssidEl.value = p.wifi_ssid || '';
                    passEl.value = p.wifi_pass || '';
                } else if (lsSsid !== null) {
                    ssidEl.value = lsSsid || '';
                    saveWifiConfig();
                }
            }).catch(() => {
                if (lsSsid !== null) ssidEl.value = lsSsid;
            });
        }

        // --- DEVICE & FIRMWARE OPTIONS (Settings) ---
        function loadDeviceOptions() {
            fetch('/api/prefs').then(r => r.json()).then(p => {
                const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
                set('opt_poll_seconds', p.poll_seconds);
                set('opt_net_mode', p.net_mode);
                set('opt_ap_window', p.ap_window_min);
                set('opt_bin_dir', p.bin_dir || '');
                const mirror = document.getElementById('opt_serial_mirror');
                if (mirror) mirror.checked = !!p.serial_mirror;
            }).catch(() => {});
        }

        function saveDeviceOptions() {
            const payload = {
                poll_seconds: parseInt(document.getElementById('opt_poll_seconds').value, 10) || 0,
                net_mode: document.getElementById('opt_net_mode').value,
                ap_window_min: parseInt(document.getElementById('opt_ap_window').value, 10) || 0,
                serial_mirror: document.getElementById('opt_serial_mirror').checked,
                bin_dir: document.getElementById('opt_bin_dir').value.trim()
            };
            fetch('/api/prefs', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(payload)
            }).then(r => r.json()).then(res => {
                if (res.error) { showToast(res.error, 'error'); return; }
                logToOutput('[System] Device & firmware options saved. They apply to the next Verify / Deploy / USB provisioning.');
                showToast('Device & firmware options saved.', 'success', 2800);
            });
        }

        async function browseBinDir() {
            if (!hasDesktopApi() || !window.pywebview.api.choose_folder) {
                alert('The folder picker is only available in the desktop app. Type the folder path instead.');
                return;
            }
            const folder = await window.pywebview.api.choose_folder();
            if (folder) document.getElementById('opt_bin_dir').value = folder;
        }

        function saveSettings() {
            const payload = {
                r2_account_id: document.getElementById('cfg_r2_account').value,
                r2_access_key: document.getElementById('cfg_r2_access').value,
                r2_secret_key: document.getElementById('cfg_r2_secret').value,
                r2_bucket: document.getElementById('cfg_r2_bucket').value,
                ngrok_domain: document.getElementById('cfg_ngrok_domain').value,
                ngrok_token: document.getElementById('cfg_ngrok_token').value,
                worker_base_url: document.getElementById('cfg_worker_url')?.value || '',
                google_client_id: document.getElementById('cfg_google_client_id')?.value || '',
                google_client_secret: document.getElementById('cfg_google_client_secret')?.value || '',
                google_email: document.getElementById('cfg_google_email')?.value || '',
                google_sub: document.getElementById('cfg_google_sub')?.value || '',
                google_id_token: document.getElementById('cfg_google_id_token')?.value || ''
            };

            fetch('/api/settings', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(payload)
            }).then(r => r.json()).then(res => {
                if (res.success) {
                    logToOutput("[System] Settings saved successfully to .env and applied to current session.");
                    showToast("Settings saved to .env and applied!", 'success');
                    loadSettings();
                } else {
                    logToOutput(`[System] Error saving settings: ${res.error}`);
                    showToast(`Error saving settings: ${res.error}`, 'error');
                }
            });
        }

        // --- GOOGLE OAUTH & PROFILE MANAGEMENT ---
        var authPollInterval = null;

        let currentAuthUrl = '';

        function openExternalAuthUrl(e) {
            if (e) e.preventDefault();
            if (!currentAuthUrl) return;
            if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) {
                window.pywebview.api.open_url(currentAuthUrl);
            } else {
                window.open(currentAuthUrl, '_blank', 'noopener,noreferrer');
            }
        }

        function startGoogleAuth() {
            const spinner = document.getElementById('auth-spinner');
            if (spinner) {
                spinner.classList.remove('hidden');
                spinner.classList.add('flex');
            }

            fetch('/api/auth/login', { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (!data.success || !data.auth_url) {
                        if (spinner) { spinner.classList.add('hidden'); spinner.classList.remove('flex'); }
                        alert('Authentication Notice: ' + (data.error || 'Failed to initiate login.'));
                        return;
                    }

                    currentAuthUrl = data.auth_url;
                    const fallbackContainer = document.getElementById('auth-fallback-container');
                    const authLink = document.getElementById('auth-link');
                    if (fallbackContainer && authLink) {
                        authLink.href = data.auth_url;
                        fallbackContainer.classList.remove('hidden');
                    }

                    // If backend did not open browser directly (e.g. remote browser session), open via pywebview/window.open
                    if (!data.opened_by_server) {
                        if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) {
                            window.pywebview.api.open_url(data.auth_url);
                        } else {
                            window.open(data.auth_url, '_blank', 'noopener,noreferrer');
                        }
                    }

                    logToOutput('[Auth] Google OAuth authorization URL opened. Awaiting login...');
                    if (authPollInterval) clearInterval(authPollInterval);
                    authPollInterval = setInterval(() => checkAuthStatus(false), 1500);
                })
                .catch(err => {
                    if (spinner) { spinner.classList.add('hidden'); spinner.classList.remove('flex'); }
                    alert('Error starting Google Login: ' + err);
                });
        }

        function continueOfflineMode() {
            fetch('/api/auth/local_bypass', { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (authPollInterval) { clearInterval(authPollInterval); authPollInterval = null; }
                    currentUserIsLocal = true;
                    try { sessionStorage.setItem('airlift_offline_session', '1'); } catch (e) {}
                    if (data.user) updateUserProfileUI(data.user);
                    applySyncModeUI({ mode: data.sync_mode || 'lan', cloud_connecting: false, ngrok_active: false });
                    const overlay = document.getElementById('auth-overlay');
                    if (overlay) {
                        overlay.classList.add('opacity-0', 'pointer-events-none');
                        setTimeout(() => overlay.classList.add('hidden'), 300);
                    }
                    logToOutput('[Auth] Entered Offline / LAN Mode for this session (local network only — zero cloud calls).');
                    refreshLiveNow();
                })
                .catch(() => {
                    currentUserIsLocal = true;
                    try { sessionStorage.setItem('airlift_offline_session', '1'); } catch (e) {}
                    applySyncModeUI({ mode: 'lan', cloud_connecting: false, ngrok_active: false });
                    const overlay = document.getElementById('auth-overlay');
                    if (overlay) overlay.classList.add('hidden');
                });
        }
        
        function checkAuthStatus(isInitialLoad = false) {
            if (isInitialLoad) {
                // Clear any legacy persisted offline/auth-mode flags so restarts always prompt cleanly
                try {
                    ['offline_mode', 'auth_mode', 'airlift_offline_mode', 'wifey_offline_mode'].forEach(k => localStorage.removeItem(k));
                } catch (e) {}
            }
            const offlineThisSession = (() => {
                try { return sessionStorage.getItem('airlift_offline_session') === '1'; } catch (e) { return false; }
            })();
            fetch('/api/auth/status')
                .then(r => r.json())
                .then(data => {
                    const isAuthed = data.status === true || data.authenticated === true;
                    const userIsLocal = isAuthed && data.user ? isLocalProfile(data.user) : false;
                    // On initial load, only skip the login prompt for a real Google session or an active in-session Offline choice
                    const allowEnter = isAuthed && data.user && (!userIsLocal || !isInitialLoad || offlineThisSession);
                    if (allowEnter) {
                        if (authPollInterval) {
                            clearInterval(authPollInterval);
                            authPollInterval = null;
                        }
                        currentUserIsLocal = userIsLocal;
                        if (!userIsLocal) {
                            try { sessionStorage.removeItem('airlift_offline_session'); } catch (e) {}
                        }
                        updateUserProfileUI(data.user);

                        const overlay = document.getElementById('auth-overlay');
                        if (overlay) {
                            overlay.classList.add('opacity-0', 'pointer-events-none');
                            setTimeout(() => overlay.classList.add('hidden'), 500);
                        }
                        const spinner = document.getElementById('auth-spinner');
                        if (spinner) spinner.classList.add('hidden');

                        if (!isInitialLoad) {
                            logToOutput(`[Auth] Google Authentication successful! Welcome, ${data.user.email || 'User'}. Recovering your active nodes and fleets...`);
                            applySyncModeUI({ mode: 'cloud', cloud_connecting: true, ngrok_active: false });
                            syncAccountNodesNow(true);
                        } else {
                            if (!currentUserIsLocal) loadCollabState();
                            refreshLiveNow();
                        }
                    } else if (isInitialLoad) {
                        currentUserIsLocal = true;
                        const overlay = document.getElementById('auth-overlay');
                        if (overlay) {
                            overlay.classList.remove('hidden', 'opacity-0', 'pointer-events-none');
                        }
                    }
                })
                .catch(err => {
                    console.error('[Auth] Status check error:', err);
                    if (isInitialLoad) {
                        currentUserIsLocal = true;
                        const overlay = document.getElementById('auth-overlay');
                        if (overlay) {
                            overlay.classList.remove('hidden', 'opacity-0', 'pointer-events-none');
                        }
                    }
                });
        }

        function updateUserProfileUI(user) {
            if (!user) return;
            const img = document.getElementById('user-profile-img');
            const fallback = document.getElementById('user-profile-fallback');
            const emailEl = document.getElementById('profile-email-text');
            const typeEl = document.getElementById('profile-account-type');
            const verEl = document.getElementById('profile-app-version');
            const localMode = isLocalProfile(user);

            if (emailEl) {
                emailEl.innerText = localMode ? 'Offline Workspace' : (user.email || 'Signed In');
            }
            if (typeEl) {
                typeEl.innerText = localMode ? 'Offline / LAN Mode' : 'Google Account';
            }
            if (verEl && typeof AIRLIFT_APP_VERSION === 'string' && AIRLIFT_APP_VERSION) {
                verEl.innerText = `AirLift Studio \u2022 v${AIRLIFT_APP_VERSION}`;
            }
            if (!localMode && img && user.picture) {
                img.src = user.picture;
                img.classList.remove('hidden');
                if (fallback) fallback.classList.add('hidden');
            } else {
                if (img) img.classList.add('hidden');
                if (fallback) fallback.classList.remove('hidden');
            }
        }

        function signOutUser() {
            closeAllMenus();
            try { sessionStorage.removeItem('airlift_offline_session'); } catch (e) {}
            fetch('/api/auth/signout', { method: 'POST' })
                .then(r => r.json())
                .then(() => {
                    const img = document.getElementById('user-profile-img');
                    const fallback = document.getElementById('user-profile-fallback');
                    const emailEl = document.getElementById('profile-email-text');
                    if (img) { img.src = ''; img.classList.add('hidden'); }
                    if (fallback) fallback.classList.remove('hidden');
                    if (emailEl) emailEl.innerText = 'Not Signed In';

                    const overlay = document.getElementById('auth-overlay');
                    if (overlay) {
                        overlay.classList.remove('hidden', 'opacity-0', 'pointer-events-none');
                    }
                    const spinner = document.getElementById('auth-spinner');
                    if (spinner) spinner.classList.add('hidden');

                    dropdownSig = '';
                    dashboardSig = '';
                    refreshLiveNow();
                    logToOutput('[Auth] User signed out and cloud state synced.');
                })
                .catch(err => {
                    alert('Error signing out: ' + err);
                });
        }

