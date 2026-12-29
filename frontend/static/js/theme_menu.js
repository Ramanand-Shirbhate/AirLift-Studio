        // --- COMMAND PALETTE (Ctrl+K / Ctrl+Shift+P) ---
        let cmdSelectedIdx = 0;
        let cmdFiltered = [];
        function getCommandRegistry() {
            return [
                { id: 'verify',   icon: 'ph-check-circle',     label: 'Verify / Compile Sketch',              hint: 'Ctrl+R',       run: () => triggerCompileOnly() },
                { id: 'deploy',   icon: 'ph-arrow-right',      label: 'Deploy OTA Update',                    hint: 'Ctrl+U',       run: () => deployFirmware() },
                { id: 'format',   icon: 'ph-magic-wand',       label: 'Auto Format Code',                     hint: 'Ctrl+T',       run: () => autoFormatActiveCode() },
                { id: 'preview',  icon: 'ph-file-code',        label: 'Open Editable OTA_Wrapped.ino',        hint: 'Tab',          run: () => { switchMainView('view-editor'); switchEditorTab('tab-wrap'); } },
                { id: 'sketch',   icon: 'ph-file-code',        label: 'Open Primary Sketch Editor',           hint: 'View',         run: () => { switchMainView('view-editor'); selectSketchFileTab(getPrimarySketchFilename()); } },
                { id: 'newfile',  icon: 'ph-file-plus',        label: 'New Header / Source File (.h / .cpp)', hint: 'File',         run: () => { switchMainView('view-editor'); promptNewSketchFile(); } },
                { id: 'find',     icon: 'ph-magnifying-glass', label: 'Find in Active File',                  hint: 'Ctrl+F',       run: () => openEditorFind() },
                { id: 'projfind', icon: 'ph-file-search',      label: 'Search & Replace Across Sketch',       hint: 'Ctrl+Shift+F', run: () => openSidebarPanel('search') },
                { id: 'explorer', icon: 'ph-folder-simple',    label: 'Toggle Sketchbook & Examples Drawer',  hint: 'Sidebar',      run: () => toggleSidebarPanel('explorer') },
                { id: 'wrap',     icon: 'ph-text-align-left',  label: 'Toggle Word Wrap in Editor',           hint: 'Alt+Z',        run: () => toggleActiveWordWrap() },
                { id: 'serial',   icon: 'ph-waveform',         label: 'Open Serial Monitor',                  hint: 'Ctrl+Shift+M', run: () => openSerialMonitorPanel() },
                { id: 'plotter',  icon: 'ph-chart-line-up',    label: 'Open Serial Plotter',                  hint: 'Ctrl+Shift+L', run: () => openSerialPlotterPanel() },
                { id: 'console',  icon: 'ph-terminal-window',  label: 'Open Output Console',                  hint: 'Panel',        run: () => { if (isPanelCollapsed) toggleBottomPanelCollapse(); switchPanelTab('panel-out'); } },
                { id: 'panel',    icon: 'ph-layout',           label: 'Toggle Bottom Panel Collapse',         hint: 'Ctrl+J',       run: () => toggleBottomPanelCollapse() },
                { id: 'libdraw',  icon: 'ph-books',            label: 'Go to Library Manager',                hint: 'Ctrl+B',       run: () => switchMainView('view-libraries') },
                { id: 'usb',      icon: 'ph-usb',              label: 'Go to Direct USB Provisioning',        hint: 'View',         run: () => switchMainView('view-usb') },
                { id: 'fleets',   icon: 'ph-hard-drives',      label: 'Go to Fleet & Device Registry',        hint: 'View',         run: () => switchMainView('view-fleets') },
                { id: 'collab',   icon: 'ph-users-three',      label: 'Go to Team Collaboration',             hint: 'View',         run: () => switchMainView('view-collab') },
                { id: 'settings', icon: 'ph-gear',             label: 'Preferences & Cloud Config',           hint: 'Ctrl+,',       run: () => switchMainView('view-settings') },
                { id: 'thmdark',  icon: 'ph-moon',             label: 'Theme: Dark (Default)',                hint: 'Theme',        run: () => setTheme('dark') },
                { id: 'thmlight', icon: 'ph-sun',              label: 'Theme: Light',                         hint: 'Theme',        run: () => setTheme('light') },
                { id: 'thmhc',    icon: 'ph-circle-half',         label: 'Theme: High Contrast',                 hint: 'Theme',        run: () => setTheme('high-contrast') },
                { id: 'thmsys',   icon: 'ph-desktop',          label: 'Theme: Follow System',                 hint: 'Theme',        run: () => setTheme('system') },
                { id: 'copy_md',  icon: 'ph-markdown-logo',    label: 'Copy Code for Forum (Markdown)',       hint: 'Edit',         run: () => copyCodeAsMarkdown() },
                { id: 'copy_html',icon: 'ph-code-simple',      label: 'Copy Code as HTML',                    hint: 'Edit',         run: () => copyCodeAsHtml() },
                { id: 'newfleet', icon: 'ph-plus-circle',      label: 'Create New Fleet',                     hint: 'Fleet',        run: () => promptNewFleet() },
                { id: 'savebin',  icon: 'ph-download-simple',  label: 'Export Compiled Binary (.bin)...',     hint: 'Alt+S',        run: () => triggerSaveBin() },
                { id: 'loadbin',  icon: 'ph-upload-simple',    label: 'Load Custom .bin File...',             hint: 'File',         run: () => triggerLoadBin() },
                { id: 'refresh',  icon: 'ph-arrows-clockwise', label: 'Refresh Live Fleet Status',            hint: 'Sync',         run: () => { refreshLiveNow(); showToast('Fleet status refreshed.', 'info', 2200); } },
                { id: 'mcloud',   icon: 'ph-cloud',            label: 'Mode: Switch to Cloud Sync & Tunnel',  hint: 'Mode',         run: () => setSyncMode('cloud') },
                { id: 'mlan',     icon: 'ph-wifi-high',        label: 'Mode: Switch to Local LAN Only',       hint: 'Mode',         run: () => setSyncMode('lan') },
                { id: 'mtoggle',  icon: 'ph-arrows-left-right',label: 'Mode: Toggle Cloud / LAN',             hint: 'Mode',         run: () => setSyncMode(currentSyncMode === 'cloud' ? 'lan' : 'cloud') },
                { id: 'updates',  icon: 'ph-arrows-clockwise', label: 'Check for Updates',                    hint: 'App',          run: () => openUpdateModal() },
            ];
        }
        function openCommandPalette() {
            const dlg = document.getElementById('cmd-palette-dialog');
            const inp = document.getElementById('cmd-palette-input');
            if (!dlg || typeof dlg.showModal !== 'function') return;
            inp.value = '';
            cmdSelectedIdx = 0;
            renderCommandPaletteList();
            if (!dlg.open) dlg.showModal();
            setTimeout(() => inp.focus(), 10);
        }
        function renderCommandPaletteList() {
            const list = document.getElementById('cmd-palette-list');
            const q = (document.getElementById('cmd-palette-input')?.value || '').toLowerCase().trim();
            const all = getCommandRegistry();
            cmdFiltered = q ? all.filter(c => c.label.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q)) : all;
            if (cmdSelectedIdx >= cmdFiltered.length) cmdSelectedIdx = Math.max(0, cmdFiltered.length - 1);
            if (!list) return;
            if (cmdFiltered.length === 0) {
                list.innerHTML = '<div class="text-center text-xs text-ardTextMuted py-6">No matching commands.</div>';
                return;
            }
            list.innerHTML = cmdFiltered.map((c, idx) => `
                <button type="button" data-idx="${idx}" class="cmd-item w-full flex items-center justify-between px-3 py-2 rounded-lg border border-transparent hover:bg-ardHover text-left text-xs transition-colors ${idx === cmdSelectedIdx ? 'cmd-active' : 'text-ardTextMain'}">
                    <span class="flex items-center gap-2.5 min-w-0">
                        <i class="ph-bold ${c.icon} text-ardTeal text-sm flex-shrink-0"></i>
                        <span class="truncate font-medium">${escHtml(c.label)}</span>
                    </span>
                    <kbd class="px-1.5 py-0.5 rounded bg-ardBg border border-ardBorder text-[10px] font-mono text-ardTextMuted flex-shrink-0 ml-2">${escHtml(c.hint)}</kbd>
                </button>
            `).join('');
            list.querySelectorAll('.cmd-item').forEach(btn => {
                btn.addEventListener('click', () => executeCommand(parseInt(btn.dataset.idx, 10)));
            });
            const activeEl = list.querySelector('.cmd-active');
            if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
        }
        function executeCommand(idx) {
            const cmd = cmdFiltered[idx];
            const dlg = document.getElementById('cmd-palette-dialog');
            if (dlg && dlg.open) dlg.close();
            if (cmd && typeof cmd.run === 'function') cmd.run();
        }
        function handleCommandPaletteKey(e) {
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                if (cmdFiltered.length) { cmdSelectedIdx = (cmdSelectedIdx + 1) % cmdFiltered.length; renderCommandPaletteList(); }
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                if (cmdFiltered.length) { cmdSelectedIdx = (cmdSelectedIdx - 1 + cmdFiltered.length) % cmdFiltered.length; renderCommandPaletteList(); }
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (cmdFiltered.length) executeCommand(cmdSelectedIdx);
            }
        }

        // Progressive-enhancement light dismiss fallback for <dialog closedby="any">
        document.addEventListener('DOMContentLoaded', () => {
            if (!('closedBy' in HTMLDialogElement.prototype)) {
                const outside = (e, dialog) => {
                    const r = dialog.getBoundingClientRect();
                    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
                };
                document.querySelectorAll('dialog[closedby="any"]').forEach(dialog => {
                    let pressedOutside = false;
                    dialog.addEventListener('pointerdown', (e) => { pressedOutside = outside(e, dialog); });
                    dialog.addEventListener('pointerup', (e) => { if (pressedOutside && outside(e, dialog)) dialog.close(); });
                });
            }
        });

        // Global IDE keyboard shortcuts
        window.addEventListener('keydown', (e) => {
            const mod = e.ctrlKey || e.metaKey;
            const k = e.key.toLowerCase();

            if (mod && (k === 'k' || (e.shiftKey && k === 'p'))) {
                e.preventDefault();
                openCommandPalette();
            } else if (mod && k === 'n' && !e.shiftKey) {
                e.preventDefault();
                newSketch();
            } else if (mod && k === 'r' && !e.shiftKey) {
                e.preventDefault();
                triggerCompileOnly();
            } else if (mod && k === 'u' && !e.shiftKey) {
                e.preventDefault();
                deployFirmware();
            } else if (mod && k === 't' && !e.shiftKey) {
                e.preventDefault();
                autoFormatActiveCode();
            } else if (mod && e.shiftKey && k === 'f') {
                e.preventDefault();
                openSidebarPanel('search');
            } else if (mod && e.shiftKey && k === 'm') {
                e.preventDefault();
                openSerialMonitorPanel();
            } else if (mod && e.shiftKey && k === 'l') {
                e.preventDefault();
                openSerialPlotterPanel();
            } else if (mod && k === ',') {
                e.preventDefault();
                switchMainView('view-settings');
            } else if (e.altKey && k === 'z') {
                e.preventDefault();
                toggleActiveWordWrap();
            } else if (e.altKey && k === 's') {
                e.preventDefault();
                triggerSaveBin();
            } else if (mod && k === 'j') {
                e.preventDefault();
                toggleBottomPanelCollapse();
            } else if (mod && k === 'b') {
                e.preventDefault();
                switchMainView('view-libraries');
            }
        });

        // =====================================================================
        // APPLICATION MENU BAR (Roving tabindex, preview on focus/hover, popover)
        // =====================================================================
        let mbWindowBlurred = false;
        let mbEnterOnOpen = null;
        let mbPointerTrigger = null;

        function closeMenuPopovers() {
            document.querySelectorAll('[role="menubar"] > [popover]').forEach(p => {
                try { if (p.matches(':popover-open')) p.hidePopover(); } catch (e) {}
            });
        }

        function initMenuBar() {
            const bar = document.querySelector('[role="menubar"]');
            if (!bar) return;
            const triggers = [...bar.querySelectorAll(':scope > button[popovertarget]')];
            const menuFor = (t) => document.getElementById(t.getAttribute('popovertarget'));
            const isOpen = (m) => { try { return m && m.matches(':popover-open'); } catch (e) { return false; } };

            window.addEventListener('blur', () => { mbWindowBlurred = true; });
            window.addEventListener('focus', () => { setTimeout(() => { mbWindowBlurred = false; }, 60); });

            // Script fallback for browsers without CSS anchor positioning
            function positionMenuFallback(menu, trigger) {
                if (CSS.supports && CSS.supports('position-area', 'block-end')) return;
                const r = trigger.getBoundingClientRect();
                menu.style.left = Math.max(4, Math.min(r.left, window.innerWidth - 240)) + 'px';
                menu.style.top = (r.bottom + 2) + 'px';
            }

            function moveToRootTrigger(from, dir) {
                const next = triggers[(triggers.indexOf(from) + dir + triggers.length) % triggers.length];
                triggers.forEach(t => { t.tabIndex = t === next ? 0 : -1; });
                triggers.forEach(t => {
                    const m = menuFor(t);
                    if (isOpen(m)) { try { m.hidePopover(); } catch (e) {} }
                });
                next.focus({ preventScroll: true });
            }

            triggers.forEach((trigger) => {
                const menu = menuFor(trigger);
                if (!menu) return;

                trigger.addEventListener('pointerdown', () => { mbPointerTrigger = trigger; });
                trigger.addEventListener('click', () => {
                    if (mbPointerTrigger === trigger) { mbPointerTrigger = null; return; }
                    mbEnterOnOpen = menu;
                });
                trigger.addEventListener('pointerenter', () => {
                    const anyOtherOpen = triggers.some(t => t !== trigger && isOpen(menuFor(t)));
                    if (anyOtherOpen) {
                        triggers.forEach(t => {
                            const m = menuFor(t);
                            if (t !== trigger && isOpen(m)) { try { m.hidePopover(); } catch (e) {} }
                        });
                        trigger.focus({ preventScroll: true });
                    }
                });
                trigger.addEventListener('focus', (e) => {
                    if (mbWindowBlurred) return;
                    if (menu.contains(e.relatedTarget)) return;
                    if (!isOpen(menu)) {
                        try {
                            menu.showPopover({ source: trigger });
                            positionMenuFallback(menu, trigger);
                        } catch (err) {
                            try { menu.showPopover(); positionMenuFallback(menu, trigger); } catch (e2) {}
                        }
                    }
                });
                trigger.addEventListener('blur', (e) => {
                    if (menu.contains(e.relatedTarget)) return;
                    if (triggers.includes(e.relatedTarget)) return;
                    setTimeout(() => {
                        if (!menu.contains(document.activeElement) && document.activeElement !== trigger) {
                            if (isOpen(menu)) { try { menu.hidePopover(); } catch (e2) {} }
                        }
                    }, 0);
                });
                trigger.addEventListener('keydown', (e) => {
                    if (e.key === 'ArrowRight') { e.preventDefault(); moveToRootTrigger(trigger, 1); }
                    else if (e.key === 'ArrowLeft') { e.preventDefault(); moveToRootTrigger(trigger, -1); }
                    else if (e.key === 'ArrowDown' || e.key === 'Home') {
                        e.preventDefault();
                        if (!isOpen(menu)) {
                            try { menu.showPopover({ source: trigger }); positionMenuFallback(menu, trigger); } catch (e2) {}
                        }
                        const first = menu.querySelector('button:not(:disabled)');
                        if (first) first.focus({ preventScroll: true });
                    } else if (e.key === 'End') {
                        e.preventDefault();
                        if (!isOpen(menu)) {
                            try { menu.showPopover({ source: trigger }); positionMenuFallback(menu, trigger); } catch (e2) {}
                        }
                        const items = [...menu.querySelectorAll('button:not(:disabled)')];
                        if (items.length) items[items.length - 1].focus({ preventScroll: true });
                    } else if (e.key === 'Escape' && isOpen(menu)) {
                        e.preventDefault();
                        try { menu.hidePopover(); } catch (e2) {}
                    }
                });

                menu.addEventListener('toggle', (ev) => {
                    const open = ev.newState === 'open';
                    trigger.setAttribute('aria-expanded', open ? 'true' : 'false');
                    if (open) {
                        positionMenuFallback(menu, trigger);
                        if (mbEnterOnOpen === menu) {
                            mbEnterOnOpen = null;
                            const first = menu.querySelector('button:not(:disabled)');
                            if (first) first.focus({ preventScroll: true });
                        }
                    }
                });

                menu.addEventListener('keydown', (e) => {
                    const items = [...menu.querySelectorAll('button:not(:disabled)')];
                    const idx = items.indexOf(document.activeElement);
                    if (e.key === 'ArrowDown') {
                        e.preventDefault();
                        if (items.length) items[(idx + 1) % items.length].focus({ preventScroll: true });
                    } else if (e.key === 'ArrowUp') {
                        e.preventDefault();
                        if (items.length) items[(idx - 1 + items.length) % items.length].focus({ preventScroll: true });
                    } else if (e.key === 'Home') {
                        e.preventDefault();
                        if (items.length) items[0].focus({ preventScroll: true });
                    } else if (e.key === 'End') {
                        e.preventDefault();
                        if (items.length) items[items.length - 1].focus({ preventScroll: true });
                    } else if (e.key === 'ArrowRight') {
                        e.preventDefault();
                        moveToRootTrigger(trigger, 1);
                    } else if (e.key === 'ArrowLeft') {
                        e.preventDefault();
                        moveToRootTrigger(trigger, -1);
                    } else if (e.key === 'Tab') {
                        closeMenuPopovers();
                    }
                });
            });
        }

        // =====================================================================
        // THEME ENGINE (Dark / Light / High Contrast / Follow System)
        // =====================================================================
        function resolveTheme(pref) {
            if (pref === 'system') {
                return (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
            }
            return ['dark', 'light', 'high-contrast'].includes(pref) ? pref : 'dark';
        }

        function setTheme(pref, silent = false) {
            const resolved = resolveTheme(pref);
            document.documentElement.setAttribute('data-theme', resolved);
            document.documentElement.setAttribute('data-theme-pref', pref);
            const meta = document.querySelector('meta[name="color-scheme"]');
            if (meta) {
                meta.content = pref === 'system' ? 'light dark' : (resolved === 'light' ? 'light' : 'dark');
            }
            try { localStorage.setItem('wifey_theme', pref); } catch (e) {}
            initThemeUI();
            if (typeof syncNativeTitleBarTheme === 'function') {
                syncNativeTitleBarTheme(resolved !== 'light');
            }
            if (cmEditor) cmEditor.refresh();
            if (cmPreviewEditor) cmPreviewEditor.refresh();
            if (typeof drawSerialPlotter === 'function') drawSerialPlotter();
            if (!silent) {
                const labels = { 'dark': 'Dark', 'light': 'Light', 'high-contrast': 'High Contrast', 'system': `System (${resolved})` };
                showToast(`Theme switched to ${labels[pref] || pref}.`, 'info', 1800);
            }
        }

        function cycleTheme() {
            const cur = document.documentElement.getAttribute('data-theme-pref') || 'dark';
            const order = ['dark', 'light', 'high-contrast'];
            const next = order[(order.indexOf(cur) + 1) % order.length];
            setTheme(next);
        }

        function initThemeUI() {
            const pref = document.documentElement.getAttribute('data-theme-pref') || 'dark';
            const resolved = document.documentElement.getAttribute('data-theme') || 'dark';
            ['dark', 'light', 'high-contrast', 'system'].forEach(k => {
                const chk = document.getElementById('thm-chk-' + k);
                if (chk) chk.innerText = (k === pref) ? '✓' : '';
            });
            const lbl = document.getElementById('sb-theme-label');
            const names = { 'dark': 'Dark', 'light': 'Light', 'high-contrast': 'HC', 'system': 'Auto' };
            if (lbl) lbl.innerText = names[pref] || 'Dark';
            const ico = document.getElementById('icon-theme-quick');
            if (ico) ico.className = 'ph-bold text-xs ' + (resolved === 'light' ? 'ph-sun' : (resolved === 'high-contrast' ? 'ph-circle-half' : 'ph-moon'));
            if (typeof syncNativeTitleBarTheme === 'function') {
                syncNativeTitleBarTheme(resolved !== 'light');
            }
        }

        if (window.matchMedia) {
            window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
                if ((document.documentElement.getAttribute('data-theme-pref') || 'dark') === 'system') {
                    setTheme('system', true);
                }
            });
        }

        // =====================================================================
        // DOCKED COLLAPSIBLE & RESIZABLE SIDEBAR DRAWER
        // =====================================================================
        let activeSidebarPanel = null; // null | 'explorer' | 'search'
        let isSidebarResizing = false;

        function openSidebarPanel(panel) {
            if (panel === 'libs') {
                switchMainView('view-libraries');
                return;
            }
            const drawer = document.getElementById('ide-sidebar-drawer');
            const resizer = document.getElementById('sidebar-resizer');
            if (!drawer) return;
            activeSidebarPanel = panel;
            drawer.classList.remove('is-collapsed');
            if (resizer) resizer.classList.remove('is-hidden');

            const map = { explorer: 'sidebar-panel-explorer', search: 'sidebar-panel-search' };
            Object.entries(map).forEach(([k, id]) => {
                const el = document.getElementById(id);
                if (el) {
                    el.classList.toggle('hidden', k !== panel);
                    el.classList.toggle('flex', k === panel);
                }
                const btn = document.getElementById('act-' + k);
                if (btn) btn.classList.toggle('is-active', k === panel);
            });

            if (panel === 'explorer') {
                renderExplorerFiles();
                if (!allFetchedExamples || allFetchedExamples.length <= 5) {
                    populateLibraryExamples();
                } else {
                    renderSidebarExamples(document.getElementById('sidebar-example-filter')?.value || '');
                }
            }
            if (panel === 'search') setTimeout(() => document.getElementById('proj-search-input')?.focus(), 30);

            try { localStorage.setItem('wifey_sidebar_panel', panel); } catch (e) {}
            setTimeout(() => {
                if (cmEditor) cmEditor.refresh();
                if (cmPreviewEditor) cmPreviewEditor.refresh();
            }, 40);
        }

        function closeSidebarDrawer() {
            const drawer = document.getElementById('ide-sidebar-drawer');
            const resizer = document.getElementById('sidebar-resizer');
            activeSidebarPanel = null;
            if (drawer) drawer.classList.add('is-collapsed');
            if (resizer) resizer.classList.add('is-hidden');
            ['explorer', 'search'].forEach(k => {
                document.getElementById('act-' + k)?.classList.remove('is-active');
            });
            try { localStorage.setItem('wifey_sidebar_panel', ''); } catch (e) {}
            setTimeout(() => {
                if (cmEditor) cmEditor.refresh();
                if (cmPreviewEditor) cmPreviewEditor.refresh();
            }, 40);
        }

        function toggleSidebarPanel(panel) {
            if (activeSidebarPanel === panel) closeSidebarDrawer();
            else openSidebarPanel(panel);
        }

        (function initSidebarResize() {
            const sr = document.getElementById('sidebar-resizer');
            const drawer = document.getElementById('ide-sidebar-drawer');
            if (!sr || !drawer) return;
            sr.addEventListener('mousedown', (e) => {
                e.preventDefault();
                isSidebarResizing = true;
                sr.classList.add('is-dragging');
                document.body.style.cursor = 'ew-resize';
            });
            window.addEventListener('mousemove', (e) => {
                if (!isSidebarResizing) return;
                const w = Math.max(200, Math.min(480, e.clientX - 44));
                drawer.style.width = w + 'px';
            });
            window.addEventListener('mouseup', () => {
                if (!isSidebarResizing) return;
                isSidebarResizing = false;
                sr.classList.remove('is-dragging');
                document.body.style.cursor = '';
                try { localStorage.setItem('wifey_sidebar_width', drawer.style.width); } catch (e) {}
                if (cmEditor) cmEditor.refresh();
                if (cmPreviewEditor) cmPreviewEditor.refresh();
            });
        })();

        function restoreWorkbenchLayout() {
            try {
                const sw = localStorage.getItem('wifey_sidebar_width');
                if (sw) document.getElementById('ide-sidebar-drawer').style.width = sw;
                const sp = localStorage.getItem('wifey_sidebar_panel');
                if (sp && ['explorer', 'search', 'libs'].includes(sp)) openSidebarPanel(sp);
                const bh = parseInt(localStorage.getItem('wifey_bottom_height') || '0', 10);
                if (bh >= 120 && bh <= window.innerHeight * 0.72) {
                    const bp = document.getElementById('bottom-panel');
                    if (bp) { bp.style.height = bh + 'px'; savedPanelHeight = bh; }
                }
            } catch (e) {}
        }

