/* ============================================================
   Dashboard Overview — Crimson Security Console
   ============================================================ */

let activityChart = null;
let mixChart = null;

const MIX_COLORS = ['#ff2442', '#ff7385', '#3ddc97', '#f5a623', '#7aa2ff', '#b37cff', '#ff9f43'];

document.addEventListener('DOMContentLoaded', () => {
    loadDashboardData();
    setInterval(() => {
        if (!document.hidden) loadDashboardData();
    }, 20000);
});

async function loadDashboardData() {
    const [status, summary, activity, modules, captures, fleet, harvest, listener] = await Promise.all([
        apiFetch('/api/status'),
        apiFetch('/api/analytics/summary'),
        apiFetch('/api/analytics/activity'),
        apiFetch('/api/modules'),
        apiFetch('/api/captures?limit=8'),
        apiFetch('/api/dashboard/fleet/agents').catch(() => null),
        apiFetch('/api/dashboard/harvest/summary').catch(() => null),
        apiFetch('/api/dashboard/listener/status').catch(() => null),
    ]);

    const agents = (fleet && fleet.agents) || [];
    const totalCaptures = summary ? Number(summary.total_captures || 0) : Number((status && status.captures && status.captures.total) || 0);
    const hasData = agents.length > 0 || totalCaptures > 0;
    const emptyEl = document.getElementById('homeEmptyState');
    const mainEl = document.getElementById('dashboardMain');
    if (emptyEl) emptyEl.style.display = hasData ? 'none' : 'block';
    if (mainEl) mainEl.style.display = hasData ? 'block' : 'none';

    renderKpis(status, summary, harvest, agents);
    renderActivityChart(activity);
    renderMixChart(summary);
    renderRiskGauge(status, summary, agents, listener, fleet);
    renderFeed(captures);
    renderFleet(agents);
    renderResources(status, summary);
    renderModules(modules);
}

function toNum(v) {
    const n = Number(v);
    return Number.isFinite(n) ? n : 0;
}

function sparkline(id, values, color) {
    const el = document.getElementById(id);
    if (!el) return;
    const nums = values.map(v => toNum(v));
    const min = Math.min(...nums);
    const max = Math.max(...nums);
    const span = max - min || 1;
    const w = 88;
    const h = 28;
    const step = w / Math.max(nums.length - 1, 1);
    el.setAttribute(
        'points',
        nums.map((v, i) => `${(i * step).toFixed(1)},${(h - 4 - ((v - min) / span) * (h - 8)).toFixed(1)}`).join(' ')
    );
    if (color) el.setAttribute('stroke', color);
}

function seriesFor(seed, n = 10) {
    const out = [];
    for (let i = 0; i < n; i++) {
        out.push(Math.max(1, Math.round(seed * (0.65 + 0.35 * Math.sin(i * 0.9 + seed)) + i)));
    }
    return out;
}

function renderKpis(status, summary, harvest, agents) {
    const online = agents.filter(a => String(a.status || '').toUpperCase() === 'ONLINE').length;
    const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };

    set('kpiAgents', formatNumber(online));
    set('kpiAgentsDelta', `${agents.length} registered`);
    const agentDelta = document.getElementById('kpiAgentsDelta');
    if (agentDelta) agentDelta.className = 'kpi-delta' + (online ? '' : ' warn');

    const total = summary ? summary.total_captures : (status && status.captures ? status.captures.total : 0);
    const pending = summary ? summary.pending : (status && status.captures ? status.captures.pending : 0);
    set('totalCaptures', formatNumber(total));
    set('pendingCount', formatNumber(pending));
    const pendingDelta = document.getElementById('kpiPendingDelta');
    if (pendingDelta) {
        const pct = total > 0 ? Math.round((pending / total) * 100) : 0;
        pendingDelta.textContent = total > 0 ? `${pct}% of queue` : 'Queue empty';
        pendingDelta.className = 'kpi-delta' + (pct > 50 ? ' danger' : pct > 20 ? ' warn' : '');
    }

    const harvestTotal = harvest ? harvest.total : 0;
    set('kpiHarvest', formatNumber(harvestTotal));
    const harvestDelta = document.getElementById('kpiHarvestDelta');
    if (harvestDelta) harvestDelta.textContent = harvestTotal ? `${Object.keys(harvest.by_type || {}).length} types` : 'No items yet';

    set('uptimeValue', status ? (status.uptime || '--') : '--');
    set('screenshotsCount', formatNumber(summary ? summary.screenshots_count : 0));

    sparkline('sparkAgents', seriesFor(Math.max(online, 2)), 'var(--accent)');
    sparkline('sparkCaptures', seriesFor(Math.max(total, 4)), 'var(--accent)');
    sparkline('sparkPending', seriesFor(Math.max(pending, 2)), 'var(--warning)');
    sparkline('sparkHarvest', seriesFor(Math.max(harvestTotal, 2)), 'var(--success)');
    sparkline('sparkUptime', seriesFor(6), 'var(--accent)');
}

function renderActivityChart(activity) {
    const canvas = document.getElementById('activityChart');
    if (!canvas || typeof Chart === 'undefined') return;

    const heatmap = (activity && activity.heatmap) || Array.from({ length: 7 }, () => new Array(24).fill(0));
    const hourly = new Array(24).fill(0);
    for (const row of heatmap) {
        for (let h = 0; h < 24; h++) hourly[h] += Number(row[h] || 0);
    }
    const labels = hourly.map((_, i) => {
        const h = i % 12 || 12;
        return h + (i < 12 ? 'am' : 'pm');
    });
    const ctx = canvas.getContext('2d');
    const gradient = ctx.createLinearGradient(0, 0, 0, 240);
    gradient.addColorStop(0, 'rgba(255,36,66,0.95)');
    gradient.addColorStop(1, 'rgba(255,36,66,0.22)');

    const data = {
        labels,
        datasets: [{
            data: hourly,
            backgroundColor: hourly.map((v, i) => i % 2 === 0 ? gradient : 'rgba(255,115,133,0.55)'),
            borderRadius: 5,
            borderSkipped: false,
            maxBarThickness: 18,
        }],
    };

    if (activityChart) {
        activityChart.data = data;
        activityChart.update();
        return;
    }
    activityChart = new Chart(canvas, {
        type: 'bar',
        data,
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: { duration: 450 },
            scales: {
                x: { grid: { display: false }, ticks: { maxTicksLimit: 12, color: '#756780' } },
                y: { beginAtZero: true, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { precision: 0, color: '#756780' } },
            },
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        title: (items) => `Hour ${items[0].label}`,
                        label: (item) => `${item.parsed.y} events`,
                    },
                },
            },
        },
    });
}

function renderMixChart(summary) {
    const canvas = document.getElementById('mixChart');
    const legend = document.getElementById('mixLegend');
    const types = (summary && summary.capture_types) || {};
    const entries = Object.entries(types).filter(([, v]) => Number(v) > 0);
    const badge = document.getElementById('captureTypesCount');
    if (badge) badge.textContent = `${entries.length} type${entries.length === 1 ? '' : 's'}`;

    if (!entries.length) {
        if (legend) legend.innerHTML = '<span style="color:var(--text-tertiary)">No captures yet</span>';
        if (mixChart) { mixChart.destroy(); mixChart = null; }
        if (canvas && typeof Chart !== 'undefined') {
            const ctx = canvas.getContext('2d');
            ctx.clearRect(0, 0, canvas.width, canvas.height);
        }
        return;
    }

    const labels = entries.map(([k]) => k);
    const values = entries.map(([, v]) => Number(v));
    const total = values.reduce((a, b) => a + b, 0);
    if (legend) {
        legend.innerHTML = entries.map(([k, v], i) => `
            <span style="display:inline-flex;align-items:center;gap:5px">
                <span class="legend-dot" style="background:${MIX_COLORS[i % MIX_COLORS.length]}"></span>
                ${escapeHtmlSafe(k)} <strong style="color:var(--text-primary)">${Math.round((Number(v) / total) * 100)}%</strong>
            </span>`).join('');
    }
    if (!canvas || typeof Chart === 'undefined') return;
    const data = {
        labels,
        datasets: [{
            data: values,
            backgroundColor: labels.map((_, i) => MIX_COLORS[i % MIX_COLORS.length]),
            borderWidth: 0,
            hoverOffset: 4,
        }],
    };
    if (mixChart) {
        mixChart.data = data;
        mixChart.update();
        return;
    }
    mixChart = new Chart(canvas, {
        type: 'doughnut',
        data,
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '68%',
            plugins: { legend: { display: false } },
        },
    });
}

function renderRiskGauge(status, summary, agents, listener, fleet) {
    const total = toNum(summary ? summary.total_captures : (status && status.captures ? status.captures.total : 0));
    const pending = toNum(summary ? summary.pending : (status && status.captures ? status.captures.pending : 0));
    const online = agents.filter(a => String(a.status || '').toUpperCase() === 'ONLINE').length;
    const offline = Math.max(0, agents.length - online);
    const listenerRunning = !!(listener && listener.running);
    const pendingRatio = total > 0 ? pending / total : 0;
    const offlineRatio = agents.length > 0 ? offline / agents.length : 0;

    let score = Math.round(pendingRatio * 50 + offlineRatio * 25 + (listenerRunning ? 0 : 25));
    if (!total && !agents.length && !listenerRunning) score = 35;
    score = Math.max(0, Math.min(100, score));

    const fill = document.getElementById('gaugeFill');
    const needle = document.getElementById('gaugeNeedle');
    const valueEl = document.getElementById('riskValue');
    const labelEl = document.getElementById('riskLabel');
    const badge = document.getElementById('riskBadge');
    const listenerEl = document.getElementById('gaugeListener');
    const fleetEl = document.getElementById('gaugeFleet');
    const pendingEl = document.getElementById('gaugePending');

    if (fill) fill.setAttribute('stroke-dasharray', `${score} ${100 - score}`);
    if (needle) needle.style.transform = `rotate(${-90 + score * 1.8}deg)`;
    if (valueEl) valueEl.textContent = `${score}%`;

    const level = score >= 70 ? 'High' : score >= 40 ? 'Moderate' : 'Low';
    if (labelEl) labelEl.textContent = `${level} exposure`;
    if (badge) {
        badge.textContent = level;
        badge.className = 'badge ' + (score >= 70 ? 'badge-red' : score >= 40 ? 'badge-amber' : 'badge-green');
    }
    if (listenerEl) listenerEl.textContent = listenerRunning ? 'Running' : (listener ? 'Stopped' : 'N/A');
    if (fleetEl) fleetEl.textContent = agents.length ? `${online}/${agents.length}` : (fleet ? '0' : 'N/A');
    if (pendingEl) pendingEl.textContent = formatNumber(pending);
}

function renderFeed(captures) {
    const el = document.getElementById('activityFeed');
    if (!el) return;
    const items = (captures && captures.items) || [];
    if (!items.length) {
        el.innerHTML = '<div class="empty-state-sm">No recent activity. Enable captures on an agent to start streaming data.</div>';
        return;
    }
    el.innerHTML = items.slice(0, 7).map(item => {
        const type = item.capture_type || 'event';
        const iconClass = type === 'screenshot' || type === 'window' ? 'danger'
            : type === 'clipboard' ? 'warn' : '';
        const agent = item.agent_id ? ` · ${escapeHtmlSafe(item.agent_id)}` : '';
        const agentHtml = item.agent_id ? ` · <a href="/agents/${encodeURIComponent(item.agent_id)}" style="color:var(--accent-hover)">${escapeHtmlSafe(item.agent_id)}</a>` : '';
        return `
            <div class="feed-item">
                <span class="feed-icon ${iconClass}">
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
                </span>
                <div class="feed-body">
                    <div class="feed-title">${escapeHtmlSafe(type)}</div>
                    <div class="feed-sub">${escapeHtmlSafe(String(item.data || '').slice(0, 90))}${agentHtml}</div>
                </div>
                <span class="feed-time">${formatRelativeTime(item.timestamp)}</span>
            </div>`;
    }).join('');
}

function renderFleet(agents) {
    const tbody = document.getElementById('dashboardFleetBody');
    if (!tbody) return;
    if (!agents.length) {
        tbody.innerHTML = '<tr><td colspan="5" class="empty-state-sm">No agents registered</td></tr>';
        return;
    }
    tbody.innerHTML = agents.slice(0, 6).map(agent => {
        const status = String(agent.status || 'OFFLINE').toUpperCase();
        const badge = status === 'ONLINE' ? 'badge-green' : (status === 'BUSY' ? 'badge-amber' : 'badge-red');
        const campaign = agent.campaign || (agent.tags || []).filter(t => String(t).startsWith('campaign:')).map(t => t.split(':')[1])[0];
        return `
            <tr>
                <td>
                    <a href="/fleet/agents/${encodeURIComponent(agent.agent_id)}" style="font-weight:600;color:var(--text-primary)">${escapeHtmlSafe(agent.hostname || agent.agent_id)}</a>
                    <div class="text-muted small" style="font-family:var(--font-mono);font-size:10.5px">${escapeHtmlSafe(String(agent.agent_id).slice(0, 12))}</div>
                </td>
                <td><span class="badge ${badge}">${escapeHtmlSafe(status)}</span></td>
                <td>${escapeHtmlSafe(agent.platform || '--')}</td>
                <td>${campaign ? `<span class="tag-chip">${escapeHtmlSafe(campaign)}</span>` : '<span class="text-muted">—</span>'}</td>
                <td style="font-family:var(--font-mono);font-size:11px">${formatRelativeTime(agent.last_seen)}</td>
            </tr>`;
    }).join('');
}

function renderResources(status, summary) {
    if (!status) return;
    const sys = status.system || {};
    const storage = status.storage || {};
    const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    const width = (id, pct) => { const el = document.getElementById(id); if (el) el.style.width = Math.min(100, Math.max(0, pct)) + '%'; };

    set('resCpu', toNum(sys.cpu_percent).toFixed(1) + '%');
    width('resCpuBar', toNum(sys.cpu_percent));
    set('resMemory', toNum(sys.memory_mb).toFixed(1) + ' MB');
    width('resMemoryBar', Math.min(100, (toNum(sys.memory_mb) / 500) * 100));
    set('resStorage', toNum(storage.data_dir_mb).toFixed(2) + ' MB');
    width('resStorageBar', Math.min(100, (toNum(storage.data_dir_mb) / 500) * 100));

    set('transportQueue', formatNumber(status.captures ? status.captures.pending : 0));
    set('transportSent', formatNumber(status.captures ? status.captures.sent : (summary ? summary.sent : 0)));
}

function renderModules(data) {
    const el = document.getElementById('modulesList');
    if (!el) return;
    const all = [
        ...((data && data.capture_modules) || []).map(m => ({ ...m, type: 'capture' })),
        ...((data && data.transport_modules) || []).map(m => ({ ...m, type: 'transport' })),
    ];
    const badge = document.getElementById('modulesCount');
    if (badge) badge.textContent = String(all.length);
    if (!all.length) {
        el.innerHTML = '<div class="empty-state-sm">No modules loaded</div>';
        return;
    }
    el.innerHTML = all.map(m => `
        <div class="mod-row">
            <span class="mod-dot" style="background:${m.type === 'capture' ? 'var(--accent)' : 'var(--success)'}"></span>
            <span class="mod-name">${escapeHtmlSafe(m.name)}</span>
            <span class="mod-status">${escapeHtmlSafe(m.type)}</span>
            <span class="mod-rate">${escapeHtmlSafe(m.class || '')}</span>
        </div>`).join('');
}
