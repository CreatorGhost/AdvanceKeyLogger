/* ============================================================
   Global alerts bell, dropdown, polling and toasts
   ============================================================ */

(function () {
    let alerts = [];
    let seenIds = new Set();
    let initialized = false;
    let polling = false;

    function badgeEl() { return document.getElementById('alertCountBadge'); }
    function listEl() { return document.getElementById('alertList'); }
    function dropdownEl() { return document.getElementById('alertDropdown'); }

    function relative(ts) {
        if (!ts) return '';
        const diff = Date.now() - ts * 1000;
        const mins = Math.floor(diff / 60000);
        if (mins < 1) return 'now';
        if (mins < 60) return mins + 'm';
        const hours = Math.floor(mins / 60);
        if (hours < 24) return hours + 'h';
        return Math.floor(hours / 24) + 'd';
    }

    function renderAlerts() {
        const list = listEl();
        const badge = badgeEl();
        const unread = alerts.filter(a => !a.read).length;
        if (badge) {
            badge.textContent = unread > 99 ? '99+' : String(unread);
            badge.style.display = unread > 0 ? 'grid' : 'none';
        }
        if (!list) return;
        if (!alerts.length) {
            list.innerHTML = '<div class="empty-state-sm">No alerts yet</div>';
            return;
        }
        list.innerHTML = alerts.map(a => `
            <div class="alert-item ${a.read ? '' : 'unread'}" data-alert-id="${escapeHtmlSafe(a.id)}">
                <span class="alert-item-dot ${escapeHtmlSafe(a.level || 'info')}"></span>
                <div style="flex:1;min-width:0">
                    <div class="alert-item-title">${escapeHtmlSafe(a.message || a.kind || 'Alert')}</div>
                    <div class="alert-item-sub">${escapeHtmlSafe(a.kind || '')}${a.agent_id ? ' · ' + escapeHtmlSafe(a.agent_id) : ''}</div>
                </div>
                <span class="alert-item-time">${relative(a.timestamp)}</span>
            </div>
        `).join('');

        list.querySelectorAll('.alert-item').forEach(el => {
            el.addEventListener('click', async () => {
                const id = el.dataset.alertId;
                if (!id) return;
                try {
                    await apiSend('/api/dashboard/alerts/read', 'POST', { ids: [id] });
                } catch (e) { /* ignore */ }
                const item = alerts.find(a => String(a.id) === String(id));
                if (item) item.read = true;
                renderAlerts();
            });
        });
    }

    function ingest(newAlerts, notify) {
        const incoming = Array.isArray(newAlerts) ? newAlerts : [];
        if (notify && initialized) {
            for (const alert of incoming) {
                if (!seenIds.has(String(alert.id))) {
                    seenIds.add(String(alert.id));
                    if (typeof showToast === 'function') {
                        showToast(
                            alert.message || alert.kind || 'New alert',
                            alert.agent_id ? 'Agent ' + alert.agent_id : '',
                            alert.level === 'warning' ? 'warning' : 'info'
                        );
                    }
                }
            }
        } else {
            incoming.forEach(a => seenIds.add(String(a.id)));
        }
        // Merge by id, newest first
        const map = new Map();
        for (const a of [...incoming, ...alerts]) {
            if (!map.has(String(a.id))) map.set(String(a.id), a);
        }
        alerts = Array.from(map.values()).sort((a, b) => (b.timestamp || 0) - (a.timestamp || 0)).slice(0, 60);
        renderAlerts();
        initialized = true;
    }

    async function loadAlerts() {
        if (polling) return;
        polling = true;
        try {
            const data = await apiFetch('/api/dashboard/alerts?limit=60');
            if (data && Array.isArray(data.alerts)) {
                ingest(data.alerts, true);
            }
        } catch (e) {
            // ignore
        } finally {
            polling = false;
        }
    }

    async function markAllRead() {
        try {
            await apiSend('/api/dashboard/alerts/read', 'POST', {});
            alerts = alerts.map(a => ({ ...a, read: true }));
            renderAlerts();
        } catch (e) {
            if (typeof showToast === 'function') showToast('Unable to mark alerts read', e.message || '', 'error');
        }
    }

    function wireWebSocket() {
        if (!window.DashboardWebSocket) return;
        try {
            const ws = new window.DashboardWebSocket();
            ws.on('alert', (alert) => {
                if (!alert || !alert.id) return;
                ingest([alert], true);
                if (!dropdownEl() || !dropdownEl().classList.contains('open')) {
                    // Already toasted by ingest; nothing else needed
                }
            });
            ws.connect();
        } catch (e) { /* ignore */ }
    }

    document.addEventListener('DOMContentLoaded', () => {
        const bell = document.getElementById('alertBell');
        const dropdown = dropdownEl();
        const markAll = document.getElementById('markAlertsRead');
        if (!bell) return; // login / public pages have no dashboard shell

        if (bell && dropdown) {
            bell.addEventListener('click', (e) => {
                e.stopPropagation();
                dropdown.classList.toggle('open');
                if (dropdown.classList.contains('open')) loadAlerts();
            });
            document.addEventListener('click', (e) => {
                if (!dropdown.contains(e.target) && e.target !== bell && !bell.contains(e.target)) {
                    dropdown.classList.remove('open');
                }
            });
        }
        if (markAll) markAll.addEventListener('click', markAllRead);

        loadAlerts();
        setInterval(() => {
            if (!document.hidden) loadAlerts();
        }, 8000);
        wireWebSocket();
    });

    window.reloadAlerts = loadAlerts;
})();
