        // --- COMPILATION & OTA DEPLOYMENT (Verify once, deploy without recompiling) ---
        let activeBin = null;   // staged binary: {file, path, name, size}



        function setVerifyChip(text, kind) {
            const chip = document.getElementById('verify-chip');
            if (!chip) return;
            if (!text) { chip.classList.add('hidden'); return; }
            const tone = kind === 'staged' ? 'border-amber-500/30 bg-amber-500/10 text-amber-300' : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400';
            chip.className = 'ml-1 text-[11px] font-mono px-2 py-0.5 rounded-full border whitespace-nowrap ' + tone;
            chip.innerText = text;
        }

        function showProgress(pct) {
            const container = document.getElementById('action-progress-container');
            const bar = document.getElementById('action-progress-bar');
            container.classList.remove('hidden');
            bar.style.width = pct + '%';
        }

        function hideProgress() {
            const container = document.getElementById('action-progress-container');
            document.getElementById('action-progress-bar').style.width = '100%';
            setTimeout(() => container.classList.add('hidden'), 500);
        }

        function hasDesktopApi() {
            return !!(window.pywebview && window.pywebview.api && window.pywebview.api.choose_bin);
        }

        function currentDeployTargetLabel() {
            if (selectedNodes.size > 0) return `${selectedNodes.size} selected node(s)`;
            return currentTargetType === 'fleet' ? `fleet '${currentFleet}'` : `node '${currentDeviceId}'`;
        }

        function deployExtras() {
            return selectedNodes.size > 0 ? {device_ids: Array.from(selectedNodes)} : {};
        }

        // Verify: compile (or reuse) and keep the .bin ready for Deploy
        function triggerCompileOnly() {
            closeAllMenus();
            showProgress(30);
            if (previewEdited && useEditedPreview) {
                logToOutput('[Build] Verifying custom-edited OTA_Wrapped.ino preview...', true);
            }
            runStreamingTask('/api/compile/stream', buildPayload(), () => { showProgress(60); },
                (success) => {
                    hideProgress();
                    if (success) {
                        setVerifyChip(previewEdited && useEditedPreview ? 'Verified (Custom Preview)' : 'Verified - .bin ready', 'ok');
                        showToast('Compilation succeeded — binary ready!', 'success', 2800);
                    } else {
                        setVerifyChip('');
                        showToast('Compilation failed. Check Output Console.', 'error');
                    }
                });
        }

        async function saveBinAs() {
            const suggested = `wifey_${currentFleet}_firmware.bin`;
            if (hasDesktopApi()) {
                const path = await window.pywebview.api.choose_save_path(suggested);
                if (!path) { logToOutput('[File] Save cancelled.'); return; }
                const res = await fetch('/api/bin/save_as', {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: path})
                }).then(r => r.json());
                if (res.success) logToOutput(`[File] Firmware binary saved to ${res.path} (${(res.size / 1024).toFixed(1)} KB)`);
                else logToOutput(`[File] [ERROR] ${res.error}`);
            } else {
                const a = document.createElement('a');
                a.href = withSessionToken('/api/download_bin');
                a.download = suggested;
                document.body.appendChild(a);
                a.click();
                a.remove();
                logToOutput('[File] Downloaded firmware binary.');
            }
        }

        function triggerSaveBin() {
            closeAllMenus();
            showProgress(30);
            logToOutput('[Build] Preparing firmware binary (reuses the verified build when the sketch is unchanged)...');
            runStreamingTask('/api/compile/stream', buildPayload(), () => { showProgress(60); },
                (success) => {
                    hideProgress();
                    if (success) { setVerifyChip('Verified - .bin ready', 'ok'); saveBinAs(); }
                });
        }

        async function triggerLoadBin() {
            closeAllMenus();
            if (hasDesktopApi()) {
                const path = await window.pywebview.api.choose_bin();
                if (!path) return;
                const info = await fetch('/api/bin/inspect', {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: path})
                }).then(r => r.json());
                if (!info.valid) { logToOutput(`[File] [ERROR] ${info.error}`); alert(info.error); return; }
                stageBin({path: info.path, name: info.name, size: info.size});
            } else {
                document.getElementById('bin-file-input').click();
            }
        }

        function handleBinLoad(event) {
            const file = event.target.files[0];
            if (file) stageBin({file: file, name: file.name, size: file.size});
            event.target.value = '';
        }

        function stageBin(bin) {
            activeBin = bin;
            logToOutput(`[File] Loaded custom binary: ${bin.name} (${(bin.size / 1024).toFixed(2)} KB)`);
            logToOutput(`[System] Binary staged. Click 'Deploy OTA' to push it to ${currentDeployTargetLabel()} - no compile needed.`);
            setVerifyChip('Staged: ' + bin.name, 'staged');
        }

        function deployFirmware() {
            showProgress(20);
            if (activeBin) {
                deployBinary(activeBin);
                return;
            }
            logToOutput(`[Deploy] Preparing firmware for ${currentDeployTargetLabel()}...`);
            showProgress(40);
            runStreamingTask('/api/compile/stream', buildPayload(), () => { showProgress(60); },
                (success) => {
                    if (!success) {
                        document.getElementById('action-progress-container').classList.add('hidden');
                        logToOutput('[Deploy] [ERROR] Compilation failed. OTA Deployment aborted.');
                        return;
                    }
                    showProgress(80);
                    logToOutput(`[Deploy] Publishing verified binary to '${currentTopic}'...`);
                    fetch('/api/deploy_compiled', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify(Object.assign({topic: currentTopic}, deployExtras()))
                    })
                    .then(res => res.json()).then(data => {
                        hideProgress();
                        logToOutput(data.logs);
                        refreshLiveNow();
                    })
                    .catch(err => {
                        document.getElementById('action-progress-container').classList.add('hidden');
                        logToOutput(`[Deploy] [ERROR] Deployment Error: ${err}`);
                    });
                });
        }

        // Deploys a staged / dropped .bin straight to the cloud (no compile)
        function deployBinary(bin) {
            showProgress(80);
            logToOutput(`[Deploy] Uploading ${bin.name} for ${currentDeployTargetLabel()}...`);
            const formData = new FormData();
            if (bin.file) formData.append('bin_file', bin.file); else formData.append('bin_path', bin.path);
            formData.append('topic', currentTopic);
            if (selectedNodes.size > 0) formData.append('device_ids', JSON.stringify(Array.from(selectedNodes)));

            fetch('/api/deploy', { method: 'POST', body: formData })
            .then(res => res.json()).then(data => {
                hideProgress();
                logToOutput(data.logs);
                if (!data.error) { activeBin = null; setVerifyChip(''); }
                refreshLiveNow();
            })
            .catch(err => {
                document.getElementById('action-progress-container').classList.add('hidden');
                logToOutput(`[Deploy] [ERROR] Deployment Error: ${err}`);
            });
        }

        // --- DRAG & DROP A .bin ANYWHERE IN THE WINDOW TO DEPLOY IT ---
        let dragDepth = 0;
        function isFileDrag(e) {
            return !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files'));
        }
        function showDropOverlay(show) {
            const ov = document.getElementById('drop-overlay');
            if (!ov) return;
            if (show) document.getElementById('drop-target').innerText = 'Target: ' + currentDeployTargetLabel();
            ov.style.display = show ? 'flex' : 'none';
        }
        window.addEventListener('dragenter', (e) => { if (!isFileDrag(e)) return; e.preventDefault(); dragDepth++; showDropOverlay(true); });
        window.addEventListener('dragover', (e) => { if (!isFileDrag(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
        window.addEventListener('dragleave', (e) => { if (!isFileDrag(e)) return; dragDepth = Math.max(0, dragDepth - 1); if (dragDepth === 0) showDropOverlay(false); });
        window.addEventListener('drop', (e) => {
            if (!isFileDrag(e)) return;
            e.preventDefault();
            dragDepth = 0;
            showDropOverlay(false);
            const files = Array.from(e.dataTransfer.files || []);
            const binFile = files.find(f => f.name.toLowerCase().endsWith('.bin'));
            const zipFile = files.find(f => f.name.toLowerCase().endsWith('.zip'));

            if (zipFile) {
                installZipLibrary(zipFile);
                return;
            }

            if (!binFile) { 
                logToOutput('[File] [ERROR] Drop a firmware .bin file to deploy or a .zip file to install a library.'); 
                return; 
            }
            const label = currentDeployTargetLabel();
            if (!confirm(`Deploy ${binFile.name} (${(binFile.size / 1024).toFixed(1)} KB) to ${label}?`)) {
                logToOutput(`[File] Dropped ${binFile.name} was not deployed.`);
                return;
            }
            deployBinary({file: binFile, name: binFile.name, size: binFile.size});
        });

