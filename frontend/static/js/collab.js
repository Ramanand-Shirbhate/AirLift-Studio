        // --- ACCOUNT AUTO-RECOVERY & COLLABORATIVE ACCESS JS ---
        function openCollabSection() {
            switchMainView('view-collab');
        }

        function syncAccountNodesNow(silent = false) {
            if (!silent) logToOutput('[Account Sync] Recovering active nodes, fleets, and shared access from your account...');
            fetch('/api/account/recover', { method: 'POST' })
                .then(r => r.json())
                .then(res => {
                    if (res.success) {
                        dropdownSig = '';
                        dashboardSig = '';
                        refreshLiveNow();
                        loadCollabState();
                    } else if (!silent && res.error) {
                        alert(res.error);
                    }
                })
                .catch(err => {
                    if (!silent) logToOutput('[Account Sync] [ERROR] ' + err);
                });
        }

        let lastLookedUpCatalog = { fleets: [], nodes: [] };

        function populateCollabTargetDropdown() {
            const scope = document.getElementById('collab_scope_type').value;
            const sel = document.getElementById('collab_target_select');
            const input = document.getElementById('collab_target_id');
            if (!sel) return;

            const fleets = lastLookedUpCatalog.fleets || [];
            const nodes = lastLookedUpCatalog.nodes || [];

            if (scope === 'all' || (fleets.length === 0 && nodes.length === 0)) {
                sel.classList.add('hidden');
                return;
            }

            sel.innerHTML = '';
            if (scope === 'fleet') {
                if (fleets.length === 0) {
                    sel.classList.add('hidden');
                    return;
                }
                fleets.forEach(f => {
                    const opt = document.createElement('option');
                    opt.value = f;
                    opt.textContent = `Fleet: ${f}`;
                    sel.appendChild(opt);
                });
                sel.classList.remove('hidden');
                sel.value = fleets[0];
                if (input) input.value = fleets[0];
            } else if (scope === 'node') {
                if (nodes.length === 0) {
                    sel.classList.add('hidden');
                    return;
                }
                nodes.forEach(n => {
                    const opt = document.createElement('option');
                    opt.value = n.id;
                    opt.textContent = `Node: ${n.id} (Fleet: ${n.fleet} • Build #${n.build})`;
                    sel.appendChild(opt);
                });
                sel.classList.remove('hidden');
                sel.value = nodes[0].id;
                if (input) input.value = nodes[0].id;
            }
        }

        function onCollabScopeChange() {
            const scope = document.getElementById('collab_scope_type').value;
            const row = document.getElementById('collab_target_row');
            const label = document.getElementById('collab_target_label');
            const input = document.getElementById('collab_target_id');
            if (scope === 'all') {
                row.classList.add('hidden');
                input.value = '*';
            } else {
                row.classList.remove('hidden');
                if (scope === 'fleet') {
                    label.innerText = 'Target Fleet (Select from Lookup dropdown or type)';
                    if (input.value === '*' || !input.value || input.value === 'node_1') input.value = 'DefaultFleet';
                } else {
                    label.innerText = 'Target Node (Select from Lookup dropdown or type)';
                    if (input.value === '*' || input.value === 'DefaultFleet') input.value = 'node_1';
                }
                populateCollabTargetDropdown();
            }
        }

        function lookupOwnerCatalog() {
            const email = (document.getElementById('collab_owner_email').value || '').trim();
            const hint = document.getElementById('collab_catalog_hint');
            const datalist = document.getElementById('collab_target_suggestions');
            if (!email) return alert("Enter the owner's Google email first.");
            fetch('/api/collab/catalog?owner_email=' + encodeURIComponent(email))
                .then(r => r.json())
                .then(res => {
                    hint.classList.remove('hidden');
                    if (datalist) datalist.innerHTML = '';
                    if (res.success && res.catalog) {
                        const fleets = res.catalog.fleets || [];
                        const nodes = res.catalog.nodes || [];
                        lastLookedUpCatalog = { fleets: fleets, nodes: nodes };
                        hint.className = 'text-[10px] text-emerald-400 mt-1 font-mono';
                        hint.innerText = `Loaded ${nodes.length} node(s) and ${fleets.length} fleet(s) for ${email} — select directly from the dropdown below!`;
                        if (datalist) {
                            fleets.forEach(f => {
                                const opt = document.createElement('option');
                                opt.value = f;
                                opt.label = `Fleet: ${f}`;
                                datalist.appendChild(opt);
                            });
                            nodes.forEach(n => {
                                const opt = document.createElement('option');
                                opt.value = n.id;
                                opt.label = `Node: ${n.id} (${n.fleet})`;
                                datalist.appendChild(opt);
                            });
                        }
                        // If owner has nodes and scope was fleet/node, auto-populate the dropdown
                        if (nodes.length > 0 && document.getElementById('collab_scope_type').value === 'all') {
                            document.getElementById('collab_scope_type').value = 'node';
                            onCollabScopeChange();
                        } else {
                            populateCollabTargetDropdown();
                        }
                    } else {
                        lastLookedUpCatalog = { fleets: [], nodes: [] };
                        populateCollabTargetDropdown();
                        hint.className = 'text-[10px] text-amber-300 mt-1';
                        hint.innerText = res.error || 'Could not fetch catalog; enter target name manually.';
                    }
                })
                .catch(err => {
                    hint.classList.remove('hidden');
                    hint.className = 'text-[10px] text-red-400 mt-1';
                    hint.innerText = 'Lookup error: ' + err;
                });
        }

        function sendCollabAccessRequest() {
            const ownerEmail = (document.getElementById('collab_owner_email').value || '').trim();
            const scopeType = document.getElementById('collab_scope_type').value;
            const selVal = document.getElementById('collab_target_select')?.value || '';
            const inputVal = (document.getElementById('collab_target_id').value || '').trim();
            const targetId = scopeType === 'all' ? '*' : (inputVal || selVal);
            const durVal = parseFloat(document.getElementById('collab_duration_val')?.value || '30');
            const durUnit = parseInt(document.getElementById('collab_duration_unit')?.value || '1', 10);
            const durationMin = Math.max(1, Math.round((isNaN(durVal) ? 30 : durVal) * (isNaN(durUnit) ? 1 : durUnit)));
            const note = (document.getElementById('collab_note').value || '').trim();

            if (!ownerEmail) return alert("Please enter the owner's Google email address.");
            if (scopeType !== 'all' && !targetId) return alert("Please select or enter the target Fleet name or Node ID.");

            fetch('/api/collab/request', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    owner_email: ownerEmail,
                    scope_type: scopeType,
                    target_id: targetId,
                    duration_min: durationMin,
                    note: note
                })
            })
            .then(r => r.json())
            .then(res => {
                if (res.error) {
                    alert(res.error);
                    return;
                }
                document.getElementById('collab_note').value = '';
                loadCollabState();
                refreshLiveNow();
            })
            .catch(err => alert('Error sending request: ' + err));
        }

        function respondCollabRequest(requestId, decision) {
            const valEl = document.getElementById('dur_val_' + requestId);
            const unitEl = document.getElementById('dur_unit_' + requestId);
            const rawVal = valEl ? parseFloat(valEl.value) : 60;
            const unitMult = unitEl ? parseInt(unitEl.value, 10) : 1;
            const durationMin = Math.max(1, Math.round((isNaN(rawVal) ? 60 : rawVal) * (isNaN(unitMult) ? 1 : unitMult)));
            if (decision === 'approve' && (!durationMin || durationMin <= 0)) {
                return alert('Please enter a valid duration greater than 0.');
            }
            fetch('/api/collab/respond', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    request_id: requestId,
                    decision: decision,
                    duration_min: durationMin
                })
            })
            .then(r => r.json())
            .then(res => {
                if (res.error) return alert(res.error);
                dropdownSig = '';
                dashboardSig = '';
                loadCollabState();
                refreshLiveNow();
            });
        }

        function revokeCollabGrant(grantId) {
            if (!confirm('Revoke this collaborator permission immediately?')) return;
            fetch('/api/collab/revoke', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({grant_id: grantId})
            })
            .then(r => r.json())
            .then(res => {
                if (res.error) return alert(res.error);
                dropdownSig = '';
                dashboardSig = '';
                loadCollabState();
                refreshLiveNow();
            });
        }

        function extendCollabGrant(grantId, addMinutes) {
            fetch('/api/collab/extend', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({grant_id: grantId, add_minutes: addMinutes})
            })
            .then(r => r.json())
            .then(res => {
                if (res.error) return alert(res.error);
                loadCollabState();
                refreshLiveNow();
            });
        }

        function loadCollabState() {
            fetch('/api/collab/state')
                .then(r => r.json())
                .then(renderCollabState)
                .catch(() => {});
        }

        function renderCollabState(state) {
            const inList = document.getElementById('collab-incoming-list');
            const badge = document.getElementById('incoming-req-badge');
            const myGrantsList = document.getElementById('collab-my-grants-list');
            const sharedList = document.getElementById('collab-shared-with-me-list');
            if (!inList || !myGrantsList || !sharedList) return;

            const incoming = (state.incoming_requests || []).filter(r => r.status === 'pending');
            if (badge) badge.innerText = `${incoming.length} Pending`;

            if (incoming.length === 0) {
                inList.innerHTML = '<div class="text-ardTextMuted text-xs py-2 text-center">No pending permission requests.</div>';
            } else {
                inList.innerHTML = incoming.map(r => {
                    const reqMin = parseInt(r.requested_duration_min, 10) || 60;
                    return `
                        <div class="p-2.5 rounded-lg bg-ardCard border border-amber-500/30 flex flex-wrap items-center justify-between gap-2">
                            <div class="min-w-0">
                                <div class="font-semibold text-white truncate">${escHtml(r.requester_email)} <span class="text-amber-300 font-mono text-[11px]">→ ${escHtml(r.scope_type.toUpperCase())}: ${escHtml(r.target_id)}</span></div>
                                <div class="text-[11px] text-ardTextMuted">Requested: ${reqMin} mins${r.note ? ' • "' + escHtml(r.note) + '"' : ''}</div>
                            </div>
                            <div class="flex items-center gap-1.5 flex-shrink-0">
                                <input type="number" id="dur_val_${escHtml(r.request_id)}" min="1" max="100000" value="${reqMin}" class="flat-input w-16 text-[11px] py-1 px-2 rounded text-white font-mono" title="Enter custom duration">
                                <select id="dur_unit_${escHtml(r.request_id)}" class="flat-input text-[11px] py-1 px-1.5 rounded text-white font-mono">
                                    <option value="1" selected>Mins</option>
                                    <option value="60">Hours</option>
                                    <option value="1440">Days</option>
                                </select>
                                <button onclick="respondCollabRequest('${escHtml(r.request_id)}', 'approve')" class="px-2.5 py-1 rounded bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300 border border-emerald-500/30 font-semibold text-[11px]">Permit</button>
                                <button onclick="respondCollabRequest('${escHtml(r.request_id)}', 'deny')" class="px-2 py-1 rounded bg-red-500/15 hover:bg-red-500/25 text-red-300 border border-red-500/30 text-[11px]">Deny</button>
                            </div>
                        </div>`;
                }).join('');
            }

            const activeGrants = (state.my_grants || []).filter(g => g.status === 'approved' && g.remaining_sec > 0);
            if (activeGrants.length === 0) {
                myGrantsList.innerHTML = '<div class="text-ardTextMuted text-xs py-2 text-center">No active permissions granted right now.</div>';
            } else {
                myGrantsList.innerHTML = activeGrants.map(g => `
                    <div class="p-2.5 rounded-lg bg-ardCard border border-ardBorder flex flex-wrap items-center justify-between gap-2">
                        <div class="min-w-0">
                            <div class="font-semibold text-white truncate">${escHtml(g.grantee_email)} <span class="text-ardTeal font-mono text-[11px]">(${escHtml(g.scope_type)}: ${escHtml(g.target_id)})</span></div>
                            <div class="text-[11px] text-emerald-400 font-mono"><i class="ph-bold ph-timer"></i> ${escHtml(formatDurationRemaining(g.remaining_sec))}</div>
                        </div>
                        <div class="flex items-center gap-1.5 flex-shrink-0">
                            <button onclick="extendCollabGrant('${escHtml(g.grant_id)}', 30)" class="px-2 py-1 rounded bg-ardPanel hover:bg-ardHover border border-ardBorder text-cyan-300 text-[11px] font-mono">+30m</button>
                            <button onclick="revokeCollabGrant('${escHtml(g.grant_id)}')" class="px-2.5 py-1 rounded bg-red-500/15 hover:bg-red-500/25 text-red-300 border border-red-500/30 text-[11px]">Revoke</button>
                        </div>
                    </div>`).join('');
            }

            const sharedActive = (state.shared_with_me || []).filter(g => g.status === 'approved' && g.remaining_sec > 0);
            const outgoing = (state.outgoing_requests || []).slice(0, 6);
            if (sharedActive.length === 0 && outgoing.length === 0) {
                sharedList.innerHTML = '<div class="text-ardTextMuted text-xs py-2 text-center">No shared nodes/fleets or outgoing requests yet.</div>';
            } else {
                const sharedHtml = sharedActive.map(g => `
                    <div class="p-2.5 rounded-lg bg-cyan-500/10 border border-cyan-500/30 flex flex-wrap items-center justify-between gap-2">
                        <div class="min-w-0">
                            <div class="font-semibold text-white truncate">Owner: ${escHtml(g.owner_email)} <span class="text-cyan-300 font-mono text-[11px]">(${escHtml(g.scope_type)}: ${escHtml(g.target_id)})</span></div>
                            <div class="text-[11px] text-cyan-300 font-mono"><i class="ph-bold ph-clock"></i> Active • ${escHtml(formatDurationRemaining(g.remaining_sec))}</div>
                        </div>
                        <button onclick="switchMainView('view-editor')" class="px-2.5 py-1 rounded bg-ardTeal text-white font-semibold text-[11px]">Open in IDE</button>
                    </div>`).join('');
                const outHtml = outgoing.map(r => {
                    const st = (r.status || 'pending').toUpperCase();
                    const tone = st === 'APPROVED' ? 'text-emerald-400' : (st === 'PENDING' ? 'text-amber-300' : 'text-red-400');
                    return `
                        <div class="p-2 rounded-lg bg-ardCard border border-ardBorder flex items-center justify-between gap-2 text-[11px]">
                            <span class="text-ardTextMain truncate">To <span class="text-white font-mono">${escHtml(r.owner_email)}</span> → ${escHtml(r.scope_type)}: <span class="font-mono text-ardTeal">${escHtml(r.target_id)}</span> (${r.requested_duration_min}m)</span>
                            <span class="font-mono font-semibold ${tone}">${escHtml(st)}</span>
                        </div>`;
                }).join('');
                sharedList.innerHTML = sharedHtml + outHtml;
            }
        }
        
