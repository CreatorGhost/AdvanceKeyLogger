/* ============================================================
   Carrier Studio — stego embed, verify, launcher downloads
   ============================================================ */

const carrierEl = (id) => document.getElementById(id);

function formatCapacity(value) {
    if (value === null || value === undefined) return 'n/a';
    if (value === 'unlimited') return 'unlimited';
    if (typeof value === 'number') {
        if (value >= 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(2)} MB`;
        if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`;
        return `${value} bytes`;
    }
    return String(value);
}

document.addEventListener('DOMContentLoaded', () => {
    carrierEl('carrierFile').addEventListener('change', onCarrierSelected);
    carrierEl('embedCarrierBtn').addEventListener('click', () => embedCarrier().catch(console.error));
    carrierEl('refreshCarriersBtn').addEventListener('click', () => loadCarriers().catch(console.error));
    loadPayloads().catch(console.error);
    loadCarriers().catch(console.error);
});

function selectedMode() {
    const el = document.querySelector('input[name="carrierMode"]:checked');
    return el ? el.value : 'trailer';
}

async function onCarrierSelected() {
    const file = carrierEl('carrierFile').files[0];
    const container = carrierEl('carrierCapacity');
    const badge = carrierEl('carrierTypeBadge');
    if (!file) {
        badge.textContent = 'No file';
        container.innerHTML = '<div class="empty-state-sm">Choose a carrier to see dimensions and capacity per mode.</div>';
        return;
    }
    badge.textContent = 'Analyzing...';
    const fd = new FormData();
    fd.append('carrier', file);
    try {
        const res = await fetch('/api/dashboard/carriers/capacity', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-CSRF-Token': getCsrfToken() },
            body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        badge.textContent = data.carrier_type || 'carrier';
        const caps = data.capacities || {};
        container.innerHTML = `
            <div class="setting-item"><span class="setting-key">File</span><span class="setting-value">${escapeHtmlSafe(data.original_name || file.name)}</span></div>
            <div class="setting-item"><span class="setting-key">Type / Format</span><span class="setting-value">${escapeHtmlSafe(data.carrier_type)} · ${escapeHtmlSafe(data.format)}</span></div>
            <div class="setting-item"><span class="setting-key">Size</span><span class="setting-value">${escapeHtmlSafe(formatCapacity(data.size))}</span></div>
            ${data.dimensions ? `<div class="setting-item"><span class="setting-key">Dimensions</span><span class="setting-value">${escapeHtmlSafe(data.dimensions)}</span></div>` : ''}
            <div class="setting-item"><span class="setting-key">trailer</span><span class="setting-value">${escapeHtmlSafe(formatCapacity(caps.trailer))}</span></div>
            <div class="setting-item"><span class="setting-key">metadata</span><span class="setting-value">${escapeHtmlSafe(formatCapacity(caps.metadata))}</span></div>
            <div class="setting-item"><span class="setting-key">lsb</span><span class="setting-value">${escapeHtmlSafe(formatCapacity(caps.lsb))}</span></div>
            <div class="setting-item"><span class="setting-key">polyglot</span><span class="setting-value">${escapeHtmlSafe(formatCapacity(caps.polyglot))}</span></div>`;
    } catch (err) {
        badge.textContent = 'Invalid';
        container.innerHTML = `<div class="warning-item">${escapeHtmlSafe(err.message || 'Capacity check failed')}</div>`;
    }
}

async function loadPayloads() {
    const select = carrierEl('carrierPayloadSelect');
    const data = await apiFetch('/api/dashboard/payloads?limit=200');
    const payloads = (data && data.payloads) || [];
    select.innerHTML = '<option value="">No payload selected</option>' + payloads.map(p => {
        const label = `${p.name || 'payload'} · ${p.payload_id || p.id} · ${p.target_os || ''}`;
        return `<option value="${escapeHtmlSafe(p.payload_id || p.id)}">${escapeHtmlSafe(label)}</option>`;
    }).join('');
}

async function embedCarrier() {
    const file = carrierEl('carrierFile').files[0];
    const status = carrierEl('embedStatus');
    if (!file) {
        status.textContent = 'Select a carrier file first.';
        return;
    }
    const payloadId = carrierEl('carrierPayloadSelect').value;
    const payloadFile = carrierEl('carrierPayloadFile').files[0];
    if (!payloadId && !payloadFile) {
        status.textContent = 'Select a built payload or upload a payload file.';
        return;
    }
    const fd = new FormData();
    fd.append('carrier', file);
    if (payloadFile) fd.append('payload_file', payloadFile);
    fd.append('payload_id', payloadId);
    fd.append('mode', selectedMode());
    fd.append('passphrase', carrierEl('carrierPassphrase').value || '');
    fd.append('launcher', carrierEl('carrierLauncher').value || 'none');
    const btn = carrierEl('embedCarrierBtn');
    btn.disabled = true;
    status.textContent = 'Embedding and verifying...';
    try {
        const res = await fetch('/api/dashboard/carriers/embed', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-CSRF-Token': getCsrfToken() },
            body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        status.textContent = 'Embedded and verified successfully.';
        showToast('Carrier created', data.output_name || '', 'success');
        renderEmbedResult(data);
        await loadCarriers();
    } catch (err) {
        status.textContent = err.message || 'Embed failed';
        showToast('Embed failed', err.message || '', 'error');
    } finally {
        btn.disabled = false;
    }
}

function renderEmbedResult(data) {
    const card = carrierEl('carrierResultCard');
    const container = carrierEl('carrierResult');
    const badge = carrierEl('carrierVerifyBadge');
    card.style.display = 'block';
    const verify = data.verify || {};
    badge.textContent = verify.ok ? 'Verified' : 'Verify failed';
    badge.className = 'badge ' + (verify.ok ? 'badge-green' : 'badge-red');
    const id = data.carrier_id || '';
    container.innerHTML = `
        <div class="setting-item"><span class="setting-key">Carrier ID</span><span class="setting-value">${escapeHtmlSafe(id)}</span></div>
        <div class="setting-item"><span class="setting-key">Output</span><span class="setting-value">${escapeHtmlSafe(data.output_name || '')}</span></div>
        <div class="setting-item"><span class="setting-key">Capacity used</span><span class="setting-value">${escapeHtmlSafe(String(data.capacity ?? 0))}</span></div>
        <div class="setting-item"><span class="setting-key">Payload sha256</span><span class="setting-value" style="font-size:10px">${escapeHtmlSafe((verify.sha256 || '').slice(0, 32))}…</span></div>
        <div class="page-head-actions" style="margin-top:12px">
            <a class="btn btn-primary btn-sm" href="/api/dashboard/carriers/${encodeURIComponent(id)}/download/carrier">Download Carrier</a>
            ${data.launcher_name ? `<a class="btn btn-sm" href="/api/dashboard/carriers/${encodeURIComponent(id)}/download/launcher">Download ${escapeHtmlSafe(data.launcher_name)}</a>` : ''}
        </div>
        ${data.stub_url ? `
            <label class="form-label" style="margin-top:12px">Stub carrier URL</label>
            <div class="input-row">
                <input type="text" class="form-input" id="carrierStubUrl" readonly value="${escapeHtmlSafe(data.stub_url)}" style="font-family:var(--font-mono);font-size:11px">
                <button class="btn copy-btn" id="copyStubUrlBtn">Copy</button>
            </div>` : ''}`;
    const copyBtn = carrierEl('copyStubUrlBtn');
    if (copyBtn) {
        copyBtn.addEventListener('click', async () => {
            await copyToClipboard(carrierEl('carrierStubUrl').value);
            showToast('Stub URL copied', '', 'success');
        });
    }
}

async function loadCarriers() {
    const tbody = carrierEl('carrierHistoryBody');
    if (!tbody) return;
    const data = await apiFetch('/api/dashboard/carriers');
    const carriers = (data && data.carriers) || [];
    if (!carriers.length) {
        tbody.innerHTML = '<tr><td colspan="5" class="empty-state-sm">No carriers created yet.</td></tr>';
        return;
    }
    tbody.innerHTML = carriers.map(c => `
        <tr>
            <td>
                <div style="font-weight:600">${escapeHtmlSafe(c.name || 'carrier')}</div>
                <div class="artifact-meta">${escapeHtmlSafe(c.carrier_type || '')} · ${escapeHtmlSafe(c.original_name || '')}</div>
            </td>
            <td><span class="badge">${escapeHtmlSafe(c.mode || '')}</span></td>
            <td>${escapeHtmlSafe(formatCapacity(c.payload_size))}<div class="artifact-meta">${escapeHtmlSafe(c.payload_id || 'upload')}</div></td>
            <td style="font-family:var(--font-mono);font-size:11px">${escapeHtmlSafe(formatRelativeTime(c.created_at))}</td>
            <td style="text-align:right;white-space:nowrap">
                <a class="btn btn-sm" href="/api/dashboard/carriers/${encodeURIComponent(c.id)}/download/carrier">Carrier</a>
                ${c.launcher_path ? `<a class="btn btn-sm" href="/api/dashboard/carriers/${encodeURIComponent(c.id)}/download/launcher">Launcher</a>` : ''}
                <button class="btn btn-sm" data-verify-carrier="${escapeHtmlSafe(c.id)}">Verify</button>
                <button class="btn btn-sm btn-danger" data-delete-carrier="${escapeHtmlSafe(c.id)}">Delete</button>
            </td>
        </tr>`).join('');
    tbody.querySelectorAll('[data-verify-carrier]').forEach(btn =>
        btn.addEventListener('click', () => verifyCarrier(btn.dataset.verifyCarrier)));
    tbody.querySelectorAll('[data-delete-carrier]').forEach(btn =>
        btn.addEventListener('click', () => deleteCarrier(btn.dataset.deleteCarrier)));
}

async function verifyCarrier(id) {
    const passphrase = prompt('Passphrase used for this carrier (leave blank if none):', '');
    if (passphrase === null) return;
    try {
        const res = await apiSend(`/api/dashboard/carriers/${encodeURIComponent(id)}/verify`, 'POST', { passphrase });
        if (res.ok) {
            showToast('Carrier verified', `sha256 ${String(res.payload_sha256 || '').slice(0, 16)}…`, 'success');
        } else {
            showToast('Verification failed', res.error || 'Hash mismatch', 'error');
        }
    } catch (err) {
        showToast('Verification failed', err.message || '', 'error');
    }
}

async function deleteCarrier(id) {
    if (!confirm('Delete this carrier and its artifacts?')) return;
    try {
        await apiSend(`/api/dashboard/carriers/${encodeURIComponent(id)}`, 'DELETE');
        showToast('Carrier deleted', '', 'success');
        await loadCarriers();
    } catch (err) {
        showToast('Delete failed', err.message || '', 'error');
    }
}
