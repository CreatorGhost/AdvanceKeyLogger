/* ============================================================
   Listener Control Page
   ============================================================ */

let configLoaded = false;

document.addEventListener('DOMContentLoaded', () => {
    wireActions();
    loadStatus().catch(console.error);
    loadClients().catch(console.error);
    loadEnrollmentKeys().catch(console.error);
    loadFleetStatus().catch(console.error);
    loadC2Status().catch(console.error);
    loadC2Beacons().catch(console.error);
    wireListenerTabs();

    setInterval(() => {
        if (!document.hidden) loadStatus().catch(console.error);
    }, 5000);
    setInterval(() => {
        if (!document.hidden) loadFleetStatus().catch(console.error);
    }, 10000);
    setInterval(() => {
        if (!document.hidden) {
            loadC2Status().catch(console.error);
            loadC2Beacons().catch(console.error);
        }
    }, 5000);
});

function wireListenerTabs() {
    document.querySelectorAll('#listenerTabs .tab').forEach(tab => {
        tab.addEventListener('click', () => {
            const target = tab.dataset.tab;
            document.querySelectorAll('#listenerTabs .tab').forEach(t => t.classList.toggle('active', t === tab));
            document.querySelectorAll('#tab-listener, #tab-c2').forEach(panel => {
                panel.classList.toggle('active', panel.id === target);
            });
        });
    });
}

function wireActions() {
    document.getElementById('listenerStartBtn').addEventListener('click', () => action('/api/dashboard/listener/start', 'Listener started'));
    document.getElementById('listenerStopBtn').addEventListener('click', () => action('/api/dashboard/listener/stop', 'Listener stopped'));
    document.getElementById('listenerRestartBtn').addEventListener('click', () => action('/api/dashboard/listener/restart', 'Listener restarted'));
    document.getElementById('generateKeyBtn').addEventListener('click', generateKey);
    document.getElementById('copyKeyBtn').addEventListener('click', () => copyKey());
    document.getElementById('addClientBtn').addEventListener('click', addClient);
    document.getElementById('saveConfigBtn').addEventListener('click', saveConfig);
    document.getElementById('createEnrollmentBtn').addEventListener('click', createEnrollmentKey);
    const copyC2 = document.getElementById('copyC2HttpsBtn');
    if (copyC2) {
        copyC2.addEventListener('click', async () => {
            const url = document.getElementById('c2HttpsUrl').value;
            if (!url) return;
            await copyToClipboard(url);
            showToast('C2 endpoint copied', '', 'success');
        });
    }
    const refreshC2 = document.getElementById('refreshC2Btn');
    if (refreshC2) {
        refreshC2.addEventListener('click', () => {
            loadC2Status().catch(console.error);
            loadC2Beacons().catch(console.error);
        });
    }
    const queueBtn = document.getElementById('queueC2CmdBtn');
    if (queueBtn) {
        queueBtn.addEventListener('click', () => queueC2Command().catch(console.error));
    }
}

async function action(url, successMsg) {
    const buttons = ['listenerStartBtn', 'listenerStopBtn', 'listenerRestartBtn'].map(id => document.getElementById(id));
    buttons.forEach(b => { if (b) b.disabled = true; });
    try {
        await apiSend(url, 'POST', {});
        showToast(successMsg, '', 'success');
        await loadStatus();
    } catch (e) {
        showToast('Action failed', e.message || 'Unknown error', 'error');
    } finally {
        buttons.forEach(b => { if (b) b.disabled = false; });
    }
}

async function loadStatus() {
    const status = await apiFetch('/api/dashboard/listener/status');
    if (!status) return;
    renderStatus(status);
    if (!configLoaded) {
        populateConfig(status.config || {});
        configLoaded = true;
    }
}

function renderStatus(st) {
    const running = !!st.running;
    const orb = document.getElementById('listenerStatusOrb');
    const title = document.getElementById('listenerStatusTitle');
    const sub = document.getElementById('listenerStatusSub');
    const pill = document.getElementById('listenerStatusPill');
    if (orb) orb.classList.toggle('running', running);
    if (title) title.textContent = running ? 'Listener is running' : 'Listener stopped';
    if (sub) sub.textContent = running
        ? `Accepting encrypted payloads on ${st.host}:${st.port}`
        : 'Ingest server is not running';
    if (pill) {
        pill.className = 'pill ' + (running ? 'pill-green' : 'pill-red');
        pill.innerHTML = `<span class="pill-dot"></span> ${running ? 'running' : 'stopped'}`;
    }
    const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    set('listenerPid', st.pid || '--');
    set('listenerHostPort', `${st.host || '--'}:${st.port || '--'}`);
    set('listenerUptime', st.uptime_seconds ? formatDuration(st.uptime_seconds) : '--');
    set('listenerCapturesDb', st.captures_db || '--');
    const keyInput = document.getElementById('listenerPublicKey');
    if (keyInput && document.activeElement !== keyInput) {
        keyInput.value = st.public_key || '';
    }
    const keyBadge = document.getElementById('listenerKeyBadge');
    if (keyBadge) keyBadge.textContent = st.public_key ? 'X25519' : 'No key';

    const warnings = document.getElementById('listenerWarnings');
    if (warnings) {
        const items = [];
        if (st.db_mismatch) items.push('Listener captures.db differs from the dashboard storage.sqlite_path — captures may not appear in the dashboard.');
        if (!st.public_key) items.push('No server key generated yet. Generate a key before building payloads.');
        warnings.style.display = items.length ? 'flex' : 'none';
        warnings.innerHTML = items.map(w => `<div class="warning-item">${escapeHtmlSafe(w)}</div>`).join('');
    }
}

function formatDuration(sec) {
    const s = Math.floor(Number(sec) || 0);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    if (h) return `${h}h ${m}m`;
    if (m) return `${m}m ${rem}s`;
    return `${rem}s`;
}

function populateConfig(cfg) {
    const val = (key, def = '') => cfg[key] !== undefined && cfg[key] !== null ? cfg[key] : def;
    document.getElementById('cfgHost').value = val('host', '0.0.0.0');
    document.getElementById('cfgPort').value = val('port', 8000);
    document.getElementById('cfgRateLimit').value = val('rate_limit_per_minute', 60);
    document.getElementById('cfgStorageDir').value = val('storage_dir', './server_data');
    document.getElementById('cfgCapturesDb').value = val('captures_db', './data/captures.db');
    document.getElementById('cfgMaxPayload').value = val('max_payload_bytes', 10485760);
    document.getElementById('cfgSslCert').value = val('ssl_certfile', '');
    document.getElementById('cfgSslKey').value = val('ssl_keyfile', '');
    document.getElementById('cfgAllowOpen').checked = !!val('allow_open_registration', false);
}

async function generateKey() {
    const btn = document.getElementById('generateKeyBtn');
    btn.disabled = true;
    try {
        const data = await apiSend('/api/dashboard/listener/generate-keys', 'POST', {});
        document.getElementById('listenerPublicKey').value = (data && data.public_key) || '';
        showToast('Server key generated', 'Public key is ready for payloads.', 'success');
        loadStatus().catch(() => {});
    } catch (e) {
        showToast('Key generation failed', e.message || '', 'error');
    } finally {
        btn.disabled = false;
    }
}

async function copyKey() {
    const value = document.getElementById('listenerPublicKey').value;
    if (!value) {
        showToast('No key to copy', '', 'warning');
        return;
    }
    await copyToClipboard(value);
    showToast('Public key copied', '', 'success');
}

async function loadClients() {
    const data = await apiFetch('/api/dashboard/listener/clients');
    const clients = (data && data.clients) || [];
    const list = document.getElementById('clientsList');
    const badge = document.getElementById('clientCountBadge');
    if (badge) badge.textContent = String(clients.length);
    if (!list) return;
    if (!clients.length) {
        list.innerHTML = '<div class="empty-state-sm">No client keys allowed yet. Add a key or enable open registration.</div>';
        return;
    }
    list.innerHTML = clients.map(c => `
        <div class="client-row">
            <span class="client-key" title="${escapeHtmlSafe(c.key)}">${escapeHtmlSafe(c.key)}</span>
            <div style="display:flex;gap:6px;flex-shrink:0">
                <button class="btn btn-sm" data-copy-client="${escapeHtmlSafe(c.key)}">Copy</button>
                <button class="btn btn-sm btn-danger" data-remove-client="${escapeHtmlSafe(c.key)}">Remove</button>
            </div>
        </div>`).join('');
    list.querySelectorAll('[data-copy-client]').forEach(btn => btn.addEventListener('click', async () => {
        await copyToClipboard(btn.dataset.copyClient);
        showToast('Client key copied', '', 'success');
    }));
    list.querySelectorAll('[data-remove-client]').forEach(btn => btn.addEventListener('click', async () => {
        try {
            await apiSend(`/api/dashboard/listener/clients?key=${encodeURIComponent(btn.dataset.removeClient)}`, 'DELETE');
            showToast('Client removed', '', 'success');
            await loadClients();
        } catch (e) {
            showToast('Remove failed', e.message || '', 'error');
        }
    }));
}

async function addClient() {
    const input = document.getElementById('clientKeyInput');
    const key = input.value.trim();
    if (!key) {
        showToast('Paste a client public key first', '', 'warning');
        return;
    }
    try {
        await apiSend('/api/dashboard/listener/clients', 'POST', { key });
        input.value = '';
        showToast('Client key added', '', 'success');
        await loadClients();
    } catch (e) {
        showToast('Add client failed', e.message || '', 'error');
    }
}

async function saveConfig() {
    const patch = {
        host: document.getElementById('cfgHost').value.trim(),
        port: parseInt(document.getElementById('cfgPort').value, 10),
        rate_limit_per_minute: parseInt(document.getElementById('cfgRateLimit').value, 10),
        storage_dir: document.getElementById('cfgStorageDir').value.trim(),
        captures_db: document.getElementById('cfgCapturesDb').value.trim(),
        max_payload_bytes: parseInt(document.getElementById('cfgMaxPayload').value, 10),
        ssl_certfile: document.getElementById('cfgSslCert').value.trim(),
        ssl_keyfile: document.getElementById('cfgSslKey').value.trim(),
        allow_open_registration: document.getElementById('cfgAllowOpen').checked,
    };
    const msg = document.getElementById('configSaveMsg');
    try {
        const result = await apiSend('/api/dashboard/listener/config', 'PUT', patch);
        const updated = Object.keys((result && result.updated) || {});
        const rejected = (result && result.rejected) || {};
        if (msg) msg.textContent = `Saved ${updated.length} key(s)${Object.keys(rejected).length ? `, rejected: ${Object.keys(rejected).join(', ')}` : ''}`;
        showToast('Configuration saved', result && result.restart_required ? 'Restart listener to apply changes.' : '', 'success');
        configLoaded = false;
        await loadStatus();
    } catch (e) {
        if (msg) msg.textContent = e.message || 'Save failed';
        showToast('Save failed', e.message || '', 'error');
    }
}

async function loadEnrollmentKeys() {
    const data = await apiFetch('/api/dashboard/enrollment-keys');
    const keys = (data && data.keys) || [];
    const list = document.getElementById('enrollmentKeysList');
    const badge = document.getElementById('enrollmentCountBadge');
    if (badge) badge.textContent = String(keys.length);
    if (!list) return;
    if (!keys.length) {
        list.innerHTML = '<div class="empty-state-sm">No enrollment keys. Create one to require validated agent registration.</div>';
        return;
    }
    list.innerHTML = keys.map(k => `
        <div class="client-row">
            <div style="min-width:0">
                <div style="font-size:12px;font-weight:600">${escapeHtmlSafe(k.label || 'Unlabeled')}</div>
                <div class="client-key" title="${escapeHtmlSafe(k.key)}">${escapeHtmlSafe(k.key)}</div>
            </div>
            <div style="display:flex;gap:6px;flex-shrink:0">
                <button class="btn btn-sm" data-copy-enroll="${escapeHtmlSafe(k.key)}">Copy</button>
                <button class="btn btn-sm btn-danger" data-revoke-enroll="${escapeHtmlSafe(k.key)}">Revoke</button>
            </div>
        </div>`).join('');
    list.querySelectorAll('[data-copy-enroll]').forEach(btn => btn.addEventListener('click', async () => {
        await copyToClipboard(btn.dataset.copyEnroll);
        showToast('Enrollment key copied', '', 'success');
    }));
    list.querySelectorAll('[data-revoke-enroll]').forEach(btn => btn.addEventListener('click', async () => {
        try {
            await apiSend(`/api/dashboard/enrollment-keys/${encodeURIComponent(btn.dataset.revokeEnroll)}`, 'DELETE');
            showToast('Enrollment key revoked', '', 'success');
            await loadEnrollmentKeys();
        } catch (e) {
            showToast('Revoke failed', e.message || '', 'error');
        }
    }));
}

async function createEnrollmentKey() {
    const label = document.getElementById('enrollmentLabel').value.trim();
    try {
        await apiSend('/api/dashboard/enrollment-keys', 'POST', { label });
        document.getElementById('enrollmentLabel').value = '';
        showToast('Enrollment key created', '', 'success');
        await loadEnrollmentKeys();
    } catch (e) {
        showToast('Create failed', e.message || '', 'error');
    }
}

async function loadFleetStatus() {
    const el = document.getElementById('fleetControllerStatus');
    const badge = document.getElementById('fleetStatusBadge');
    const data = await apiFetch('/api/dashboard/fleet/agents');
    if (!el) return;
    if (!data) {
        if (badge) { badge.className = 'badge badge-amber'; badge.textContent = 'Disabled'; }
        el.innerHTML = '<div class="empty-state-sm">Fleet controller is disabled or unavailable.</div>';
        return;
    }
    const agents = data.agents || [];
    const online = agents.filter(a => String(a.status || '').toUpperCase() === 'ONLINE').length;
    if (badge) { badge.className = 'badge badge-green'; badge.textContent = 'Online'; }
    el.innerHTML = `
        <div class="metric-row" style="margin-top:0">
            <div class="mini-metric"><div class="label">Total Agents</div><div class="value">${agents.length}</div></div>
            <div class="mini-metric"><div class="label">Online</div><div class="value" style="color:var(--success)">${online}</div></div>
            <div class="mini-metric"><div class="label">Offline</div><div class="value" style="color:var(--accent-hover)">${Math.max(0, agents.length - online)}</div></div>
            <div class="mini-metric"><div class="label">API</div><div class="value" style="font-size:12px">/api/v1/fleet</div></div>
        </div>
        <div style="margin-top:12px"><a href="/fleet" class="btn btn-sm">Manage Fleet</a></div>`;
}

async function loadC2Status() {
    const data = await apiFetch('/api/dashboard/c2/status');
    if (!data) return;
    const urlInput = document.getElementById('c2HttpsUrl');
    if (urlInput) urlInput.value = (data.https_covert && data.https_covert.url) || '';
    const dns = data.dns || {};
    const stats = data.stats || {};
    const set = (id, value) => { const e = document.getElementById(id); if (e) e.textContent = value; };
    set('c2DnsDomain', dns.domain || '--');
    set('c2DnsNameserver', `${dns.nameserver || '--'}:${dns.port || '--'}`);
    set('c2DnsPort', dns.port || '--');
    set('c2PendingCount', stats.commands_pending ?? '--');
    const dnsBadge = document.getElementById('c2DnsBadge');
    if (dnsBadge) {
        dnsBadge.textContent = dns.enabled ? 'Enabled' : 'Disabled';
        dnsBadge.className = 'badge ' + (dns.enabled ? 'badge-green' : 'badge-amber');
    }
}

async function loadC2Beacons() {
    const tbody = document.getElementById('c2BeaconsBody');
    if (!tbody) return;
    const data = await apiFetch('/api/dashboard/c2/beacons?limit=100');
    const beacons = (data && data.beacons) || [];
    if (!beacons.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="empty-state-sm">No C2 beacons received yet.</td></tr>';
        return;
    }
    tbody.innerHTML = beacons.map(b => {
        const payload = b.payload && typeof b.payload === 'object' ? JSON.stringify(b.payload) : String(b.payload || '');
        return `<tr>
            <td style="font-family:var(--font-mono);font-size:11px">${escapeHtmlSafe(formatRelativeTime(b.created_at))}</td>
            <td style="font-family:var(--font-mono);font-size:11px">${escapeHtmlSafe(b.agent_id || '--')}</td>
            <td><span class="badge">${escapeHtmlSafe(b.channel || '--')}</span></td>
            <td><span class="badge badge-red">${escapeHtmlSafe(b.msg_type || '--')}</span></td>
            <td style="max-width:360px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${escapeHtmlSafe(payload)}">${escapeHtmlSafe(payload.slice(0, 180))}</td>
            <td style="font-family:var(--font-mono);font-size:11px">${escapeHtmlSafe(b.remote || '--')}</td>
        </tr>`;
    }).join('');
}

async function queueC2Command() {
    const agentId = document.getElementById('c2CmdAgent').value.trim();
    const action = document.getElementById('c2CmdAction').value.trim();
    const msg = document.getElementById('c2CmdMsg');
    if (!action) {
        if (msg) msg.textContent = 'Action is required';
        return;
    }
    let parameters = {};
    const rawParams = (document.getElementById('c2CmdParams').value || '').trim();
    if (rawParams) {
        try {
            parameters = JSON.parse(rawParams);
        } catch (e) {
            if (msg) msg.textContent = 'Parameters must be valid JSON';
            return;
        }
    }
    try {
        await apiSend('/api/dashboard/c2/commands', 'POST', { agent_id: agentId, action, parameters });
        if (msg) msg.textContent = 'Command queued';
        showToast('C2 command queued', action, 'success');
        await loadC2Status();
    } catch (e) {
        if (msg) msg.textContent = e.message || 'Queue failed';
        showToast('Queue failed', e.message || '', 'error');
    }
}
