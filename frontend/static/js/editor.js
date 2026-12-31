        // Example Sketches Library
        const EXAMPLE_SKETCHES = {
            blink: `int ledPin = 2;\n\nvoid setup() {\n  pinMode(ledPin, OUTPUT);\n  Serial.println("Hello from AirLift Studio Global OTA!");\n}\n\nvoid loop() {\n  digitalWrite(ledPin, HIGH);\n  delay(1000);\n  digitalWrite(ledPin, LOW);\n  delay(1000);\n}`,
            wifi_scan: `void setup() {\n  Serial.begin(115200);\n  Serial.println("Scanning WiFi Networks...");\n  int n = WiFi.scanNetworks();\n  if (n == 0) {\n    Serial.println("No networks found.");\n  } else {\n    Serial.printf("%d networks found:\\n", n);\n    for (int i = 0; i < n; ++i) {\n      Serial.printf("%d: %s (%d dBm)\\n", i + 1, WiFi.SSID(i).c_str(), WiFi.RSSI(i));\n    }\n  }\n}\n\nvoid loop() {\n  delay(10000);\n}`,
            http_client: `void setup() {\n  Serial.begin(115200);\n  Serial.println("ESP32 HTTP Client Ready");\n}\n\nvoid loop() {\n  if (WiFi.status() == WL_CONNECTED) {\n    HTTPClient http;\n    http.begin("https://api.ipify.org?format=json");\n    int code = http.GET();\n    if (code > 0) {\n      Serial.printf("[HTTP] Code: %d Payload: %s\\n", code, http.getString().c_str());\n    }\n    http.end();\n  }\n  delay(15000);\n}`,
            sensor: `const int sensorPin = 34;\n\nvoid setup() {\n  Serial.begin(115200);\n  pinMode(sensorPin, INPUT);\n  Serial.println("Analog Sensor Reader Started");\n}\n\nvoid loop() {\n  int val = analogRead(sensorPin);\n  Serial.printf("Analog Value: %d\\n", val);\n  delay(1000);\n}`,
            deep_sleep: `void setup() {\n  Serial.begin(115200);\n  Serial.println("Awake! Performing task...");\n  delay(2000);\n  Serial.println("Going to sleep for 10 seconds...");\n  esp_sleep_enable_timer_wakeup(10 * 1000000ULL);\n  esp_deep_sleep_start();\n}\n\nvoid loop() {}`
        };

        // --- CUSTOM WIFEY C++ HIGHLIGHTER (Fixes grey #include/#define lines!) ---
        function defineWiFeyCppMode() {
            if (typeof CodeMirror === 'undefined' || !CodeMirror.overlayMode) {
                return "text/x-c++src";
            }
            if (!CodeMirror.modes || !CodeMirror.modes["wifey-cpp"]) {
                const baseMode = CodeMirror.getMode({indentUnit: 2}, "text/x-c++src");
                const ppOverlay = {
                    token: function(stream) {
                        // Always advance at least 1 char on every branch to prevent tokenizer loops
                        if (stream.eatSpace()) return null;

                        const line = stream.string;
                        // Check preprocessor keyword right at start of non-whitespace content
                        if (/^\s*#/.test(line)) {
                            const prefix = line.slice(0, stream.pos);
                            if (/^\s*$/.test(prefix) && stream.match(/^#\s*(?:include|define|ifdef|ifndef|endif|else|elif|undef|pragma|error|warning|line)\b/)) {
                                return "wifey-pp-dir";
                            }
                            if (/^\s*#\s*include\b/.test(line) && !/\/\//.test(prefix)) {
                                if (stream.match(/^[<>]/)) return "wifey-pp-angle";
                                if (stream.match(/^"[^"]+"/)) return "wifey-pp-header";
                                if (stream.match(/^[A-Za-z0-9_./-]+\.h(?:pp)?\b/)) return "wifey-pp-header";
                                if (stream.match(/^\/\/.*/)) return null;
                                stream.next();
                                return null;
                            }
                            if (/^\s*#\s*(?:define|ifdef|ifndef|undef)\b/.test(line) && !/\/\//.test(prefix)) {
                                if (/^\s*#\s*(?:define|ifdef|ifndef|undef)\s+$/.test(prefix) && stream.match(/^[A-Za-z_][A-Za-z0-9_]*/)) {
                                    return "wifey-pp-macro";
                                }
                            }
                        }

                        // Skip comments and strings so API tokens never override comment/string styling
                        if (stream.match(/^\/\/.*/)) return null;
                        if (stream.match(/^"(?:\\.|[^"\\])*"/)) return null;
                        if (stream.match(/^'(?:\\.|[^'\\])*'/)) return null;

                        // Highlight common Arduino / ESP32 core objects distinctly
                        if (stream.match(/^(?:Serial|Serial1|Serial2|WiFi|WiFiUDP|WiFiClient|WiFiClientSecure|HTTPClient|httpUpdate|Update|Preferences|ESP|Wire|SPI|WebServer|DNSServer|MDNS)\b/)) {
                            return "wifey-api";
                        }

                        stream.next();
                        return null;
                    }
                };
                CodeMirror.defineMode("wifey-cpp", function() {
                    return CodeMirror.overlayMode(baseMode, ppOverlay, true);
                });
            }
            return "wifey-cpp";
        }

        function buildEditorOptions(extraKeys, isPreview) {
            const modeName = defineWiFeyCppMode();
            const hasFold = !!(CodeMirror.fold && CodeMirror.fold.brace);
            const opts = {
                mode: modeName,
                lineNumbers: true,
                indentUnit: 2,
                tabSize: 2,
                lineWrapping: false,
                styleActiveLine: true,
                matchBrackets: true,
                autoCloseBrackets: true,
                extraKeys: extraKeys
            };
            if (hasFold) {
                opts.foldGutter = true;
                opts.gutters = ["CodeMirror-linenumbers", "CodeMirror-foldgutter"];
            }
            return opts;
        }

        function updateStatusBarForEditor(editor) {
            if (!editor) return;
            const pos = editor.getCursor();
            const curEl = document.getElementById('cursor-pos');
            if (curEl) curEl.innerText = `Ln ${pos.line + 1}, Col ${pos.ch + 1}`;
            const cntEl = document.getElementById('char-count');
            if (cntEl) cntEl.innerText = `${editor.lineCount()} lines`;
            const modeEl = document.getElementById('editor-mode-indicator');
            if (modeEl) {
                if (editor === cmPreviewEditor) {
                    modeEl.innerText = previewEdited ? 'OTA_Wrapped.ino (Edited)' : 'OTA_Wrapped.ino';
                    modeEl.className = 'sb-item hidden sm:inline-flex ' + (previewEdited ? 'text-amber-400 font-semibold' : 'text-ardTeal');
                } else {
                    modeEl.innerText = activeSketchFile ? `${activeSketchFile} • C++` : 'C++ (Arduino)';
                    modeEl.className = 'sb-item hidden sm:inline-flex text-ardTeal';
                }
            }
        }

        function updatePreviewBadgeUI() {
            const badge = document.getElementById('preview-mode-badge');
            const dot = document.getElementById('preview-dirty-dot');
            const chk = document.getElementById('chk-use-edited-preview');
            const refreshLbl = document.getElementById('btn-refresh-preview-label');
            if (chk) chk.checked = !!useEditedPreview;
            if (dot) dot.classList.toggle('hidden', !previewEdited);
            if (badge) {
                if (previewEdited && useEditedPreview) {
                    badge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/35 flex-shrink-0';
                    badge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-amber-400"></span> Custom Edited (Active)';
                } else if (previewEdited) {
                    badge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-orange-500/15 text-orange-300 border border-orange-500/30 flex-shrink-0';
                    badge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-orange-400"></span> Edited (Bypassed)';
                } else {
                    badge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-ardTeal/15 text-ardTeal border border-ardTeal/30 flex-shrink-0';
                    badge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-ardTeal"></span> Auto-Generated';
                }
            }
            if (refreshLbl) refreshLbl.innerText = previewEdited ? 'Reset to Auto' : 'Refresh Preview';
            if (activeEditorPane === 'wrap' && cmPreviewEditor) updateStatusBarForEditor(cmPreviewEditor);
        }

        function onToggleUseEditedPreview(checked) {
            useEditedPreview = !!checked;
            if (useEditedPreview && !previewEdited && cmPreviewEditor) {
                previewEdited = true;
            }
            updatePreviewBadgeUI();
            if (useEditedPreview) {
                showToast('Builds will now compile your edited OTA_Wrapped.ino preview.', 'warning');
            } else {
                showToast('Builds reverted to auto-wrapping Sketch.ino.', 'info');
            }
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }


        // =====================================================================
        // SKETCHBOOK EXPLORER & EXAMPLES SIDEBAR
        // =====================================================================
        function renderExplorerFiles() {
            const list = document.getElementById('explorer-files-list');
            const cnt = document.getElementById('explorer-file-count');
            if (!list) return;
            const names = Object.keys(sketchFiles || { 'Sketch.ino': '' });
            if (cnt) cnt.innerText = names.length;
            list.innerHTML = '';
            names.forEach(fname => {
                const row = document.createElement('button');
                row.type = 'button';
                const active = activeEditorPane === 'raw' && fname === activeSketchFile;
                row.className = 'w-full flex items-center justify-between px-2 py-1 rounded text-left text-xs transition-colors ' +
                    (active ? 'bg-ardTeal/15 text-ardTextMain font-medium' : 'text-ardTextMuted hover:bg-ardHover hover:text-ardTextMain');
                const icon = fname.endsWith('.ino') ? 'ph-file-code text-ardTeal' : 'ph-file-cpp text-cyan-400';
                row.innerHTML = `<span class="flex items-center gap-1.5 min-w-0 truncate"><i class="ph-bold ${icon} text-xs flex-shrink-0"></i><span class="truncate font-mono text-[11px]">${escHtml(fname)}</span></span>`;
                row.onclick = () => { switchMainView('view-editor'); selectSketchFileTab(fname); renderExplorerFiles(); };
                list.appendChild(row);
            });
            // Also list generated preview pseudo-file
            const pRow = document.createElement('button');
            pRow.type = 'button';
            pRow.className = 'w-full flex items-center gap-1.5 px-2 py-1 rounded text-left text-xs transition-colors ' +
                (activeEditorPane === 'wrap' ? 'bg-ardTeal/15 text-ardTextMain font-medium' : 'text-ardTextMuted hover:bg-ardHover hover:text-ardTextMain');
            pRow.innerHTML = `<i class="ph-bold ph-file-code text-cyan-400 text-xs flex-shrink-0"></i><span class="truncate font-mono text-[11px]">OTA_Wrapped.ino</span>`;
            pRow.onclick = () => { switchMainView('view-editor'); switchEditorTab('tab-wrap'); renderExplorerFiles(); };
            list.appendChild(pRow);
        }

        function renderSidebarExamples(filterText = '') {
            const box = document.getElementById('explorer-examples-list');
            if (!box) return;
            const q = (filterText || '').toLowerCase().trim();
            const items = (allFetchedExamples || []).filter(ex =>
                !q || ex.name.toLowerCase().includes(q) || (ex.library || '').toLowerCase().includes(q)
            ).slice(0, 80);
            if (!items.length) {
                box.innerHTML = '<div class="px-2 py-3 text-[11px] text-ardTextMuted">No matching examples.</div>';
                return;
            }
            box.innerHTML = '';
            items.forEach(ex => {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = 'w-full px-2 py-1 rounded hover:bg-ardHover text-left transition-colors';
                b.innerHTML = `<div class="text-[11px] text-ardTextMain truncate">${escHtml(ex.name)}</div><div class="text-[10px] text-ardTextMuted truncate">${escHtml(ex.library || 'Built-in')}</div>`;
                b.onclick = () => {
                    switchMainView('view-editor');
                    document.getElementById('selected-example-label').innerText = ex.name;
                    if (ex.path) loadExampleFromPath(ex.path);
                    else if (ex.key) loadExampleSketch(ex.key);
                };
                box.appendChild(b);
            });
        }

        // =====================================================================
        // PROJECT-WIDE SEARCH & REPLACE (across .ino, .h, .cpp)
        // =====================================================================
        const projSearchFlags = { case: false, word: false, regex: false };

        function toggleSearchFlag(flag) {
            projSearchFlags[flag] = !projSearchFlags[flag];
            document.getElementById('sf-' + flag)?.classList.toggle('is-active', projSearchFlags[flag]);
            runProjectSearch();
        }

        function buildProjectSearchRegex(query) {
            if (!query) return null;
            let src = projSearchFlags.regex ? query : query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            if (projSearchFlags.word) src = '\\b' + src + '\\b';
            return new RegExp(src, projSearchFlags.case ? 'g' : 'gi');
        }

        function runProjectSearch() {
            saveCurrentTabBuffer();
            const q = document.getElementById('proj-search-input')?.value || '';
            const resBox = document.getElementById('proj-search-results');
            const sumEl = document.getElementById('proj-search-summary');
            if (!resBox || !sumEl) return;
            if (!q) {
                sumEl.innerText = 'Type to search across .ino, .h, .cpp files.';
                resBox.innerHTML = '';
                return;
            }
            let re;
            try { re = buildProjectSearchRegex(q); }
            catch (err) {
                sumEl.innerText = 'Invalid regex pattern.';
                resBox.innerHTML = '';
                return;
            }
            let totalMatches = 0;
            let fileCount = 0;
            resBox.innerHTML = '';
            Object.entries(sketchFiles).forEach(([fname, content]) => {
                const lines = (content || '').split('\n');
                const fileMatches = [];
                lines.forEach((line, li) => {
                    re.lastIndex = 0;
                    const m = re.exec(line);
                    if (m) fileMatches.push({ line: li, ch: m.index, len: Math.max(1, m[0].length), text: line });
                });
                if (!fileMatches.length) return;
                fileCount++;
                totalMatches += fileMatches.length;
                const hdr = document.createElement('div');
                hdr.className = 'px-1.5 pt-1.5 pb-0.5 text-[11px] font-semibold text-ardTextMain flex items-center justify-between font-mono';
                hdr.innerHTML = `<span class="truncate">${escHtml(fname)}</span><span class="text-[10px] px-1 rounded bg-ardCard border border-ardBorder text-ardTextMuted tabular-nums">${fileMatches.length}</span>`;
                resBox.appendChild(hdr);
                fileMatches.slice(0, 60).forEach(hit => {
                    const row = document.createElement('button');
                    row.type = 'button';
                    row.className = 'w-full px-2 py-1 rounded hover:bg-ardHover text-left font-mono text-[11px] text-ardTextMuted hover:text-ardTextMain flex items-baseline gap-2';
                    row.innerHTML = `<span class="text-[10px] text-ardTeal flex-shrink-0 tabular-nums w-6 text-right">${hit.line + 1}</span><span class="truncate">${escHtml(hit.text.trim() || '(blank line)')}</span>`;
                    row.onclick = () => jumpToFileLine(fname, hit.line, hit.ch, hit.len);
                    resBox.appendChild(row);
                });
            });
            sumEl.innerText = totalMatches ? `${totalMatches} result${totalMatches > 1 ? 's' : ''} in ${fileCount} file${fileCount > 1 ? 's' : ''}` : 'No results found.';
        }

        function replaceAllInProject() {
            const q = document.getElementById('proj-search-input')?.value || '';
            const rep = document.getElementById('proj-replace-input')?.value ?? '';
            if (!q) return showToast('Enter a search query first.', 'info', 2200);
            let re;
            try { re = buildProjectSearchRegex(q); }
            catch (err) { return showToast('Invalid regex pattern.', 'error', 2600); }
            saveCurrentTabBuffer();
            let replaced = 0;
            Object.keys(sketchFiles).forEach(fname => {
                const orig = sketchFiles[fname] || '';
                const next = orig.replace(re, () => { replaced++; return rep; });
                sketchFiles[fname] = next;
                if (fname === activeSketchFile && cmEditor && orig !== next) {
                    cmEditor.setValue(next);
                }
            });
            runProjectSearch();
            showToast(`Replaced ${replaced} occurrence${replaced !== 1 ? 's' : ''} across sketch.`, replaced ? 'success' : 'info', 2600);
        }

        function jumpToFileLine(fname, lineIdx, ch = 0, len = 0) {
            switchMainView('view-editor');
            if (fname === 'OTA_Wrapped.ino') {
                switchEditorTab('tab-wrap');
            } else {
                const matchKey = Object.keys(sketchFiles).find(k => k.toLowerCase() === fname.toLowerCase());
                if (matchKey) selectSketchFileTab(matchKey);
            }
            const ed = (activeEditorPane === 'wrap') ? cmPreviewEditor : cmEditor;
            if (!ed) return;
            setTimeout(() => {
                ed.focus();
                const ln = Math.max(0, Math.min(ed.lineCount() - 1, lineIdx));
                if (len > 0) ed.setSelection({ line: ln, ch: ch }, { line: ln, ch: ch + len });
                else ed.setCursor({ line: ln, ch: ch });
                ed.scrollIntoView({ line: ln, ch: ch }, 80);
                const handle = ed.addLineClass(ln, 'background', 'cm-error-line-bg');
                setTimeout(() => { try { ed.removeLineClass(ln, 'background', 'cm-error-line-bg'); } catch (e) {} }, 1800);
            }, 35);
        }

        // =====================================================================
        // EDITOR TOOLS: AUTO FORMAT (Ctrl+T), COMMENT, MARKDOWN & HTML EXPORT
        // =====================================================================
        function autoFormatActiveCode() {
            const ed = (activeEditorPane === 'wrap') ? cmPreviewEditor : cmEditor;
            if (!ed) return;
            const src = ed.getValue();
            const lines = src.split('\n');
            let indent = 0;
            const out = lines.map(raw => {
                const trimmed = raw.trim();
                if (!trimmed) return '';
                // Preprocessor directives flush left
                if (trimmed.startsWith('#')) return trimmed;
                const startsClose = trimmed.startsWith('}') || trimmed.startsWith(']') || trimmed.startsWith(')');
                const isCase = /^(case\b|default\s*:)/.test(trimmed);
                const isAccess = /^(public|private|protected)\s*:/.test(trimmed);
                let lineIndent = startsClose ? Math.max(0, indent - 1) : indent;
                if (isCase || isAccess) lineIndent = Math.max(0, indent - 1);
                // Count net braces outside strings & single-line comments
                const stripped = trimmed
                    .replace(/\/\/.*$/, '')
                    .replace(/"(?:\\.|[^"\\])*"/g, '')
                    .replace(/'(?:\\.|[^'\\])*'/g, '');
                let delta = 0;
                for (let i = 0; i < stripped.length; i++) {
                    if (stripped[i] === '{') delta++;
                    else if (stripped[i] === '}') delta--;
                }
                indent = Math.max(0, indent + delta);
                return '  '.repeat(lineIndent) + trimmed;
            });
            const formatted = out.join('\n');
            if (formatted !== src) {
                const cur = ed.getCursor();
                ed.operation(() => {
                    ed.replaceRange(formatted, { line: 0, ch: 0 }, { line: ed.lastLine(), ch: ed.getLine(ed.lastLine()).length });
                    ed.setCursor(Math.min(cur.line, ed.lastLine()), cur.ch);
                });
                showToast('Code auto-formatted.', 'success', 1800);
            } else {
                showToast('Code is already neatly formatted.', 'info', 1600);
            }
        }

        function toggleActiveComment() {
            const ed = (activeEditorPane === 'wrap') ? cmPreviewEditor : cmEditor;
            if (ed) { ed.focus(); ed.execCommand('toggleComment'); }
        }

        function copyCodeAsMarkdown() {
            const ed = (activeEditorPane === 'wrap') ? cmPreviewEditor : cmEditor;
            if (!ed) return;
            const md = '```cpp\n' + ed.getValue() + '\n```';
            navigator.clipboard.writeText(md);
            showToast('Copied code formatted as Markdown.', 'success', 2200);
        }

        function copyCodeAsHtml() {
            const ed = (activeEditorPane === 'wrap') ? cmPreviewEditor : cmEditor;
            if (!ed) return;
            const html = '<pre><code class="language-cpp">' + escHtml(ed.getValue()) + '</code></pre>';
            navigator.clipboard.writeText(html);
            showToast('Copied code formatted as HTML.', 'success', 2200);
        }

        function updateWifiToolbarBadge() {
            const ssid = (document.getElementById('top-wifi-ssid')?.value || '').trim();
            const badge = document.getElementById('wifi-ssid-badge');
            const ico = document.getElementById('wifi-toolbar-icon');
            if (badge) badge.innerText = ssid ? ssid : 'Wi-Fi';
            if (ico) ico.className = 'ph-bold ph-wifi-high text-sm ' + (ssid ? 'text-ardTeal' : 'text-ardTextMuted');
        }

        function updateBreadcrumb() {
            const bf = document.getElementById('breadcrumb-file');
            const bb = document.getElementById('breadcrumb-board');
            const sel = document.getElementById('board-selector');
            if (bf) bf.innerText = (activeEditorPane === 'wrap') ? 'OTA_Wrapped.ino' : (activeSketchFile || 'Sketch.ino');
            if (bb && sel) bb.innerText = sel.options[sel.selectedIndex]?.text || sel.value;
        }

        function openSerialMonitorPanel() {
            if (isPanelCollapsed) toggleBottomPanelCollapse();
            switchPanelTab('panel-serial');
        }

        function openSerialPlotterPanel() {
            if (isPanelCollapsed) toggleBottomPanelCollapse();
            switchPanelTab('panel-plotter');
            setTimeout(() => drawSerialPlotter(), 30);
        }


        // --- EXAMPLES SEARCH & POPULATION ---
        let examplesLoading = false;
        function populateLibraryExamples() {
            const builtinExamples = [
                { library: 'Built-in', name: 'Blink LED', key: 'blink' },
                { library: 'Built-in', name: 'WiFi Scanner', key: 'wifi_scan' },
                { library: 'Built-in', name: 'HTTP REST Client', key: 'http_client' },
                { library: 'Built-in', name: 'Analog Sensor Read', key: 'sensor' },
                { library: 'Built-in', name: 'ESP32 Deep Sleep', key: 'deep_sleep' }
            ];
            if (!allFetchedExamples || allFetchedExamples.length === 0) {
                allFetchedExamples = builtinExamples;
                renderExamples(allFetchedExamples);
            }
            if (examplesLoading) return;
            examplesLoading = true;
            const sBox = document.getElementById('explorer-examples-list');
            if (sBox && allFetchedExamples.length <= builtinExamples.length) {
                const note = document.createElement('div');
                note.className = 'px-2 py-1 text-[10px] text-ardTextMuted italic';
                note.textContent = 'Loading library examples...';
                sBox.appendChild(note);
            }
            fetch('/api/lib/examples')
                .then(r => r.json())
                .then(data => {
                    examplesLoading = false;
                    const customExamples = (data.examples || []).map(ex => ({
                        library: ex.library, name: ex.name, path: ex.path
                    }));
                    allFetchedExamples = [...builtinExamples, ...customExamples];
                    renderExamples(allFetchedExamples);
                })
                .catch(err => {
                    examplesLoading = false;
                    console.error('Failed to load library examples:', err);
                    allFetchedExamples = builtinExamples;
                    renderExamples(allFetchedExamples);
                });
        }
        
        function renderExamples(examples) {
            if (typeof renderSidebarExamples === 'function') {
                renderSidebarExamples(document.getElementById('sidebar-example-filter')?.value || '');
            }
            const container = document.getElementById('example-options-container');
            if (!container) return;
            container.innerHTML = '';
        
            if (examples.length === 0) {
                container.innerHTML = '<div class="text-ardTextMuted text-center py-2 text-xs">No examples found</div>';
                return;
            }
        
            examples.forEach(ex => {
                const opt = document.createElement('div');
                opt.className = 'p-2 rounded-lg hover:bg-ardHover cursor-pointer flex flex-col transition-colors border border-transparent hover:border-ardBorder';
                opt.onclick = () => {
                    document.getElementById('selected-example-label').innerText = `${ex.name}`;
                    closeAllMenus();
                    if (ex.path) loadExampleFromPath(ex.path);
                    else if (ex.key) loadExampleSketch(ex.key);
                };
                opt.innerHTML = `
                    <div class="text-white font-medium truncate">${escHtml(ex.name)}</div>
                    <div class="text-[10px] text-ardTeal truncate">${escHtml(ex.library)}</div>
                `;
                container.appendChild(opt);
            });
        }
        
        function filterExamples() {
            const query = (document.getElementById('example-search-input').value || '').toLowerCase().trim();
            const filtered = allFetchedExamples.filter(ex => 
                ex.name.toLowerCase().includes(query) || ex.library.toLowerCase().includes(query)
            );
            renderExamples(filtered);
        }
        
        // --- MULTI-FILE SKETCH TABS (.ino + .h + .cpp) & EDITOR ACTIONS ---
        let sketchFiles = { "Sketch.ino": "" };
        let primarySketchFile = "Sketch.ino";
        let activeSketchFile = "Sketch.ino";

        function getPrimarySketchFilename() {
            if (primarySketchFile && Object.prototype.hasOwnProperty.call(sketchFiles, primarySketchFile)) {
                return primarySketchFile;
            }
            const keys = Object.keys(sketchFiles || {});
            const ino = keys.find(k => /\.(ino|pde)$/i.test(k));
            return ino || keys[0] || "Sketch.ino";
        }

        function initSketchFiles() {
            const mainFile = getPrimarySketchFilename();
            if (cmEditor) {
                sketchFiles[mainFile] = cmEditor.getValue();
            }
            primarySketchFile = mainFile;
            activeSketchFile = mainFile;
            renderSketchFileTabs();
        }

        function saveCurrentTabBuffer() {
            if (cmEditor && activeSketchFile && Object.prototype.hasOwnProperty.call(sketchFiles, activeSketchFile)) {
                sketchFiles[activeSketchFile] = cmEditor.getValue();
            }
        }

        function getPrimaryInoCode() {
            saveCurrentTabBuffer();
            const mainFile = getPrimarySketchFilename();
            return sketchFiles[mainFile] || (cmEditor ? cmEditor.getValue() : "");
        }

        function getExtraSketchFiles() {
            saveCurrentTabBuffer();
            const mainFile = getPrimarySketchFilename();
            const extra = {};
            Object.entries(sketchFiles).forEach(([fname, content]) => {
                if (fname !== mainFile) extra[fname] = content;
            });
            return extra;
        }

        function renderSketchFileTabs() {
            const container = document.getElementById('sketch-file-tabs');
            if (!container) return;
            container.innerHTML = '';
            const isWrapVisible = !document.getElementById('tab-wrap').classList.contains('view-hidden');
            const mainFile = getPrimarySketchFilename();

            Object.keys(sketchFiles).forEach(fname => {
                const isActive = (!isWrapVisible && fname === activeSketchFile);
                const btn = document.createElement('button');
                btn.className = 'editor-tab flex-shrink-0 ' +
                    (isActive ? 'text-ardTextMain border-b-ardTeal bg-ardPanel' : 'text-ardTextMuted hover:text-ardTextMain border-b-transparent bg-transparent');
                const icon = /\.(ino|pde)$/i.test(fname) ? 'ph-file-code text-ardTeal' : 'ph-file-cpp text-cyan-400';
                btn.innerHTML = `<i class="ph-bold ${icon}"></i> <span>${escHtml(fname)}</span>`;
                btn.onclick = () => selectSketchFileTab(fname);

                if (fname !== mainFile) {
                    const renameIcon = document.createElement('i');
                    renameIcon.className = 'ph-bold ph-pencil-simple text-[10px] text-ardTextMuted hover:text-ardTeal ml-1 p-0.5 rounded';
                    renameIcon.title = `Rename ${fname}`;
                    renameIcon.onclick = (e) => {
                        e.stopPropagation();
                        renameSketchFileTab(fname);
                    };
                    btn.appendChild(renameIcon);

                    const closeIcon = document.createElement('i');
                    closeIcon.className = 'ph-bold ph-x text-[10px] text-ardTextMuted hover:text-rose-400 ml-0.5 p-0.5 rounded';
                    closeIcon.title = `Delete ${fname}`;
                    closeIcon.onclick = (e) => {
                        e.stopPropagation();
                        deleteSketchFileTab(fname);
                    };
                    btn.appendChild(closeIcon);
                }
                container.appendChild(btn);
            });
            if (typeof renderExplorerFiles === 'function') renderExplorerFiles();
            if (typeof updateBreadcrumb === 'function') updateBreadcrumb();
        }

        function selectSketchFileTab(fname, skipSave = false) {
            if (!Object.prototype.hasOwnProperty.call(sketchFiles, fname)) return;
            if (!skipSave) saveCurrentTabBuffer();
            activeSketchFile = fname;
            activeEditorPane = 'raw';
            document.getElementById('tab-wrap').classList.add('view-hidden');
            document.getElementById('tab-raw').classList.remove('view-hidden');
            const wrapBtn = document.getElementById('btn-tab-wrap');
            if (wrapBtn) {
                wrapBtn.classList.remove('text-white', 'border-ardTeal', 'bg-ardPanel/60');
                wrapBtn.classList.add('text-ardTextMuted', 'border-transparent');
            }
            if (cmEditor) {
                _suppressDirtyTracking = true;
                try {
                    cmEditor.setValue(sketchFiles[fname] || "");
                } finally {
                    _suppressDirtyTracking = false;
                }
                setTimeout(() => {
                    cmEditor.refresh();
                    updateStatusBarForEditor(cmEditor);
                }, 15);
            }
            renderSketchFileTabs();
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }

        function promptNewSketchFile() {
            let name = prompt("Enter file name to add to this sketch folder (e.g. config.h, sensors.h, helpers.cpp):", "config.h");
            if (!name || !name.trim()) return;
            name = name.trim().replace(/[^A-Za-z0-9_.-]/g, '_');
            if (!/\.(h|hpp|cpp|c|ino)$/i.test(name)) {
                name += ".h";
            }
            if (Object.prototype.hasOwnProperty.call(sketchFiles, name)) {
                selectSketchFileTab(name);
                return;
            }
            saveCurrentTabBuffer();
            const mainFile = getPrimarySketchFilename();
            if (name.toLowerCase().endsWith('.h') || name.toLowerCase().endsWith('.hpp')) {
                const guard = name.toUpperCase().replace(/[^A-Z0-9]/g, '_') + '_';
                sketchFiles[name] = `#ifndef ${guard}\n#define ${guard}\n\n#include <Arduino.h>\n\n// Add your header declarations & constants here\n\n#endif // ${guard}\n`;
                const inc = `#include "${name}"`;
                if (!(sketchFiles[mainFile] || "").includes(inc)) {
                    sketchFiles[mainFile] = inc + "\n" + (sketchFiles[mainFile] || "");
                }
            } else {
                sketchFiles[name] = `#include <Arduino.h>\n\n// ${name}\n`;
            }
            selectSketchFileTab(name);
            setUnsavedChanges(true);
            logToOutput(`[File] Created '${name}' tab in sketch folder.`);
        }

        function renameSketchFileTab(oldName) {
            if (oldName === getPrimarySketchFilename()) return;
            let newName = prompt(`Rename '${oldName}' to:`, oldName);
            if (!newName || !newName.trim() || newName.trim() === oldName) return;
            newName = newName.trim().replace(/[^A-Za-z0-9_.-]/g, '_');
            if (!/\.(h|hpp|cpp|c|ino)$/i.test(newName)) newName += ".h";
            if (Object.prototype.hasOwnProperty.call(sketchFiles, newName)) {
                return alert(`A file named '${newName}' already exists in this sketch.`);
            }
            saveCurrentTabBuffer();
            sketchFiles[newName] = sketchFiles[oldName];
            delete sketchFiles[oldName];
            if (activeSketchFile === oldName) activeSketchFile = newName;
            renderSketchFileTabs();
            setUnsavedChanges(true);
            logToOutput(`[File] Renamed '${oldName}' to '${newName}'.`);
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }

        function deleteSketchFileTab(fname) {
            const mainFile = getPrimarySketchFilename();
            if (fname === mainFile) return;
            if (!confirm(`Delete '${fname}' from this sketch?`)) return;
            delete sketchFiles[fname];
            setUnsavedChanges(true);
            if (activeSketchFile === fname) {
                selectSketchFileTab(mainFile, true);
                return;
            }
            renderSketchFileTabs();
            logToOutput(`[File] Removed '${fname}' from sketch folder.`);
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }

        function newSketch() {
            if (confirm("Reset editor to empty starter sketch? (Clears extra tabs)")) {
                const starter = `void setup() {\n  Serial.begin(115200);\n  Serial.println("AirLift Sketch Initialized");\n}\n\nvoid loop() {\n  delay(1000);\n}`;
                sketchFiles = { "Sketch.ino": starter };
                primarySketchFile = "Sketch.ino";
                activeSketchFile = "Sketch.ino";
                previewEdited = false;
                useEditedPreview = false;
                updatePreviewBadgeUI();
                workspaceProjectName = "AirLiftSketch";
                workspaceProjectPath = "";
                selectSketchFileTab("Sketch.ino", true);
                setUnsavedChanges(false);
                logToOutput("[File] Created new starter sketch.");
                scheduleWorkspaceAutosave();
            }
        }

        function copyEditorCode() {
            navigator.clipboard.writeText(cmEditor.getValue());
            logToOutput(`[File] Copied ${activeSketchFile} to clipboard.`);
        }

        function replaceSketchWithFiles(filesObj, mainFile, label) {
            const entries = Object.entries(filesObj || {});
            if (!entries.length) return;
            const ordered = {};
            const resolvedMain = (mainFile && Object.prototype.hasOwnProperty.call(filesObj, mainFile))
                ? mainFile
                : (entries.find(([k]) => /\.(ino|pde)$/i.test(k))?.[0] || entries[0][0]);
            ordered[resolvedMain] = filesObj[resolvedMain];
            entries.forEach(([k, v]) => {
                if (k !== resolvedMain) ordered[k] = v;
            });
            sketchFiles = ordered;
            primarySketchFile = resolvedMain;
            activeSketchFile = resolvedMain;
            previewEdited = false;
            useEditedPreview = false;
            updatePreviewBadgeUI();
            selectSketchFileTab(resolvedMain, true);
            setUnsavedChanges(false);
            const fnames = Object.keys(sketchFiles);
            logToOutput(`[File] Loaded ${label} (${fnames.length} file${fnames.length > 1 ? 's' : ''}: ${fnames.join(', ')}).`);
            showToast(`Loaded ${fnames.length} file${fnames.length > 1 ? 's' : ''}: ${resolvedMain}`, 'success', 2200);
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }

        function loadExampleSketch(key) {
            if (EXAMPLE_SKETCHES[key]) {
                const nameMap = {
                    blink: 'Blink.ino',
                    wifi_scan: 'WiFi_Scanner.ino',
                    http_client: 'HTTP_Client.ino',
                    sensor: 'Analog_Sensor.ino',
                    deep_sleep: 'Deep_Sleep.ino'
                };
                const fname = nameMap[key] || `${key}.ino`;
                replaceSketchWithFiles({ [fname]: EXAMPLE_SKETCHES[key] }, fname, `example sketch '${key}'`);
            }
        }

        function loadExampleFromPath(path) {
            fetch('/api/lib/example/content', {
                method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: path})
            })
            .then(r => r.json()).then(data => {
                if (data.files && typeof data.files === 'object' && Object.keys(data.files).length > 0) {
                    replaceSketchWithFiles(data.files, data.main_file, 'example folder');
                } else if (data.code) {
                    const fname = data.main_file || 'Sketch.ino';
                    replaceSketchWithFiles({ [fname]: data.code }, fname, 'library example');
                } else {
                    showToast("Failed to load example: " + (data.error || "Unknown error"), 'error');
                }
            })
            .catch(err => {
                showToast("Failed to load example: " + err, 'error');
            });
        }
        
        function setPreviewCodeContent(text, isGenerated) {
            previewSuppressDirty = true;
            if (cmPreviewEditor) {
                const cursor = cmPreviewEditor.getCursor();
                cmPreviewEditor.setValue(text);
                try { cmPreviewEditor.setCursor(cursor); } catch (e) {}
                setTimeout(() => cmPreviewEditor.refresh(), 20);
            } else {
                const ta = document.getElementById('preview-textarea');
                if (ta) ta.value = text;
            }
            if (isGenerated) {
                previewLastGenerated = text;
                previewEdited = false;
                useEditedPreview = false;
            }
            previewSuppressDirty = false;
            updatePreviewBadgeUI();
        }

        function fetchPreview(forceReset) {
            if (previewEdited && !forceReset) {
                updatePreviewBadgeUI();
                if (cmPreviewEditor) setTimeout(() => cmPreviewEditor.refresh(), 20);
                return;
            }
            const rawCode = getPrimaryInoCode();
            const payload = {
                ssid: document.getElementById('top-wifi-ssid').value,
                pass: document.getElementById('top-wifi-pass').value,
                api_url: NGROK_API_URL, 
                topic: currentTopic, 
                code: rawCode,
                extra_files: getExtraSketchFiles(),
                runtime_config: readRuntimeConfigFromUI(),
                fqbn: document.getElementById('prov_board_selector').value
            };
            previewSuppressDirty = true;
            if (cmPreviewEditor) cmPreviewEditor.setValue("// Generating smart OTA C++ preview...");
            previewSuppressDirty = false;
            fetch('/preview', { 
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) 
            })
            .then(res => res.json())
            .then(data => {
                setPreviewCodeContent(data.code || '// Empty preview', true);
                if (forceReset) showToast('Preview regenerated from Sketch.ino.', 'success', 2400);
            })
            .catch(err => {
                setPreviewCodeContent("// Error generating preview: " + err, false);
                showToast('Failed to generate preview: ' + err, 'error');
            });
        }

        async function refreshPreviewClicked() {
            if (previewEdited) {
                const ok = await uiConfirm({
                    title: 'Reset Custom Preview Edits?',
                    message: 'Regenerating OTA_Wrapped.ino from Sketch.ino will discard your custom edits inside the preview editor.',
                    confirmText: 'Reset & Regenerate',
                    danger: true
                });
                if (!ok) return;
            }
            fetchPreview(true);
        }

        function openEditorFind() {
            const ed = (activeEditorPane === 'wrap' && cmPreviewEditor) ? cmPreviewEditor : cmEditor;
            if (!ed) return;
            ed.focus();
            if (ed.execCommand) ed.execCommand('find');
        }

        function openPreviewFind() {
            if (!cmPreviewEditor) return;
            cmPreviewEditor.focus();
            if (cmPreviewEditor.execCommand) cmPreviewEditor.execCommand('find');
        }

        function copyPreviewCode() {
            const code = cmPreviewEditor ? cmPreviewEditor.getValue() : (document.getElementById('preview-textarea')?.value || '');
            navigator.clipboard.writeText(code);
            showToast('Copied OTA_Wrapped.ino to clipboard.', 'success', 2200);
            logToOutput('[File] Copied OTA_Wrapped.ino to clipboard.');
        }

        function copyActiveEditorCode() {
            if (activeEditorPane === 'wrap') return copyPreviewCode();
            copyEditorCode();
            showToast(`Copied ${activeSketchFile} to clipboard.`, 'success', 2200);
        }

        function toggleActiveWordWrap() {
            if (activeEditorPane === 'wrap' && cmPreviewEditor) {
                previewWordWrap = !previewWordWrap;
                cmPreviewEditor.setOption('lineWrapping', previewWordWrap);
                showToast(`Preview word wrap ${previewWordWrap ? 'enabled' : 'disabled'}.`, 'info', 1800);
            } else if (cmEditor) {
                editorWordWrap = !editorWordWrap;
                cmEditor.setOption('lineWrapping', editorWordWrap);
                showToast(`Word wrap ${editorWordWrap ? 'enabled' : 'disabled'}.`, 'info', 1800);
            }
            const btn = document.getElementById('btn-toggle-wrap-active');
            const active = (activeEditorPane === 'wrap') ? previewWordWrap : editorWordWrap;
            if (btn) btn.className = 'w-6 h-6 rounded text-xs flex items-center justify-center transition-colors ' +
                (active ? 'bg-ardTeal/20 text-ardTeal' : 'bg-transparent hover:bg-ardHover text-ardTextMuted hover:text-ardTextMain');
        }
        
        function buildPayload(extra) {
            const codeVal = getPrimaryInoCode();
            const extraFiles = getExtraSketchFiles();
            const base = {
                ssid: document.getElementById('top-wifi-ssid').value,
                pass: document.getElementById('top-wifi-pass').value,
                api_url: NGROK_API_URL,
                topic: currentTopic,
                code: codeVal,
                extra_files: extraFiles,
                runtime_config: readRuntimeConfigFromUI(),
                fqbn: document.getElementById('prov_board_selector').value,
                update_wifi: Boolean(document.getElementById('opt-update-wifi-ota')?.checked)
            };
            if (previewEdited && useEditedPreview && cmPreviewEditor) {
                base.use_custom_wrapped = true;
                base.wrapped_code = cmPreviewEditor.getValue();
            }
            return Object.assign(base, extra || {});
        }

        // =====================================================================
        // WORKSPACE AUTO-SAVE, RESTORE & SAVE/OPEN PROJECT FOLDER
        // =====================================================================
        let workspaceProjectName = "AirLiftSketch";
        let workspaceProjectPath = "";
        let _workspaceAutosaveTimer = null;
        let _workspaceRestoring = false;
        let _workspaceReady = false;

        function setAutosaveStatus(stateText, isBusy) {
            const el = document.getElementById('sb-autosave-status');
            if (!el) return;
            el.textContent = stateText;
            el.className = 'sb-item hidden sm:inline-flex ' + (isBusy ? 'text-ardTeal' : 'text-ardTextMuted');
        }

        function buildWorkspaceSnapshot() {
            saveCurrentTabBuffer();
            const activeEd = (activeEditorPane === 'wrap' && cmPreviewEditor) ? cmPreviewEditor : cmEditor;
            const cur = activeEd ? activeEd.getCursor() : { line: 0, ch: 0 };
            const boardSel = document.getElementById('board-selector');
            const filesCopy = Object.assign({}, sketchFiles);
            const mainFile = getPrimarySketchFilename();
            if (!Object.keys(filesCopy).length) {
                filesCopy["Sketch.ino"] = cmEditor ? cmEditor.getValue() : "";
            }
            return {
                version: 1,
                project_name: workspaceProjectName || "AirLiftSketch",
                project_path: workspaceProjectPath || "",
                primary_file: mainFile,
                active_file: activeSketchFile || mainFile,
                active_editor_tab: (activeEditorPane === 'wrap') ? 'tab-wrap' : 'tab-code',
                files: filesCopy,
                use_edited_preview: Boolean(previewEdited && useEditedPreview),
                edited_preview_code: (previewEdited && cmPreviewEditor) ? cmPreviewEditor.getValue() : "",
                board_fqbn: boardSel ? boardSel.value : 'esp32:esp32:esp32',
                cursor: { line: cur.line || 0, ch: cur.ch || 0 },
                runtime_config: readRuntimeConfigFromUI()
            };
        }

        function scheduleWorkspaceAutosave(immediate) {
            if (_workspaceRestoring || !_workspaceReady) return;
            setAutosaveStatus('Saving...', true);
            if (_workspaceAutosaveTimer) {
                clearTimeout(_workspaceAutosaveTimer);
                _workspaceAutosaveTimer = null;
            }
            if (immediate) {
                flushWorkspaceAutosave(false);
                return;
            }
            _workspaceAutosaveTimer = setTimeout(() => {
                _workspaceAutosaveTimer = null;
                flushWorkspaceAutosave(false);
            }, 1000);
        }

        function flushWorkspaceAutosave(useBeacon) {
            if (_workspaceRestoring || !_workspaceReady) return;
            if (_workspaceAutosaveTimer) {
                clearTimeout(_workspaceAutosaveTimer);
                _workspaceAutosaveTimer = null;
            }
            let payload;
            try {
                payload = buildWorkspaceSnapshot();
            } catch (e) {
                return;
            }
            const jsonBody = JSON.stringify(payload);
            const url = '/api/workspace/autosave';
            if (useBeacon && typeof navigator !== 'undefined' && navigator.sendBeacon) {
                try {
                    const blob = new Blob([jsonBody], { type: 'application/json' });
                    const sent = navigator.sendBeacon(withSessionToken(url), blob);
                    if (sent) {
                        setAutosaveStatus('Saved', false);
                        return;
                    }
                } catch (e) {}
            }
            try {
                fetch(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: jsonBody,
                    keepalive: Boolean(useBeacon)
                })
                .then(r => r.json())
                .then(res => {
                    if (res && res.ok) setAutosaveStatus('Saved', false);
                    else setAutosaveStatus('Save err', false);
                })
                .catch(() => setAutosaveStatus('Save err', false));
            } catch (e) {}
        }

        function applyWorkspaceSnapshot(ws) {
            if (!ws || !ws.files || typeof ws.files !== 'object') return false;
            const keys = Object.keys(ws.files);
            if (!keys.length) return false;
            _workspaceRestoring = true;
            try {
                workspaceProjectName = ws.project_name || "AirLiftSketch";
                workspaceProjectPath = ws.project_path || "";
                const ordered = {};
                const mainFile = (ws.primary_file && Object.prototype.hasOwnProperty.call(ws.files, ws.primary_file))
                    ? ws.primary_file
                    : (keys.find(k => /\.(ino|pde)$/i.test(k)) || keys[0]);
                ordered[mainFile] = String(ws.files[mainFile] ?? "");
                keys.forEach(k => {
                    if (k !== mainFile) ordered[k] = String(ws.files[k] ?? "");
                });
                sketchFiles = ordered;
                primarySketchFile = mainFile;
                const activeFile = (ws.active_file && Object.prototype.hasOwnProperty.call(ordered, ws.active_file))
                    ? ws.active_file
                    : mainFile;
                activeSketchFile = activeFile;

                if (ws.board_fqbn && typeof syncBoardSelectors === 'function') {
                    syncBoardSelectors(ws.board_fqbn);
                }
                if (ws.runtime_config && typeof writeRuntimeConfigToUI === 'function') {
                    writeRuntimeConfigToUI(ws.runtime_config);
                }

                if (ws.edited_preview_code && cmPreviewEditor) {
                    previewSuppressDirty = true;
                    cmPreviewEditor.setValue(String(ws.edited_preview_code));
                    previewSuppressDirty = false;
                    previewEdited = true;
                    useEditedPreview = Boolean(ws.use_edited_preview);
                } else {
                    previewEdited = false;
                    useEditedPreview = false;
                }
                updatePreviewBadgeUI();

                if (cmEditor) {
                    cmEditor.setValue(sketchFiles[activeFile] || "");
                }

                const wantWrap = (ws.active_editor_tab === 'tab-wrap');
                if (wantWrap && cmPreviewEditor) {
                    activeEditorPane = 'wrap';
                    document.getElementById('tab-raw')?.classList.add('view-hidden');
                    document.getElementById('tab-wrap')?.classList.remove('view-hidden');
                    const wrapBtn = document.getElementById('btn-tab-wrap');
                    if (wrapBtn) {
                        wrapBtn.classList.remove('text-ardTextMuted', 'border-transparent');
                        wrapBtn.classList.add('text-white', 'border-ardTeal', 'bg-ardPanel/60');
                    }
                    if (!ws.edited_preview_code && typeof fetchPreview === 'function') {
                        fetchPreview(false);
                    }
                } else {
                    activeEditorPane = 'raw';
                    document.getElementById('tab-wrap')?.classList.add('view-hidden');
                    document.getElementById('tab-raw')?.classList.remove('view-hidden');
                    const wrapBtn = document.getElementById('btn-tab-wrap');
                    if (wrapBtn) {
                        wrapBtn.classList.remove('text-white', 'border-ardTeal', 'bg-ardPanel/60');
                        wrapBtn.classList.add('text-ardTextMuted', 'border-transparent');
                    }
                }

                renderSketchFileTabs();
                updateBreadcrumb();
                renderExplorerFiles();

                const cur = (ws.cursor && typeof ws.cursor === 'object') ? ws.cursor : null;
                setTimeout(() => {
                    const ed = (activeEditorPane === 'wrap' && cmPreviewEditor) ? cmPreviewEditor : cmEditor;
                    if (ed) {
                        ed.refresh();
                        if (cur) {
                            const maxLine = Math.max(0, ed.lineCount() - 1);
                            const ln = Math.max(0, Math.min(maxLine, parseInt(cur.line, 10) || 0));
                            const ch = Math.max(0, parseInt(cur.ch, 10) || 0);
                            ed.setCursor({ line: ln, ch: ch });
                            ed.scrollIntoView({ line: ln, ch: ch }, 60);
                        }
                        updateStatusBarForEditor(ed);
                    }
                }, 40);
                setAutosaveStatus('Saved', false);
                setUnsavedChanges(false);
                return true;
            } finally {
                _workspaceRestoring = false;
            }
        }

        async function _pickProjectFolder(title) {
            if (window.pywebview && window.pywebview.api && window.pywebview.api.choose_folder) {
                try {
                    const p = await window.pywebview.api.choose_folder(workspaceProjectPath || "");
                    if (p) return String(p);
                    return "";
                } catch (e) {}
            }
            const fallback = prompt(title, workspaceProjectPath || "");
            return (fallback || "").trim();
        }

        async function saveProjectFolder() {
            const folderPath = await _pickProjectFolder("Enter folder path to save sketch files:");
            if (!folderPath) return;
            saveCurrentTabBuffer();
            try {
                const resp = await fetch('/api/workspace/save_folder', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        folder_path: folderPath,
                        project_name: workspaceProjectName,
                        files: sketchFiles
                    })
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    return showToast(data.error || 'Failed to save project folder.', 'error', 3600);
                }
                workspaceProjectPath = data.folder_path || folderPath;
                workspaceProjectName = data.project_name || workspaceProjectName;
                setUnsavedChanges(false);
                scheduleWorkspaceAutosave(true);
                showToast(`Saved ${data.saved_files.length} file(s) to ${workspaceProjectName}`, 'success', 2800);
                logToOutput(`[File] Saved project folder: ${workspaceProjectPath}`);
            } catch (e) {
                showToast('Failed to save project folder: ' + e, 'error', 3600);
            }
        }

        async function saveManualWorkspace() {
            saveCurrentTabBuffer();
            let payload;
            try {
                payload = buildWorkspaceSnapshot();
                await fetch('/api/workspace/autosave', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                if (workspaceProjectPath) {
                    await fetch('/api/workspace/save_folder', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            folder_path: workspaceProjectPath,
                            project_name: workspaceProjectName,
                            files: sketchFiles
                        })
                    });
                }
                setAutosaveStatus('Saved', false);
                setUnsavedChanges(false);
            } catch (e) {}
        }

        function showUnsavedCloseModal() {
            const dlg = document.getElementById('unsaved-close-dialog');
            if (!dlg || typeof dlg.showModal !== 'function') {
                if (window.pywebview && window.pywebview.api && window.pywebview.api.force_close_window) {
                    window.pywebview.api.force_close_window();
                }
                return;
            }
            if (!dlg.open) dlg.showModal();
        }
        window.showUnsavedCloseModal = showUnsavedCloseModal;

        async function unsavedCloseSave() {
            const saveBtn = document.getElementById('unsaved-close-save');
            const discardBtn = document.getElementById('unsaved-close-discard');
            if (saveBtn) saveBtn.disabled = true;
            if (discardBtn) discardBtn.disabled = true;
            try {
                await saveManualWorkspace();
            } finally {
                const dlg = document.getElementById('unsaved-close-dialog');
                if (dlg && dlg.open) dlg.close();
                if (saveBtn) saveBtn.disabled = false;
                if (discardBtn) discardBtn.disabled = false;
                if (window.pywebview && window.pywebview.api && window.pywebview.api.force_close_window) {
                    window.pywebview.api.force_close_window();
                }
            }
        }

        function unsavedCloseDiscard() {
            _skipBeforeUnloadAutosave = true;
            setUnsavedChanges(false);
            const dlg = document.getElementById('unsaved-close-dialog');
            if (dlg && dlg.open) dlg.close();
            if (window.pywebview && window.pywebview.api && window.pywebview.api.force_close_window) {
                window.pywebview.api.force_close_window();
            }
        }

        function unsavedCloseCancel() {
            const dlg = document.getElementById('unsaved-close-dialog');
            if (dlg && dlg.open) dlg.close();
            if (window.pywebview && window.pywebview.api && window.pywebview.api.cancel_close_prompt) {
                Promise.resolve(window.pywebview.api.cancel_close_prompt()).catch(() => {});
            }
        }

        async function openProjectFolder() {
            const folderPath = await _pickProjectFolder("Enter sketch folder path to open:");
            if (!folderPath) return;
            try {
                const resp = await fetch('/api/workspace/open_folder', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ folder_path: folderPath })
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    return showToast(data.error || 'Failed to open project folder.', 'error', 3600);
                }
                workspaceProjectPath = data.folder_path || folderPath;
                workspaceProjectName = data.project_name || workspaceProjectName;
                replaceSketchWithFiles(data.files, data.main_file, `folder '${workspaceProjectName}'`);
                scheduleWorkspaceAutosave(true);
            } catch (e) {
                showToast('Failed to open project folder: ' + e, 'error', 3600);
            }
        }

        // =====================================================================
        // 5-SLOT MODULAR RUNTIME PROFILE (v5)
        // =====================================================================
        const DEFAULT_RUNTIME_CONFIG = {
            connectivity_mode: 'auto',
            offline_boot_mode: 'instant',
            ping_mode: 'interval',
            ping_value: 30,
            ping_unit: 'seconds',
            deep_sleep: false,
            enable_lan_ota: true,
            enable_cloud_ota: true,
            enable_lan_serial: false,
            enable_wan_serial: false,
            led_enabled: true,
            led_pin: 'auto',
            led_active_low: 'auto'
        };
        let currentRuntimeConfig = Object.assign({}, DEFAULT_RUNTIME_CONFIG);
        let _rtAnalyzeTimer = null;

        function readRuntimeConfigFromUI() {
            const cm = document.getElementById('rt-connectivity-mode');
            if (!cm) return Object.assign({}, currentRuntimeConfig);
            const bootRadio = document.querySelector('input[name="rt-boot-mode"]:checked');
            const cfg = {
                connectivity_mode: cm.value || 'auto',
                offline_boot_mode: bootRadio ? bootRadio.value : 'instant',
                ping_mode: document.getElementById('rt-ping-none')?.checked ? 'none' : 'interval',
                ping_value: Math.max(1, parseInt(document.getElementById('rt-ping-value')?.value || '30', 10) || 30),
                ping_unit: document.getElementById('rt-ping-unit')?.value || 'seconds',
                deep_sleep: Boolean(document.getElementById('rt-deep-sleep')?.checked),
                enable_lan_ota: Boolean(document.getElementById('rt-enable-lan')?.checked),
                enable_cloud_ota: Boolean(document.getElementById('rt-enable-cloud')?.checked),
                enable_lan_serial: Boolean(document.getElementById('rt-enable-lan-serial')?.checked),
                enable_wan_serial: Boolean(document.getElementById('rt-enable-wan-serial')?.checked),
                led_enabled: Boolean(document.getElementById('rt-led-enabled')?.checked),
                led_pin: (document.getElementById('rt-led-pin')?.value || 'auto').trim() || 'auto',
                led_active_low: 'auto'
            };
            currentRuntimeConfig = cfg;
            return cfg;
        }

        function writeRuntimeConfigToUI(raw) {
            const cfg = Object.assign({}, DEFAULT_RUNTIME_CONFIG, raw || {});
            currentRuntimeConfig = cfg;
            const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
            const setChk = (id, v) => { const el = document.getElementById(id); if (el) el.checked = !!v; };
            setVal('rt-connectivity-mode', cfg.connectivity_mode);
            const r = document.querySelector(`input[name="rt-boot-mode"][value="${cfg.offline_boot_mode}"]`);
            if (r) r.checked = true;
            setChk('rt-ping-none', cfg.ping_mode === 'none');
            setVal('rt-ping-value', cfg.ping_value);
            setVal('rt-ping-unit', cfg.ping_unit);
            setChk('rt-deep-sleep', cfg.deep_sleep);
            setChk('rt-enable-lan', cfg.enable_lan_ota);
            setChk('rt-enable-cloud', cfg.enable_cloud_ota);
            setChk('rt-enable-lan-serial', cfg.enable_lan_serial);
            setChk('rt-enable-wan-serial', cfg.enable_wan_serial);
            setChk('rt-led-enabled', cfg.led_enabled);
            setVal('rt-led-pin', cfg.led_pin || 'auto');
            _updateRuntimeConditionalRows(cfg);
            refreshRuntimeAnalysis();
        }

        function _updateRuntimeConditionalRows(cfg, effectiveConn) {
            const pingRow = document.getElementById('rt-ping-interval-row');
            if (pingRow) pingRow.style.opacity = cfg.ping_mode === 'none' ? '0.4' : '1';
            const bootRow = document.getElementById('rt-offline-boot-row');
            const isOff = (effectiveConn ? effectiveConn === 'offline' : cfg.connectivity_mode !== 'online');
            if (bootRow) bootRow.style.display = isOff ? 'flex' : 'none';
        }

        function applyRuntimePreset(name) {
            const isCloudSync = (typeof currentSyncMode === 'undefined') || currentSyncMode !== 'lan';
            const presets = {
                max_ram_offline: {
                    connectivity_mode: 'offline', offline_boot_mode: 'max_ram',
                    ping_mode: 'interval', ping_value: 1, ping_unit: 'hours',
                    deep_sleep: false, enable_lan_ota: true, enable_cloud_ota: isCloudSync,
                    enable_lan_serial: false, enable_wan_serial: false, led_enabled: true, led_pin: 'auto'
                },
                deep_sleep_monthly: {
                    connectivity_mode: 'offline', offline_boot_mode: 'instant',
                    ping_mode: 'interval', ping_value: 1, ping_unit: 'months',
                    deep_sleep: true, enable_lan_ota: false, enable_cloud_ota: true,
                    enable_lan_serial: false, enable_wan_serial: false, led_enabled: true, led_pin: 'auto'
                },
                lan_workshop: {
                    connectivity_mode: 'online', offline_boot_mode: 'instant',
                    ping_mode: 'interval', ping_value: 15, ping_unit: 'seconds',
                    deep_sleep: false, enable_lan_ota: true, enable_cloud_ota: false,
                    enable_lan_serial: true, enable_wan_serial: false, led_enabled: true, led_pin: 'auto'
                },
                wan_live_studio: {
                    connectivity_mode: 'online', offline_boot_mode: 'instant',
                    ping_mode: 'interval', ping_value: 30, ping_unit: 'seconds',
                    deep_sleep: false, enable_lan_ota: true, enable_cloud_ota: true,
                    enable_lan_serial: true, enable_wan_serial: true, led_enabled: true, led_pin: 'auto'
                }
            };
            const p = presets[name];
            if (!p) return;
            writeRuntimeConfigToUI(p);
            onRuntimeConfigChanged();
            showToast(`Applied runtime preset: ${name.replace(/_/g, ' ')}`, 'success', 1800);
        }

        function onRuntimeConfigChanged() {
            const cfg = readRuntimeConfigFromUI();
            _updateRuntimeConditionalRows(cfg);
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
            if (_rtAnalyzeTimer) clearTimeout(_rtAnalyzeTimer);
            _rtAnalyzeTimer = setTimeout(refreshRuntimeAnalysis, 180);
            if (activeEditorPane === 'wrap' && !previewEdited && typeof fetchPreview === 'function') {
                fetchPreview(false);
            }
        }

        function refreshRuntimeAnalysis() {
            const cfg = readRuntimeConfigFromUI();
            const codeVal = (typeof getPrimaryInoCode === 'function') ? getPrimaryInoCode() : '';
            const extraFiles = (typeof getExtraSketchFiles === 'function') ? getExtraSketchFiles() : {};
            const fqbn = document.getElementById('board-selector')?.value || 'esp32:esp32:esp32';
            fetch('/api/wrapper/analyze', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ code: codeVal, extra_files: extraFiles, runtime_config: cfg, fqbn: fqbn })
            })
            .then(r => r.json())
            .then(res => {
                if (!res || !res.connectivity) return;
                const conn = res.connectivity;
                _updateRuntimeConditionalRows(cfg, conn.effective);

                const detEl = document.getElementById('rt-detected-badge');
                if (detEl) {
                    const label = conn.detected === 'online' ? 'Online' : 'Offline';
                    detEl.textContent = `Detected: ${label}`;
                    detEl.className = 'text-[10px] font-mono px-1.5 py-0.5 rounded bg-ardCard border border-ardBorder ' + (conn.detected === 'online' ? 'text-emerald-400' : 'text-ardTeal');
                }
                const tierEl = document.getElementById('rt-tier-badge');
                if (tierEl) tierEl.textContent = res.tier || 'Balanced';

                const pill = document.getElementById('runtime-summary-pill');
                if (pill) {
                    const modeLbl = cfg.connectivity_mode === 'auto'
                        ? `Auto: ${conn.effective === 'online' ? 'Online' : 'Offline'}`
                        : (conn.effective === 'online' ? 'Online' : 'Offline');
                    const unitShort = { seconds: 's', minutes: 'm', hours: 'h', days: 'd', months: 'mo' }[cfg.ping_unit] || 's';
                    const pingLbl = cfg.ping_mode === 'none' ? 'Boot' : `${cfg.ping_value}${unitShort}`;
                    const trans = [];
                    if (cfg.enable_cloud_ota) trans.push('Cloud');
                    if (cfg.enable_lan_ota) trans.push('LAN');
                    if (cfg.enable_wan_serial) trans.push('WAN');
                    pill.textContent = `${modeLbl} • ${pingLbl}${trans.length ? ' • ' + trans.join('+') : ''}`;
                }

                const warnBox = document.getElementById('rt-warnings-box');
                if (warnBox) {
                    const ws = res.warnings || [];
                    if (ws.length) {
                        warnBox.classList.remove('hidden');
                        warnBox.innerHTML = ws.map(w => `<div>⚠ ${escHtml(w)}</div>`).join('');
                    } else {
                        warnBox.classList.add('hidden');
                        warnBox.innerHTML = '';
                    }
                }
            })
            .catch(() => {});
        }

