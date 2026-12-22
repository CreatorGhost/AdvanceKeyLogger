/* ============================================================
   Captures Page JS — agent filters + window attribution
   ============================================================ */

document.addEventListener('DOMContentLoaded', async () => {
    await populateAgents();
    applyUrlFilters();
    loadCaptures().catch(console.error);

    document.getElementById('refreshCaptures').addEventListener('click', () => loadCaptures().catch(console.error));
    document.getElementById('captureTypeFilter').addEventListener('change', onFilterChange);
    document.getElementById('captureLimitFilter').addEventListener('change', onFilterChange);
    document.getElementById('captureAgentFilter').addEventListener('change', onFilterChange);
});

async function populateAgents() {
    const select = document.getElementById('captureAgentFilter');
    if (!select) return;
    const data = await apiFetch('/api/agents');
    const ids = (data && data.agents) || [];
    const current = select.value;
    select.innerHTML = '<option value="">All Agents</option>' + ids.map(id =>
        `<option value="${escapeHtml(id)}">${escapeHtml(id)}</option>`
    ).join('');
    if (current) select.value = current;
}

function applyUrlFilters() {
    const params = new URLSearchParams(window.location.search);
    const type = params.get('capture_type') || params.get('type') || '';
    const agent = params.get('agent_id') || '';
    const limit = params.get('limit') || '';
    if (type) document.getElementById('captureTypeFilter').value = type;
    if (agent) {
        const sel = document.getElementById('captureAgentFilter');
        if (!Array.from(sel.options).some(o => o.value === agent)) {
            const opt = document.createElement('option');
            opt.value = agent;
            opt.textContent = agent;
            sel.appendChild(opt);
        }
        sel.value = agent;
    }
    if (limit) document.getElementById('captureLimitFilter').value = limit;
}

function onFilterChange() {
    const params = new URLSearchParams();
    const type = document.getElementById('captureTypeFilter').value;
    const agent = document.getElementById('captureAgentFilter').value;
    const limit = document.getElementById('captureLimitFilter').value;
    if (type) params.set('capture_type', type);
    if (agent) params.set('agent_id', agent);
    if (limit && limit !== '50') params.set('limit', limit);
    const qs = params.toString();
    history.replaceState(null, '', qs ? `?${qs}` : window.location.pathname);
    loadCaptures().catch(console.error);
}

async function loadCaptures() {
    const type = document.getElementById('captureTypeFilter').value;
    const agent = document.getElementById('captureAgentFilter').value;
    const limit = document.getElementById('captureLimitFilter').value;

    let url = `/api/captures?limit=${encodeURIComponent(limit)}`;
    if (type) url += `&capture_type=${encodeURIComponent(type)}`;
    if (agent) url += `&agent_id=${encodeURIComponent(agent)}`;

    const data = await apiFetch(url);
    if (data) renderCapturesTable(data);
}

function renderCapturesTable(data) {
    const tbody = document.getElementById('capturesBody');
    const badge = document.getElementById('captureCountBadge');
    if (badge) badge.textContent = `${data.items.length} / ${data.total}`;

    if (data.items.length === 0) {
        tbody.innerHTML = `
            <tr><td colspan="7" class="empty-state">
                No captures found for this filter. Start monitoring to see data here.
            </td></tr>`;
        return;
    }

    tbody.innerHTML = data.items.map(item => {
        const typeClass = getTypeBadgeClass(item.capture_type);
        const statusClass = item.status === 'sent' ? 'badge-green' : 'badge-amber';
        const timestamp = item.timestamp ? new Date(item.timestamp).toLocaleString() : '--';
        const agent = item.agent_id
            ? `<a href="/agents/${encodeURIComponent(item.agent_id)}" style="color:var(--accent-hover);font-family:var(--font-mono);font-size:11px">${escapeHtml(item.agent_id)}</a>`
            : '<span class="text-muted">—</span>';
        const win = (item.window_app || item.window_title)
            ? `<div style="font-size:11.5px;color:var(--text-primary)">${escapeHtml(item.window_app || '')}</div>
               <div style="font-size:10.5px;color:var(--text-tertiary);max-width:180px;overflow:hidden;text-overflow:ellipsis">${escapeHtml(item.window_title || '')}</div>`
            : '<span class="text-muted">—</span>';

        return `
            <tr>
                <td style="font-family:var(--font-mono);color:var(--text-tertiary)">#${escapeHtml(String(item.id))}</td>
                <td><span class="badge ${typeClass}">${escapeHtml(item.capture_type || 'unknown')}</span></td>
                <td>${agent}</td>
                <td>${win}</td>
                <td title="${escapeHtml(item.data)}">${escapeHtml(truncate(item.data, 72))}</td>
                <td style="font-family:var(--font-mono);font-size:11px">${escapeHtml(timestamp)}</td>
                <td><span class="badge ${statusClass}">${escapeHtml(item.status || 'pending')}</span></td>
            </tr>
        `;
    }).join('');
}

function getTypeBadgeClass(type) {
    const map = {
        keystroke: 'badge-blue',
        keyboard: 'badge-blue',
        mouse: 'badge-green',
        clipboard: 'badge-amber',
        window: 'badge',
        screenshot: 'badge-red',
    };
    return map[type] || 'badge';
}

function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    const div = document.createElement('div');
    div.textContent = String(str);
    return div.innerHTML;
}

function truncate(str, max) {
    if (!str) return '';
    return String(str).length > max ? String(str).substring(0, max) + '...' : String(str);
}
