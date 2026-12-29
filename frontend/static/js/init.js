        window.onload = () => {
            initMenuBar();
            initThemeUI();
            restoreWorkbenchLayout();
            loadWifiConfig();
            updateWifiToolbarBadge();
            loadSerialPorts();
            loadFleetsAndDevices();
            loadSettings();
            loadSyncMode();
            checkAuthStatus(true);
            initLiveFeatures();
            populateLibraryExamples();

            const commonKeys = {
                "Ctrl-S": function() {
                    if (typeof saveManualWorkspace === 'function') saveManualWorkspace();
                    triggerCompileOnly();
                },
                "Cmd-S": function() {
                    if (typeof saveManualWorkspace === 'function') saveManualWorkspace();
                    triggerCompileOnly();
                },
                "Ctrl-R": function() { triggerCompileOnly(); },
                "Cmd-R": function() { triggerCompileOnly(); },
                "Ctrl-U": function() { deployFirmware(); },
                "Cmd-U": function() { deployFirmware(); },
                "Ctrl-T": function() { autoFormatActiveCode(); },
                "Cmd-T": function() { autoFormatActiveCode(); },
                "Ctrl-/": "toggleComment",
                "Cmd-/": "toggleComment"
            };

            // Initialize Primary CodeMirror IDE (Sketch.ino + .h/.cpp tabs)
            cmEditor = CodeMirror.fromTextArea(document.getElementById('code-editor'), buildEditorOptions(commonKeys, false));
            cmEditor.on("change", function(cm, changeObj) {
                if (_workspaceReady && !_workspaceRestoring && !_suppressDirtyTracking && changeObj && changeObj.origin !== 'setValue') {
                    setUnsavedChanges(true);
                }
                if (activeEditorPane === 'raw') updateStatusBarForEditor(cmEditor);
                if (typeof setVerifyChip === 'function' && !activeBin) setVerifyChip('');
                if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
            });
            cmEditor.on("cursorActivity", function() {
                if (activeEditorPane === 'raw') updateStatusBarForEditor(cmEditor);
            });

            // Initialize Editable OTA_Wrapped.ino Preview CodeMirror IDE
            cmPreviewEditor = CodeMirror.fromTextArea(document.getElementById('preview-textarea'), buildEditorOptions(commonKeys, true));
            cmPreviewEditor.on("change", function(cm, changeObj) {
                if (previewSuppressDirty) return;
                const currentVal = cmPreviewEditor.getValue();
                if (previewLastGenerated && currentVal !== previewLastGenerated) {
                    const wasEdited = previewEdited;
                    previewEdited = true;
                    useEditedPreview = true;
                    if (_workspaceReady && !_workspaceRestoring && !_suppressDirtyTracking && changeObj && changeObj.origin !== 'setValue') {
                        setUnsavedChanges(true);
                    }
                    if (!wasEdited) {
                        showToast('Preview edited — Verify & Deploy will use your custom C++.', 'warning', 3600);
                    }
                    updatePreviewBadgeUI();
                    if (typeof setVerifyChip === 'function' && !activeBin) setVerifyChip('');
                }
                if (activeEditorPane === 'wrap') updateStatusBarForEditor(cmPreviewEditor);
                if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
            });
            cmPreviewEditor.on("cursorActivity", function() {
                if (activeEditorPane === 'wrap') updateStatusBarForEditor(cmPreviewEditor);
            });

            // Auto-restore last saved workspace before falling back to starter sketch
            fetch('/api/workspace/autosave')
                .then(r => r.json())
                .then(data => {
                    const restored = (data && data.exists && data.workspace && typeof applyWorkspaceSnapshot === 'function')
                        ? applyWorkspaceSnapshot(data.workspace)
                        : false;
                    if (!restored) {
                        initSketchFiles();
                        CodeMirror.signal(cmEditor, "change", cmEditor);
                        updatePreviewBadgeUI();
                        updateBreadcrumb();
                        renderExplorerFiles();
                    } else {
                        logToOutput(`[Workspace] Restored previous session (${Object.keys(sketchFiles).length} file(s), active: ${activeSketchFile}).`);
                    }
                })
                .catch(() => {
                    initSketchFiles();
                    CodeMirror.signal(cmEditor, "change", cmEditor);
                    updatePreviewBadgeUI();
                    updateBreadcrumb();
                    renderExplorerFiles();
                })
                .finally(() => {
                    _workspaceReady = true;
                    setUnsavedChanges(false);
                    if (typeof refreshRuntimeAnalysis === 'function') refreshRuntimeAnalysis();
                    fetchLibraries();
                });

            // Flush unsaved edits immediately when window closes or hides (unless discarding)
            window.addEventListener('beforeunload', () => {
                if (_skipBeforeUnloadAutosave) return;
                if (typeof flushWorkspaceAutosave === 'function') flushWorkspaceAutosave(true);
            });
            document.addEventListener('visibilitychange', () => {
                if (_skipBeforeUnloadAutosave) return;
                if (document.visibilityState === 'hidden' && typeof flushWorkspaceAutosave === 'function') {
                    flushWorkspaceAutosave(true);
                }
            });

            const unsavedDlg = document.getElementById('unsaved-close-dialog');
            if (unsavedDlg) {
                unsavedDlg.addEventListener('cancel', () => {
                    if (typeof unsavedCloseCancel === 'function') unsavedCloseCancel();
                });
            }

            // Silent background update check 5s after startup (never blocks offline/LAN launch)
            setTimeout(() => {
                if (typeof checkForUpdatesSilent === 'function') {
                    checkForUpdatesSilent();
                }
            }, 5000);
        };



        // --- REALTIME EVENT STREAM ---
        try {
            const eventSource = new EventSource(withSessionToken('/api/events/stream'));
            eventSource.onmessage = function(e) {
                if (!e.data || e.data.startsWith(':')) return;
                try {
                    const payload = JSON.parse(e.data);
                    if (payload.text) {
                        logToOutput(payload.text);
                        if (payload.text.includes("[OTA") || payload.text.includes("[Batch") || payload.text.includes("[System]") || payload.text.includes("[LAN]")) {
                            refreshLiveNow();
                        }
                    }
                } catch(err) {}
            };
        } catch(err) {}

