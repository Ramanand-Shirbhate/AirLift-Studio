        // =====================================================================
        // REAL-TIME SERIAL PLOTTER (Multi-channel Canvas Chart)
        // =====================================================================
        const PLOTTER_COLORS = ['#00b8bc', '#f59e0b', '#38bdf8', '#a855f7', '#22c55e', '#f43f5e'];
        let plotterSeries = {}; // name -> number[]
        let plotterLineBuf = '';
        let plotterPaused = false;
        let plotterMaxSamples = 200;
        let plotterHasData = false;

        function togglePlotterPause() {
            plotterPaused = !plotterPaused;
            const ico = document.getElementById('icon-plotter-pause');
            const lbl = document.getElementById('lbl-plotter-pause');
            if (ico) ico.className = 'ph-bold text-[10px] ' + (plotterPaused ? 'ph-play' : 'ph-pause');
            if (lbl) lbl.innerText = plotterPaused ? 'Resume' : 'Pause';
        }

        function clearPlotter() {
            plotterSeries = {};
            plotterLineBuf = '';
            plotterHasData = false;
            document.getElementById('plotter-empty-hint')?.classList.remove('hidden');
            const lg = document.getElementById('plotter-legend');
            if (lg) lg.innerHTML = '<span>Waiting for numeric stream (e.g. <code class="text-ardTeal">temp:24.5,hum:60</code> or <code class="text-ardTeal">512 680</code>)...</span>';
            drawSerialPlotter();
        }

        function feedSerialPlotter(chunk) {
            if (plotterPaused || !chunk) return;
            plotterLineBuf += chunk;
            const lines = plotterLineBuf.split(/\r?\n/);
            plotterLineBuf = lines.pop();
            let updated = false;
            lines.forEach(line => {
                const s = line.trim();
                if (!s || s.startsWith('[*]')) return;
                // Pattern 1: key:value or key=value pairs
                const kvMatches = [...s.matchAll(/([A-Za-z_][A-Za-z0-9_]{0,18})\s*[:=]\s*(-?\d+(?:\.\d+)?)/g)];
                if (kvMatches.length > 0) {
                    kvMatches.forEach(m => {
                        const key = m[1];
                        const val = parseFloat(m[2]);
                        if (!isNaN(val)) {
                            if (!plotterSeries[key]) plotterSeries[key] = [];
                            plotterSeries[key].push(val);
                            if (plotterSeries[key].length > 500) plotterSeries[key].shift();
                            updated = true;
                        }
                    });
                } else {
                    // Pattern 2: CSV / whitespace-separated numbers
                    const tokens = s.split(/[,;\s\t]+/).filter(Boolean);
                    if (tokens.length > 0 && tokens.every(t => /^-?\d+(?:\.\d+)?$/.test(t))) {
                        tokens.slice(0, 6).forEach((t, idx) => {
                            const key = 'CH' + (idx + 1);
                            if (!plotterSeries[key]) plotterSeries[key] = [];
                            plotterSeries[key].push(parseFloat(t));
                            if (plotterSeries[key].length > 500) plotterSeries[key].shift();
                            updated = true;
                        });
                    }
                }
            });
            if (updated) {
                plotterHasData = true;
                document.getElementById('plotter-empty-hint')?.classList.add('hidden');
                const panel = document.getElementById('panel-plotter');
                if (panel && !panel.classList.contains('view-hidden')) drawSerialPlotter();
            }
        }

        function drawSerialPlotter() {
            const canvas = document.getElementById('serial-plotter-canvas');
            const wrap = document.getElementById('plotter-canvas-wrap');
            if (!canvas || !wrap) return;
            const rect = wrap.getBoundingClientRect();
            const dpr = window.devicePixelRatio || 1;
            const W = Math.max(100, Math.floor(rect.width));
            const H = Math.max(60, Math.floor(rect.height));
            canvas.width = W * dpr;
            canvas.height = H * dpr;
            canvas.style.width = W + 'px';
            canvas.style.height = H + 'px';
            const ctx = canvas.getContext('2d');
            ctx.scale(dpr, dpr);

            const cs = getComputedStyle(document.documentElement);
            const bg = cs.getPropertyValue('--bg-canvas').trim() || '#14161b';
            const grid = cs.getPropertyValue('--border-subtle').trim() || '#2a2d37';
            const txt = cs.getPropertyValue('--text-muted').trim() || '#8a92a4';
            ctx.fillStyle = bg;
            ctx.fillRect(0, 0, W, H);

            const keys = Object.keys(plotterSeries);
            if (!keys.length) return;

            const padL = 48, padR = 14, padT = 12, padB = 18;
            const cw = Math.max(20, W - padL - padR);
            const ch = Math.max(20, H - padT - padB);

            let minV = Infinity, maxV = -Infinity;
            keys.forEach(k => {
                const slice = plotterSeries[k].slice(-plotterMaxSamples);
                slice.forEach(v => { if (v < minV) minV = v; if (v > maxV) maxV = v; });
            });
            if (!isFinite(minV) || !isFinite(maxV)) return;
            if (minV === maxV) { minV -= 1; maxV += 1; }
            const padRange = (maxV - minV) * 0.08;
            minV -= padRange; maxV += padRange;

            // Grid lines + Y labels
            ctx.strokeStyle = grid;
            ctx.lineWidth = 1;
            ctx.fillStyle = txt;
            ctx.font = '10px "JetBrains Mono", monospace';
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            const rows = 4;
            for (let i = 0; i <= rows; i++) {
                const y = padT + (ch * i) / rows;
                ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + cw, y); ctx.stroke();
                const val = maxV - ((maxV - minV) * i) / rows;
                ctx.fillText(Math.abs(val) >= 100 ? val.toFixed(0) : val.toFixed(1), padL - 6, y);
            }

            // Plot channels
            const legendParts = [];
            keys.forEach((k, idx) => {
                const color = PLOTTER_COLORS[idx % PLOTTER_COLORS.length];
                const slice = plotterSeries[k].slice(-plotterMaxSamples);
                if (slice.length > 0) {
                    const last = slice[slice.length - 1];
                    legendParts.push(`<span class="inline-flex items-center gap-1"><span class="w-2 h-2 rounded-sm" style="background:${color}"></span>${escHtml(k)}: <strong class="text-ardTextMain">${last}</strong></span>`);
                }
                if (slice.length < 2) return;
                ctx.strokeStyle = color;
                ctx.lineWidth = 1.75;
                ctx.beginPath();
                slice.forEach((v, i) => {
                    const x = padL + (cw * i) / Math.max(1, plotterMaxSamples - 1);
                    const y = padT + ch - ((v - minV) / (maxV - minV)) * ch;
                    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
                });
                ctx.stroke();
            });
            const lg = document.getElementById('plotter-legend');
            if (lg && legendParts.length) lg.innerHTML = legendParts.join('');
        }

        window.addEventListener('resize', () => {
            const p = document.getElementById('panel-plotter');
            if (p && !p.classList.contains('view-hidden')) drawSerialPlotter();
        });


        // --- SERIAL PORT OPERATIONS (USB + wireless LAN serial monitor with RX counter & command history) ---
        let serialMode = 'usb';
        let wserialSource = null;
        let wserialKey = null;
        let wanSource = null;
        let wanCountdownTimer = null;
        let wanConnectedFlag = false;
        let serialRxBytes = 0;
        let serialCmdHistory = [];
        let serialHistoryIdx = -1;

        function updateSerialRxCounter() {
            const el = document.getElementById('serial-rx-counter');
            if (!el) return;
            if (serialRxBytes < 1024) el.innerText = `RX: ${serialRxBytes} B`;
            else el.innerText = `RX: ${(serialRxBytes / 1024).toFixed(1)} KB`;
        }

        function appendSerialText(text, isTx = false) {
            const out = document.getElementById('serial_out');
            const emptyState = document.getElementById('serial-empty-state');
            if (emptyState) emptyState.remove();
            if (!isTx) {
                serialRxBytes += (text || '').length;
                updateSerialRxCounter();
                if (typeof feedSerialPlotter === 'function') feedSerialPlotter(text);
            }
            const span = document.createElement('span');
            if (isTx) span.className = 'text-ardTeal font-semibold';
            else if (text.includes('[*]') || text.includes('[AirLift]')) span.className = 'text-cyan-300';
            span.textContent = text;
            out.appendChild(span);
            if (document.getElementById('serial-autoscroll').checked) out.scrollTop = out.scrollHeight;
        }

        function setSerialConnectedUI(connected, labelText = '') {
            document.getElementById('btn-serial-connect').style.display = connected ? 'none' : 'inline-flex';
            document.getElementById('btn-serial-disconnect').style.display = connected ? 'inline-flex' : 'none';
            const dot = document.getElementById('serial-status-dot');
            const tabDot = document.getElementById('serial-tab-dot');
            const sbDot = document.getElementById('sb-serial-dot');
            const sbLbl = document.getElementById('sb-serial-label');
            const txt = document.getElementById('serial-status-text');
            const pill = document.getElementById('serial-status-pill');
            if (connected) {
                if (dot) dot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 pulse-live';
                if (tabDot) tabDot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 pulse-live ml-0.5';
                if (sbDot) sbDot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 pulse-live';
                if (sbLbl) sbLbl.innerText = labelText || 'Serial Live';
                if (txt) txt.innerText = labelText || 'Connected';
                if (pill) pill.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 border border-emerald-500/30 text-emerald-400';
            } else {
                if (dot) dot.className = 'w-1.5 h-1.5 rounded-full bg-gray-500';
                if (tabDot) tabDot.className = 'w-1.5 h-1.5 rounded-full bg-gray-500 ml-0.5';
                if (sbDot) sbDot.className = 'w-1.5 h-1.5 rounded-full bg-gray-500';
                if (sbLbl) sbLbl.innerText = 'Serial Offline';
                if (txt) txt.innerText = 'Offline';
                if (pill) pill.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[10px] font-mono bg-ardPanel border border-ardBorder text-ardTextMuted';
            }
        }

        function setSerialMode(mode) {
            serialMode = mode;
            const lan = mode === 'lan';
            const wan = mode === 'wan';
            const usbCtrl = document.getElementById('serial-usb-controls');
            const lanCtrl = document.getElementById('serial-lan-controls');
            const wanCtrl = document.getElementById('serial-wan-controls');
            const wanBanner = document.getElementById('wan-status-banner');
            if (usbCtrl) usbCtrl.className = (lan || wan) ? 'hidden items-center gap-1.5' : 'flex items-center gap-1.5';
            if (lanCtrl) lanCtrl.className = lan ? 'flex items-center gap-1.5' : 'hidden items-center gap-1.5';
            if (wanCtrl) wanCtrl.className = wan ? 'flex items-center gap-1.5' : 'hidden items-center gap-1.5';
            if (wanBanner && !wan) wanBanner.classList.add('hidden');
            const btnStyle = (active) => 'px-2 py-0.5 rounded text-[11px] font-medium flex items-center gap-1 transition-colors ' + (active ? 'bg-ardTeal text-white' : 'text-ardTextMuted hover:text-ardTextMain');
            const bUsb = document.getElementById('serial-mode-usb');
            const bLan = document.getElementById('serial-mode-lan');
            const bWan = document.getElementById('serial-mode-wan');
            if (bUsb) bUsb.className = btnStyle(!lan && !wan);
            if (bLan) bLan.className = btnStyle(lan);
            if (bWan) bWan.className = btnStyle(wan);
            setSerialConnectedUI(wan ? !!wanSource : (lan ? !!wserialSource : !!serialEventSource));
            if (lan && liveData) populateWserialDevices(liveData);
            if (wan && liveData) populateWanDevices(liveData);
        }

        function populateWanDevices(data) {
            const sel = document.getElementById('wan_device');
            if (!sel) return;
            const devs = Object.keys((data && data.devices) || {}).sort();
            const sig = devs.join('|');
            if (sel.dataset.sig === sig) return;
            sel.dataset.sig = sig;
            const prev = sel.value;
            sel.innerHTML = devs.length
                ? devs.map(id => `<option value="${escHtml(id)}">${escHtml(id)}</option>`).join('')
                : '<option value="">No registered nodes</option>';
            if (prev && devs.includes(prev)) sel.value = prev;
        }

        function _startWanCountdown(devId) {
            _stopWanCountdown();
            const cdEl = document.getElementById('wan-countdown-text');
            if (!cdEl) return;
            const tick = () => {
                const cfg = (typeof readRuntimeConfigFromUI === 'function') ? readRuntimeConfigFromUI() : {};
                const mult = { seconds: 1, minutes: 60, hours: 3600, days: 86400, months: 2592000 }[cfg.ping_unit] || 1;
                const interval = cfg.ping_mode === 'none' ? 0 : Math.max(5, (parseInt(cfg.ping_value, 10) || 30) * mult);
                if (!interval) {
                    cdEl.textContent = 'Boot/manual check — tap Reset on board to connect now';
                    return;
                }
                const dev = liveData && liveData.devices && liveData.devices[devId];
                const lastSeen = (dev && dev.last_seen) ? Number(dev.last_seen) : (Date.now() / 1000);
                const eta = Math.max(0, Math.round(interval - ((Date.now() / 1000) - lastSeen) % interval));
                const mm = String(Math.floor(eta / 60)).padStart(2, '0');
                const ss = String(eta % 60).padStart(2, '0');
                cdEl.textContent = `est. ~${mm}:${ss} (or tap Reset on board)`;
            };
            tick();
            wanCountdownTimer = setInterval(tick, 1000);
        }

        function _stopWanCountdown() {
            if (wanCountdownTimer) { clearInterval(wanCountdownTimer); wanCountdownTimer = null; }
            const cdEl = document.getElementById('wan-countdown-text');
            if (cdEl) cdEl.textContent = '';
        }

        function _updateWanBanner(st) {
            const banner = document.getElementById('wan-status-banner');
            const msgEl = document.getElementById('wan-status-msg');
            const triggerBtn = document.getElementById('btn-wan-trigger-ota');
            if (!banner || !msgEl) return;
            banner.classList.remove('hidden');
            msgEl.textContent = st.message || st.state || 'Connecting...';
            if (st.state === 'connected') {
                wanConnectedFlag = true;
                _stopWanCountdown();
                banner.className = 'px-2.5 py-1 border-b border-emerald-500/30 bg-emerald-500/15 text-[11px] text-emerald-300 flex items-center justify-between gap-2 flex-shrink-0';
                if (triggerBtn) { triggerBtn.classList.remove('hidden'); triggerBtn.classList.add('inline-flex'); }
                setSerialConnectedUI(true, `WAN ${st.device_id}`);
            } else if (st.state === 'error') {
                wanConnectedFlag = false;
                _stopWanCountdown();
                banner.className = 'px-2.5 py-1 border-b border-rose-500/30 bg-rose-500/15 text-[11px] text-rose-300 flex items-center justify-between gap-2 flex-shrink-0';
                if (triggerBtn) { triggerBtn.classList.add('hidden'); triggerBtn.classList.remove('inline-flex'); }
            } else {
                wanConnectedFlag = false;
                banner.className = 'px-2.5 py-1 border-b border-ardTeal/30 bg-ardTeal/10 text-[11px] text-ardTextMain flex items-center justify-between gap-2 flex-shrink-0';
                if (triggerBtn) { triggerBtn.classList.add('hidden'); triggerBtn.classList.remove('inline-flex'); }
                if (st.state === 'waiting') _startWanCountdown(st.device_id);
            }
        }

        function connectWanSerial() {
            const deviceId = document.getElementById('wan_device')?.value || '';
            const useTls = Boolean(document.getElementById('wan_use_tls')?.checked);
            if (!deviceId) return showToast('Select a registered node for WAN Serial.', 'warning', 2500);
            _updateWanBanner({ state: 'starting', message: 'Opening secure Pinggy tunnel... (~3–5s)', device_id: deviceId });
            fetch('/api/wan_serial/connect', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ device_id: deviceId, tls: useTls })
            })
            .then(r => r.json().then(j => ({ ok: r.ok, j })))
            .then(({ ok, j }) => {
                if (!ok || j.error) {
                    _updateWanBanner({ state: 'error', message: j.error || 'Failed starting WAN Serial.' });
                    return;
                }
                setSerialConnectedUI(true, `WAN ${deviceId}…`);
                if (wanSource) { wanSource.close(); wanSource = null; }
                wanSource = new EventSource(withSessionToken('/api/wan_serial/stream'));
                wanSource.onmessage = function(e) {
                    if (!e.data || e.data.startsWith(':')) return;
                    const data = JSON.parse(e.data);
                    if (data.status) _updateWanBanner(data.status);
                    if (data.text) {
                        let t = data.text;
                        if (document.getElementById('serial-timestamps').checked) {
                            t = `[${new Date().toLocaleTimeString()}] ${t}`;
                        }
                        appendSerialText(t);
                    }
                    if (data.closed) disconnectWanSerial(true);
                };
            })
            .catch(err => _updateWanBanner({ state: 'error', message: 'WAN Serial error: ' + err }));
        }

        function disconnectWanSerial(quiet = false) {
            _stopWanCountdown();
            wanConnectedFlag = false;
            if (wanSource) { wanSource.close(); wanSource = null; }
            const triggerBtn = document.getElementById('btn-wan-trigger-ota');
            if (triggerBtn) { triggerBtn.classList.add('hidden'); triggerBtn.classList.remove('inline-flex'); }
            setSerialConnectedUI(false);
            if (!quiet) {
                fetch('/api/wan_serial/disconnect', { method: 'POST' }).catch(() => {});
                document.getElementById('wan-status-banner')?.classList.add('hidden');
                appendSerialText('\n[*] WAN Serial (Pinggy) session stopped.\n', true);
            }
        }

        function triggerWanOtaNow() {
            fetch('/api/wan_serial/trigger_ota', { method: 'POST' })
                .then(r => r.json())
                .then(res => {
                    if (res.ok) showToast('Sent OTA check trigger over WAN tunnel!', 'success', 2400);
                    else showToast(res.error || 'Could not trigger OTA.', 'error', 2600);
                })
                .catch(e => showToast('Trigger failed: ' + e, 'error', 2600));
        }

        function loadSerialPorts() {
            fetch('/api/ports').then(r => r.json()).then(ports => {
                let sel1 = document.getElementById('serial_port');
                let sel2 = document.getElementById('prov_port');
                const html = ports.length ?
                    ports.map(p => `<option value="${escHtml(p.device)}" title="${escHtml(p.device + ' - ' + p.desc)}">${escHtml(p.device)} - ${escHtml(p.desc)}</option>`).join('') :
                    '<option value="">No Devices Detected</option>';
                if (sel1) sel1.innerHTML = html;
                if (sel2) sel2.innerHTML = html;
            });
        }

        function populateWserialDevices(data) {
            const sel = document.getElementById('wserial_device');
            if (!sel) return;
            const live = Object.entries(data.devices || {}).filter(([_, d]) => d.lan);
            const sig = live.map(([id, d]) => id + '@' + d.ip).join('|');
            if (sel.dataset.sig === sig) return;
            sel.dataset.sig = sig;
            const previous = sel.value;
            sel.innerHTML = live.length
                ? live.map(([id, d]) => `<option value="${escHtml(id)}">${escHtml(id)} (${escHtml(d.ip)})</option>`).join('')
                : '<option value="">No live LAN nodes</option>';
            if (previous && live.some(([id]) => id === previous)) sel.value = previous;
        }

        function openWirelessSerialFor(devId) {
            switchMainView('view-editor');
            switchPanelTab('panel-serial');
            setSerialMode('lan');
            const sel = document.getElementById('wserial_device');
            if (liveData) { sel.dataset.sig = ''; populateWserialDevices(liveData); }
            sel.value = devId;
            if (sel.value !== devId) { alert(`Node '${devId}' is not live on the LAN right now.`); return; }
            if (!wserialSource) connectSerial();
        }

        function connectSerial() {
            if (serialMode === 'wan') return connectWanSerial();
            if (serialMode === 'lan') return connectWirelessSerial();
            return connectUsbSerial();
        }

        function connectUsbSerial() {
            const port = document.getElementById('serial_port').value;
            const baud = document.getElementById('serial_baud').value;
            if (!port) return alert("Select a COM port first.");

            fetch('/api/serial/connect', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({port: port, baud: baud})
            })
            .then(r => r.json()).then(res => {
                if (res.error) {
                    alert("Serial connection error: " + res.error);
                    return;
                }
                setSerialConnectedUI(true, `${port} @ ${baud}`);
                appendSerialText(`[*] Connected to ${port} @ ${baud} baud\n`, true);

                serialEventSource = new EventSource(withSessionToken('/api/serial/stream'));
                serialEventSource.onmessage = function(e) {
                    const data = JSON.parse(e.data);
                    let text = data.text;
                    if (document.getElementById('serial-timestamps').checked) {
                        text = `[${new Date().toLocaleTimeString()}] ${text}`;
                    }
                    appendSerialText(text);
                };
            });
        }

        function disconnectSerial(quiet = false) {
            if (serialMode === 'wan' && wanSource) return disconnectWanSerial(quiet);
            if (serialMode === 'lan' && wserialSource) return disconnectWirelessSerial(quiet);
            if (serialMode === 'usb' && serialEventSource) return disconnectUsbSerial(quiet);
            if (wanSource) return disconnectWanSerial(quiet);
            if (wserialSource) return disconnectWirelessSerial(quiet);
            return disconnectUsbSerial(quiet);
        }

        function disconnectUsbSerial(quiet = false) {
            fetch('/api/serial/disconnect', {method: 'POST'}).then(() => {
                if (serialEventSource) {
                    serialEventSource.close();
                    serialEventSource = null;
                }
                setSerialConnectedUI(false);
                if (!quiet) appendSerialText('\n[*] Serial Connection Terminated.\n', true);
            });
        }

        function connectWirelessSerial() {
            const deviceId = document.getElementById('wserial_device').value;
            const ip = document.getElementById('wserial_ip').value.trim();
            if (!deviceId && !ip) return alert('Pick a node that is live on the LAN, or type its IP address (for example 192.168.4.1 when you are on the ESP32 hotspot).');
            fetch('/api/wserial/connect', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({device_id: deviceId, ip: ip})
            }).then(r => r.json().then(j => ({ok: r.ok, j: j}))).then(({ok, j}) => {
                if (!ok || j.error) { alert(j.error || 'Could not open the wireless serial connection.'); return; }
                wserialKey = j.key;
                setSerialConnectedUI(true, `LAN ${j.key} (${j.ip})`);
                appendSerialText(`[*] Wireless serial connected to ${j.key} (${j.ip}:${j.port})\n`, true);
                wserialSource = new EventSource(withSessionToken('/api/wserial/stream?key=' + encodeURIComponent(j.key)));
                wserialSource.onmessage = function(e) {
                    const data = JSON.parse(e.data);
                    if (data.closed) { disconnectWirelessSerial(true); appendSerialText('\n[*] Wireless serial ended.\n', true); return; }
                    let text = data.text;
                    if (document.getElementById('serial-timestamps').checked) {
                        text = `[${new Date().toLocaleTimeString()}] ${text}`;
                    }
                    appendSerialText(text);
                };
            }).catch(err => alert('Wireless serial error: ' + err));
        }

        function disconnectWirelessSerial(quiet = false) {
            const key = wserialKey;
            if (wserialSource) { wserialSource.close(); wserialSource = null; }
            wserialKey = null;
            setSerialConnectedUI(false);
            if (key) {
                fetch('/api/wserial/disconnect', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({key: key})
                }).catch(() => {});
            }
            if (!quiet) appendSerialText('\n[*] Wireless serial disconnected.\n', true);
        }

        function handleSerialInputKey(e) {
            const input = document.getElementById('serial-input');
            if (e.key === 'Enter') {
                e.preventDefault();
                sendSerialCommand();
            } else if (e.key === 'ArrowUp') {
                if (serialCmdHistory.length > 0 && serialHistoryIdx < serialCmdHistory.length - 1) {
                    e.preventDefault();
                    serialHistoryIdx++;
                    input.value = serialCmdHistory[serialCmdHistory.length - 1 - serialHistoryIdx];
                }
            } else if (e.key === 'ArrowDown') {
                if (serialHistoryIdx > 0) {
                    e.preventDefault();
                    serialHistoryIdx--;
                    input.value = serialCmdHistory[serialCmdHistory.length - 1 - serialHistoryIdx];
                } else if (serialHistoryIdx === 0) {
                    e.preventDefault();
                    serialHistoryIdx = -1;
                    input.value = '';
                }
            }
        }

        function sendSerialCommand() {
            const input = document.getElementById('serial-input');
            const lineEnding = document.getElementById('serial-line-ending').value;
            const text = input.value;
            if (!text) return;
            const lan = serialMode === 'lan';
            const wan = serialMode === 'wan';
            if (lan && !wserialKey) return alert('Connect to a LAN node first.');
            if (wan && !wanConnectedFlag) return alert('Wait for the remote node to connect via Pinggy first.');

            if (!serialCmdHistory.length || serialCmdHistory[serialCmdHistory.length - 1] !== text) {
                serialCmdHistory.push(text);
                if (serialCmdHistory.length > 50) serialCmdHistory.shift();
            }
            serialHistoryIdx = -1;

            const endpoint = wan ? '/api/wan_serial/send' : (lan ? '/api/wserial/send' : '/api/serial/send');
            const bodyObj = wan ? {text: text, line_ending: lineEnding} : (lan ? {key: wserialKey, text: text, line_ending: lineEnding} : {text: text, line_ending: lineEnding});
            fetch(endpoint, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(bodyObj)
            }).then(r => r.json()).then(res => {
                if (res.error) logToOutput(`[Serial] Send Error: ${res.error}`);
                else {
                    input.value = '';
                    appendSerialText(`TX > ${text}\n`, true);
                }
            });
        }

