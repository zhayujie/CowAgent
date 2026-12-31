/* The team page's variables in three layers: the instance's, an Agent's and
   one's own. A name set in several takes the most specific. Values are typed
   in and only ever come back masked. Classic script sharing the global scope. */

const ENV_LAYERS = ['global', 'agent', 'personal'];
let envAgentId = '';

function openEnvVars() {
    let overlay = document.getElementById('env-vars-overlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'env-vars-overlay';
        overlay.className = 'env-overlay';
        overlay.innerHTML = '<div class="env-modal"></div>';
        overlay.addEventListener('mousedown', e => { if (e.target === overlay) closeEnvVars(); });
        document.body.appendChild(overlay);
    }
    overlay.classList.remove('hidden');
    _envLoad();
}

function closeEnvVars() {
    document.getElementById('env-vars-overlay')?.classList.add('hidden');
}

function _envLoad() {
    return fetch(`/api/env?agent_id=${encodeURIComponent(envAgentId)}`).then(r => r.json()).then(_envRender);
}

function _envPost(body) {
    return fetch('/api/env', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: envAgentId, ...body }),
    }).then(r => r.json()).then(data => {
        if (data.status === 'success') return _envRender(data);
        const status = document.getElementById('env-status');
        if (status) status.textContent = data.message || t('board_action_failed');
    });
}

function _envRowsHTML(layer, rows) {
    return rows.map(v => `<div class="env-row">
        <span class="env-name">${escapeHtml(v.name)}</span>
        <code>${escapeHtml(v.value)}</code>
        <span class="env-over">${v.overridden_by ? escapeHtml(t('env_overridden_' + v.overridden_by)) : ''}</span>
        <button type="button" class="dev-icon-btn" data-layer="${layer}" data-name="${escapeHtml(v.name)}" onclick="removeEnvVar(this)" title="${escapeHtml(t('members_delete'))}"><i class="fas fa-xmark"></i></button>
    </div>`).join('') || `<div class="env-empty">${escapeHtml(t('env_empty'))}</div>`;
}

function _envRender(data) {
    const box = document.querySelector('#env-vars-overlay .env-modal');
    if (!box || data.status !== 'success') return;
    envAgentId = data.agent_id;
    const agents = agentCatalog.map(a => `<option value="${escapeHtml(a.id)}"${a.id === envAgentId ? ' selected' : ''}>${escapeHtml(a.name || a.id)}</option>`).join('');
    const warnings = data.warnings.map(w => `<div class="env-warning"><i class="fas fa-triangle-exclamation"></i>
        ${escapeHtml(t('env_group_warning'))} ${w.names.map(n => `${escapeHtml(n.name)} (${escapeHtml(t('env_layer_' + n.layer))})`).join(', ')}</div>`).join('');
    box.innerHTML = `
        <div class="env-head"><h3>${escapeHtml(t('env_title'))}</h3>
            <button type="button" class="dev-icon-btn" onclick="closeEnvVars()"><i class="fas fa-times"></i></button></div>
        <p class="agent-field-hint">${escapeHtml(t('env_tip'))}</p>
        ${warnings}
        ${ENV_LAYERS.map(layer => `<section class="env-layer">
            <div class="env-layer-head"><span>${escapeHtml(t('env_layer_' + layer))}</span>
                ${layer === 'agent' ? `<select class="agent-input env-agent" onchange="pickEnvAgent(this.value)">${agents}</select>` : ''}</div>
            ${_envRowsHTML(layer, data.layers[layer])}
            <div class="env-add">
                <input class="agent-input font-mono" data-env="name" placeholder="${escapeHtml(t('members_env_name'))}" autocomplete="off" spellcheck="false">
                <input class="agent-input" data-env="value" type="password" placeholder="${escapeHtml(t('members_env_value'))}" autocomplete="new-password">
                <button type="button" class="agent-btn agent-btn-ghost" data-layer="${layer}" onclick="addEnvVar(this)">${escapeHtml(t('members_env_save'))}</button>
            </div>
        </section>`).join('')}
        <div id="env-status" class="agent-field-hint text-red-500"></div>`;
}

function pickEnvAgent(id) {
    envAgentId = id;
    _envLoad();
}

function addEnvVar(button) {
    const row = button.closest('.env-add');
    const name = row.querySelector('[data-env="name"]').value.trim();
    const value = row.querySelector('[data-env="value"]').value;
    if (name && value) _envPost({ layer: button.dataset.layer, name, value });
}

function removeEnvVar(button) {
    if (!window.confirm(`${t('members_delete')} ${button.dataset.name}?`)) return;
    _envPost({ layer: button.dataset.layer, name: button.dataset.name, delete: true });
}
