// Per-launch localhost session token gatekeeper (auto-attached to all same-origin requests)
        const AIRLIFT_SESSION_TOKEN = (document.querySelector('meta[name="airlift-token"]') || {}).content || '';
        function withSessionToken(url) {
            if (!AIRLIFT_SESSION_TOKEN) return url;
            try {
                const sep = String(url).includes('?') ? '&' : '?';
                return `${url}${sep}token=${encodeURIComponent(AIRLIFT_SESSION_TOKEN)}`;
            } catch (e) {
                return url;
            }
        }
        (function() {
            const _nativeFetch = window.fetch.bind(window);
            window.fetch = function(input, init) {
                try {
                    const urlStr = typeof input === 'string' ? input : (input && input.url) || '';
                    const isSameOrigin = urlStr.startsWith('/') || urlStr.startsWith(window.location.origin);
                    if (isSameOrigin && AIRLIFT_SESSION_TOKEN) {
                        const opts = Object.assign({}, init || {});
                        const headers = new Headers(opts.headers || (typeof input !== 'string' && input.headers) || {});
                        if (!headers.has('X-AirLift-Token')) {
                            headers.set('X-AirLift-Token', AIRLIFT_SESSION_TOKEN);
                        }
                        opts.headers = headers;
                        return _nativeFetch(input, opts);
                    }
                } catch (e) {}
                return _nativeFetch(input, init);
            };
        })();

// --- NATIVE OS TITLE BAR THEME SYNC (Windows 10/11 DWM dark/light) ---
        function syncNativeTitleBarTheme(isDark) {
            const send = () => {
                const api = window.pywebview && window.pywebview.api;
                if (api && typeof api.set_native_theme === 'function') {
                    Promise.resolve(api.set_native_theme(!!isDark)).catch(() => {});
                }
            };
            if (window.pywebview && window.pywebview.api) {
                send();
            } else {
                window.addEventListener('pywebviewready', send, { once: true });
            }
        }

        // Disable accidental pinch-zoom, browser reload/nav shortcuts & chrome context menu
        (function() {
            window.addEventListener('wheel', function(e) {
                if (e.ctrlKey || e.metaKey) {
                    e.preventDefault();
                }
            }, { passive: false });
            ['gesturestart', 'gesturechange', 'gestureend'].forEach(function(evt) {
                document.addEventListener(evt, function(e) {
                    e.preventDefault();
                }, { passive: false });
            });
            window.addEventListener('keydown', function(e) {
                const mod = e.ctrlKey || e.metaKey;
                const k = e.key;
                const kl = (k || '').toLowerCase();

                // Block browser zoom defaults
                if (mod && !e.altKey) {
                    if (k === '+' || k === '=' || k === '-' || k === '_' || k === '0' ||
                        e.code === 'NumpadAdd' || e.code === 'NumpadSubtract' || e.code === 'Numpad0') {
                        e.preventDefault();
                        return;
                    }
                }
                // Block browser reload & history navigation (preserve Ctrl+R / Cmd+R for Verify!)
                if (k === 'F5' || (mod && e.shiftKey && kl === 'r') ||
                    (e.altKey && (k === 'ArrowLeft' || k === 'ArrowRight')) ||
                    k === 'BrowserBack' || k === 'BrowserForward') {
                    e.preventDefault();
                    return;
                }
                // Block browser DevTools shortcut in desktop shell
                if (k === 'F12' || (mod && e.shiftKey && kl === 'i')) {
                    e.preventDefault();
                }
            }, true);

            // Disable browser right-click menu on UI chrome; allow inside editor, inputs, console & serial
            document.addEventListener('contextmenu', function(e) {
                const t = e.target;
                if (t && t.closest && t.closest('.CodeMirror, input, textarea, [contenteditable="true"], #panel-out, #panel-serial')) {
                    return;
                }
                e.preventDefault();
            });
        })();

// Shared application state
        let activeBinFile = null; 
        let serialEventSource = null;
        let currentFleet = "DefaultFleet";
        let currentTargetType = "fleet"; 
        let currentDeviceId = "node_1";
        let currentTopic = "DefaultFleet/fleet/update";
        let cmEditor;
        let cmPreviewEditor;
        let previewEdited = false;
        let useEditedPreview = false;
        let hasUnsavedChanges = false;
        let _lastSyncedDirtyState = null;
        let _suppressDirtyTracking = false;
        let _skipBeforeUnloadAutosave = false;

        function setUnsavedChanges(dirty) {
            const next = Boolean(dirty);
            if (hasUnsavedChanges === next && _lastSyncedDirtyState === next) return;
            hasUnsavedChanges = next;
            _lastSyncedDirtyState = next;
            const api = window.pywebview && window.pywebview.api;
            if (api && typeof api.set_dirty_state === 'function') {
                Promise.resolve(api.set_dirty_state(next)).catch(() => {});
            }
        }
        window.addEventListener('pywebviewready', () => {
            const api = window.pywebview && window.pywebview.api;
            if (api && typeof api.set_dirty_state === 'function') {
                _lastSyncedDirtyState = hasUnsavedChanges;
                Promise.resolve(api.set_dirty_state(hasUnsavedChanges)).catch(() => {});
            }
        });
        let previewSuppressDirty = false;
        let previewLastGenerated = "";
        let editorWordWrap = false;
        let previewWordWrap = false;
        let activeEditorPane = "raw"; // "raw" | "wrap"
        let outputFilter = "all";
        let outputErrorCount = 0;
        let fleetFilterStatus = "all";
        let fleetSearchQuery = "";

        // --- NON-BLOCKING TOAST NOTIFICATIONS (popover="manual" + aria-live) ---
        function showToast(message, type = 'info', durationMs = 4200) {
            const region = document.getElementById('toast-region');
            const announcer = document.getElementById('toast-live-announcer');
            if (!region) return;
            if (announcer) announcer.textContent = message;

            const palette = {
                success: { border: 'border-emerald-500/45', icon: 'ph-check-circle text-emerald-400' },
                error:   { border: 'border-rose-500/50',    icon: 'ph-warning-circle text-rose-400' },
                warning: { border: 'border-amber-500/45',   icon: 'ph-warning text-amber-400' },
                info:    { border: 'border-ardTeal/45',     icon: 'ph-info text-ardTeal' }
            };
            const style = palette[type] || palette.info;

            const toast = document.createElement('div');
            toast.className = `wifey-toast toast-entering ${style.border}`;
            toast.setAttribute('popover', 'manual');
            toast.setAttribute('role', 'status');
            toast.innerHTML = `
                <i class="ph-bold ${style.icon} text-base mt-0.5 flex-shrink-0"></i>
                <div class="flex-1 min-w-0 break-words">${escHtml(message)}</div>
                <button type="button" class="text-ardTextMuted hover:text-white p-0.5 rounded transition-colors flex-shrink-0" aria-label="Dismiss notification">
                    <i class="ph-bold ph-x text-xs"></i>
                </button>
            `;
            let timer = null;
            const dismiss = () => {
                if (timer) clearTimeout(timer);
                toast.classList.add('toast-leaving');
                setTimeout(() => {
                    try { if (toast.hidePopover) toast.hidePopover(); } catch (e) {}
                    toast.remove();
                }, 180);
            };
            toast.querySelector('button').addEventListener('click', dismiss);
            region.appendChild(toast);
            try { if (toast.showPopover) toast.showPopover(); } catch (e) {}
            requestAnimationFrame(() => toast.classList.remove('toast-entering'));

            // Pause auto-dismiss while hovered or focused
            const startTimer = () => {
                if (type === 'error') return; // errors stay until dismissed
                if (timer) clearTimeout(timer);
                timer = setTimeout(dismiss, durationMs);
            };
            toast.addEventListener('mouseenter', () => { if (timer) clearTimeout(timer); });
            toast.addEventListener('mouseleave', startTimer);
            toast.addEventListener('focusin', () => { if (timer) clearTimeout(timer); });
            toast.addEventListener('focusout', startTimer);
            startTimer();
        }

        // --- NATIVE <dialog> CONFIRMATION HELPER ---
        function uiConfirm({ title = 'Confirm Action', message = '', confirmText = 'Confirm', danger = false } = {}) {
            const dlg = document.getElementById('confirm-dialog');
            if (!dlg || typeof dlg.showModal !== 'function') {
                return Promise.resolve(confirm(message || title));
            }
            document.getElementById('confirm-dialog-title').textContent = title;
            document.getElementById('confirm-dialog-message').textContent = message;
            const okBtn = document.getElementById('confirm-dialog-ok');
            okBtn.textContent = confirmText;
            okBtn.className = danger
                ? 'px-3.5 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-semibold text-white transition-colors'
                : 'px-3.5 py-1.5 rounded-lg bg-ardTeal hover:bg-[#009b9d] text-xs font-semibold text-white transition-colors';
            const iconBox = document.getElementById('confirm-dialog-icon');
            if (iconBox) {
                iconBox.className = danger
                    ? 'w-9 h-9 rounded-lg bg-rose-500/15 border border-rose-500/35 flex items-center justify-center text-rose-400 flex-shrink-0'
                    : 'w-9 h-9 rounded-lg bg-ardTeal/15 border border-ardTeal/30 flex items-center justify-center text-ardTeal flex-shrink-0';
            }
            return new Promise((resolve) => {
                const onClose = () => {
                    const val = dlg.returnValue;
                    dlg.returnValue = '';
                    dlg.removeEventListener('close', onClose);
                    resolve(val === 'confirm');
                };
                dlg.addEventListener('close', onClose);
                dlg.showModal();
            });
        }


        function togglePassword(inputId, btnEl) {
            const el = document.getElementById(inputId);
            if (!el) return;
            const isHidden = (el.type === 'password');
            el.type = isHidden ? 'text' : 'password';
            const btn = btnEl || document.getElementById('btn-toggle-wifi-pass');
            if (btn) {
                const icon = btn.querySelector('i');
                if (icon) {
                    icon.className = isHidden
                        ? 'ph-bold ph-eye-slash text-xs text-ardTeal pointer-events-none'
                        : 'ph-bold ph-eye text-xs pointer-events-none';
                }
            }
        }

        function copyNgrokUrl() {
            const url = document.getElementById('ngrok-pill')?.dataset.url || NGROK_API_URL;
            navigator.clipboard.writeText(url);
            logToOutput(`[System] Copied Server URL to clipboard: ${url}`);
            showToast('Server URL copied to clipboard.', 'success', 2200);
        }


        // --- Bottom Panel Resizer & Expand/Collapse Logic ---
        const resizer = document.getElementById('panel-resizer');
        const bottomPanel = document.getElementById('bottom-panel');
        let isResizing = false;
        let savedPanelHeight = 255;
        let isPanelCollapsed = false;
        
        resizer.addEventListener('mousedown', function(e) {
            e.preventDefault();
            isResizing = true;
            isPanelCollapsed = false;
            document.body.style.cursor = 'ns-resize'; 
        });

        function toggleBottomPanelCollapse() {
            const icon = document.getElementById('icon-panel-collapse');
            if (!isPanelCollapsed) {
                savedPanelHeight = bottomPanel.offsetHeight || 240;
                bottomPanel.style.minHeight = '32px';
                bottomPanel.style.height = '32px';
                isPanelCollapsed = true;
                if (icon) icon.className = 'ph-bold ph-caret-up text-xs';
                document.getElementById('tb-btn-panel')?.setAttribute('aria-pressed', 'false');
            } else {
                bottomPanel.style.minHeight = '110px';
                bottomPanel.style.height = Math.max(180, savedPanelHeight) + 'px';
                isPanelCollapsed = false;
                if (icon) icon.className = 'ph-bold ph-caret-down text-xs';
                document.getElementById('tb-btn-panel')?.setAttribute('aria-pressed', 'true');
            }
        }

        function toggleBottomPanelSize() {
            const maxH = Math.floor(window.innerHeight * 0.62);
            bottomPanel.style.minHeight = '110px';
            isPanelCollapsed = false;
            const icon = document.getElementById('icon-panel-collapse');
            if (icon) icon.className = 'ph-bold ph-caret-down text-xs';
            if (bottomPanel.offsetHeight < maxH - 40) {
                savedPanelHeight = bottomPanel.offsetHeight || 255;
                bottomPanel.style.height = maxH + 'px';
            } else {
                bottomPanel.style.height = (savedPanelHeight || 255) + 'px';
            }
        }
        
        window.addEventListener('mousemove', function(e) {
            if (!isResizing) return;
            const newHeight = window.innerHeight - e.clientY;
            if (newHeight >= 120 && newHeight <= (window.innerHeight * 0.75)) {
                bottomPanel.style.height = newHeight + 'px';
            }
        });
        
        window.addEventListener('mouseup', function() {
            if (isResizing) {
                isResizing = false;
                document.body.style.cursor = ''; 
                try { localStorage.setItem('wifey_bottom_height', String(bottomPanel.offsetHeight || 240)); } catch (e) {}
                if (typeof drawSerialPlotter === 'function') {
                    const p = document.getElementById('panel-plotter');
                    if (p && !p.classList.contains('view-hidden')) drawSerialPlotter();
                }
            }
        });

        window.addEventListener('blur', function() {
            if (isResizing) {
                isResizing = false;
                document.body.style.cursor = '';
            }
        });

        // --- NAVIGATION & TABS ---
        function switchMainView(viewId) {
            ['view-editor', 'view-usb', 'view-libraries', 'view-fleets', 'view-collab', 'view-settings'].forEach(id => {
                const el = document.getElementById(id);
                if (el) el.classList.add('view-hidden');
            });
            const target = document.getElementById(viewId);
            if (target) target.classList.remove('view-hidden');

            document.querySelectorAll('.nav-btn').forEach(btn => {
                btn.classList.remove('is-active');
            });
            const activeNav = document.getElementById('nav-' + viewId.replace('view-', ''));
            if (activeNav) {
                activeNav.classList.add('is-active');
            }

            if (viewId === 'view-usb') loadSerialPorts();
            if (viewId === 'view-libraries') fetchLibraries();
            if (viewId === 'view-fleets') loadFleetDashboard();
            if (viewId === 'view-collab') loadCollabState();
            if (viewId === 'view-settings') loadSettings();
            if (viewId === 'view-editor') {
                setTimeout(() => {
                    if (cmEditor) cmEditor.refresh();
                    if (cmPreviewEditor) cmPreviewEditor.refresh();
                }, 20);
            }
        }

        function switchEditorTab(tabId) {
            saveCurrentTabBuffer();
            document.querySelectorAll('.editor-content').forEach(el => el.classList.add('view-hidden'));
            document.getElementById(tabId).classList.remove('view-hidden');
            const wrapBtn = document.getElementById('btn-tab-wrap');
            if (tabId === 'tab-wrap') {
                activeEditorPane = 'wrap';
                if (wrapBtn) {
                    wrapBtn.classList.remove('text-ardTextMuted', 'border-transparent');
                    wrapBtn.classList.add('text-white', 'border-ardTeal', 'bg-ardPanel/60');
                }
                renderSketchFileTabs();
                fetchPreview(false);
                setTimeout(() => {
                    if (cmPreviewEditor) { cmPreviewEditor.refresh(); updateStatusBarForEditor(cmPreviewEditor); }
                }, 25);
            } else {
                activeEditorPane = 'raw';
                if (wrapBtn) {
                    wrapBtn.classList.remove('text-white', 'border-ardTeal', 'bg-ardPanel/60');
                    wrapBtn.classList.add('text-ardTextMuted', 'border-transparent');
                }
                renderSketchFileTabs();
                setTimeout(() => {
                    if (cmEditor) { cmEditor.refresh(); updateStatusBarForEditor(cmEditor); }
                }, 25);
            }
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }

        function switchPanelTab(tabId) {
            document.querySelectorAll('.panel-content').forEach(el => el.classList.add('view-hidden'));
            document.querySelectorAll('.panel-tab').forEach(el => {
                el.classList.remove('text-ardTextMain', 'text-white', 'border-ardTeal');
                el.classList.add('text-ardTextMuted', 'border-transparent');
            });
            const panel = document.getElementById(tabId);
            if (panel) panel.classList.remove('view-hidden');
            const activeBtn = document.getElementById('btn-' + tabId);
            if (activeBtn) {
                activeBtn.classList.remove('text-ardTextMuted', 'border-transparent');
                activeBtn.classList.add('text-ardTextMain', 'border-ardTeal');
            }
            const fltGroup = document.getElementById('output-filter-group');
            if (fltGroup) fltGroup.style.display = (tabId === 'panel-out') ? '' : 'none';
            if (tabId === 'panel-plotter' && typeof drawSerialPlotter === 'function') {
                setTimeout(() => drawSerialPlotter(), 25);
            }
            document.getElementById('tb-btn-serial')?.setAttribute('aria-pressed', tabId === 'panel-serial' && !isPanelCollapsed ? 'true' : 'false');
            document.getElementById('tb-btn-plotter')?.setAttribute('aria-pressed', tabId === 'panel-plotter' && !isPanelCollapsed ? 'true' : 'false');
        }

        function toggleDropdown(dropdownId, event) {
            if (event) event.stopPropagation();
            const el = document.getElementById(dropdownId);
            const isOpen = el.classList.contains("show");
            closeAllMenus();
            if (!isOpen) {
                el.classList.add("show");
            }
        }

        function closeAllMenus() {
            var dropdowns = document.getElementsByClassName("dropdown-content");
            for (var i = 0; i < dropdowns.length; i++) dropdowns[i].classList.remove('show');
        }

        window.addEventListener('mousedown', function(event) {
            if (!event.target.closest('#fleet-selector-btn') && !event.target.closest('#btn-wifi-popover') && !event.target.closest('.dropdown-content') && !event.target.closest('button')) {
                closeAllMenus();
            }
        });

        // --- REAL-TIME STREAMING, FILTERING & OUTPUT LOGGING ---
        let outputLineCount = 1;

        function classifyLogLine(msg) {
            if (msg.includes("Error") || msg.includes("❌") || msg.includes("[ERROR]") || msg.includes("FAILED") || msg.includes("error:")) return 'error';
            if (msg.includes("[Deploy]") || msg.includes("[Batch") || msg.includes("[OTA")) return 'deploy';
            if (msg.includes("[Build]") || msg.includes("[SUCCESS]") || msg.includes("[Hardware]") || msg.includes("[Upload]")) return 'build';
            if (msg.includes("[CLI]") || msg.includes("Sketch uses") || msg.includes("Global variables")) return 'cli';
            return 'system';
        }

        function setOutputFilter(filter) {
            outputFilter = filter;
            ['all', 'error', 'build', 'deploy', 'cli'].forEach(k => {
                const btn = document.getElementById('log-flt-' + k);
                if (btn) btn.classList.toggle('active', k === filter);
            });
            const panel = document.getElementById('panel-out');
            if (!panel) return;
            Array.from(panel.children).forEach(el => {
                const cat = el.dataset.cat || 'system';
                el.style.display = (filter === 'all' || cat === filter) ? '' : 'none';
            });
        }

        function updateOutputErrorBadge() {
            const badge = document.getElementById('out-err-badge');
            if (!badge) return;
            badge.innerText = outputErrorCount;
            badge.classList.toggle('hidden', outputErrorCount === 0);
        }

        function logToOutput(msg, forceSwitch) {
            const outputPanel = document.getElementById('panel-out');
            if (!outputPanel) return;
            const logEntry = document.createElement('div');
            const now = new Date().toLocaleTimeString();
            const cat = classifyLogLine(msg);
            logEntry.dataset.cat = cat;
            
            let color = "text-[#cccccc]";
            if (cat === 'error') { color = "text-rose-400 font-medium"; outputErrorCount++; updateOutputErrorBadge(); }
            else if (msg.includes("[Build]") || msg.includes("[SUCCESS]") || msg.includes("SUCCESS")) color = "text-ardTeal font-medium";
            else if (cat === 'deploy') color = "text-cyan-400 font-medium";
            else if (msg.includes("[Hardware]") || msg.includes("[Upload]")) color = "text-amber-400 font-medium";
            else if (cat === 'cli') color = "text-[#9cdcfe]";
            else if (msg.includes("[System]") || msg.includes("[Library]")) color = "text-emerald-400";
            else if (msg.includes("[File]")) color = "text-yellow-400";
            
            logEntry.className = color + " font-mono text-xs whitespace-pre-wrap leading-5";
            if (outputFilter !== 'all' && cat !== outputFilter) {
                logEntry.style.display = 'none';
            }
            
            const displayText = (msg.startsWith("[CLI]") || msg.startsWith("  ") || msg.startsWith("\t"))
                ? msg
                : `[${now}] ${msg}`;

            // Make Arduino/GCC file:line:col error references clickable (jumps straight to line!)
            const locMatch = displayText.match(/([A-Za-z0-9_.-]+\.(?:ino|cpp|c|h|hpp)):(\d+)(?::(\d+))?/);
            if (locMatch && typeof jumpToFileLine === 'function') {
                const fullIdx = displayText.indexOf(locMatch[0]);
                const before = displayText.slice(0, fullIdx);
                const after = displayText.slice(fullIdx + locMatch[0].length);
                const targetFile = locMatch[1].toLowerCase().includes('airliftsketch') || locMatch[1].toLowerCase().includes('wifeysketch') ? getPrimarySketchFilename() : locMatch[1];
                const ln = Math.max(0, parseInt(locMatch[2], 10) - 1);
                const col = locMatch[3] ? Math.max(0, parseInt(locMatch[3], 10) - 1) : 0;
                logEntry.appendChild(document.createTextNode(before));
                const link = document.createElement('button');
                link.type = 'button';
                link.className = 'log-err-link font-mono text-inherit bg-transparent border-0 p-0';
                link.title = `Jump to ${targetFile} line ${ln + 1}`;
                link.textContent = locMatch[0];
                link.onclick = () => jumpToFileLine(targetFile, ln, col, 0);
                logEntry.appendChild(link);
                logEntry.appendChild(document.createTextNode(after));
            } else {
                logEntry.textContent = displayText;
            }
            
            outputPanel.appendChild(logEntry);
            outputPanel.scrollTop = outputPanel.scrollHeight;
            outputLineCount++;
            const badge = document.getElementById('out-line-badge');
            if (badge) badge.innerText = outputLineCount;

            // Only auto-switch away from Serial Monitor for active foreground tasks or errors
            const isForegroundTask = forceSwitch || cat === 'error' || cat === 'cli' || cat === 'build' || cat === 'deploy';
            if (isForegroundTask) switchPanelTab('panel-out');
        }

        function clearCurrentPanel() {
            const isSerialActive = !document.getElementById('panel-serial').classList.contains('view-hidden');
            if (isSerialActive) {
                const sOut = document.getElementById('serial_out');
                const isConn = !!(serialEventSource || wserialSource);
                sOut.innerHTML = isConn ? '' : '<div id="serial-empty-state" class="h-full flex flex-col items-center justify-center text-ardTextMuted select-none py-6"><i class="ph-bold ph-waveform text-2xl text-ardBorder mb-1"></i><span class="text-xs">Serial Monitor Disconnected — Select a COM port or LAN node and click Connect.</span></div>';
                serialRxBytes = 0;
                updateSerialRxCounter();
            } else {
                document.getElementById('panel-out').innerHTML = '<div data-cat="system" class="text-ardTextMuted">[System] Output console cleared.</div>';
                outputLineCount = 1;
                outputErrorCount = 0;
                updateOutputErrorBadge();
                const badge = document.getElementById('out-line-badge');
                if (badge) badge.innerText = '1';
            }
        }

        function copyActivePanelLogs() {
            const isSerialActive = !document.getElementById('panel-serial').classList.contains('view-hidden');
            const targetEl = document.getElementById(isSerialActive ? 'serial_out' : 'panel-out');
            if (!targetEl) return;
            navigator.clipboard.writeText(targetEl.innerText || '');
            logToOutput(`[System] Copied ${isSerialActive ? 'Serial Monitor' : 'Output Console'} logs to clipboard.`);
        }

        // Generic stream reader: reads chunks from a streaming response and feeds lines to logToOutput
        async function runStreamingTask(url, payload, onStart, onComplete) {
            if (onStart) onStart();
            document.getElementById('output-spinner').classList.remove('hidden');
            document.getElementById('output-spinner').classList.add('flex');
            
            let success = true;
            try {
                const response = await fetch(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });

                if (!response.body) {
                    const fullText = await response.text();
                    fullText.split('\n').forEach(line => {
                        if (line.trim()) logToOutput(line.trim());
                    });
                    if (fullText.includes("[ERROR]") || fullText.includes("❌")) success = false;
                } else {
                    const reader = response.body.getReader();
                    const decoder = new TextDecoder();
                    let buffer = '';

                    while (true) {
                        const { value, done } = await reader.read();
                        if (done) {
                            if (buffer.trim()) {
                                logToOutput(buffer.trim());
                                if (buffer.includes("[ERROR]") || buffer.includes("❌")) success = false;
                            }
                            break;
                        }
                        buffer += decoder.decode(value, { stream: true });
                        const lines = buffer.split('\n');
                        buffer = lines.pop(); // keep trailing incomplete line
                        for (const line of lines) {
                            const trimmed = line.trim();
                            if (trimmed) {
                                logToOutput(trimmed);
                                if (trimmed.includes("[ERROR]") || trimmed.includes("❌") || trimmed.includes("FAILED")) {
                                    success = false;
                                }
                            }
                        }
                    }
                }
            } catch (err) {
                success = false;
                logToOutput(`[System] [ERROR] Streaming failed: ${err}`);
            } finally {
                document.getElementById('output-spinner').classList.remove('flex');
                document.getElementById('output-spinner').classList.add('hidden');
                if (onComplete) onComplete(success);
            }
            return success;
        }

