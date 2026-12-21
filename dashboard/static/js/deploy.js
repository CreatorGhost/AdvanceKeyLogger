/* ============================================================
   One-click mission deploy — presets, orchestration, bundle
   ============================================================ */

(function () {
    let presets = [];
    let selectedPresetId = 'full_monitor';
    let targetOs = 'linux';
    let nameTouched = false;

    const $ = (id) => document.getElementById(id);

    const PRESET_ICONS = {
        monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/>',
        ghost: '<path d="M12 2a7 7 0 0 0-7 7v12l3-2 4 2 4-2 3 2V9a7 7 0 0 0-7-7z"/><circle cx="9.5" cy="10" r="1"/><circle cx="14.5" cy="10" r="1"/>',
        key: '<circle cx="7.5" cy="15.5" r="3.5"/><path d="M10 13l9-9 2 2-2 2 2 2-2 2-2-2-2 2"/>',
        radar: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><line x1="12" y1="12" x2="20" y2="4"/>',
        record: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3"/>',
        image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/>',
        mission: '<path d="M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z"/>',
    };

    document.addEventListener('DOMContentLoaded', () => {
        $('deployBtn').addEventListener('click', () => runDeploy().catch(console.error));
        $('deployName').addEventListener('input', () => { nameTouched = true; updateAdvancedLink(); });
        $('deployCampaign').addEventListener('input', updateAdvancedLink);
        $('deployTargetOs').querySelectorAll('.segmented-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                targetOs = btn.dataset.os;
                $('deployTargetOs').querySelectorAll('.segmented-btn').forEach(b => b.classList.toggle('active', b === btn));
                updateAdvancedLink();
            });
        });
        loadPresets().catch(console.error);
    });

    function escapeAttr(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/"/g, '&quot;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    function suggestName() {
        const preset = presets.find(p => p.id === selectedPresetId);
        const base = preset ? preset.id : 'mission';
        return `${base}-${Math.random().toString(36).slice(2, 8)}`;
    }

    async function loadPresets() {
        const data = await apiFetch('/api/dashboard/presets');
        presets = (data && data.presets) || [];
        const grid = $('presetGrid');
        if (!presets.length) {
            grid.innerHTML = '<div class="empty-state-sm">No mission presets available.</div>';
            return;
        }
        if (!presets.some(p => p.id === selectedPresetId)) selectedPresetId = presets[0].id;
        grid.innerHTML = presets.map(p => {
            const icon = PRESET_ICONS[p.icon] || PRESET_ICONS.mission;
            const bullets = (p.bullets || []).map(b => `<li>${escapeHtmlSafe(b)}</li>`).join('');
            return `
                <button type="button" class="preset-card ${p.id === selectedPresetId ? 'active' : ''}" data-preset-id="${escapeAttr(p.id)}">
                    <div class="preset-card-head">
                        <span class="preset-icon"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${icon}</svg></span>
                        <div>
                            <div class="preset-name">${escapeHtmlSafe(p.name)}</div>
                            <div class="preset-desc">${escapeHtmlSafe(p.description)}</div>
                        </div>
                    </div>
                    <ul class="preset-bullets">${bullets}</ul>
                </button>`;
        }).join('');
        grid.querySelectorAll('.preset-card').forEach(card => {
            card.addEventListener('click', () => {
                selectedPresetId = card.dataset.presetId;
                grid.querySelectorAll('.preset-card').forEach(c => c.classList.toggle('active', c === card));
                if (!nameTouched) $('deployName').value = suggestName();
                updateAdvancedLink();
            });
        });
        if (!nameTouched) $('deployName').value = suggestName();
        updateAdvancedLink();
        loadListenerHint().catch(() => {});
    }

    async function loadListenerHint() {
        const data = await apiFetch('/api/dashboard/payloads/defaults');
        if (!data) return;
        const hint = $('deployListenerHint');
        if (!hint) return;
        if (data.listener_running) {
            hint.textContent = `Listener running · ${data.listener_url}`;
        } else {
            hint.textContent = 'Listener stopped — Deploy will generate a key and start it';
        }
    }

    function updateAdvancedLink() {
        const params = new URLSearchParams({
            preset: selectedPresetId,
            name: $('deployName').value.trim(),
            target_os: targetOs,
            campaign: $('deployCampaign').value.trim(),
        });
        const url = `/payload?${params.toString()}`;
        const link = $('advancedDeployLink');
        const open = $('openAdvancedBtn');
        if (link) link.href = url;
        if (open) open.href = url;
    }

    async function runDeploy() {
        const btn = $('deployBtn');
        const status = $('deployStatus');
        const name = $('deployName').value.trim();
        const campaign = $('deployCampaign').value.trim();
        if (!selectedPresetId) {
            status.textContent = 'Select a mission preset.';
            return;
        }
        btn.disabled = true;
        status.textContent = 'Deploying — generating keys, starting listener, building bundle...';
        try {
            const res = await apiSend('/api/dashboard/deploy/oneclick', 'POST', {
                preset: selectedPresetId,
                name,
                target_os: targetOs,
                campaign,
            });
            status.textContent = 'Deployment ready.';
            showToast('Deployment ready', res.payload_id || '', 'success');
            renderResult(res);
        } catch (err) {
            status.textContent = `Deploy failed: ${err.message || ''}`;
            showToast('Deploy failed', err.message || '', 'error');
        } finally {
            btn.disabled = false;
        }
    }

    function renderResult(res) {
        const card = $('deployResultCard');
        const container = $('deployResult');
        card.style.display = 'block';
        const listener = res.listener || {};
        const listenerBits = [
            listener.key_generated ? 'server key generated' : 'existing server key',
            listener.started ? 'listener running' : 'listener not started',
        ].join(' · ');
        const warnings = (res.warnings || []).map(w => `<div class="warning-item">${escapeHtmlSafe(w)}</div>`).join('');
        const preset = presets.find(p => p.id === res.preset);
        const bullets = preset ? (preset.bullets || []).map(b => `<li>${escapeHtmlSafe(b)}</li>`).join('') : '';
        const advancedParams = new URLSearchParams({
            preset: res.preset || selectedPresetId,
            name: res.name || $('deployName').value.trim(),
            target_os: res.target_os || targetOs,
            campaign: $('deployCampaign').value.trim(),
        });
        container.innerHTML = `
            <div class="setting-item"><span class="setting-key">Payload ID</span><span class="setting-value">${escapeHtmlSafe(res.payload_id || '')}</span></div>
            <div class="setting-item"><span class="setting-key">Listener</span><span class="setting-value">${escapeHtmlSafe(listenerBits)}</span></div>
            <div class="deploy-result-grid">
                <div>
                    <div class="form-label">Run command</div>
                    <div class="input-row">
                        <input type="text" class="form-input" id="deployRunCommand" readonly value="${escapeAttr(res.run_command || '')}" style="font-family:var(--font-mono);font-size:11px">
                        <button class="btn copy-btn" id="copyRunCommandBtn">Copy</button>
                    </div>
                </div>
                <div>
                    <div class="form-label">Bundle</div>
                    <a class="btn btn-primary" href="${escapeAttr(res.bundle_url || '#')}" target="_blank">Download bundle (.zip)</a>
                </div>
            </div>
            ${bullets ? `<div style="margin-top:14px"><div class="form-label">What this mission enables</div><ul class="preset-bullets">${bullets}</ul></div>` : ''}
            <div class="page-head-actions" style="margin-top:16px">
                <a class="btn" href="/payload?${advancedParams.toString()}">Open in Advanced</a>
                <a class="btn" href="/fleet">View agents</a>
            </div>
            ${warnings ? `<div class="warning-list" style="display:flex;margin-top:14px">${warnings}</div>` : ''}`;
        const copyBtn = $('copyRunCommandBtn');
        if (copyBtn) {
            copyBtn.addEventListener('click', async () => {
                await copyToClipboard($('deployRunCommand').value || '');
                showToast('Run command copied', '', 'success');
            });
        }
        card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
})();
