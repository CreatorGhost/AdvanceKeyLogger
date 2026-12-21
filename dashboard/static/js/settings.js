/* ============================================================
   Settings Page JS — editable runtime config + profiles + push
   ============================================================ */

const FIELD_GROUPS = [
    {
        title: 'General & Capture',
        tab: 'capture',
        fields: [
            { key: 'general.report_interval', type: 'number', min: 1, step: 1, label: 'Report interval (s)' },
            { key: 'capture.keyboard.enabled', type: 'bool', label: 'Keyboard capture' },
            { key: 'capture.mouse.enabled', type: 'bool', label: 'Mouse capture' },
            { key: 'capture.screenshot.enabled', type: 'bool', label: 'Screenshot capture' },
            { key: 'capture.screenshot.quality', type: 'number', min: 1, max: 100, label: 'Screenshot quality' },
            { key: 'capture.clipboard.enabled', type: 'bool', label: 'Clipboard capture' },
            { key: 'capture.window.enabled', type: 'bool', label: 'Window capture' },
            { key: 'capture.audio.enabled', type: 'bool', label: 'Audio capture' },
        ],
    },
    {
        title: 'Stealth',
        tab: 'stealth',
        fields: [
            { key: 'stealth.enabled', type: 'bool', label: 'Stealth enabled' },
            { key: 'stealth.level', type: 'select', label: 'Stealth level', options: ['off', 'low', 'medium', 'high', 'maximum'] },
            { key: 'stealth.hollowing.enabled', type: 'bool', label: 'Process hollowing' },
            { key: 'stealth.etw.enabled', type: 'bool', label: 'ETW evasion' },
        ],
    },
    {
        title: 'Harvest',
        tab: 'capture',
        fields: [
            { key: 'harvest.enabled', type: 'bool', label: 'Harvest enabled' },
            { key: 'harvest.interval_seconds', type: 'number', min: 1, step: 1, label: 'Interval (s)' },
            { key: 'harvest.change_detection', type: 'bool', label: 'Change detection' },
            { key: 'harvest.exfil', type: 'bool', label: 'Exfiltrate results' },
            { key: 'harvest.sources', type: 'list', label: 'Sources (comma-separated)' },
        ],
    },
    {
        title: 'Adaptive Capture',
        tab: 'capture',
        fields: [
            { key: 'adaptive.enabled', type: 'bool', label: 'Adaptive policy' },
            { key: 'adaptive.base_interval', type: 'number', min: 0.05, step: 0.05, label: 'Base interval (s)' },
            { key: 'adaptive.cpu_high_threshold', type: 'number', min: 0, max: 100, label: 'High CPU %' },
            { key: 'adaptive.cpu_critical_threshold', type: 'number', min: 0, max: 100, label: 'Critical CPU %' },
            { key: 'adaptive.memory_high_threshold', type: 'number', min: 0, max: 100, label: 'High memory %' },
            { key: 'adaptive.idle_pause_seconds', type: 'number', min: 0, step: 1, label: 'Idle threshold (s)' },
            { key: 'adaptive.idle_interval', type: 'number', min: 0.05, step: 0.05, label: 'Idle interval (s)' },
            { key: 'adaptive.burst_interval', type: 'number', min: 0.05, step: 0.05, label: 'Burst interval (s)' },
        ],
    },
    {
        title: 'Resource Budgets',
        tab: 'capture',
        fields: [
            { key: 'resources.enabled', type: 'bool', label: 'Resource budgets' },
            { key: 'resources.cpu_limit', type: 'number', min: 0, max: 100, label: 'CPU limit %' },
            { key: 'resources.memory_limit_mb', type: 'number', min: 1, step: 1, label: 'Memory limit (MB)' },
            { key: 'resources.disk_limit_mb', type: 'number', min: 1, step: 1, label: 'Disk limit (MB)' },
            { key: 'resources.check_interval', type: 'number', min: 0.1, step: 0.1, label: 'Check interval (s)' },
        ],
    },
    {
        title: 'Recording',
        tab: 'capture',
        fields: [
            { key: 'recording.enabled', type: 'bool', label: 'Session recording' },
        ],
    },
    {
        title: 'Transport',
        tab: 'transport',
        fields: [
            { key: 'transport.method', type: 'select', label: 'Transport method', options: ['http', 'websocket', 'dns', 'https_covert', 'domain_fronting', 'email', 'telegram'] },
            { key: 'transport.http.url', type: 'text', label: 'HTTP URL' },
            { key: 'transport.http.timeout', type: 'number', min: 1, step: 1, label: 'HTTP timeout (s)' },
            { key: 'transport.batch_size', type: 'number', min: 0, step: 1, label: 'Batch size' },
            { key: 'transport.retry_attempts', type: 'number', min: 0, step: 1, label: 'Retry attempts' },
            { key: 'transport.failover.enabled', type: 'bool', label: 'Transport failover' },
        ],
    },
    {
        title: 'C2 Covert Channel',
        tab: 'transport',
        fields: [
            { key: 'c2.enabled', type: 'bool', label: 'C2 beacon' },
            { key: 'c2.method', type: 'select', label: 'C2 method', options: ['dns', 'https_covert', 'domain_fronting'] },
            { key: 'c2.interval_seconds', type: 'number', min: 1, step: 1, label: 'C2 interval (s)' },
        ],
    },
    {
        title: 'Fleet',
        tab: 'fleet',
        fields: [
            { key: 'fleet.enabled', type: 'bool', label: 'Fleet controller' },
            { key: 'fleet.enrollment.required', type: 'bool', label: 'Require enrollment key' },
            { key: 'fleet.agent.controller_url', type: 'text', label: 'Controller URL' },
            { key: 'fleet.agent.heartbeat_interval', type: 'number', min: 1, step: 1, label: 'Heartbeat interval (s)' },
            { key: 'fleet.agent.command_poll_interval', type: 'number', min: 1, step: 1, label: 'Command poll interval (s)' },
        ],
    },
];

const state = {
    config: null,
    original: {},
    profiles: [],
    agents: [],
    selectedAgents: new Set(),
    editingProfile: null,
};

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('copyConfig').addEventListener('click', copyRawConfig);
    document.getElementById('saveSettingsBtn').addEventListener('click', saveSettings);
    document.getElementById('resetSettingsBtn').addEventListener('click', () => loadSettings().catch(console.error));
    document.getElementById('newProfileBtn').addEventListener('click', clearProfileEditor);
    document.getElementById('cancelProfileBtn').addEventListener('click', clearProfileEditor);
    document.getElementById('saveProfileBtn').addEventListener('click', saveProfile);
    document.getElementById('pushConfigBtn').addEventListener('click', pushConfigToAgents);
    wireSettingsTabs();
    loadSettings().catch(console.error);
    loadProfiles().catch(console.error);
    loadAgents().catch(console.error);
});

function wireSettingsTabs() {
    const tabs = document.querySelectorAll('#settingsTabs .tab');
    tabs.forEach(tab => {
        tab.addEventListener('click', () => {
            const target = tab.dataset.settingsTab;
            tabs.forEach(t => t.classList.toggle('active', t === tab));
            document.querySelectorAll('[id^="settings-tab-"]').forEach(panel => {
                panel.classList.toggle('active', panel.id === `settings-tab-${target}`);
            });
        });
    });
}

function getPath(obj, path) {
    return path.split('.').reduce((acc, key) => (acc && typeof acc === 'object' ? acc[key] : undefined), obj);
}

function setNested(target, path, value) {
    const parts = path.split('.');
    let cur = target;
    for (let i = 0; i < parts.length - 1; i++) {
        if (!cur[parts[i]] || typeof cur[parts[i]] !== 'object') cur[parts[i]] = {};
        cur = cur[parts[i]];
    }
    cur[parts[parts.length - 1]] = value;
}

async function loadSettings(silent = false) {
    const data = await apiFetch('/api/dashboard/config') || await apiFetch('/api/config');
    if (!data || !data.config) return;
    state.config = data.config;
    state.original = {};
    for (const group of FIELD_GROUPS) {
        for (const field of group.fields) {
            const value = getPath(state.config, field.key);
            state.original[field.key] = value === undefined ? defaultFieldValue(field) : value;
        }
    }
    renderSettingsForm();
    renderRawConfig(state.config);
    if (!silent) setSettingsStatus('Loaded current configuration.', 'info');
}

function renderSettingsForm() {
    const tabMap = {
        capture: 'settingsFormCapture',
        transport: 'settingsFormTransport',
        stealth: 'settingsFormStealth',
        fleet: 'settingsFormFleet',
    };
    for (const [tab, containerId] of Object.entries(tabMap)) {
        const container = document.getElementById(containerId);
        if (!container) continue;
        const groups = FIELD_GROUPS.filter(g => (g.tab || 'capture') === tab);
        if (!groups.length) {
            container.innerHTML = '<div class="empty-state-sm">No settings in this tab.</div>';
            continue;
        }
        container.innerHTML = groups.map((group) => {
            const fields = group.fields.map((field) => renderField(field)).join('');
            return `
                <div class="settings-section">
                    <h3>${escapeHtmlSafe(group.title)}</h3>
                    <div class="settings-fields">${fields}</div>
                </div>`;
        }).join('');
    }
}

function defaultFieldValue(field) {
    if (field.type === 'bool') return false;
    if (field.type === 'number') return field.min !== undefined ? field.min : 0;
    if (field.type === 'list') return [];
    if (field.type === 'select') return (field.options && field.options[0]) || '';
    return '';
}

function renderField(field) {
    let value = getPath(state.config, field.key);
    if (value === undefined) value = defaultFieldValue(field);
    const id = `field-${field.key.replace(/\./g, '-')}`;
    let control = '';
    if (field.type === 'bool') {
        control = `<input type="checkbox" id="${id}" data-key="${field.key}" data-type="bool" ${value ? 'checked' : ''}>`;
    } else if (field.type === 'select') {
        const opts = field.options.map((o) => `<option value="${o}" ${String(value) === o ? 'selected' : ''}>${o}</option>`).join('');
        control = `<select id="${id}" data-key="${field.key}" data-type="select">${opts}</select>`;
    } else if (field.type === 'list') {
        const display = Array.isArray(value) ? value.join(', ') : String(value || '');
        control = `<input type="text" id="${id}" data-key="${field.key}" data-type="list" value="${escapeAttr(display)}">`;
    } else if (field.type === 'number') {
        const min = field.min !== undefined ? `min="${field.min}"` : '';
        const max = field.max !== undefined ? `max="${field.max}"` : '';
        const step = field.step !== undefined ? `step="${field.step}"` : 'step="any"';
        control = `<input type="number" id="${id}" data-key="${field.key}" data-type="number" ${min} ${max} ${step} value="${escapeAttr(value ?? '')}">`;
    } else {
        control = `<input type="text" id="${id}" data-key="${field.key}" data-type="text" value="${escapeAttr(value ?? '')}">`;
    }
    return `<div class="settings-field"><label for="${id}">${escapeHtmlSafe(field.label)}</label>${control}</div>`;
}

function readFieldValue(input) {
    const type = input.dataset.type;
    if (type === 'bool') return input.checked;
    if (type === 'number') {
        if (input.value === '') return undefined;
        return Number(input.value);
    }
    if (type === 'list') {
        return input.value.split(',').map((s) => s.trim()).filter(Boolean);
    }
    return input.value;
}

function buildPatch(changedOnly = true) {
    const patch = {};
    for (const group of FIELD_GROUPS) {
        for (const field of group.fields) {
            const input = document.querySelector(`[data-key="${field.key}"]`);
            if (!input) continue;
            const value = readFieldValue(input);
            if (value === undefined) continue;
            if (changedOnly) {
                if (JSON.stringify(value) === JSON.stringify(state.original[field.key])) continue;
            }
            setNested(patch, field.key, value);
        }
    }
    return patch;
}

async function saveSettings() {
    const patch = buildPatch(true);
    if (Object.keys(patch).length === 0) {
        setSettingsStatus('No changes to save.', 'info');
        return;
    }
    try {
        const res = await apiSend('/api/dashboard/config', 'PUT', { patch });
        const accepted = res.accepted || [];
        const rejected = res.rejected || {};
        const rejectedKeys = Object.keys(rejected);
        const message = rejectedKeys.length
            ? `Saved ${accepted.length}; rejected: ${rejectedKeys.map((k) => `${k} (${rejected[k]})`).join(', ')}`
            : `Saved ${accepted.length} setting(s).`;
        const level = rejectedKeys.length ? 'warning' : 'success';
        if (!rejectedKeys.length) showToast('Settings saved', `${accepted.length} key(s) updated`);
        await loadSettings(true);
        setSettingsStatus(message, level);
    } catch (err) {
        setSettingsStatus(`Save failed: ${err.message}`, 'error');
    }
}

function setSettingsStatus(message, level) {
    const el = document.getElementById('settingsStatus');
    if (!el) return;
    el.textContent = message;
    el.style.color = level === 'error' ? 'var(--danger)'
        : level === 'warning' ? 'var(--warning)'
        : level === 'success' ? 'var(--success)' : 'var(--text-secondary)';
}

async function loadProfiles() {
    const data = await apiFetch('/api/dashboard/profiles');
    state.profiles = (data && data.profiles) || [];
    const el = document.getElementById('profileList');
    if (!el) return;
    if (!state.profiles.length) {
        el.innerHTML = '<div class="empty-state-sm">No profiles yet. Create one with the editor.</div>';
        return;
    }
    el.innerHTML = state.profiles.map((p) => `
        <div class="profile-item">
            <div>
                <div class="profile-name">${escapeHtmlSafe(p.name)}</div>
                <div class="profile-meta">${escapeHtmlSafe(p.description || 'No description')}${p.extends ? ` · extends ${escapeHtmlSafe(p.extends)}` : ''}</div>
            </div>
            <div class="profile-actions">
                <button class="btn btn-sm" data-edit-profile="${escapeAttr(p.name)}">Edit</button>
                <button class="btn btn-sm" data-push-profile="${escapeAttr(p.name)}">Push</button>
                <button class="btn btn-sm btn-danger" data-delete-profile="${escapeAttr(p.name)}">Delete</button>
            </div>
        </div>`).join('');
    el.querySelectorAll('[data-edit-profile]').forEach((btn) =>
        btn.addEventListener('click', () => editProfile(btn.dataset.editProfile)));
    el.querySelectorAll('[data-push-profile]').forEach((btn) =>
        btn.addEventListener('click', () => pushProfile(btn.dataset.pushProfile)));
    el.querySelectorAll('[data-delete-profile]').forEach((btn) =>
        btn.addEventListener('click', () => deleteProfile(btn.dataset.deleteProfile)));
}

function clearProfileEditor() {
    state.editingProfile = null;
    document.getElementById('profileEditorMode').textContent = 'New profile';
    document.getElementById('profileName').value = '';
    document.getElementById('profileName').disabled = false;
    document.getElementById('profileDescription').value = '';
    document.getElementById('profileExtends').value = '';
    document.getElementById('profileOverrides').value = '';
    document.getElementById('profileStatus').textContent = '';
}

function editProfile(name) {
    const profile = state.profiles.find((p) => p.name === name);
    if (!profile) return;
    state.editingProfile = name;
    document.getElementById('profileEditorMode').textContent = `Editing ${name}`;
    document.getElementById('profileName').value = profile.name;
    document.getElementById('profileName').disabled = true;
    document.getElementById('profileDescription').value = profile.description || '';
    document.getElementById('profileExtends').value = profile.extends || '';
    document.getElementById('profileOverrides').value = yamlStringify(profile.overrides || {}, 0);
    document.getElementById('profileStatus').textContent = '';
}

function parseScalar(raw) {
    const text = String(raw).trim();
    if (text === 'true') return true;
    if (text === 'false') return false;
    if (text === 'null' || text === '~') return null;
    if (/^-?\d+(\.\d+)?$/.test(text)) return Number(text);
    if ((text.startsWith('"') && text.endsWith('"')) || (text.startsWith("'") && text.endsWith("'"))) {
        return text.slice(1, -1);
    }
    if (text.startsWith('[') && text.endsWith(']')) {
        try { return JSON.parse(text); } catch { /* fall through */ }
    }
    return text;
}

function parseYamlLite(text) {
    const trimmed = String(text || '').trim();
    if (!trimmed) return {};
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
        return JSON.parse(trimmed);
    }
    const lines = trimmed.split('\n')
        .map((line) => line.replace(/\t/g, '  ').replace(/\s+$/, ''))
        .filter((line) => line.trim() && !line.trim().startsWith('#'));
    let index = 0;
    const indentOf = (line) => line.match(/^\s*/)[0].length;
    function parseBlock(indent) {
        if (index >= lines.length) return {};
        const first = lines[index].trim();
        if (first.startsWith('- ')) {
            const arr = [];
            while (index < lines.length && indentOf(lines[index]) === indent && lines[index].trim().startsWith('- ')) {
                arr.push(parseScalar(lines[index].trim().slice(2)));
                index++;
            }
            return arr;
        }
        const obj = {};
        while (index < lines.length) {
            const line = lines[index];
            const ind = indentOf(line);
            if (ind < indent) break;
            if (ind > indent) { index++; continue; }
            const content = line.trim();
            const sep = content.indexOf(':');
            if (sep === -1) { index++; continue; }
            const key = content.slice(0, sep).trim();
            const rest = content.slice(sep + 1).trim();
            index++;
            if (rest === '') {
                if (index < lines.length && indentOf(lines[index]) > indent) {
                    obj[key] = parseBlock(indentOf(lines[index]));
                } else {
                    obj[key] = null;
                }
            } else {
                obj[key] = parseScalar(rest);
            }
        }
        return obj;
    }
    const parsed = parseBlock(0);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
}

async function saveProfile() {
    const status = document.getElementById('profileStatus');
    const name = document.getElementById('profileName').value.trim();
    if (!name) {
        status.textContent = 'Name is required';
        return;
    }
    let overrides;
    try {
        overrides = parseYamlLite(document.getElementById('profileOverrides').value);
    } catch (err) {
        status.textContent = `Invalid overrides: ${err.message}`;
        return;
    }
    const body = {
        name,
        description: document.getElementById('profileDescription').value.trim(),
        extends: document.getElementById('profileExtends').value.trim() || null,
        overrides,
    };
    try {
        if (state.editingProfile) {
            await apiSend(`/api/dashboard/profiles/${encodeURIComponent(state.editingProfile)}`, 'PUT', body);
            status.textContent = 'Profile updated';
        } else {
            await apiSend('/api/dashboard/profiles', 'POST', body);
            status.textContent = 'Profile created';
        }
        await loadProfiles();
        clearProfileEditor();
        showToast('Profile saved', name);
    } catch (err) {
        status.textContent = `Save failed: ${err.message}`;
    }
}

async function deleteProfile(name) {
    if (!confirm(`Delete profile "${name}"?`)) return;
    try {
        await apiSend(`/api/dashboard/profiles/${encodeURIComponent(name)}`, 'DELETE');
        if (state.editingProfile === name) clearProfileEditor();
        await loadProfiles();
        showToast('Profile deleted', name);
    } catch (err) {
        showToast('Delete failed', err.message, 'error');
    }
}

async function loadAgents() {
    const data = await apiFetch('/api/dashboard/fleet/agents');
    state.agents = (data && data.agents) || [];
    const el = document.getElementById('agentPushList');
    if (!el) return;
    if (!state.agents.length) {
        el.innerHTML = '<div class="empty-state-sm">No fleet agents online (or fleet controller unavailable).</div>';
        return;
    }
    el.innerHTML = state.agents.map((agent) => `
        <label class="agent-check">
            <input type="checkbox" data-agent-id="${escapeAttr(agent.agent_id)}">
            <span>${escapeHtmlSafe(agent.hostname || agent.agent_id)} · <span class="setting-key">${escapeHtmlSafe(agent.agent_id)}</span> · ${escapeHtmlSafe(agent.status || '')}</span>
        </label>`).join('');
    el.querySelectorAll('[data-agent-id]').forEach((cb) =>
        cb.addEventListener('change', () => {
            if (cb.checked) state.selectedAgents.add(cb.dataset.agentId);
            else state.selectedAgents.delete(cb.dataset.agentId);
        }));
}

function selectedAgentIds() {
    return Array.from(state.selectedAgents);
}

function setPushStatus(message, isError = false) {
    const el = document.getElementById('pushStatus');
    if (!el) return;
    el.textContent = message;
    el.style.color = isError ? 'var(--danger)' : 'var(--text-secondary)';
}

async function pushProfile(name) {
    const ids = selectedAgentIds();
    if (!ids.length) {
        setPushStatus('Select at least one agent first.', true);
        return;
    }
    try {
        const res = await apiSend('/api/dashboard/fleet/commands/bulk', 'POST', {
            agent_ids: ids,
            action: 'apply_profile',
            parameters: { name },
        });
        setPushStatus(`Profile "${name}" queued: ${(res.queued || []).length}, skipped: ${(res.skipped || []).length}`);
        showToast('Profile pushed', name);
    } catch (err) {
        setPushStatus(`Push failed: ${err.message}`, true);
    }
}

async function pushConfigToAgents() {
    const ids = selectedAgentIds();
    if (!ids.length) {
        setPushStatus('Select at least one agent first.', true);
        return;
    }
    const patch = buildPatch(false);
    if (!Object.keys(patch).length) {
        setPushStatus('No settings to push.', true);
        return;
    }
    try {
        const res = await apiSend('/api/dashboard/fleet/commands/bulk', 'POST', {
            agent_ids: ids,
            action: 'update_config',
            parameters: { patch },
        });
        setPushStatus(`Config queued: ${(res.queued || []).length}, skipped: ${(res.skipped || []).length}`);
        showToast('Settings pushed', `${(res.queued || []).length} agent(s)`);
    } catch (err) {
        setPushStatus(`Push failed: ${err.message}`, true);
    }
}

function escapeAttr(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/"/g, '&quot;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
}

function renderRawConfig(config) {
    const el = document.getElementById('rawConfig');
    el.textContent = yamlStringify(config, 0);
}

function yamlStringify(obj, indent) {
    let result = '';
    const pad = '  '.repeat(indent);
    for (const [key, value] of Object.entries(obj || {})) {
        if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
            result += `${pad}${key}:\n${yamlStringify(value, indent + 1)}`;
        } else if (Array.isArray(value)) {
            result += `${pad}${key}:\n`;
            for (const item of value) {
                result += `${pad}  - ${item}\n`;
            }
        } else {
            let display = value;
            if (typeof value === 'string') display = `"${value}"`;
            result += `${pad}${key}: ${display}\n`;
        }
    }
    return result;
}

async function copyRawConfig() {
    const raw = document.getElementById('rawConfig').textContent;
    try {
        await navigator.clipboard.writeText(raw);
        const btn = document.getElementById('copyConfig');
        const original = btn.innerHTML;
        btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> Copied!';
        setTimeout(() => { btn.innerHTML = original; }, 2000);
    } catch {
        const textarea = document.createElement('textarea');
        textarea.value = raw;
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand('copy');
        document.body.removeChild(textarea);
    }
}
