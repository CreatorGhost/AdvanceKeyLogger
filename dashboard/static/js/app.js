/* ============================================================
   Dashboard — Core JS (Crimson Security Console)
   ============================================================ */

// --- Theme Toggle ---
(function() {
    const saved = localStorage.getItem('sys-theme');
    if (saved === 'light') document.documentElement.classList.add('light');
})();

document.addEventListener('DOMContentLoaded', () => {
    const themeToggle = document.getElementById('theme-toggle');
    if (themeToggle) {
        themeToggle.addEventListener('click', toggleTheme);
    }

    const hamburger = document.getElementById('hamburger-btn');
    const sidebar = document.getElementById('sidebar');
    if (hamburger && sidebar) {
        hamburger.addEventListener('click', () => {
            sidebar.classList.toggle('mobile-open');
        });

        document.addEventListener('click', (e) => {
            if (sidebar.classList.contains('mobile-open') &&
                !sidebar.contains(e.target) &&
                !hamburger.contains(e.target)) {
                sidebar.classList.remove('mobile-open');
            }
        });
    }
});

function toggleTheme() {
    document.documentElement.classList.toggle('light');
    const isLight = document.documentElement.classList.contains('light');
    localStorage.setItem('sys-theme', isLight ? 'light' : 'dark');
}

// --- CSRF token (double-submit cookie) ---
function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : '';
}

// --- API Helper (GET) ---
async function apiFetch(endpoint) {
    try {
        const response = await fetch(endpoint, { credentials: 'same-origin' });
        if (response.status === 401) {
            window.location.href = '/login';
            return null;
        }
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        return await response.json();
    } catch (err) {
        console.error(`API fetch failed: ${endpoint}`, err);
        return null;
    }
}

// --- API Helper (mutating JSON calls with CSRF) ---
async function apiSend(endpoint, method = 'POST', body = null, opts = {}) {
    const headers = { 'Accept': 'application/json' };
    const token = getCsrfToken();
    if (token) headers['X-CSRF-Token'] = token;
    const init = { method, headers, credentials: 'same-origin' };
    if (body !== null && body !== undefined) {
        headers['Content-Type'] = 'application/json';
        init.body = typeof body === 'string' ? body : JSON.stringify(body);
    }
    const response = await fetch(endpoint, init);
    if (response.status === 401 && !opts.noRedirect) {
        window.location.href = '/login';
        throw new Error('Not authenticated');
    }
    let data = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
        data = await response.json().catch(() => null);
    } else {
        data = await response.text().catch(() => '');
    }
    if (!response.ok) {
        const detail = data && typeof data === 'object' && data.detail
            ? data.detail
            : (typeof data === 'string' && data ? data : `HTTP ${response.status}`);
        const err = new Error(detail);
        err.status = response.status;
        err.data = data;
        throw err;
    }
    return data;
}

// --- Formatting helpers ---
function formatNumber(n) {
    if (n === null || n === undefined || n === '--') return '--';
    if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M';
    if (n >= 1000) return (n / 1000).toFixed(1) + 'K';
    return Number(n).toLocaleString();
}

function formatRelativeTime(ts) {
    if (!ts) return '--';
    const date = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts);
    const diff = Date.now() - date.getTime();
    if (diff < 0) return date.toLocaleString();
    const sec = Math.floor(diff / 1000);
    if (sec < 60) return 'just now';
    const mins = Math.floor(sec / 60);
    if (mins < 60) return mins + 'm ago';
    const hours = Math.floor(mins / 60);
    if (hours < 24) return hours + 'h ago';
    return Math.floor(hours / 24) + 'd ago';
}

function escapeHtmlSafe(str) {
    if (str === null || str === undefined) return '';
    const div = document.createElement('div');
    div.textContent = String(str);
    return div.innerHTML;
}

async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch {
        const ta = document.createElement('textarea');
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
        return true;
    }
}

function showToast(title, message = '', level = 'info') {
    const container = document.getElementById('toastContainer');
    if (!container) return;
    const el = document.createElement('div');
    el.className = 'toast';
    const color = level === 'error' ? 'var(--danger)'
        : level === 'warning' ? 'var(--warning)'
        : level === 'success' ? 'var(--success)'
        : 'var(--info)';
    el.innerHTML = `
        <span style="width:7px;height:7px;border-radius:50%;background:${color};margin-top:5px;flex-shrink:0"></span>
        <div>
            <div style="font-weight:600;font-size:12px">${escapeHtmlSafe(title)}</div>
            ${message ? `<div style="font-size:11.5px;color:var(--text-secondary);margin-top:2px">${escapeHtmlSafe(message)}</div>` : ''}
        </div>`;
    container.appendChild(el);
    setTimeout(() => {
        el.style.opacity = '0';
        el.style.transform = 'translateY(6px)';
        el.style.transition = 'all .2s ease';
        setTimeout(() => el.remove(), 220);
    }, 4200);
}

// --- Chart.js Defaults ---
if (typeof Chart !== 'undefined') {
    Chart.defaults.color = '#8d8098';
    Chart.defaults.borderColor = 'rgba(255,255,255,0.06)';
    Chart.defaults.font.family = "'Geist', -apple-system, sans-serif";
    Chart.defaults.font.size = 11;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.pointStyleWidth = 9;
    Chart.defaults.plugins.legend.labels.padding = 14;
    Chart.defaults.plugins.tooltip.backgroundColor = '#120d16';
    Chart.defaults.plugins.tooltip.borderColor = 'rgba(255,36,66,0.35)';
    Chart.defaults.plugins.tooltip.borderWidth = 1;
    Chart.defaults.plugins.tooltip.titleColor = '#f5f0f8';
    Chart.defaults.plugins.tooltip.bodyColor = '#b1a4bb';
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
}
