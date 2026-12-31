        // --- FLEET & DEVICE MANAGEMENT (live status, checkbox node selection, fleet removal) ---
        let selectedNodes = new Set();
        let liveData = null;
        let liveTimer = null;
        let dropdownSig = '';
        let dashboardSig = '';

        function escHtml(s) {
            return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
        }

        function timeAgo(sec) {
            if (sec < 60) return sec + 's ago';
            if (sec < 3600) return Math.floor(sec / 60) + 'm ago';
            return Math.floor(sec / 3600) + 'h ago';
        }

        function fetchLive() {
            return fetch('/api/live').then(r => r.json()).then(data => { liveData = data; return data; });
        }

        function refreshLiveNow() {
            return fetchLive().then(data => {
                // forget selected nodes that no longer exist
                Array.from(selectedNodes).forEach(id => { if (!data.devices[id]) selectedNodes.delete(id); });
                renderLiveChrome(data);
                renderFleetDropdown(data);
                if (!document.getElementById('view-fleets').classList.contains('view-hidden')) renderDashboard(data);
                populateWserialDevices(data);
                refreshTargetLabel();
            }).catch(err => console.error('Live refresh failed:', err));
        }

        function initLiveFeatures() {
            refreshLiveNow();
            if (liveTimer) clearInterval(liveTimer);
            liveTimer = setInterval(refreshLiveNow, 3000);
            pollWarmup();
            setInterval(pollWarmup, 4000);
        }

        function pollWarmup() {
            fetch('/api/setup_status').then(r => r.json()).then(s => {
                if (s.done && (!allFetchedExamples || allFetchedExamples.length <= 5) && !examplesLoading) {
                    populateLibraryExamples();
                }
                const chip = document.getElementById('warmup-chip');
                if (!chip) return;
                const w = s.warmup || {};
                if (w.state === 'running') {
                    chip.className = 'text-amber-400';
                    chip.innerText = 'Preloading libraries...';
                } else if (w.state === 'done') {
                    chip.className = 'text-emerald-400';
                    chip.innerText = 'Compiler warm';
                } else {
                    chip.className = 'hidden';
                }
            }).catch(() => {});
        }

        function formatDurationRemaining(sec) {
            if (sec === null || sec === undefined) return '';
            sec = Math.max(0, Math.floor(sec));
            if (sec <= 0) return 'Expired';
            if (sec < 60) return sec + 's left';
            if (sec < 3600) return Math.floor(sec / 60) + 'm ' + (sec % 60) + 's left';
            const h = Math.floor(sec / 3600);
            const m = Math.floor((sec % 3600) / 60);
            return h + 'h ' + m + 'm left';
        }

        let currentSyncMode = 'cloud';
        let currentUserIsLocal = false;

        function isLocalProfile(user) {
            if (!user) return true;
            if (user.is_local) return true;
            const sub = String(user.google_sub || '').trim();
            const email = String(user.email || '').trim().toLowerCase();
            return (!sub && !email) || sub === 'local_workspace' || email === 'local@airlift.studio' || email === 'local@wifey.studio';
        }

        function openAuthOverlay(reasonMsg) {
            const overlay = document.getElementById('auth-overlay');
            if (overlay) {
                overlay.classList.remove('hidden', 'opacity-0', 'pointer-events-none');
            }
            if (reasonMsg) showToast(reasonMsg, 'info', 3500);
        }

        function applySyncModeUI(data) {
            const mode = (data && data.mode) || (data && data.sync_mode) || currentSyncMode || 'cloud';
            currentSyncMode = (mode === 'lan') ? 'lan' : 'cloud';
            const btnCloud = document.getElementById('btn-mode-cloud');
            const btnLan = document.getElementById('btn-mode-lan');
            const dotCloud = document.getElementById('dot-mode-cloud');
            const nPill = document.getElementById('ngrok-pill');
            const nText = document.getElementById('ngrok-text');
            const activeCloud = currentSyncMode === 'cloud';
            const tunnelOk = !!(data && data.ngrok_active && data.ngrok_url && data.ngrok_url.startsWith('https://'));
            const connecting = !!(data && data.cloud_connecting);

            if (btnCloud) {
                btnCloud.className = 'h-[18px] px-1.5 rounded-[3px] flex items-center gap-1 transition-colors cursor-pointer ' +
                    (activeCloud ? 'bg-ardTeal/20 text-ardTeal font-semibold' : 'text-ardTextMuted hover:text-ardTextMain');
                btnCloud.title = activeCloud
                    ? (tunnelOk ? `Cloud Mode active — Worker + Ngrok (${data.ngrok_url})` : connecting ? 'Cloud Mode — connecting cloud sync...' : 'Cloud Mode active — Cloudflare Worker + R2 sync')
                    : (currentUserIsLocal ? 'Sign in with Google to enable Cloud Mode' : 'Switch to Cloud Mode (Cloudflare Worker + R2 sync)');
            }
            if (btnLan) {
                btnLan.className = 'h-[18px] px-1.5 rounded-[3px] flex items-center gap-1 transition-colors cursor-pointer ' +
                    (!activeCloud ? 'bg-cyan-500/20 text-cyan-400 font-semibold' : 'text-ardTextMuted hover:text-ardTextMain');
                btnLan.title = !activeCloud
                    ? 'LAN Mode active — local network server only (cloud sync paused)'
                    : 'Switch to LAN Mode (local-only, pauses cloud sync)';
            }
            if (dotCloud) {
                if (!activeCloud) {
                    dotCloud.className = 'w-1.5 h-1.5 rounded-full bg-gray-500/70';
                } else if (connecting) {
                    dotCloud.className = 'w-1.5 h-1.5 rounded-full bg-amber-400 pulse-live';
                } else {
                    dotCloud.className = 'w-1.5 h-1.5 rounded-full bg-emerald-500 pulse-live';
                }
            }
            if (nPill && nText) {
                if (activeCloud && tunnelOk) {
                    nPill.classList.remove('hidden');
                    nPill.classList.add('xl:flex');
                    nText.innerText = 'Copy URL';
                    nPill.title = `Click to copy public Cloud URL: ${data.ngrok_url}`;
                    nPill.dataset.url = data.ngrok_url;
                    const nDot = nPill.querySelector('span');
                    if (nDot) nDot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-500 pulse-live';
                } else {
                    nPill.classList.add('hidden');
                    nPill.classList.remove('xl:flex');
                    nPill.dataset.url = (data && data.ngrok_url) || NGROK_API_URL;
                }
            }
        }

        function loadSyncMode() {
            fetch('/api/network/mode')
                .then(r => r.json())
                .then(data => applySyncModeUI(data))
                .catch(() => {});
        }

        function setSyncMode(mode) {
            const target = (mode === 'lan') ? 'lan' : 'cloud';
            if (target === 'cloud' && currentUserIsLocal) {
                applySyncModeUI({ mode: 'lan', cloud_connecting: false, ngrok_active: false });
                openAuthOverlay('Sign in with Google to enable Cloud Mode.');
                return;
            }
            currentSyncMode = target;
            applySyncModeUI({ mode: target, cloud_connecting: target === 'cloud', ngrok_active: false });
            fetch('/api/network/mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: target })
            })
            .then(async r => ({ status: r.status, data: await r.json().catch(() => ({})) }))
            .then(({ status, data }) => {
                if (status === 401 || data.requires_auth) {
                    currentUserIsLocal = true;
                    applySyncModeUI({ mode: 'lan', cloud_connecting: false, ngrok_active: false });
                    openAuthOverlay(data.message || 'Sign in with Google to enable Cloud Mode.');
                    return;
                }
                if (!data.success) {
                    showToast(data.error || 'Failed to switch mode.', 'error');
                    return;
                }
                applySyncModeUI(data);
                if (target === 'cloud') {
                    showToast('Switched to Cloud Mode — Cloudflare sync active.', 'info', 2500);
                } else {
                    showToast('Switched to LAN Mode — local server only.', 'info', 2500);
                }
                setTimeout(refreshLiveNow, 400);
            })
            .catch(err => showToast('Failed to switch mode: ' + err, 'error'));
        }

        function renderLiveChrome(data) {
            applySyncModeUI(data);
            const dot = document.getElementById('lan-dot');
            const text = document.getElementById('lan-pill-text');
            if (dot && text) {
                const n = data.lan_online || 0;
                text.innerText = n > 0 ? `LAN ${n} live` : 'LAN idle';
                dot.className = 'w-2 h-2 rounded-full ' + (n > 0 ? 'bg-cyan-400 pulse-live' : 'bg-gray-500');
            }
            const cBtn = document.getElementById('nav-collab');
            const cBadge = document.getElementById('collab-sidebar-badge');
            if (cBtn && cBadge) {
                const pending = data.pending_requests || 0;
                const sharedTotal = (data.shared_with_me_count || 0) + (data.active_grants_count || 0);
                if (pending > 0) {
                    cBadge.innerText = pending > 9 ? '9+' : String(pending);
                    cBadge.className = 'absolute top-0.5 right-0.5 min-w-[14px] h-[14px] px-1 rounded-full text-[9px] font-mono font-bold leading-[14px] text-center bg-amber-500 text-black';
                    cBtn.title = `Team Collaboration (${pending} pending request${pending > 1 ? 's' : ''})`;
                } else if (sharedTotal > 0) {
                    cBadge.innerText = sharedTotal > 9 ? '9+' : String(sharedTotal);
                    cBadge.className = 'absolute top-0.5 right-0.5 min-w-[14px] h-[14px] px-1 rounded-full text-[9px] font-mono font-bold leading-[14px] text-center bg-cyan-500 text-black';
                    cBtn.title = `Team Collaboration (${sharedTotal} active share${sharedTotal > 1 ? 's' : ''})`;
                } else {
                    cBadge.className = 'hidden';
                    cBadge.innerText = '';
                    cBtn.title = 'Team Collaboration & Shared Node Access';
                }
            }
        }

        function displayFleetName(name) {
            return (!name || name === 'DefaultFleet') ? 'All Nodes' : name;
        }

        function refreshTargetLabel() {
            const label = document.getElementById('target-label');
            const status = document.getElementById('status-target');
            if (!label || !status) return;
            if (selectedNodes.size > 0) {
                label.innerText = selectedNodes.size + (selectedNodes.size > 1 ? ' nodes selected' : ' node selected');
                status.innerText = Array.from(selectedNodes).join(', ');
            } else if (currentTargetType === 'fleet') {
                const flLabel = displayFleetName(currentFleet);
                label.innerText = currentFleet === 'DefaultFleet' ? 'All Nodes' : `${flLabel} (Fleet)`;
                status.innerText = currentFleet === 'DefaultFleet' ? 'All Nodes' : `${flLabel}/fleet`;
            } else {
                const flLabel = displayFleetName(currentFleet);
                label.innerText = `${currentDeviceId} (${flLabel})`;
                status.innerText = `${flLabel}/${currentDeviceId}`;
            }
        }

        function toggleNode(devId, checked) {
            if (checked) selectedNodes.add(devId); else selectedNodes.delete(devId);
            syncSelectionUI();
        }

        function syncSelectionUI() {
            document.querySelectorAll('.node-cb').forEach(cb => { cb.checked = selectedNodes.has(cb.dataset.dev); });
            const count = document.getElementById('sel-count');
            if (count) count.innerText = selectedNodes.size;
            const deployBtn = document.getElementById('btn-deploy-selected');
            if (deployBtn) deployBtn.disabled = selectedNodes.size === 0;
            const all = document.getElementById('select-all-cb');
            if (all) {
                const total = document.querySelectorAll('.node-cb').length;
                all.checked = total > 0 && selectedNodes.size >= total;
            }
            refreshTargetLabel();
        }

        function selectAllNodes(checked) {
            document.querySelectorAll('.node-cb').forEach(cb => {
                if (checked) selectedNodes.add(cb.dataset.dev); else selectedNodes.delete(cb.dataset.dev);
            });
            syncSelectionUI();
        }

        function selectOnlineNodes() {
            selectedNodes.clear();
            Object.entries((liveData && liveData.devices) || {}).forEach(([id, d]) => { if (d.online) selectedNodes.add(id); });
            syncSelectionUI();
        }

        function selectFleetNodes(fleet) {
            Object.entries((liveData && liveData.devices) || {}).forEach(([id, d]) => { if (d.fleet === fleet) selectedNodes.add(id); });
            syncSelectionUI();
        }

        function clearSelection() {
            selectedNodes.clear();
            syncSelectionUI();
        }

        function loadFleetsAndDevices() {
            dropdownSig = '';
            return refreshLiveNow();
        }

        function renderFleetDropdown(data) {
            const sig = JSON.stringify([data.fleets, Object.entries(data.devices).map(([id, d]) => [id, d.fleet, d.build, d.online, d.lan]), Array.from(selectedNodes)]);
            if (sig === dropdownSig) return;
            dropdownSig = sig;

            const container = document.getElementById('fleet-options-container');
            container.innerHTML = '';
            const fleets = Object.keys(data.fleets || {});
            if (!fleets.includes('DefaultFleet')) fleets.unshift('DefaultFleet');

            fleets.forEach(fleet => {
                const info = (data.fleets || {})[fleet] || {target_build: 100, total: 0, online: 0};
                const fleetItem = document.createElement('div');
                fleetItem.className = 'flex items-center justify-between p-2 rounded-lg hover:bg-ardHover cursor-pointer border border-transparent hover:border-ardBorder';
                fleetItem.addEventListener('click', () => { selectedNodes.clear(); selectTarget(fleet, 'fleet'); syncSelectionUI(); });

                const left = document.createElement('div');
                left.className = 'flex items-center gap-2 min-w-0';
                const flLabel = displayFleetName(fleet);
                const sharedTag = info.shared
                    ? `<span class="text-[10px] text-cyan-300 bg-cyan-500/15 border border-cyan-500/30 px-1.5 py-0.2 rounded ml-1">Shared • ${escHtml(formatDurationRemaining(info.remaining_sec))}</span>`
                    : (fleet === 'DefaultFleet'
                        ? `<span class="text-xs text-ardTextMuted font-normal">(Global Tier)</span>`
                        : `<span class="text-xs text-ardTextMuted font-normal">(Custom Fleet)</span>`);
                left.innerHTML = `<i class="ph-bold ph-tree-structure ${info.shared ? 'text-cyan-400' : 'text-ardTeal'}"></i>
                    <div class="min-w-0">
                        <div class="font-semibold text-white truncate">${escHtml(flLabel)} ${sharedTag}</div>
                        <div class="text-[10px] text-ardTextMuted">Target Build: #${info.target_build}${info.owner_email ? ' • ' + escHtml(info.owner_email) : ''}</div>
                    </div>`;
                const right = document.createElement('div');
                right.className = 'flex items-center gap-1.5 flex-shrink-0';
                right.innerHTML = `<span class="text-[10px] bg-emerald-500/10 text-emerald-400 px-2 py-0.5 rounded border border-emerald-500/20">${info.online}/${info.total} Online</span>`;
                if (fleet !== 'DefaultFleet') {
                    const del = document.createElement('button');
                    del.title = 'Remove fleet';
                    del.className = 'text-ardTextMuted hover:text-red-400 p-1 rounded hover:bg-red-500/10';
                    del.innerHTML = '<i class="ph-bold ph-trash text-sm"></i>';
                    del.addEventListener('click', (e) => { e.stopPropagation(); deleteFleet(fleet); });
                    right.appendChild(del);
                }
                fleetItem.appendChild(left);
                fleetItem.appendChild(right);
                container.appendChild(fleetItem);

                Object.entries(data.devices || {}).filter(([_, d]) => d.fleet === fleet).forEach(([devId, dev]) => {
                    const nodeItem = document.createElement('div');
                    nodeItem.className = 'flex items-center justify-between pl-4 pr-2 py-1.5 rounded-lg hover:bg-ardHover cursor-pointer text-xs text-ardTextMuted hover:text-white';
                    nodeItem.addEventListener('click', () => { selectedNodes.clear(); selectTarget(fleet, 'node', devId); syncSelectionUI(); });

                    const nl = document.createElement('div');
                    nl.className = 'flex items-center gap-2 min-w-0';
                    const cb = document.createElement('input');
                    cb.type = 'checkbox';
                    cb.className = 'node-cb rounded border-ardBorder';
                    cb.dataset.dev = devId;
                    cb.checked = selectedNodes.has(devId);
                    cb.title = 'Select for multi-node deploy';
                    cb.addEventListener('click', (e) => e.stopPropagation());
                    cb.addEventListener('change', () => toggleNode(devId, cb.checked));
                    nl.appendChild(cb);
                    const liveCls = dev.lan ? 'bg-cyan-400 pulse-live' : (dev.online ? 'bg-emerald-400' : 'bg-gray-500');
                    nl.insertAdjacentHTML('beforeend', `<span class="w-1.5 h-1.5 rounded-full flex-shrink-0 ${liveCls}"></span><span class="truncate">${escHtml(devId)}</span>`);
                    const nr = document.createElement('span');
                    nr.className = 'text-[10px] font-mono text-ardTeal flex-shrink-0';
                    nr.innerText = `Build #${dev.build}`;
                    nodeItem.appendChild(nl);
                    nodeItem.appendChild(nr);
                    container.appendChild(nodeItem);
                });
            });
        }

        function selectTarget(fleet, type, deviceId = "") {
            currentFleet = fleet;
            currentTargetType = type;
            currentDeviceId = deviceId;
            closeAllMenus();
            currentTopic = type === 'fleet' ? `${fleet}/fleet/update` : `${fleet}/devices/${deviceId}/update`;
            refreshTargetLabel();
            const dispTarget = type === 'fleet'
                ? (fleet === 'DefaultFleet' ? 'All Nodes' : `${displayFleetName(fleet)} (Fleet)`)
                : `${deviceId} (${displayFleetName(fleet)})`;
            logToOutput(`[System] Switched target to: ${dispTarget}`);
        }

        function promptNewFleet() {
            const name = prompt("Enter new fleet name:");
            if (name && name.trim()) {
                const clean = name.trim();
                if (clean.toLowerCase() === 'all nodes' || clean.toLowerCase() === 'defaultfleet') {
                    alert("'All Nodes' is the built-in global tier and cannot be duplicated.");
                    return;
                }
                fetch('/api/fleet/create', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({fleet: clean})
                }).then(r => r.json()).then(res => {
                    if (res.error) { alert(res.error); return; }
                    selectedNodes.clear();
                    selectTarget(clean, 'fleet');
                    refreshLiveNow();
                    logToOutput(`[System] Created new fleet: ${clean}`);
                });
            }
        }

        function deleteFleet(fleet) {
            const nodes = Object.values((liveData && liveData.devices) || {}).filter(d => d.fleet === fleet).length;
            const msg = nodes > 0
                ? `Remove fleet '${fleet}'? Its ${nodes} node(s) will be moved to All Nodes.`
                : `Remove fleet '${fleet}'?`;
            if (!confirm(msg)) return;
            fetch('/api/fleet/delete', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({fleet: fleet})
            }).then(r => r.json()).then(res => {
                if (res.success) {
                    if (currentFleet === fleet) { selectedNodes.clear(); selectTarget('DefaultFleet', 'fleet'); }
                    const moved = (res.moved || []).length;
                    logToOutput(`[System] Removed fleet '${fleet}'` + (moved ? ` (${moved} node(s) moved to All Nodes)` : ''));
                    dropdownSig = ''; dashboardSig = '';
                    refreshLiveNow();
                } else {
                    logToOutput(`[System] [ERROR] ${res.error || 'Could not remove fleet'}`);
                    alert(res.error || 'Could not remove fleet');
                }
            }).catch(err => logToOutput(`[System] [ERROR] Fleet removal failed: ${err}`));
        }

        function loadFleetDashboard() {
            dashboardSig = '';
            return fetchLive().then(renderDashboard).catch(err => console.error('Dashboard error:', err));
        }

        function setFleetStatusFilter(status) {
            fleetFilterStatus = status || 'all';
            ['all', 'lan', 'online', 'offline', 'shared'].forEach(k => {
                const btn = document.getElementById('fleet-flt-' + k);
                if (btn) btn.classList.toggle('active', k === fleetFilterStatus);
            });
            dashboardSig = '';
            if (liveData) renderDashboard(liveData);
        }

        function onFleetSearchInput(val) {
            fleetSearchQuery = (val || '').toLowerCase().trim();
            dashboardSig = '';
            if (liveData) renderDashboard(liveData);
        }

        function copyDeviceId(devId) {
            navigator.clipboard.writeText(devId);
            showToast(`Copied device ID: ${devId}`, 'success', 2000);
        }

        function renderDashboard(data) {
            const devices = Object.entries(data.devices || {});
            const fleets = Object.entries(data.fleets || {});

            document.getElementById('stat-total-fleets').innerText = fleets.length;
            document.getElementById('stat-total-nodes').innerText = devices.length;
            document.getElementById('stat-online-nodes').innerText = data.online_nodes || 0;
            const lanStatEl = document.getElementById('stat-lan-nodes');
            if (lanStatEl) lanStatEl.innerText = data.lan_online || 0;

            const sig = JSON.stringify([fleets, devices.map(([id, d]) => [id, d.fleet, d.build, d.online, d.lan, d.ip, d.override, d.shared]), fleetFilterStatus, fleetSearchQuery]);
            if (sig === dashboardSig) {
                // structure unchanged: only refresh the "last seen" texts so rows never flicker
                devices.forEach(([id, d]) => {
                    const cell = document.querySelector(`.ago-cell[data-dev="${CSS.escape(id)}"]`);
                    if (cell) cell.innerText = d.lan ? 'live' : timeAgo(d.ago);
                });
                return;
            }
            dashboardSig = sig;

            // Fleets table
            const fbody = document.getElementById('fleets-table-body');
            fbody.innerHTML = '';
            fleets.forEach(([name, f]) => {
                const row = document.createElement('tr');
                row.className = 'hover:bg-ardPanel/50 transition-colors border-b border-ardBorder/50';
                const sharedFleetBadge = f.shared
                    ? `<span class="ml-2 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-mono bg-cyan-500/15 text-cyan-300 border border-cyan-500/30"><i class="ph-bold ph-clock"></i> Shared by ${escHtml(f.owner_email)} (${escHtml(formatDurationRemaining(f.remaining_sec))})</span>`
                    : '';
                row.innerHTML = `
                    <td class="p-3 font-medium text-white">${escHtml(displayFleetName(name))}${sharedFleetBadge}</td>
                    <td class="p-3 font-mono text-ardTeal font-semibold">Build #${f.target_build}</td>
                    <td class="p-3 text-ardTextMain">${f.online}/${f.total} online</td>
                    <td class="p-3 text-right space-x-1">
                        <button class="act-target-fleet px-2 py-1 text-xs text-cyan-300 hover:underline font-medium">${name === 'DefaultFleet' ? 'Target All Nodes' : 'Target Fleet'}</button>
                        <button class="act-select px-2 py-1 text-xs text-ardTeal hover:underline font-medium">Select nodes</button>
                        <button class="act-remove px-2 py-1 text-xs text-red-400 hover:underline">Remove</button>
                    </td>`;
                row.querySelector('.act-target-fleet').addEventListener('click', () => { selectedNodes.clear(); syncSelectionUI(); selectTarget(name, 'fleet'); switchMainView('view-editor'); });
                row.querySelector('.act-select').addEventListener('click', () => selectFleetNodes(name));
                const rm = row.querySelector('.act-remove');
                if (name === 'DefaultFleet' || f.shared) {
                    rm.disabled = true;
                    rm.className = 'px-2 py-1 text-xs text-ardTextMuted opacity-40 cursor-not-allowed';
                    rm.title = f.shared ? 'Shared fleets are owned by a collaborator' : 'All Nodes is built-in and cannot be removed or renamed';
                } else {
                    rm.addEventListener('click', () => deleteFleet(name));
                }
                fbody.appendChild(row);
            });

            // Filter devices by status & search query
            const filteredDevices = devices.filter(([devId, dev]) => {
                if (fleetFilterStatus === 'lan' && !dev.lan) return false;
                if (fleetFilterStatus === 'online' && !dev.online) return false;
                if (fleetFilterStatus === 'offline' && (dev.online || dev.lan)) return false;
                if (fleetFilterStatus === 'shared' && !dev.shared) return false;
                if (fleetSearchQuery) {
                    const hay = `${devId} ${dev.fleet || ''} ${dev.ip || ''} ${dev.owner_email || ''}`.toLowerCase();
                    if (!hay.includes(fleetSearchQuery)) return false;
                }
                return true;
            });

            // Nodes table
            const tbody = document.getElementById('devices-table-body');
            tbody.innerHTML = '';
            if (devices.length === 0) {
                tbody.innerHTML = '<tr><td colspan="9" class="p-6 text-center text-ardTextMuted">No hardware nodes registered yet. Flash an ESP32 via USB to provision!</td></tr>';
            } else if (filteredDevices.length === 0) {
                tbody.innerHTML = '<tr><td colspan="9" class="p-6 text-center text-ardTextMuted">No nodes match the current search or status filter.</td></tr>';
            }
            filteredDevices.forEach(([devId, dev]) => {
                let overrideHtml = '<span class="text-ardTextMuted font-mono text-[11px]">Fleet Default</span>';
                if (dev.override !== null && dev.override !== undefined) {
                    overrideHtml = `<span class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-amber-500/15 text-amber-300 border border-amber-500/30">Build #${dev.override}
                        <button class="act-clear-override hover:text-white font-bold ml-1" title="Clear override">×</button></span>`;
                }
                const lanBadge = dev.lan
                    ? `<span class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-cyan-500/20 text-cyan-300 border border-cyan-500/30 font-mono" title="IP: ${escHtml(dev.ip)}"><i class="ph-bold ph-wifi-high text-xs"></i> LAN (${escHtml(dev.ip)})</span>`
                    : '<span class="text-[10px] text-ardTextMuted font-mono">WAN Cloud</span>';
                let statusHtml;
                if (dev.lan) statusHtml = '<span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-medium bg-cyan-500/10 text-cyan-300 border border-cyan-500/30"><span class="w-1.5 h-1.5 rounded-full bg-cyan-400 pulse-live"></span>Live on LAN</span>';
                else if (dev.online) statusHtml = '<span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"><span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>Online (cloud)</span>';
                else statusHtml = '<span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-medium bg-gray-500/10 text-gray-400 border border-gray-500/20"><span class="w-1.5 h-1.5 rounded-full bg-gray-500"></span>Offline</span>';

                const sharedNodeBadge = dev.shared
                    ? `<div class="text-[10px] font-mono text-cyan-300 mt-0.5"><i class="ph-bold ph-clock"></i> Shared by ${escHtml(dev.owner_email)} • ${escHtml(formatDurationRemaining(dev.remaining_sec))}</div>`
                    : '';
                const row = document.createElement('tr');
                row.className = 'hover:bg-ardPanel/50 transition-colors border-b border-ardBorder/50';
                row.innerHTML = `
                    <td class="p-3 w-8"><input type="checkbox" class="node-cb rounded border-ardBorder" data-dev="${escHtml(devId)}"></td>
                    <td class="p-3 font-mono font-medium text-white"><div class="flex items-center gap-1.5"><span>${escHtml(devId)}</span><button class="act-copy-id text-ardTextMuted hover:text-ardTeal p-0.5 rounded transition-colors" title="Copy Device ID"><i class="ph-bold ph-copy text-[11px]"></i></button></div>${sharedNodeBadge}</td>
                    <td class="p-3"><span class="font-medium text-ardTextMain">${escHtml(displayFleetName(dev.fleet))}</span>
                        <button class="act-reassign ml-1.5 text-ardTextMuted hover:text-ardTeal text-xs" title="Reassign Fleet"><i class="ph-bold ph-pencil-simple"></i></button></td>
                    <td class="p-3 font-mono text-ardTeal font-semibold">Build #${dev.build}</td>
                    <td class="p-3">${overrideHtml}</td>
                    <td class="p-3">${lanBadge}</td>
                    <td class="p-3 text-ardTextMuted font-mono text-[11px] ago-cell" data-dev="${escHtml(devId)}">${dev.lan ? 'live' : timeAgo(dev.ago)}</td>
                    <td class="p-3">${statusHtml}</td>
                    <td class="p-3 text-right space-x-1">
                        <button class="act-target px-2 py-1 text-xs text-ardTeal hover:underline font-medium">Target</button>
                        <button class="act-serial px-2 py-1 text-xs text-cyan-300 hover:underline">Serial</button>
                        <button class="act-override px-2 py-1 text-xs text-amber-400 hover:underline">Override</button>
                        <button class="act-delete px-2 py-1 text-xs text-red-400 hover:underline">Delete</button>
                    </td>`;
                const cb = row.querySelector('.node-cb');
                cb.checked = selectedNodes.has(devId);
                cb.addEventListener('change', () => toggleNode(devId, cb.checked));
                row.querySelector('.act-copy-id').addEventListener('click', () => copyDeviceId(devId));
                row.querySelector('.act-reassign').addEventListener('click', () => promptReassignFleet(devId, dev.fleet));
                row.querySelector('.act-target').addEventListener('click', () => { selectedNodes.clear(); syncSelectionUI(); selectTarget(dev.fleet, 'node', devId); switchMainView('view-editor'); });
                row.querySelector('.act-serial').addEventListener('click', () => openWirelessSerialFor(devId));
                row.querySelector('.act-override').addEventListener('click', () => promptSetOverride(devId));
                row.querySelector('.act-delete').addEventListener('click', () => deleteDevice(devId));
                const clr = row.querySelector('.act-clear-override');
                if (clr) clr.addEventListener('click', () => clearDeviceOverride(devId));
                tbody.appendChild(row);
            });
            syncSelectionUI();
        }

        function promptReassignFleet(devId, oldFleet) {
            const newFleet = prompt(`Reassign node '${devId}' to new fleet (type 'All Nodes' for global tier):`, displayFleetName(oldFleet));
            if (newFleet && newFleet.trim()) {
                const clean = newFleet.trim();
                const fleetId = clean.toLowerCase() === 'all nodes' ? 'DefaultFleet' : clean;
                if (fleetId === oldFleet) return;
                fetch('/api/device/reassign_fleet', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({device_id: devId, new_fleet: fleetId})
                }).then(r => r.json()).then(res => {
                    if (res.success) {
                        loadFleetDashboard();
                        loadFleetsAndDevices();
                        logToOutput(`[System] Reassigned node ${devId} to ${displayFleetName(fleetId)}`);
                    }
                });
            }
        }

        function promptSetOverride(devId) {
            const buildStr = prompt(`Set custom build override number for node '${devId}' (integer):`);
            if (buildStr !== null) {
                const bNum = parseInt(buildStr.trim());
                if (isNaN(bNum)) {
                    alert("Please enter a valid integer build number.");
                    return;
                }
                fetch('/api/device/override', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({device_id: devId, build_num: bNum})
                }).then(r => r.json()).then(res => {
                    loadFleetDashboard();
                    logToOutput(`[System] Set build override #${bNum} on ${devId}`);
                });
            }
        }

        function clearDeviceOverride(devId) {
            fetch('/api/device/override', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({device_id: devId, clear: true})
            }).then(r => r.json()).then(() => {
                loadFleetDashboard();
                logToOutput(`[System] Cleared build override for ${devId}`);
            });
        }

        function triggerBatchFleetDeploy() {
            fetch('/api/db').then(r => r.json()).then(data => {
                const fleets = Object.keys(data.manifest || {});
                if (fleets.length === 0) {
                    alert("No fleets exist to deploy to.");
                    return;
                }
                const defaultList = fleets.join(', ');
                const inputFleets = prompt("Enter target fleet names for batch deployment (comma-separated):", defaultList);
                if (!inputFleets) return;

                const selectedFleets = inputFleets.split(',').map(s => s.trim()).filter(Boolean);
                if (selectedFleets.length === 0) return;

                const buildStr = prompt("Enter target build number for this batch deployment (integer):", "105");
                if (!buildStr) return;
                const targetBuild = parseInt(buildStr.trim());
                if (isNaN(targetBuild)) {
                    alert("Invalid build number.");
                    return;
                }

                logToOutput(`[Batch Deploy] Starting multi-fleet deployment to ${selectedFleets.length} fleets with build #${targetBuild}...`);
                
                fetch('/api/fleets/batch_update', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({
                        fleet_ids: selectedFleets,
                        target_build: targetBuild
                    })
                }).then(r => r.json()).then(res => {
                    if (res.success) {
                        logToOutput(`🎉 ${res.message || 'Batch deployment complete!'}`);
                        loadFleetDashboard();
                        loadFleetsAndDevices();
                        alert(`Batch deploy successful for: ${selectedFleets.join(', ')}`);
                    } else {
                        logToOutput(`❌ Batch deploy failed: ${res.error}`);
                    }
                }).catch(err => {
                    logToOutput(`❌ Batch deploy network error: ${err}`);
                });
            });
        }

        function cloudSyncUpload() {
            const sub = document.getElementById('cfg_google_sub')?.value || '';
            const email = document.getElementById('cfg_google_email')?.value || '';
            const token = document.getElementById('cfg_google_id_token')?.value || '';

            if (!sub) {
                showToast("Enter your Google Sub (User ID) in Settings to sync with cloud.", 'warning');
                return;
            }

            logToOutput("[Cloud Sync] Uploading local database to Cloudflare / R2 storage...");
            fetch('/api/cloud/sync', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': token ? `Bearer ${token}` : ''
                },
                body: JSON.stringify({
                    google_sub: sub,
                    email: email,
                    id_token: token
                })
            }).then(r => r.json()).then(res => {
                if (res.success) {
                    logToOutput("🎉 [Cloud Sync] Successfully uploaded wifey_db.json to multi-tenant cloud storage!");
                    showToast("Database uploaded to cloud successfully!", 'success');
                } else {
                    logToOutput(`❌ [Cloud Sync] Upload failed: ${res.error}`);
                    showToast(`Upload failed: ${res.error}`, 'error');
                }
            }).catch(err => {
                logToOutput(`❌ [Cloud Sync] Network error: ${err}`);
                showToast(`Cloud sync error: ${err}`, 'error');
            });
        }

        async function cloudSyncDownload() {
            const sub = document.getElementById('cfg_google_sub')?.value || '';
            const token = document.getElementById('cfg_google_id_token')?.value || '';

            if (!sub) {
                showToast("Enter your Google Sub (User ID) in Settings to sync with cloud.", 'warning');
                return;
            }

            const ok = await uiConfirm({
                title: 'Download Cloud Database?',
                message: 'This will replace your local wifey_db.json fleets and nodes with the latest cloud snapshot.',
                confirmText: 'Download & Replace',
                danger: true
            });
            if (!ok) return;

            logToOutput("[Cloud Sync] Downloading database from Cloudflare / R2 storage...");
            fetch(`/api/cloud/sync?google_sub=${encodeURIComponent(sub)}`, {
                headers: token ? {'Authorization': `Bearer ${token}`} : {}
            }).then(r => r.json()).then(res => {
                if (res.success) {
                    logToOutput("🎉 [Cloud Sync] Database downloaded and applied successfully!");
                    loadFleetDashboard();
                    loadFleetsAndDevices();
                    showToast("Cloud database downloaded and synchronized!", 'success');
                } else {
                    logToOutput(`❌ [Cloud Sync] Download failed: ${res.error}`);
                    showToast(`Download failed: ${res.error}`, 'error');
                }
            }).catch(err => {
                logToOutput(`❌ [Cloud Sync] Network error: ${err}`);
                showToast(`Cloud sync error: ${err}`, 'error');
            });
        }

        function deleteDevice(devId) {
            if (confirm(`Remove device '${devId}' from database?`)) {
                fetch('/api/device/delete', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({device_id: devId})
                }).then(() => {
                    loadFleetDashboard();
                    loadFleetsAndDevices();
                    logToOutput(`[System] Deleted device ${devId}`);
                });
            }
        }

        // --- OFFLINE ENCRYPTED DEVICE TRANSFER (AES-256-GCM .airlift-backup) ---
        let deviceTransferMode = 'export';
        let importedBackupPayload = null;

        function openExportDevicesModal() {
            deviceTransferMode = 'export';
            importedBackupPayload = null;
            const dlg = document.getElementById('device-transfer-dialog');
            if (!dlg || typeof dlg.showModal !== 'function') return;
            document.getElementById('transfer-title-text').innerText = 'Export Devices';
            document.getElementById('transfer-desc-text').innerText =
                'Create an AES-256-GCM encrypted .airlift-backup file containing your fleets and device tokens to move offline boards to another PC. OAuth tokens and Wi-Fi passwords are never included.';
            document.getElementById('transfer-file-row').classList.add('hidden');
            document.getElementById('transfer-submit-btn').innerText = 'Export Backup';
            document.getElementById('transfer-passphrase').value = '';
            if (!dlg.open) dlg.showModal();
            setTimeout(() => document.getElementById('transfer-passphrase').focus(), 20);
        }

        function openImportDevicesModal() {
            deviceTransferMode = 'import';
            importedBackupPayload = null;
            const dlg = document.getElementById('device-transfer-dialog');
            if (!dlg || typeof dlg.showModal !== 'function') return;
            document.getElementById('transfer-title-text').innerText = 'Import Devices';
            document.getElementById('transfer-desc-text').innerText =
                'Select an encrypted .airlift-backup file exported from another PC and enter its passphrase. Existing fleets and devices on this PC will be preserved and merged.';
            document.getElementById('transfer-file-row').classList.remove('hidden');
            document.getElementById('transfer-file-input').value = '';
            document.getElementById('transfer-file-label').innerText = 'No file selected.';
            document.getElementById('transfer-submit-btn').innerText = 'Import & Merge';
            document.getElementById('transfer-passphrase').value = '';
            if (!dlg.open) dlg.showModal();
        }

        function handleDeviceBackupFile(event) {
            const file = event.target && event.target.files && event.target.files[0];
            if (!file) return;
            const lbl = document.getElementById('transfer-file-label');
            const reader = new FileReader();
            reader.onload = () => {
                try {
                    importedBackupPayload = JSON.parse(String(reader.result || '{}'));
                    if (lbl) lbl.innerText = `Loaded: ${file.name}`;
                } catch (e) {
                    importedBackupPayload = null;
                    if (lbl) lbl.innerText = 'Invalid JSON backup file.';
                }
            };
            reader.readAsText(file);
        }

        function submitDeviceTransfer() {
            const pass = (document.getElementById('transfer-passphrase').value || '');
            const dlg = document.getElementById('device-transfer-dialog');
            if (deviceTransferMode === 'export') {
                if (pass.length < 6) {
                    showToast('Passphrase must be at least 6 characters.', 'warning', 3200);
                    return;
                }
                fetch('/api/devices/export', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ passphrase: pass })
                })
                .then(r => r.json().then(j => ({ ok: r.ok, j })))
                .then(({ ok, j }) => {
                    if (!ok || !j.ok) {
                        showToast((j && j.error) || 'Export failed.', 'error', 4000);
                        return;
                    }
                    const blob = new Blob([JSON.stringify(j.backup, null, 2)], { type: 'application/json' });
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement('a');
                    a.href = url;
                    a.download = j.filename || 'AirLift_Devices.airlift-backup';
                    document.body.appendChild(a);
                    a.click();
                    a.remove();
                    setTimeout(() => URL.revokeObjectURL(url), 2000);
                    if (dlg && dlg.open) dlg.close();
                    showToast(`Exported ${j.devices_count} device(s) across ${j.fleets_count} fleet(s).`, 'success', 4000);
                    logToOutput(`[Transfer] Exported encrypted device backup: ${a.download}`);
                })
                .catch(err => showToast('Export error: ' + err, 'error', 4000));
            } else {
                if (!importedBackupPayload) {
                    showToast('Please select a .airlift-backup file first.', 'warning', 3200);
                    return;
                }
                if (!pass) {
                    showToast('Enter the backup passphrase.', 'warning', 3200);
                    return;
                }
                fetch('/api/devices/import', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ backup: importedBackupPayload, passphrase: pass })
                })
                .then(r => r.json().then(j => ({ ok: r.ok, j })))
                .then(({ ok, j }) => {
                    if (!ok || !j.ok) {
                        showToast((j && j.error) || 'Import failed.', 'error', 4200);
                        return;
                    }
                    if (dlg && dlg.open) dlg.close();
                    showToast(`Imported +${j.devices_added} new device(s), ${j.devices_updated} updated, +${j.fleets_added} fleet(s).`, 'success', 4500);
                    refreshLiveNow();
                    if (typeof loadFleetDashboard === 'function') loadFleetDashboard();
                })
                .catch(err => showToast('Import error: ' + err, 'error', 4000));
            }
        }

