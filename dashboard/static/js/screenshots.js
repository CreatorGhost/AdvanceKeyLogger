/* ============================================================
   Screenshots Page JS — agent filter + URL state
   ============================================================ */

document.addEventListener('DOMContentLoaded', async () => {
    await populateAgents();
    const params = new URLSearchParams(window.location.search);
    const agent = params.get('agent_id') || '';
    const limit = params.get('limit') || '';
    if (agent) {
        const sel = document.getElementById('screenshotAgentFilter');
        if (!Array.from(sel.options).some(o => o.value === agent)) {
            const opt = document.createElement('option');
            opt.value = agent; opt.textContent = agent; sel.appendChild(opt);
        }
        sel.value = agent;
    }
    if (limit) document.getElementById('screenshotLimit').value = limit;
    loadScreenshots();

    document.getElementById('refreshScreenshots').addEventListener('click', loadScreenshots);
    document.getElementById('screenshotAgentFilter').addEventListener('change', onFilterChange);
    document.getElementById('screenshotLimit').addEventListener('change', onFilterChange);

    document.getElementById('lightboxClose').addEventListener('click', closeLightbox);
    document.querySelector('.lightbox-backdrop').addEventListener('click', closeLightbox);
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') closeLightbox();
    });
});

async function populateAgents() {
    const select = document.getElementById('screenshotAgentFilter');
    if (!select) return;
    const data = await apiFetch('/api/agents');
    const ids = (data && data.agents) || [];
    select.innerHTML = '<option value="">All Agents</option>' + ids.map(id =>
        `<option value="${escapeHtmlHtml(id)}">${escapeHtmlHtml(id)}</option>`
    ).join('');
}

function escapeHtmlHtml(str) {
    const div = document.createElement('div');
    div.textContent = String(str);
    return div.innerHTML;
}

function onFilterChange() {
    const params = new URLSearchParams();
    const agent = document.getElementById('screenshotAgentFilter').value;
    const limit = document.getElementById('screenshotLimit').value;
    if (agent) params.set('agent_id', agent);
    if (limit && limit !== '20') params.set('limit', limit);
    const qs = params.toString();
    history.replaceState(null, '', qs ? `?${qs}` : window.location.pathname);
    loadScreenshots();
}

async function loadScreenshots() {
    const limit = document.getElementById('screenshotLimit').value;
    const agent = document.getElementById('screenshotAgentFilter').value;
    let url = `/api/screenshots?limit=${encodeURIComponent(limit)}`;
    if (agent) url += `&agent_id=${encodeURIComponent(agent)}`;
    const data = await apiFetch(url);
    if (data) renderScreenshots(data);
}

function renderScreenshots(data) {
    const grid = document.getElementById('screenshotGrid');
    const badge = document.getElementById('screenshotCountBadge');
    if (badge) badge.textContent = `${data.screenshots.length} / ${data.total}`;
    grid.innerHTML = '';

    if (data.screenshots.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'empty-state';
        empty.style.gridColumn = '1 / -1';
        empty.textContent = 'No screenshots captured yet.';
        grid.appendChild(empty);
        return;
    }

    const fallbackSrc = "data:image/svg+xml," + encodeURIComponent(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60">'
        + '<rect fill="#141414" width="100" height="60"/>'
        + '<text x="50" y="35" fill="#555555" text-anchor="middle" font-size="8">No Preview</text>'
        + '</svg>'
    );

    for (const s of data.screenshots) {
        const card = document.createElement('div');
        card.className = 'screenshot-card';
        card.dataset.path = s.path;
        card.dataset.filename = s.filename;
        card.dataset.timestamp = s.timestamp;
        card.addEventListener('click', function () {
            openLightbox(this.dataset.path, this.dataset.filename, this.dataset.timestamp);
        });

        const img = document.createElement('img');
        img.className = 'screenshot-thumb';
        img.src = s.path;
        img.alt = s.filename;
        img.loading = 'lazy';
        img.onerror = function () { this.src = fallbackSrc; };

        const meta = document.createElement('div');
        meta.className = 'screenshot-meta';
        const nameSpan = document.createElement('span');
        nameSpan.className = 'screenshot-name';
        nameSpan.textContent = s.filename;
        const sizeSpan = document.createElement('span');
        sizeSpan.className = 'screenshot-size';
        sizeSpan.textContent = s.agent_id ? `${s.agent_id.slice(0, 12)} · ${s.size_kb} KB` : `${s.size_kb} KB`;
        meta.appendChild(nameSpan);
        meta.appendChild(sizeSpan);
        card.appendChild(img);
        card.appendChild(meta);
        grid.appendChild(card);
    }
}

function openLightbox(src, filename, timestamp) {
    const lightbox = document.getElementById('lightbox');
    const img = document.getElementById('lightboxImage');
    const info = document.getElementById('lightboxInfo');
    img.src = src;
    info.textContent = `${filename} — ${new Date(timestamp).toLocaleString()}`;
    lightbox.classList.add('active');
    document.body.style.overflow = 'hidden';
}

function closeLightbox() {
    const lightbox = document.getElementById('lightbox');
    lightbox.classList.remove('active');
    document.body.style.overflow = '';
}
