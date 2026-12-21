/* ============================================================
   Unified per-agent timeline
   ============================================================ */

document.addEventListener('DOMContentLoaded', () => {
    const page = document.getElementById('agentTimelinePage');
    if (!page) return;
    const agentId = page.dataset.agentId || '';
    const limitSel = document.getElementById('timelineLimit');

    document.getElementById('refreshTimelineBtn').addEventListener('click', () => load().catch(console.error));
    if (limitSel) limitSel.addEventListener('change', () => load().catch(console.error));
    setInterval(() => {
        if (!document.hidden) load().catch(() => {});
    }, 12000);

    loadAgentHeader(agentId).catch(() => {});
    load().catch(console.error);

    async function load() {
        const limit = limitSel ? limitSel.value : '200';
        const data = await apiFetch(`/api/dashboard/agents/${encodeURIComponent(agentId)}/timeline?limit=${encodeURIComponent(limit)}`);
        if (!data) return;
        const counts = data.counts || {};
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
        set('timelineTotal', formatNumber(data.total || 0));
        set('timelineCaptures', formatNumber(counts.capture || 0));
        set('timelineHarvest', formatNumber(counts.harvest || 0));
        set('timelineCommands', formatNumber(counts.command || 0));
        renderTimeline(data.events || []);
    }

    async function loadAgentHeader(id) {
        const agent = await apiFetch(`/api/dashboard/fleet/agents/${encodeURIComponent(id)}`);
        if (!agent) return;
        const title = document.getElementById('timelineHeaderTitle');
        const sub = document.getElementById('timelineHeaderSub');
        if (title) title.textContent = agent.hostname || agent.agent_id;
        if (sub) sub.textContent = `${String(agent.status || '').toUpperCase()} · ${agent.platform || '--'} · last seen ${formatRelativeTime(agent.last_seen)}`;
    }

    function renderTimeline(events) {
        const list = document.getElementById('timelineList');
        if (!list) return;
        if (!events.length) {
            list.innerHTML = '<div class="empty-state">No events recorded for this agent yet.</div>';
            return;
        }
        list.innerHTML = `<div class="timeline">${events.map(ev => {
            const kind = ev.kind || 'capture';
            const cls = kind === 'command' ? 'command' : kind === 'harvest' ? 'harvest' : '';
            const ts = ev.timestamp ? new Date(ev.timestamp * 1000).toLocaleString() : '--';
            let title = '';
            let body = '';
            if (kind === 'capture') {
                title = `<span class="badge badge-blue">${escapeHtml(ev.type || 'capture')}</span>`;
                body = `<div class="timeline-body">${escapeHtml(String(ev.data || '').slice(0, 400))}${ev.file_path ? `<div class="artifact-meta">${escapeHtml(ev.file_path)}</div>` : ''}</div>`;
            } else if (kind === 'harvest') {
                title = `<span class="badge badge-amber">${escapeHtml(ev.type || 'harvest')}</span>`;
                const d = ev.data || {};
                const label = d.identifier || d.username || d.url || d.host || d.name || d.browser || '';
                body = `<div class="timeline-body">${label ? `<strong>${escapeHtml(label)}</strong>` : ''}<pre>${escapeHtml(JSON.stringify(d, null, 2))}</pre></div>`;
            } else if (kind === 'command') {
                const status = String(ev.status || '').toUpperCase();
                const statusClass = status === 'COMPLETED' ? 'badge-green' : status === 'FAILED' ? 'badge-red' : 'badge-amber';
                title = `<span class="badge">${escapeHtml(ev.type || 'command')}</span> <span class="badge ${statusClass}">${escapeHtml(status)}</span>`;
                body = `<div class="timeline-body">${ev.error ? `<span class="text-danger">${escapeHtml(ev.error)}</span>` : `<pre>${escapeHtml(JSON.stringify(ev.result, null, 2))}</pre>`}</div>`;
            } else {
                title = `<span class="badge">${escapeHtml(kind)}</span>`;
            }
            return `<div class="timeline-item ${cls}">
                <div class="timeline-head">
                    <div class="timeline-title">${title}</div>
                    <span class="timeline-time">${escapeHtml(ts)}</span>
                </div>
                ${body}
            </div>`;
        }).join('')}</div>`;
    }

    function escapeHtml(str) {
        if (str === null || str === undefined) return '';
        const div = document.createElement('div');
        div.textContent = String(str);
        return div.innerHTML;
    }
});
