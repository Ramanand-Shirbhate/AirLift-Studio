        // --- SEARCH & LIBRARY FILTER STATE ---
        let allFetchedLibraries = [];
        let allFetchedExamples = [];
        let activeLibFilter = 'all';
        let activeLibQuery = '';
        
        // --- LIBRARY MANAGER LOGIC (Independent Page + Collapsible Drawer + Online Registry Install) ---
        function openLibraryManagerSection() {
            switchMainView('view-libraries');
        }

        function toggleLibrarySidebar(forceOpen) {
            if (forceOpen === false) return;
            switchMainView('view-libraries');
        }

        function searchOnlineLibraries() {
            const q = (document.getElementById('online-lib-search-input')?.value || '').trim();
            const resultsBox = document.getElementById('online-lib-results');
            const btn = document.getElementById('btn-online-lib-search');
            if (!q || q.length < 2) return alert('Enter at least 2 characters to search the official Arduino Library Registry.');
            if (!resultsBox) return;

            resultsBox.classList.remove('hidden');
            resultsBox.innerHTML = `<div class="col-span-full text-center text-ardTeal text-xs py-6"><i class="ph-bold ph-spinner animate-spin mr-1.5"></i> Searching official Arduino Registry for "${escHtml(q)}"...</div>`;
            if (btn) btn.disabled = true;

            fetch('/api/lib/search?q=' + encodeURIComponent(q))
                .then(r => r.json())
                .then(data => {
                    if (btn) btn.disabled = false;
                    if (data.error) {
                        resultsBox.innerHTML = `<div class="col-span-full text-red-400 text-xs text-center py-4">${escHtml(data.error)}</div>`;
                        return;
                    }
                    const libs = data.libraries || [];
                    if (libs.length === 0) {
                        resultsBox.innerHTML = `<div class="col-span-full text-ardTextMuted text-xs text-center py-6">No libraries found matching "${escHtml(q)}".</div>`;
                        return;
                    }
                    resultsBox.innerHTML = '';
                    libs.forEach(lib => {
                        const card = document.createElement('div');
                        card.className = 'p-3.5 rounded-xl bg-ardPanel border border-ardBorder hover:border-ardTeal/60 flex flex-col justify-between gap-2.5 transition-all';
                        const verOpts = (lib.versions && lib.versions.length ? lib.versions : [lib.version || 'latest']).map(v => `<option value="${escHtml(v)}">v${escHtml(v)}</option>`).join('');
                        card.innerHTML = `
                            <div>
                                <div class="flex items-start justify-between gap-2">
                                    <div class="font-bold text-white text-xs truncate" title="${escHtml(lib.name)}">${escHtml(lib.name)}</div>
                                    <span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-ardCard border border-ardBorder text-ardTeal flex-shrink-0">${escHtml(lib.category || 'Library')}</span>
                                </div>
                                <div class="text-[10px] text-ardTextMuted truncate mt-0.5">by ${escHtml(lib.author || 'Community')}</div>
                                <p class="text-[11px] text-ardTextMain mt-1.5 line-clamp-2">${escHtml(lib.sentence || 'Official Arduino library package.')}</p>
                            </div>
                            <div class="flex items-center justify-between gap-2 pt-2 border-t border-ardBorder/60">
                                <select class="ver-sel flat-input text-[11px] py-1 px-2 rounded text-white font-mono">${verOpts}</select>
                                <button class="act-install-online px-3 py-1 rounded-lg ${lib.installed ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30' : 'bg-ardTeal hover:bg-[#009b9d] text-white'} text-xs font-semibold flex items-center gap-1 transition-all">
                                    <i class="ph-bold ${lib.installed ? 'ph-check' : 'ph-download-simple'}"></i>
                                    <span>${lib.installed ? 'Installed (' + escHtml(lib.installed_version || 'v' + lib.version) + ')' : 'Download & Install'}</span>
                                </button>
                            </div>
                        `;
                        const verSel = card.querySelector('.ver-sel');
                        const instBtn = card.querySelector('.act-install-online');
                        instBtn.onclick = () => installOnlineLibrary(lib.name, verSel.value, instBtn);
                        resultsBox.appendChild(card);
                    });
                })
                .catch(err => {
                    if (btn) btn.disabled = false;
                    resultsBox.innerHTML = `<div class="col-span-full text-red-400 text-xs text-center py-4">Search error: ${escHtml(err)}</div>`;
                });
        }

        function installOnlineLibrary(name, version, btnEl) {
            if (btnEl) {
                btnEl.disabled = true;
                btnEl.innerHTML = `<i class="ph-bold ph-spinner animate-spin"></i> Installing...`;
            }
            fetch('/api/lib/install', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name, version: version === 'latest' ? '' : version})
            })
            .then(r => r.json())
            .then(res => {
                if (res.success) {
                    if (btnEl) {
                        btnEl.disabled = false;
                        btnEl.className = 'act-install-online px-3 py-1 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 text-xs font-semibold flex items-center gap-1';
                        btnEl.innerHTML = `<i class="ph-bold ph-check"></i> Installed`;
                    }
                    fetchLibraries();
                    populateLibraryExamples();
                } else {
                    if (btnEl) {
                        btnEl.disabled = false;
                        btnEl.innerHTML = `<i class="ph-bold ph-download-simple"></i> Retry`;
                    }
                    alert('Failed to install ' + name + ': ' + (res.error || 'Unknown error'));
                }
            })
            .catch(err => {
                if (btnEl) {
                    btnEl.disabled = false;
                    btnEl.innerHTML = `<i class="ph-bold ph-download-simple"></i> Download & Install`;
                }
                alert('Network error installing library: ' + err);
            });
        }
        
        function fetchLibraries() {
            const c = document.getElementById('usb-lib-list-container');
            const loadingHtml = '<div class="col-span-full text-center text-ardTextMuted text-xs py-6"><i class="ph-bold ph-spinner animate-spin text-ardTeal mr-1"></i> Indexing installed libraries...</div>';
            if (c) c.innerHTML = loadingHtml;
            
            fetch('/api/lib/list')
                .then(r => r.json())
                .then(data => {
                    if (data.error) {
                        if (c) c.innerHTML = `<div class="col-span-full text-rose-400 text-xs text-center py-4">${escHtml(data.error)}</div>`;
                        return;
                    }
                    allFetchedLibraries = data.libraries || [];
                    allFetchedLibraries.sort((a, b) => (b.deletable ? 1 : 0) - (a.deletable ? 1 : 0) || a.name.localeCompare(b.name));
                    updateLibraryStats();
                    applyLibraryFilters();
                })
                .catch(() => {
                    if (c) c.innerHTML = `<div class="col-span-full text-rose-400 text-xs text-center py-4">Failed to load libraries.</div>`;
                });
        }

        function updateLibraryStats() {
            const total = allFetchedLibraries.length;
            const customCount = allFetchedLibraries.filter(l => l.deletable).length;
            const coreCount = total - customCount;
            const elTotal = document.getElementById('lib-stat-total');
            const elUser = document.getElementById('lib-stat-user');
            const elCore = document.getElementById('lib-stat-core');
            if (elTotal) elTotal.innerText = `${total} Total`;
            if (elUser) elUser.innerText = `${customCount} Custom ZIP`;
            if (elCore) elCore.innerText = `${coreCount} ESP Core`;
        }

        function setLibFilter(filter) {
            activeLibFilter = filter;
            ['all', 'user', 'core'].forEach(k => {
                const b = document.getElementById('usb-lib-tab-' + k);
                const active = (k === filter);
                if (b) b.className = active
                    ? 'px-3 py-1 rounded bg-ardTeal text-white font-semibold transition-colors'
                    : 'px-3 py-1 rounded text-ardTextMuted hover:text-ardTextMain transition-colors';
            });
            applyLibraryFilters();
        }

        function syncLibSearch(val) {
            activeLibQuery = (val || '');
            const i = document.getElementById('usb-lib-search-input');
            if (i && i.value !== activeLibQuery) i.value = activeLibQuery;
            applyLibraryFilters();
        }

        function filterLibraries() {
            const i = document.getElementById('usb-lib-search-input');
            syncLibSearch(i ? i.value : '');
        }

        function applyLibraryFilters() {
            const q = activeLibQuery.toLowerCase().trim();
            const filtered = allFetchedLibraries.filter(lib => {
                if (activeLibFilter === 'user' && !lib.deletable) return false;
                if (activeLibFilter === 'core' && lib.deletable) return false;
                if (q && !lib.name.toLowerCase().includes(q) && !(lib.version || '').toLowerCase().includes(q)) return false;
                return true;
            });
            renderLibraries(filtered);
        }

        function insertLibraryInclude(libName) {
            if (!cmEditor) return;
            const headerName = libName.replace(/\s+/g, '_') + '.h';
            const includeLine = `#include <${headerName}>`;
            saveCurrentTabBuffer();
            const mainFile = getPrimarySketchFilename();
            const curIno = sketchFiles[mainFile] || cmEditor.getValue();
            if (curIno.includes(includeLine)) {
                logToOutput(`[Library] ${includeLine} is already present in ${mainFile}.`);
                return;
            }
            sketchFiles[mainFile] = includeLine + '\n' + curIno;
            if (activeSketchFile === mainFile) {
                cmEditor.setValue(sketchFiles[mainFile]);
            }
            logToOutput(`[Library] Injected ${includeLine} into ${mainFile}.`);
        }
        
        function renderLibraries(libs) {
            const containers = [
                document.getElementById('usb-lib-list-container')
            ].filter(Boolean);

            containers.forEach(container => {
                container.innerHTML = '';
                if (libs.length === 0) {
                    container.innerHTML = '<div class="col-span-full text-ardTextMuted text-xs text-center py-8 bg-ardPanel/50 rounded-xl border border-ardBorder/60">No matching libraries found.</div>';
                    return;
                }

                libs.forEach(lib => {
                    const isCustom = !!lib.deletable;
                    const card = document.createElement('div');
                    card.className = 'flex flex-col justify-between p-3 bg-ardPanel border border-ardBorder rounded-lg hover:border-ardTeal/70 transition-colors group';

                    const badgeTone = isCustom
                        ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                        : 'bg-ardCard text-ardTextMuted border-ardBorder';
                    const iconTone = isCustom
                        ? 'bg-ardTeal/15 text-ardTeal border-ardTeal/30'
                        : 'bg-ardCard text-ardTextMuted border-ardBorder';
                    const iconClass = isCustom ? 'ph-package' : 'ph-cpu';

                    card.innerHTML = `
                        <div class="flex items-start justify-between gap-2 mb-2.5">
                            <div class="flex items-center gap-2.5 min-w-0">
                                <div class="w-8 h-8 rounded-md border ${iconTone} flex items-center justify-center flex-shrink-0">
                                    <i class="ph-bold ${iconClass} text-sm"></i>
                                </div>
                                <div class="min-w-0">
                                    <div class="text-xs font-semibold text-ardTextMain truncate group-hover:text-ardTeal transition-colors" title="${escHtml(lib.name)}">${escHtml(lib.name)}</div>
                                    <div class="flex items-center gap-1.5 mt-0.5">
                                        <span class="text-[10px] font-mono px-1.5 rounded border ${badgeTone}">${escHtml(lib.version || '1.0.0')}</span>
                                    </div>
                                </div>
                            </div>
                        </div>
                        <div class="flex items-center justify-between gap-1.5 pt-2 border-t border-ardBorder">
                            <button class="act-inc flex-1 py-1 px-2 rounded bg-ardCard hover:bg-ardTeal/15 text-ardTextMain hover:text-ardTeal border border-ardBorder hover:border-ardTeal/40 text-[10px] font-mono font-semibold flex items-center justify-center gap-1 transition-colors" title="Insert #include <${escHtml(lib.name)}.h> into editor">
                                <i class="ph-bold ph-code"></i> + #include
                            </button>
                            ${isCustom ? `
                            <button class="act-del py-1 px-2 rounded bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 border border-rose-500/30 text-[10px] font-semibold flex items-center gap-1 transition-colors" title="Uninstall library">
                                <i class="ph-bold ph-trash"></i>
                            </button>` : `
                            <span class="text-[10px] text-ardTextMuted font-mono px-1.5" title="Built-in hardware core library">Built-in</span>`}
                        </div>
                    `;

                    card.querySelector('.act-inc').addEventListener('click', () => insertLibraryInclude(lib.name));
                    const delBtn = card.querySelector('.act-del');
                    if (delBtn) delBtn.addEventListener('click', () => uninstallLibrary(lib.name));
                    container.appendChild(card);
                });
            });
        }
        
        function handleLibZipSelect(event) {
            const file = event.target.files[0];
            if (file) {
                installZipLibrary(file);
            }
            event.target.value = ''; // Reset input
        }
        
        function installZipLibrary(file) {
            const container = document.getElementById('usb-lib-list-container');
            if (container) container.innerHTML = `<div class="col-span-full text-center text-ardTeal text-sm py-4"><i class="ph-bold ph-spinner animate-spin"></i> Installing ${escHtml(file.name)}...</div>`;
            
            const formData = new FormData();
            formData.append('zip_file', file);
            
            fetch('/api/lib/upload', {
                method: 'POST',
                body: formData
            })
            .then(r => r.json())
            .then(res => {
                if (res.success) {
                    logToOutput('[System] Successfully installed library: ' + file.name);
                } else {
                    logToOutput('[System] [ERROR] Failed to install library: ' + (res.error || 'Unknown error'));
                    alert("Failed to install library: " + res.error);
                }
                fetchLibraries();
            })
            .catch(err => {
                logToOutput('[System] [ERROR] Network error installing library: ' + err);
                fetchLibraries();
            });
        }
        
        function uninstallLibrary(libName) {
            if (!confirm('Are you sure you want to completely remove the library "' + libName + '"?')) return;
            
            const container = document.getElementById('usb-lib-list-container');
            if (container) container.innerHTML = `<div class="col-span-full text-center text-rose-400 text-sm py-4"><i class="ph-bold ph-spinner animate-spin"></i> Removing ${escHtml(libName)}...</div>`;
            
            fetch('/api/lib/uninstall', {
                method: 'POST',
            headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: libName})
            })
            .then(r => r.json())
            .then(res => {
                if (res.success) {
                    logToOutput('[System] Successfully removed library: ' + libName);
                } else {
                    logToOutput('[System] [ERROR] Failed to remove library: ' + (res.error || 'Unknown error'));
                    alert("Failed to remove library: " + res.error);
                }
                fetchLibraries();
            })
            .catch(err => {
                logToOutput('[System] [ERROR] Network error removing library: ' + err);
                fetchLibraries();
            });
        }
        
