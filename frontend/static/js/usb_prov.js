        // --- USB FLASHING WITH LIVE CLI STREAMING ---
        let pendingSerialReconnect = false;
        let savedPort = "";
        let savedBaud = "";

        function generateRandomDeviceId() {
            const rand = Math.random().toString(16).substring(2, 6);
            document.getElementById('prov_device_id').value = `node_${rand}`;
        }

        function syncBoardSelectors(value) {
            const el1 = document.getElementById('board-selector');
            const el2 = document.getElementById('prov_board_selector');
            if (el1 && el1.value !== value) el1.value = value;
            if (el2 && el2.value !== value) el2.value = value;
            if (typeof scheduleWorkspaceAutosave === 'function') scheduleWorkspaceAutosave();
        }

        function flashDevice() {
            const port = document.getElementById('prov_port').value;
            if (!port) return alert("Select a COM port first.");

            if (serialEventSource) {
                savedPort = document.getElementById('serial_port').value;
                savedBaud = document.getElementById('serial_baud').value;
                if (savedPort === port) {
                    pendingSerialReconnect = true;
                    disconnectUsbSerial(true);
                }
            }

            const btn = document.getElementById('btn-flash-device');
            btn.disabled = true;
            btn.innerHTML = `<i class="ph-bold ph-spinner animate-spin text-lg"></i> Flashing Bootloader...`;

            const payload = {
                port: port,
                baud: document.getElementById('prov_baud').value,
                ssid: document.getElementById('top-wifi-ssid').value,
                pass: document.getElementById('top-wifi-pass').value,
                api_url: NGROK_API_URL,
                fleet_id: document.getElementById('prov_fleet_id').value,
                device_id: document.getElementById('prov_device_id').value,
                fqbn: document.getElementById('prov_board_selector').value
            };

            runStreamingTask('/flash/stream', payload, 
                () => {
                    switchPanelTab('panel-out');
                },
                (success) => {
                    btn.disabled = false;
                    btn.innerHTML = `<i class="ph-bold ph-lightning text-lg"></i> <span>Compile & Provision via USB</span>`;
                    loadFleetsAndDevices();

                    if (pendingSerialReconnect) {
                        logToOutput("[System] Reconnecting Serial Monitor in 2 seconds...");
                        setTimeout(() => {
                            document.getElementById('serial_port').value = savedPort;
                            document.getElementById('serial_baud').value = savedBaud;
                            connectUsbSerial();
                            pendingSerialReconnect = false;
                            switchPanelTab('panel-serial');
                        }, 2000);
                    }
                }
            );
        }

