        // --- IN-APP SOFTWARE UPDATE CHECKER & SELF-UPDATER ---
        let latestUpdateInfo = null;
        let updateStatusTimer = null;
        let updateBusy = false;
        let updateToastShownForVer = '';

        function _updFormatMB(bytes) {
            const n = Number(bytes || 0);
            if (!isFinite(n) || n <= 0) return '0.0 MB';
            return (n / (1024 * 1024)).toFixed(1) + ' MB';
        }

        function _updEscape(str) {
            return String(str || '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function formatReleaseNotesHtml(rawText) {
            const text = String(rawText || '').trim();
            if (!text) {
                return '<div class="text-ardTextMuted italic">No release notes were provided for this version.</div>';
            }
            const lines = text.split(/\r?\n/);
            const out = [];
            let inList = false;

            const inlineFmt = (s) => {
                let h = _updEscape(s);
                h = h.replace(/`([^`]+)`/g, '<code>$1</code>');
                h = h.replace(/\*\*([^*]+)\*\*/g, '<strong class="text-ardTextMain font-semibold">$1</strong>');
                h = h.replace(/(https:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
                return h;
            };

            for (const rawLine of lines) {
                const line = rawLine.trim();
                if (!line) {
                    if (inList) { out.push('</ul>'); inList = false; }
                    continue;
                }
                const bullet = line.match(/^[-*]\s+(.*)$/);
                if (bullet) {
                    if (!inList) { out.push('<ul>'); inList = true; }
                    out.push('<li>' + inlineFmt(bullet[1]) + '</li>');
                    continue;
                }
                if (inList) { out.push('</ul>'); inList = false; }
                const heading = line.match(/^#{1,4}\s+(.*)$/);
                if (heading) {
                    out.push('<div class="text-ardTextMain font-semibold pt-1">' + inlineFmt(heading[1]) + '</div>');
                } else {
                    out.push('<p>' + inlineFmt(line) + '</p>');
                }
            }
            if (inList) out.push('</ul>');
            return out.join('');
        }

        function _showUpdateState(stateName) {
            const ids = ['checking', 'uptodate', 'available', 'progress', 'error'];
            for (const id of ids) {
                const el = document.getElementById('upd-state-' + id);
                if (!el) continue;
                const active = id === stateName;
                el.classList.toggle('hidden', !active);
                if (id === 'checking' || id === 'uptodate' || id === 'error') {
                    el.classList.toggle('flex', active);
                }
            }
            const closeBtn = document.getElementById('update-close-btn');
            if (closeBtn) closeBtn.disabled = !!updateBusy;
        }

        function updateProfileUpdateUI(info) {
            const dot = document.getElementById('profile-update-dot');
            const btn = document.getElementById('btn-check-updates');
            const icon = document.getElementById('profile-update-icon');
            const label = document.getElementById('profile-update-label');
            const badge = document.getElementById('profile-update-badge');

            const hasUpdate = Boolean(info && info.ok && info.update_available);
            if (dot) dot.classList.toggle('hidden', !hasUpdate);
            if (btn) btn.classList.toggle('has-update', hasUpdate);
            if (icon) {
                icon.className = hasUpdate
                    ? 'ph-bold ph-arrow-circle-up text-xs text-ardTeal flex-shrink-0'
                    : 'ph-bold ph-arrows-clockwise text-xs text-ardTextMuted flex-shrink-0';
            }
            if (label) {
                label.innerText = hasUpdate ? 'Update Available' : 'Check for Updates';
            }
            if (badge) {
                if (hasUpdate && info.latest_version) {
                    badge.innerText = 'v' + info.latest_version;
                    badge.classList.remove('hidden');
                } else {
                    badge.classList.add('hidden');
                }
            }
        }

        function _renderUpdateInfoInModal(info) {
            const curVerFallback = (typeof AIRLIFT_APP_VERSION === 'string' && AIRLIFT_APP_VERSION) ? AIRLIFT_APP_VERSION : '2.0.3';
            if (!info || !info.ok) {
                const isOffline = Boolean(info && info.offline);
                const iconEl = document.getElementById('upd-err-icon');
                const titleEl = document.getElementById('upd-err-title');
                const msgEl = document.getElementById('upd-err-msg');
                const relBtn = document.getElementById('upd-btn-open-releases');
                if (iconEl) iconEl.className = isOffline ? 'ph-bold ph-wifi-slash text-2xl' : 'ph-bold ph-warning-circle text-2xl';
                if (titleEl) titleEl.innerText = isOffline ? 'You Appear to Be Offline' : 'Unable to Check for Updates';
                if (msgEl) msgEl.innerText = (info && info.message) ? info.message : 'Unable to reach update server.';
                if (relBtn) relBtn.classList.toggle('hidden', !(info && info.release_url));
                _showUpdateState('error');
                return;
            }

            if (!info.update_available) {
                const meta = document.getElementById('upd-uptodate-meta');
                if (meta) {
                    meta.innerText = `Installed version: v${info.current_version || curVerFallback}`;
                }
                _showUpdateState('uptodate');
                return;
            }

            const curEl = document.getElementById('upd-cur-ver');
            const newEl = document.getElementById('upd-new-ver');
            const sizeEl = document.getElementById('upd-asset-size');
            const titleEl = document.getElementById('upd-release-title');
            const notesEl = document.getElementById('upd-release-notes');
            const hintEl = document.getElementById('upd-mode-hint');
            const applyLabel = document.getElementById('upd-btn-apply-label');
            const applyBtn = document.getElementById('upd-btn-apply');
            const ghBtn = document.getElementById('upd-btn-github');

            if (curEl) curEl.innerText = 'v' + (info.current_version || curVerFallback);
            if (newEl) newEl.innerText = 'v' + (info.latest_version || curVerFallback);
            if (sizeEl) {
                if (info.asset_size > 0) {
                    sizeEl.innerText = _updFormatMB(info.asset_size);
                    sizeEl.classList.remove('hidden');
                } else {
                    sizeEl.classList.add('hidden');
                }
            }
            if (titleEl) titleEl.innerText = info.release_name || ('AirLift Studio v' + info.latest_version);
            if (notesEl) notesEl.innerHTML = formatReleaseNotesHtml(info.release_notes);
            if (ghBtn) ghBtn.classList.toggle('hidden', !info.release_url);

            if (info.can_auto_update) {
                if (applyLabel) applyLabel.innerText = 'Update & Restart';
                if (applyBtn) applyBtn.classList.remove('hidden');
                if (hintEl) { hintEl.innerText = ''; hintEl.classList.add('hidden'); }
            } else if (!info.is_frozen && info.can_launch_installer) {
                if (applyLabel) applyLabel.innerText = 'Launch Updater';
                if (applyBtn) applyBtn.classList.remove('hidden');
                if (hintEl) {
                    hintEl.innerText = 'Running from source — clicking Launch Updater opens AirLift Studio Setup on the Update page.';
                    hintEl.classList.remove('hidden');
                }
            } else {
                if (applyLabel) applyLabel.innerText = 'Open Release Page';
                if (applyBtn) applyBtn.classList.toggle('hidden', !info.release_url);
                if (hintEl) {
                    hintEl.innerText = info.is_frozen
                        ? 'No Windows executable asset was attached to this release. Download it manually from GitHub.'
                        : 'Download the latest release from GitHub.';
                    hintEl.classList.remove('hidden');
                }
            }
            _showUpdateState('available');
        }

        function checkForUpdatesSilent() {
            fetch('/api/app/update/check')
                .then(r => r.json())
                .then(info => {
                    latestUpdateInfo = info;
                    updateProfileUpdateUI(info);
                    if (info && info.ok && info.update_available && info.latest_version !== updateToastShownForVer) {
                        updateToastShownForVer = info.latest_version;
                        if (typeof showToast === 'function') {
                            showToast(`AirLift Studio v${info.latest_version} is available — open your profile menu to update.`, 'info', 6000);
                        }
                    }
                })
                .catch(() => {
                    // Silent failure when offline / LAN mode — never spam toasts
                });
        }

        function runUpdateCheck(force = false) {
            if (updateBusy) return;
            _showUpdateState('checking');
            const url = force ? '/api/app/update/check?force=1' : '/api/app/update/check';
            fetch(url)
                .then(r => r.json())
                .then(info => {
                    latestUpdateInfo = info;
                    updateProfileUpdateUI(info);
                    _renderUpdateInfoInModal(info);
                })
                .catch(() => {
                    _renderUpdateInfoInModal({
                        ok: false,
                        offline: true,
                        message: 'Unable to reach update server (offline).',
                        release_url: (latestUpdateInfo && latestUpdateInfo.release_url) || ''
                    });
                });
        }

        function openUpdateModal() {
            const dlg = document.getElementById('update-dialog');
            if (!dlg || typeof dlg.showModal !== 'function') return;
            if (!dlg.open) dlg.showModal();
            if (updateBusy) {
                _showUpdateState('progress');
                return;
            }
            if (latestUpdateInfo && latestUpdateInfo.ok && latestUpdateInfo.update_available) {
                _renderUpdateInfoInModal(latestUpdateInfo);
            } else {
                runUpdateCheck(true);
            }
        }

        function closeUpdateModal() {
            if (updateBusy) return;
            const dlg = document.getElementById('update-dialog');
            if (dlg && dlg.open) dlg.close();
        }

        function openUpdateReleaseUrl() {
            const url = (latestUpdateInfo && latestUpdateInfo.release_url) || '';
            if (!url) return;
            if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) {
                window.pywebview.api.open_url(url);
            } else {
                window.open(url, '_blank', 'noopener,noreferrer');
            }
        }

        function _stopUpdateStatusPolling() {
            if (updateStatusTimer) {
                clearInterval(updateStatusTimer);
                updateStatusTimer = null;
            }
        }

        function _pollUpdateStatus() {
            _stopUpdateStatusPolling();
            updateStatusTimer = setInterval(() => {
                fetch('/api/app/update/status')
                    .then(r => r.json())
                    .then(st => {
                        const statusEl = document.getElementById('upd-progress-status');
                        const bytesEl = document.getElementById('upd-progress-bytes');
                        const pctEl = document.getElementById('upd-progress-pct');
                        const barEl = document.getElementById('upd-progress-bar');

                        const pct = Math.max(0, Math.min(100, Number(st.percent || 0)));
                        if (statusEl) statusEl.innerText = st.message || 'Working...';
                        if (pctEl) pctEl.innerText = pct + '%';
                        if (barEl) barEl.style.width = pct + '%';
                        if (bytesEl) {
                            if (st.total_bytes > 0) {
                                bytesEl.innerText = `${_updFormatMB(st.downloaded_bytes)} / ${_updFormatMB(st.total_bytes)}`;
                            } else if (st.downloaded_bytes > 0) {
                                bytesEl.innerText = _updFormatMB(st.downloaded_bytes);
                            } else {
                                bytesEl.innerText = '';
                            }
                        }

                        if (st.state === 'error') {
                            _stopUpdateStatusPolling();
                            updateBusy = false;
                            const closeBtn = document.getElementById('update-close-btn');
                            if (closeBtn) closeBtn.disabled = false;
                            _renderUpdateInfoInModal({
                                ok: false,
                                offline: false,
                                message: st.message || 'Update failed while downloading or verifying.',
                                release_url: (latestUpdateInfo && latestUpdateInfo.release_url) || ''
                            });
                        } else if (st.state === 'applying') {
                            _stopUpdateStatusPolling();
                            if (statusEl) statusEl.innerText = st.message || 'Restarting AirLift Studio...';
                            if (barEl) barEl.style.width = '100%';
                            if (pctEl) pctEl.innerText = '100%';
                        } else if (st.state === 'ready_manual') {
                            _stopUpdateStatusPolling();
                            updateBusy = false;
                            const closeBtn = document.getElementById('update-close-btn');
                            if (closeBtn) closeBtn.disabled = false;
                            if (statusEl) statusEl.innerText = st.message || 'Update downloaded & verified! Folder opened in your file manager.';
                            if (barEl) barEl.style.width = '100%';
                            if (pctEl) pctEl.innerText = '100%';
                            if (typeof showToast === 'function') {
                                showToast('Verified update saved — replace the app bundle from the opened folder.', 'success', 6000);
                            }
                        }
                    })
                    .catch(() => {
                        // Server exiting to swap EXE — ignore transient disconnect
                    });
            }, 350);
        }

        function applyAppUpdate() {
            if (updateBusy) return;
            if (latestUpdateInfo && !latestUpdateInfo.can_auto_update && !(!latestUpdateInfo.is_frozen && latestUpdateInfo.can_launch_installer)) {
                openUpdateReleaseUrl();
                return;
            }

            updateBusy = true;
            const statusEl = document.getElementById('upd-progress-status');
            const bytesEl = document.getElementById('upd-progress-bytes');
            const pctEl = document.getElementById('upd-progress-pct');
            const barEl = document.getElementById('upd-progress-bar');
            if (statusEl) statusEl.innerText = 'Starting update...';
            if (bytesEl) bytesEl.innerText = '';
            if (pctEl) pctEl.innerText = '0%';
            if (barEl) barEl.style.width = '0%';
            _showUpdateState('progress');

            fetch('/api/app/update/apply', { method: 'POST' })
                .then(r => r.json().then(body => ({ ok: r.ok, body })))
                .then(({ ok, body }) => {
                    if (!ok || !body.ok) {
                        updateBusy = false;
                        _renderUpdateInfoInModal({
                            ok: false,
                            offline: false,
                            message: (body && body.message) || 'Could not start update.',
                            release_url: (body && body.release_url) || (latestUpdateInfo && latestUpdateInfo.release_url) || ''
                        });
                        return;
                    }
                    if (body.mode === 'browser' && body.open_url) {
                        updateBusy = false;
                        if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) {
                            window.pywebview.api.open_url(body.open_url);
                        } else {
                            window.open(body.open_url, '_blank', 'noopener,noreferrer');
                        }
                        closeUpdateModal();
                        return;
                    }
                    if (body.mode === 'installer') {
                        if (statusEl) statusEl.innerText = 'Launching AirLift Studio Updater...';
                        if (barEl) barEl.style.width = '100%';
                        if (pctEl) pctEl.innerText = '100%';
                        return;
                    }
                    _pollUpdateStatus();
                })
                .catch(err => {
                    updateBusy = false;
                    _renderUpdateInfoInModal({
                        ok: false,
                        offline: true,
                        message: 'Update request failed: ' + err,
                        release_url: (latestUpdateInfo && latestUpdateInfo.release_url) || ''
                    });
                });
        }

        // Prevent Esc from closing the update modal while downloading / applying
        document.addEventListener('DOMContentLoaded', () => {
            const dlg = document.getElementById('update-dialog');
            if (dlg) {
                dlg.addEventListener('cancel', (e) => {
                    if (updateBusy) e.preventDefault();
                });
            }
        });
