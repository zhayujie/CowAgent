/* Agent roster, detail drawer, avatars and core files.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Agents
// =====================================================================
let agentCatalog = [];
let channelInstances = [];
let rosterRevision = '';
let defaultAgentId = localStorage.getItem('cow_default_agent') || 'default';
let selectedAdminAgentId = '';
let selectedCoreRevision = '';
let installedSkills = [];
// What may follow a leading "@name"; keep in sync with _SEPARATORS in agent/team_addressing.py.
const MENTION_BOUNDARY = '(?=[\\s,，:：、。！？；!?;]|$)';
// What may separate consecutive leading "@name" mentions; keep in sync with
// _CHAIN_SEPARATORS in agent/team_addressing.py.
const MENTION_CHAIN_SEP = /^[\s,，、;；]+/;

function findAgent(agentId) {
    return agentCatalog.find(a => a.id === agentId) || null;
}

function enabledAgents() {
    return agentCatalog.filter(a => a.enabled);
}

/* An uploaded avatar reuses the same URL every time, so the browser would keep
   serving the stale bytes. The roster revision only moves when the roster's
   *content* changes, and re-uploading over an existing image leaves the field as
   the same "image" token — so we stamp each successful upload with a fresh token
   here and prefer it, which forces the one re-fetch that shows the new picture. */
const avatarVersions = {};

/* How many muted discs the initials fallback cycles through. */
const AVATAR_TONES = 6;

/* Which disc an Agent gets. Keyed off the id alone, so a face never changes
   colour once the Agent exists, and so a draft in the create modal (no id yet)
   sits on the neutral tone instead of shifting as its name is typed. */
function avatarTone(agentId) {
    const key = String(agentId || '');
    let hash = 0;
    for (let i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
    return hash % AVATAR_TONES;
}

/* The character an Agent is shown by when it has no picture. Array.from rather
   than [0] so an astral-plane character is taken whole instead of as half a
   surrogate pair; uppercased for latin, left alone for scripts without case. */
function avatarInitial(name) {
    return (Array.from(String(name || '').trim())[0] || '').toUpperCase();
}

/* Every Agent wears its own face: the image its owner uploaded, or a muted disc
   carrying the first character of its name. Initials rather than the product
   logo so a team is distinguishable at a glance, and low-saturation tones so a
   roster of them stays quiet.

   A null agent means the id no longer resolves - a conversation pinned to a
   since-deleted Agent. Fall back to the default Agent's face rather than an
   empty disc, so the deleted Agent visibly degrades to the default one. */
function agentAvatarHTML(agent, size) {
    const cls = `agent-avatar agent-avatar-${size || 32}`;
    if (!agent && defaultAgentId) {
        agent = findAgent(defaultAgentId);
    }
    if (agent && agent.avatar === 'image') {
        // Prefer the server's per-file token (avatar mtime): it changes on every
        // upload, so replacing a picture busts the cache even after a hard reload
        // when in-memory hints are gone and the roster revision hasn't moved.
        const v = avatarVersions[agent.id] || agent.avatar_rev || rosterRevision || agent.id;
        return `<img class="${cls}" src="/api/agents/${encodeURIComponent(agent.id)}/avatar?v=${encodeURIComponent(v)}" alt="">`;
    }
    // The default (first) Agent falls back to the product logo when it has no
    // uploaded picture, so the instance's own Agent wears the CowAgent face.
    // Added Agents keep the initial-disc fallback so a team stays distinguishable.
    if (agent && agent.id && agent.id === defaultAgentId) {
        return `<img class="${cls}" src="/assets/logo.jpg" alt="">`;
    }
    const initial = avatarInitial(agent && (agent.name || agent.id));
    return `<span class="${cls} agent-avatar-tone-${avatarTone(agent && agent.id)}">${escapeHtml(initial)}</span>`;
}

/* Repaint the faces on bubbles already on screen. Bubbles are rendered once and
   left alone, so an avatar changed in Settings would otherwise keep showing the
   old picture in the open conversation until reload. Each bot bubble remembers
   its speaker; the loading indicator follows the active Agent. */
function refreshBubbleAvatars() {
    const container = document.getElementById('chat-messages');
    if (!container) return;
    container.querySelectorAll('.bot-face').forEach(face => {
        const group = face.closest('.bot-message-group');
        // A bubble knows its speaker; the loading indicator (no group) tracks the
        // active Agent, the only one that can be mid-reply in a solo chat.
        const id = (group && group.dataset.speakerAgent) || activeAgentId;
        face.innerHTML = agentAvatarHTML(findAgent(id), 32);
    });
}

// Derive the ascii slug from a name, or '' when there is no ascii to work with
// (e.g. a name written in Chinese). Callers fall back to randomAgentId().
function slugAgentId(name) {
    return String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 32);
}

// A generated id taken by another Agent gets a numbered suffix.
function freeAgentId(base) {
    if (!base || !findAgent(base)) return base;
    for (let n = 2; ; n++) {
        const id = `${base.slice(0, 28)}-${n}`;
        if (!findAgent(id)) return id;
    }
}

// An id for a name that yields no slug.
function randomAgentId() {
    return 'agent-' + Math.random().toString(36).slice(2, 8);
}

function loadAgentCatalog() {
    return fetch('/api/agents')
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') throw new Error(data.message || 'Failed to load Agents');
            agentCatalog = data.agents || [];
            channelInstances = data.channel_instances || [];
            rosterRevision = data.revision || '';
            defaultAgentId = data.default_agent_id || (agentCatalog[0] && agentCatalog[0].id) || 'default';
            localStorage.setItem('cow_default_agent', defaultAgentId);
            // The default Agent leads every list it appears in — menus, the grid,
            // the memory picker — so its position never depends on load order.
            agentCatalog.sort((a, b) => (b.id === defaultAgentId) - (a.id === defaultAgentId));
            const enabled = enabledAgents();
            if (!enabled.some(a => a.id === activeAgentId)) {
                activeAgentId = defaultAgentId;
                localStorage.setItem('cow_active_agent', activeAgentId);
            }
            if (!selectedAdminAgentId || !agentCatalog.some(a => a.id === selectedAdminAgentId)) {
                selectedAdminAgentId = '';
            }
            // Two-pane workbench: on a wide screen, land on the first Agent so the
            // right pane is never a blank placeholder. On a phone the list shows
            // first (the detail is a sheet), so leave nothing selected there.
            if (!selectedAdminAgentId && currentView === 'agents'
                    && agentCatalog.length && window.innerWidth > 900) {
                openAgentDetail((enabledAgents()[0] || agentCatalog[0]).id);
                return data;
            }
            renderAgentsGrid();
            if (selectedAdminAgentId) renderAgentDetail();
            else closeAgentDetail();
            renderComposerIdentity();
            renderMemoryAgentSelect();
            // The knowledge page may have drawn its picker before the roster arrived.
            if (typeof renderKnowledgeAgentSelect === 'function') renderKnowledgeAgentSelect();
            // The new-chat button only sprouts a menu (and its caret) once there
            // is more than one Agent to choose between.
            document.getElementById('new-chat-caret')?.classList.toggle('hidden', !multiAgentMode());
            // A name or avatar may have changed; keep faces already on screen in
            // sync with the roster instead of only new bubbles.
            refreshBubbleAvatars();
            return data;
        })
        .catch(err => {
            const status = document.getElementById('agent-editor-status');
            if (status) status.textContent = err.message;
        });
}

function renderAgentsGrid() {
    const grid = document.getElementById('agents-grid');
    if (!grid) return;
    if (!agentCatalog.length) {
        grid.innerHTML = `<div class="col-span-full text-sm text-slate-400 py-16 text-center">${escapeHtml(t('agents_empty'))}</div>`;
        return;
    }
    grid.innerHTML = agentCatalog.map(agent => {
        const selected = agent.id === selectedAdminAgentId;
        const desc = (agent.description || '').trim();
        // Status chips float in the top-right corner so a "default" or
        // "archived" card is exactly as tall as every other card.
        const corner = agent.id === defaultAgentId
            ? `<span class="agent-card-badge agent-chip-on">${escapeHtml(t('agents_default'))}</span>`
            : (!agent.enabled ? `<span class="agent-card-badge">${escapeHtml(t('agents_archived'))}</span>` : '');
        return `<div class="agent-card${selected ? ' selected' : ''}${agent.enabled ? '' : ' archived'}" onclick="openAgentDetail('${escapeHtml(agent.id)}')">
            ${corner}
            <div class="agent-card-top">
                ${agentAvatarHTML(agent, 32)}
                <div class="min-w-0 flex-1">
                    <div class="agent-card-name truncate">${escapeHtml(agent.name)}${agent.engine
                        ? `<span class="agent-engine-tag" data-tooltip="${escapeHtml(t('agents_engine_external'))}">${engineCardDot(agent.id)}${escapeHtml(engineLabel(agent.engine))}</span>`
                        : ''}</div>
                    <div class="agent-card-desc">${desc ? escapeHtml(desc) : `<span class="agent-card-desc-empty">${escapeHtml(t('agents_no_desc'))}</span>`}</div>
            </div>
            </div>
        </div>`;
    }).join('');
}

function openAgentDetail(agentId) {
    selectedAdminAgentId = agentId;
    document.getElementById('agent-detail')?.classList.remove('hidden');
    renderAgentsGrid();
    renderAgentDetail();
    // Reset the core-file picker to a clean state per Agent, rather than
    // carrying over whichever file/view mode was left selected for the
    // previous one.
    const fileDd = document.getElementById('agent-core-file');
    if (fileDd) fileDd._ddValue = 'AGENT.md';
    setAgentCoreViewMode('edit');
    loadAgentCoreFile();
    // The model picker is drawn from the same catalog the composer uses, which
    // depends on which providers have keys. Re-render once it has arrived.
    if (!_sessCfg) refreshSessionSettings().then(() => {
        if (selectedAdminAgentId === agentId) renderAgentDetail();
    });
}

function closeAgentDetail() {
    selectedAdminAgentId = '';
    const detail = document.getElementById('agent-detail');
    if (detail) {
        detail.classList.add('hidden');
        // The empty pane's placeholder text (desktop two-pane layout).
        detail.setAttribute('data-empty-label', t('agents_select_hint'));
    }
    renderAgentsGrid();
}

function selectAgentDetailTab(tab) {
    document.querySelectorAll('.agent-detail-tab').forEach(el => {
        el.classList.toggle('active', el.dataset.tab === tab);
    });
    ['profile', 'skills', 'files'].forEach(name => {
        document.getElementById(`agent-detail-${name}`)?.classList.toggle('hidden', name !== tab);
    });
    if (tab === 'skills') renderAgentSkillsPane();
    if (tab === 'files') loadAgentCoreFile();
}

// A field label followed by a small info icon whose help shows on hover, so a
// form stays compact instead of carrying a paragraph of hint under every field.
// The tip text may contain \n to force a line break (e.g. one line per option
// of a shared/own choice) — rendered via the popup's `white-space: pre-line`.
function fieldLabelWithTip(label, tip) {
    return `<div class="agent-field-label-row">
        <label class="agent-field-label">${escapeHtml(label)}</label>
        <span class="agent-field-tip" data-tip="${escapeHtml(tip)}"><i class="fas fa-circle-info"></i></span>
    </div>`;
}

// Single popup instance fixed to <body>, positioned relative to whichever
// .agent-field-tip is hovered. Living outside every drawer/modal means it is
// never clipped by an ancestor's `overflow: auto` (unlike a CSS ::after would
// be inside the scrolling Agent detail pane).
let _fieldTipEl = null;
let _fieldTipIcon = null;  // which icon the popup currently belongs to
function _ensureFieldTipEl() {
    if (!_fieldTipEl) {
        _fieldTipEl = document.createElement('div');
        _fieldTipEl.className = 'agent-tip-popup';
        document.body.appendChild(_fieldTipEl);
    }
    return _fieldTipEl;
}

function _showFieldTip(iconEl) {
    const tip = iconEl.dataset.tip;
    if (!tip) return;
    // Already showing for this icon: don't re-measure/re-animate. Moving the
    // cursor from the <span> onto its own <i> would otherwise re-trigger the
    // whole show sequence and make the tip visibly flicker.
    if (_fieldTipIcon === iconEl && _fieldTipEl && _fieldTipEl.classList.contains('show')) return;
    _fieldTipIcon = iconEl;
    const popup = _ensureFieldTipEl();
    popup.textContent = tip;
    popup.classList.remove('show');
    popup.style.left = '0px';
    popup.style.top = '0px';
    // Measure after layout so width/height reflect the actual (possibly
    // multi-line) content before we clamp it into the viewport.
    requestAnimationFrame(() => {
        const rect = iconEl.getBoundingClientRect();
        const pw = popup.offsetWidth, ph = popup.offsetHeight;
        let left = rect.left + rect.width / 2 - pw / 2;
        const margin = 8;
        left = Math.max(margin, Math.min(left, window.innerWidth - pw - margin));
        let top = rect.top - ph - 8;
        let arrowTop = false;
        if (top < margin) { top = rect.bottom + 8; arrowTop = true; } // flip below if clipped above
        popup.style.left = `${left}px`;
        popup.style.top = `${top}px`;
        popup.style.setProperty('--tip-arrow-x', `${rect.left + rect.width / 2 - left}px`);
        popup.classList.toggle('tip-arrow-top', arrowTop);
        popup.classList.add('show');
    });
}

function _hideFieldTip() {
    // Bound to every scroll: avoid a no-op class write that wakes the Tailwind runtime.
    if (_fieldTipEl && _fieldTipEl.classList.contains('show')) _fieldTipEl.classList.remove('show');
    _fieldTipIcon = null;
}

document.addEventListener('mouseover', (e) => {
    const icon = e.target.closest ? e.target.closest('.agent-field-tip') : null;
    if (icon) _showFieldTip(icon);
});
document.addEventListener('mouseout', (e) => {
    const icon = e.target.closest ? e.target.closest('.agent-field-tip') : null;
    if (!icon) return;
    // mouseout fires when moving between the icon's own children (span -> <i>).
    // Only hide when the cursor actually leaves this icon's subtree, i.e. the
    // element it moved to isn't inside the same .agent-field-tip.
    const to = e.relatedTarget;
    if (to && icon.contains(to)) return;
    _hideFieldTip();
});
document.addEventListener('scroll', _hideFieldTip, true);

function copyAgentId(agentId, btn) {
    copyToClipboard(agentId).then(() => {
        const icon = btn.querySelector('i');
        icon.className = 'fas fa-check';
        setTimeout(() => { icon.className = 'far fa-copy'; }, 1200);
    }).catch(() => {});
}

function renderAgentDetail() {
    const agent = findAgent(selectedAdminAgentId);
    const identity = document.getElementById('agent-detail-identity');
    const profile = document.getElementById('agent-detail-profile');
    if (!agent || !identity || !profile) return;
    identity.innerHTML = `
        ${agentAvatarHTML(agent, 56)}
        <div class="min-w-0">
            <div class="text-lg font-semibold text-slate-800 dark:text-slate-100 truncate">${escapeHtml(agent.name)}</div>
            <div class="flex items-center gap-1 text-xs text-slate-400 min-w-0">
                <span class="font-mono truncate">ID: ${escapeHtml(agent.id)}</span>
                <button type="button" class="flex-shrink-0 p-0.5 hover:text-slate-600 dark:hover:text-slate-300 cursor-pointer"
                        onclick="copyAgentId('${escapeHtml(agent.id)}', this)" data-tooltip="${escapeHtml(t('agents_copy_id'))}" data-tip-float>
                    <i class="far fa-copy"></i>
                </button>
            </div>
        </div>`;
    const isDefault = agent.id === defaultAgentId;
    const external = !!agent.engine;
    const runtimeFields = external ? `
        <div class="agent-field">
            ${fieldLabelWithTip(t('agents_engine'), t('agents_engine_hint'))}
            ${engineDropdownHTML('agent-edit-engine-preset')}
            <div id="agent-edit-builtin-hint" class="agent-field-hint hidden">${escapeHtml(t('agents_engine_to_builtin_hint'))}</div>
        </div>
        <div class="agent-engine-settings" id="agent-edit-engine-settings">${engineFormHTML('agent-edit', agent.engine)}</div>` : `
        <div class="agent-field">
            <label class="agent-field-label">${escapeHtml(t('agents_model'))}</label>
            ${isDefault
                ? `<div class="agent-input-locked">${escapeHtml(t('agents_model_follows_global'))}</div>
                   <p class="agent-field-hint">${escapeHtml(t('agents_model_default_hint'))}</p>`
                : `<div id="agent-edit-model" class="cfg-dropdown" tabindex="0">
                       <div class="cfg-dropdown-selected">
                           <span class="cfg-dropdown-text">--</span>
                           <i class="fas fa-chevron-down cfg-dropdown-arrow"></i>
                       </div>
                       <div class="cfg-dropdown-menu"></div>
                   </div>`}
        </div>
        ${isDefault ? '' : `
        <div class="agent-field">
            ${fieldLabelWithTip(t('agents_knowledge'), t('agents_knowledge_hint'))}
            <div class="flex items-center gap-3">
                <div id="agent-knowledge-toggle" class="agent-seg" role="group">
                    <button type="button" class="agent-seg-btn ${agent.knowledge_mode !== 'own' ? 'active' : ''}" data-mode="shared" onclick="setAgentKnowledgeMode('${escapeHtml(agent.id)}','shared')">
                        <i class="fas fa-users mr-1"></i>${escapeHtml(t('agents_knowledge_shared'))}
                    </button>
                    <button type="button" class="agent-seg-btn ${agent.knowledge_mode === 'own' ? 'active' : ''}" data-mode="own" onclick="setAgentKnowledgeMode('${escapeHtml(agent.id)}','own')">
                        <i class="fas fa-box-archive mr-1"></i>${escapeHtml(t('agents_knowledge_own'))}
                    </button>
                </div>
                <span id="agent-knowledge-status" class="agent-field-hint" style="margin-top:0"></span>
            </div>
        </div>`}`;
    profile.innerHTML = `
        <div class="agent-field">
            <label class="agent-field-label">${escapeHtml(t('agents_avatar'))}</label>
            <div id="agent-edit-avatar" class="agent-avatar-picker"></div>
        </div>
        <div class="agent-field">
            <label class="agent-field-label">${escapeHtml(t('agents_name'))}</label>
            <input id="agent-edit-name" value="${escapeHtml(agent.name)}" class="agent-input">
        </div>
        <div class="agent-field">
            ${fieldLabelWithTip(t('agents_description'), t('agents_description_hint'))}
            <textarea id="agent-edit-description" rows="4"
                   placeholder="${escapeHtml(t('agents_description_placeholder'))}"
                   class="agent-input agent-textarea">${escapeHtml(agent.description || '')}</textarea>
        </div>
        ${runtimeFields}
        <div class="agent-detail-actions">
            <button type="button" onclick="saveAgentProfile()" class="agent-btn agent-btn-primary">${escapeHtml(t('save'))}</button>
            <button type="button" onclick="startChatWithAgent('${escapeHtml(agent.id)}')" class="agent-btn agent-btn-ghost">${escapeHtml(t('agents_chat'))}</button>
            ${isDefault ? '' : `<button type="button" onclick="deleteAgent('${escapeHtml(agent.id)}')" class="agent-btn agent-btn-danger agent-detail-delete">${escapeHtml(t('agents_delete'))}</button>`}
        </div>
        <div id="agent-profile-status" class="agent-field-hint mt-3"></div>`;

    renderAvatarPicker('agent-edit-avatar', agent, (file) => uploadAgentAvatar(agent.id, file));

    if (external) {
        initEngineForm('agent-edit', agent.engine, agent.id, onEditEngineChange, false, true);
    } else if (!isDefault) {
        const dd = document.getElementById('agent-edit-model');
        const opts = agentModelDropdownOptions();
        const current = agent.model ? `${agent.bot_type || ''}|${agent.model}` : '';
        initDropdown(dd, opts, current, () => {}, { placeholder: t('agents_model_follows_global') });
    }
    // A save may re-render this pane several times; re-apply an in-flight
    // "saved" confirmation so it survives instead of being wiped.
    paintAgentSavedFlash();

    // Switching Agents while the skills tab is open must repaint that pane with
    // the newly selected Agent's checkboxes, not leave the previous Agent's.
    const skillsPane = document.getElementById('agent-detail-skills');
    if (skillsPane && !skillsPane.classList.contains('hidden')) {
        renderAgentSkillsPane();
    }
}

/* A live preview beside an upload button, in the page's own styling rather than
   a raw file input. The default is the Agent's initial; uploading swaps it for
   the chosen image. `onUpload` may be null when the Agent does not exist yet
   (the create modal), leaving just the preview. */
function renderAvatarPicker(containerId, agent, onUpload) {
    const box = document.getElementById(containerId);
    if (!box) return;
    box.innerHTML = `
        <div class="agent-avatar-picker-preview">${agentAvatarHTML(agent, 56)}</div>
        <div class="agent-avatar-picker-body">
            ${onUpload ? `<button type="button" class="agent-avatar-upload">
                <i class="fas fa-arrow-up-from-bracket"></i><span>${escapeHtml(t('agents_avatar_upload'))}</span>
                <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden>
            </button>` : ''}
        </div>`;
    const upload = box.querySelector('.agent-avatar-upload');
    if (upload && onUpload) {
        const input = upload.querySelector('input');
        upload.addEventListener('click', () => input.click());
        input.addEventListener('change', () => onUpload(input.files && input.files[0]));
    }
}

/* Flattened for the styled dropdown: one row per model, its provider carried in
   the value (a model asked of the wrong vendor is an error), its brand shown as
   a dim hint. The first row clears the choice back to the configured model. */
function agentModelDropdownOptions() {
    const opts = [{ value: '', label: t('agents_model_follows_global') }];
    const providers = (_sessCfg && _sessCfg.model && _sessCfg.model.providers) || [];
    providers.forEach(p => {
        (p.models || []).forEach(m => {
            opts.push({ value: `${p.id}|${m}`, label: m, hint: localizedLabel(p.label) });
        });
    });
    return opts;
}

// Persist an Agent's skill selection. Writes are serialized per Agent and
// coalesce to the latest desired state, so ticking several boxes quickly sends
// them in order (each with the revision the previous one returned) instead of
// racing and tripping the stale-roster guard. No catalog reload happens, so the
// grid, composer and avatars never flicker and the checkboxes never jump.
//   null  -> use every installed skill (the "use all" master toggle)
//   [...] -> exactly this subset ([] means none)
const _skillSaveState = {};  // agentId -> { inflight: bool, pending: skills|undefined }

function saveAgentSkills(agent, skills) {
    agent.skills = skills;  // optimistic; the pane already reflects it
    const st = _skillSaveState[agent.id] || (_skillSaveState[agent.id] = { inflight: false, pending: undefined });
    if (st.inflight) { st.pending = skills; return; }  // newest wins; drop stale intermediate
    st.inflight = true;
    fetch('/api/agents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'update', id: agent.id, revision: rosterRevision, skills }),
    }).then(r => r.json()).then(data => {
        if (data.status === 'success') {
            if (data.revision) rosterRevision = data.revision;
        } else {
            const status = document.getElementById('agent-editor-status');
            if (status) status.textContent = data.message || 'Update failed';
        }
    }).catch(() => {}).then(() => {
        st.inflight = false;
        if (st.pending !== undefined) {
            const next = st.pending;
            st.pending = undefined;
            saveAgentSkills(agent, next);  // flush the latest queued state
        }
    });
}

// Switch an Agent between the shared knowledge base and its own. This is a
// filesystem toggle (symlink vs a real knowledge/ dir), so it applies at once
// rather than waiting for the profile "save".
async function setAgentKnowledgeMode(agentId, mode) {
    const agent = findAgent(agentId);
    if (!agent || agent.knowledge_mode === mode) return;
    const status = document.getElementById('agent-knowledge-status');
    const paintActive = (m) => document.querySelectorAll('#agent-knowledge-toggle .agent-seg-btn')
        .forEach(b => b.classList.toggle('active', b.dataset.mode === m));
    const prev = agent.knowledge_mode || 'shared';
    agent.knowledge_mode = mode;  // optimistic
    paintActive(mode);
    if (status) status.textContent = t('agents_knowledge_working') || '...';
    try {
        const res = await fetch('/api/agents', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'set_knowledge_mode', id: agentId, mode }),
        });
        const data = await res.json();
        if (data.status === 'success') {
            agent.knowledge_mode = (data.mode || mode);
            paintActive(agent.knowledge_mode);
            if (status) status.textContent = '';
        } else {
            agent.knowledge_mode = prev;  // roll back
            paintActive(prev);
            if (status) status.textContent = data.message || t('agents_knowledge_failed') || 'Failed';
        }
    } catch (e) {
        agent.knowledge_mode = prev;
        paintActive(prev);
        if (status) status.textContent = t('agents_knowledge_failed') || 'Failed';
    }
}

function renderAgentSkillsPane() {
    const pane = document.getElementById('agent-detail-skills');
    const agentId = selectedAdminAgentId;
    const agent = findAgent(agentId);
    if (!pane || !agent) return;
    const render = () => {
        // The skills list is fetched asynchronously; if the user switched Agents
        // before it arrived, drop this paint and let the new Agent's call win.
        if (selectedAdminAgentId !== agentId) return;
        const current = findAgent(agentId);
        if (!current) return;
        const all = current.skills == null;
        const picked = new Set(all ? [] : (current.skills || []));
        pane.innerHTML = `
            <label class="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300 mb-3">
                <input type="checkbox" id="agent-skills-all" ${all ? 'checked' : ''}>
                <span>${escapeHtml(t('agents_skills_all'))}</span>
            </label>
            <p class="text-xs text-slate-400 mb-3">${escapeHtml(t('agents_skills_pick'))}</p>
            ${(installedSkills || []).map(skill => {
                const name = skill.name || skill.id;
                const checked = all || picked.has(name);
                return `<label class="agent-skill-row">
                    <input type="checkbox" class="agent-skill-item" value="${escapeHtml(name)}" ${checked ? 'checked' : ''} ${all ? 'disabled' : ''}>
                    <div>
                        <div class="text-sm text-slate-700 dark:text-slate-200">${escapeHtml(skill.display_name || name)}</div>
                        <div class="text-xs text-slate-400">${escapeHtml(skill.display_description || skill.description || '')}</div>
                    </div>
                </label>`;
            }).join('')}`;
        document.getElementById('agent-skills-all')?.addEventListener('change', (e) => {
            // Toggle only flips ALL <-> empty subset. Turning it off starts from
            // an empty list so the user picks up exactly what they want, and the
            // stored value is [] rather than a full enumeration.
            const next = e.target.checked ? null : [];
            saveAgentSkills(current, next);
            render();  // repaint in place — no page-wide reload, no flicker
        });
        pane.querySelectorAll('.agent-skill-item').forEach(box => {
            box.addEventListener('change', () => {
                const names = Array.from(pane.querySelectorAll('.agent-skill-item:checked')).map(el => el.value);
                saveAgentSkills(current, names);
            });
        });
    };
    if (installedSkills.length) {
        render();
        return;
    }
    fetch('/api/skills').then(r => r.json()).then(data => {
        installedSkills = data.skills || [];
        render();
    }).catch(() => {
        if (selectedAdminAgentId !== agentId) return;
        pane.innerHTML = `<p class="text-sm text-slate-400">${escapeHtml(t('agents_skills_all'))}</p>`;
    });
}

// Held between opening the create modal and a successful create: the chosen
// avatar has nowhere to live server-side until the Agent exists, so we keep the
// File and its preview URL client-side and upload once creation returns.
// =====================================================================
// External engines
// =====================================================================
// An Agent may run on an external engine: a program on this machine speaking
// ACP (Claude Code, Codex, ...). Its turns are answered there; the console
// picks the program, checks that it answers and installs it when missing.
let engineCatalog = null;
// Last check per Agent id ('' is the create form): {state, result}.
const engineChecks = {};
const ENGINE_CUSTOM = '__custom';
// The create form's own runtime, listed first in the same picker.
const ENGINE_BUILTIN = '__builtin';
const ENGINE_PERMISSIONS = ['read-only', 'workspace-write', 'full-access'];
const ENGINE_NAMES = { 'claude-code': 'Claude Code', codex: 'Codex', gemini: 'Gemini CLI', opencode: 'OpenCode', antigravity: 'Antigravity' };
const ENGINE_ICONS = {
    [ENGINE_BUILTIN]: 'cowagent', 'claude-code': 'claudeAPI', codex: 'codex',
    gemini: 'gemini', opencode: 'opencode', antigravity: 'antigravity', [ENGINE_CUSTOM]: 'custom',
};
// Single-colour marks, inverted in dark mode to stay visible.
const ENGINE_ICONS_DARK_INVERT = new Set(['opencode', 'custom']);
// Variables each preset may read. Used when switching engines so the previous
// one's keys (and addresses) are dropped even if the catalog omits env_names.
const ENGINE_ENV_NAMES = {
    'claude-code': ['ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_MODEL'],
    codex: ['OPENAI_API_KEY', 'OPENAI_BASE_URL', 'CODEX_API_KEY'],
    gemini: ['GEMINI_API_KEY', 'GOOGLE_GEMINI_BASE_URL'],
};

function engineApi(body) {
    return fetch('/api/agents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || 'Request failed');
        return data.result;
    });
}

function loadEngineCatalog(force) {
    if (engineCatalog && !force) return Promise.resolve(engineCatalog);
    return engineApi({ action: 'list_engines' }).then(result => { engineCatalog = result; return result; });
}

function engineLabel(engine) {
    if (!engine) return '';
    if (engine.preset) return ENGINE_NAMES[engine.preset] || engine.preset;
    return (engine.command || [])[0] || t('agents_engine_external');
}

function enginePermissionLabel(mode) {
    return t('perm_' + mode.replace(/-/g, '_'));
}

function engineDropdownHTML(id) {
    return `<div id="${id}" class="cfg-dropdown" tabindex="0">
            <div class="cfg-dropdown-selected">
                <span class="cfg-dropdown-text">--</span>
                <i class="fas fa-chevron-down cfg-dropdown-arrow"></i>
            </div>
            <div class="cfg-dropdown-menu"></div>
        </div>`;
}

// What an external engine needs below its picker: the command for a custom
// one, whether it answers, its variables, and the rarely changed settings.
function engineFormHTML(prefix, engine) {
    engine = engine || {};
    const command = (engine.command || []).concat(engine.args || []).join(' ');
    const mode = engine.permission_mode || 'workspace-write';
    const share = engine.share_assets === false ? 'off' : 'on';
    const advancedOpen = mode !== 'workspace-write' || share === 'off';
    const seg = ENGINE_PERMISSIONS.map(m => `<button type="button" class="agent-seg-btn${m === mode ? ' active' : ''}"
            data-mode="${m}">${escapeHtml(enginePermissionLabel(m))}</button>`).join('');
    const shareSeg = ['on', 'off'].map(v => `<button type="button" class="agent-seg-btn${v === share ? ' active' : ''}"
            data-mode="${v}">${escapeHtml(t(`agents_engine_share_${v}`))}</button>`).join('');
    return `
        <div id="${prefix}-engine-command-field" class="agent-field${engine.preset || !engine.command ? ' hidden' : ''}">
            ${fieldLabelWithTip(t('agents_engine_command'), t('agents_engine_command_hint'))}
            <input id="${prefix}-engine-command" value="${escapeHtml(command)}"
                   placeholder="${escapeHtml(t('agents_engine_command_placeholder'))}" class="agent-input font-mono">
        </div>
        <div id="${prefix}-engine-status" class="agent-engine-status"></div>
        <div class="agent-field">
            ${fieldLabelWithTip(t('agents_engine_env'), t('agents_engine_env_hint'))}
            <div id="${prefix}-engine-env" class="agent-env-list"></div>
            <div class="agent-engine-links">
                <button type="button" class="agent-engine-link" onclick="addEngineEnvRow('${prefix}')">
                    <i class="fas fa-plus"></i><span>${escapeHtml(t('agents_engine_env_add'))}</span>
                </button>
                <button type="button" id="${prefix}-engine-env-link" class="agent-engine-link hidden" onclick="linkEngineEnv('${prefix}')">
                    <i class="fas fa-link"></i><span>${escapeHtml(t('agents_engine_env_link'))}</span>
                </button>
            </div>
        </div>
        <button type="button" class="agent-engine-more${advancedOpen ? ' open' : ''}" onclick="toggleEngineAdvanced('${prefix}')">
            <i class="fas fa-chevron-right"></i><span>${escapeHtml(t('agents_engine_advanced'))}</span>
        </button>
        <div id="${prefix}-engine-advanced" class="agent-engine-advanced${advancedOpen ? '' : ' hidden'}">
            <div class="agent-field">
                ${fieldLabelWithTip(t('agents_engine_permission'), t('agents_engine_permission_hint'))}
                <div id="${prefix}-engine-permission" class="agent-seg" role="group" data-value="${mode}">${seg}</div>
            </div>
            <div class="agent-field">
                ${fieldLabelWithTip(t('agents_engine_share'), t('agents_engine_share_hint'))}
                <div id="${prefix}-engine-share" class="agent-seg" role="group" data-value="${share}">${shareSeg}</div>
            </div>
        </div>`;
}

function toggleEngineAdvanced(prefix) {
    const box = document.getElementById(`${prefix}-engine-advanced`);
    if (!box) return;
    const open = box.classList.toggle('hidden') === false;
    box.previousElementSibling?.classList.toggle('open', open);
}

// --- Environment variables: one row per KEY / value ---------------------
// A value written as ${NAME} is a reference resolved when the program starts
// (CowAgent's own settings, ~/.cow/.env or the environment); it shows as linked
// instead of as text, so a key taken from the settings never reaches the page.
const ENGINE_ENV_REF = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}$/;
// The variables last linked from a preset, per form: dropped when another
// engine is picked, as long as the user has not edited them.
const _engineEnvAuto = {};

function enginePreset(id) {
    return ((engineCatalog && engineCatalog.presets) || []).find(p => p.id === id) || null;
}

function engineEnvRowHTML(key, value, keyHint) {
    const ref = ENGINE_ENV_REF.test(value || '');
    const valueCell = ref
        ? `<div class="agent-env-ref" data-ref="${escapeHtml(value)}"><i class="fas fa-link"></i><span>${escapeHtml(t('agents_engine_env_ref'))}</span></div>`
        : `<input class="agent-input font-mono agent-env-value" value="${escapeHtml(value || '')}"
                  placeholder="${escapeHtml(t('agents_engine_env_value'))}" spellcheck="false" autocomplete="off">`;
    return `<div class="agent-env-row">
            <input class="agent-input font-mono agent-env-key" value="${escapeHtml(key || '')}"
                   placeholder="${escapeHtml(keyHint || 'KEY')}" spellcheck="false" autocomplete="off">
            ${valueCell}
            <button type="button" class="agent-env-remove" aria-label="${escapeHtml(t('agents_engine_env_remove'))}"
                    onclick="removeEngineEnvRow(this)"><i class="fas fa-xmark"></i></button>
        </div>`;
}

function renderEngineEnv(prefix, env, keyHint) {
    const list = document.getElementById(`${prefix}-engine-env`);
    if (!list) return;
    const rows = Object.entries(env || {});
    list.innerHTML = rows.length
        ? rows.map(([k, v]) => engineEnvRowHTML(k, v)).join('')
        : engineEnvRowHTML('', '', keyHint);
}

function addEngineEnvRow(prefix) {
    const list = document.getElementById(`${prefix}-engine-env`);
    if (!list) return;
    list.insertAdjacentHTML('beforeend', engineEnvRowHTML('', ''));
    list.lastElementChild?.querySelector('.agent-env-key')?.focus();
}

function removeEngineEnvRow(button) {
    const row = button.closest('.agent-env-row');
    const list = row && row.parentElement;
    if (!row || !list) return;
    if (list.children.length > 1) { row.remove(); return; }
    list.innerHTML = engineEnvRowHTML('', '');
}

function readEngineEnv(prefix) {
    const env = {};
    document.querySelectorAll(`#${prefix}-engine-env .agent-env-row`).forEach(row => {
        const key = (row.querySelector('.agent-env-key')?.value || '').trim();
        const ref = row.querySelector('.agent-env-ref');
        const value = ref ? ref.dataset.ref : (row.querySelector('.agent-env-value')?.value || '').trim();
        if (key) env[key] = value;
    });
    return env;
}

// Names a preset reads (API keys and addresses). Prefers the catalog list,
// then the static map, then whatever keys are present on the preset object.
function engineEnvNames(preset) {
    if (!preset) return [];
    if (preset.env_names && preset.env_names.length) return preset.env_names;
    if (ENGINE_ENV_NAMES[preset.id]) return ENGINE_ENV_NAMES[preset.id];
    return [...new Set([...(preset.env_keys || []), ...Object.keys(preset.config_env || {})])];
}

// When the engine changes, drop what only the previous one reads and link
// CowAgent's own settings for the new one. Removing a row leaves the program
// on its own sign-in.
function switchEngineEnv(prefix, fromId, toId) {
    const from = enginePreset(fromId);
    const to = enginePreset(toId);
    const stale = new Set(engineEnvNames(from).concat(ENGINE_ENV_NAMES[fromId] || []));
    const env = {};
    Object.entries(readEngineEnv(prefix)).forEach(([k, v]) => { if (!stale.has(k)) env[k] = v; });
    Object.assign(env, (to && to.config_env) || {});
    renderEngineEnv(prefix, env, to && (to.env_keys || [])[0]);
}

function linkDefaultEngineEnv(prefix, presetId) {
    const preset = enginePreset(presetId);
    if (!preset || !Object.keys(preset.config_env || {}).length) return;
    if (Object.keys(readEngineEnv(prefix)).length) return;
    renderEngineEnv(prefix, Object.assign({}, preset.config_env), (preset.env_keys || [])[0]);
}

function showEngineEnvLink(prefix, presetId) {
    const preset = enginePreset(presetId);
    const link = document.getElementById(`${prefix}-engine-env-link`);
    if (link) {
        link.dataset.preset = presetId || '';
        link.classList.toggle('hidden', !Object.keys((preset && preset.config_env) || {}).length);
    }
}

function linkEngineEnv(prefix) {
    const link = document.getElementById(`${prefix}-engine-env-link`);
    const presetId = link && link.dataset.preset;
    const preset = enginePreset(presetId);
    const drop = new Set(engineEnvNames(preset).concat(ENGINE_ENV_NAMES[presetId] || []));
    const env = {};
    Object.entries(readEngineEnv(prefix)).forEach(([k, v]) => { if (!drop.has(k)) env[k] = v; });
    Object.assign(env, (preset && preset.config_env) || {});
    renderEngineEnv(prefix, env, preset && (preset.env_keys || [])[0]);
}

function enginePresetOptions(catalog, withBuiltin) {
    const presets = catalog && catalog.presets
        ? catalog.presets.map(p => ({ value: p.id, label: p.name, hint: p.installed ? '' : t('agents_engine_not_installed_short') }))
        : Object.entries(ENGINE_NAMES).map(([value, label]) => ({ value, label }));
    return (withBuiltin ? [{ value: ENGINE_BUILTIN, label: t('agents_engine_builtin') }] : [])
        .concat(presets, [{ value: ENGINE_CUSTOM, label: t('agents_engine_custom') }])
        .map(opt => {
            const icon = ENGINE_ICONS[opt.value];
            return icon ? Object.assign(opt, { icon: `/assets/logos/${icon}.svg`, iconInvert: ENGINE_ICONS_DARK_INVERT.has(icon) }) : opt;
        });
}

// Fill the engine picker (``${prefix}-engine-preset``) and the settings drawn
// by engineFormHTML. ``key`` is the Agent id the checks are kept under ('' for
// an Agent not created yet); a new Agent (``isNew``) is offered CowAgent itself
// first, as is an existing one moving to it (``withBuiltin``).
function initEngineForm(prefix, engine, key, onChange, isNew, withBuiltin) {
    engine = engine || {};
    const presetEl = document.getElementById(`${prefix}-engine-preset`);
    if (!presetEl) return Promise.resolve();
    let selected = engine.preset || (engine.command ? ENGINE_CUSTOM : (isNew ? ENGINE_BUILTIN : 'claude-code'));
    const choose = value => {
        const previous = selected;
        selected = value;
        document.getElementById(`${prefix}-engine-command-field`)?.classList.toggle('hidden', value !== ENGINE_CUSTOM);
        delete engineChecks[key];
        if (value !== previous) switchEngineEnv(prefix, previous, value);
        showEngineEnvLink(prefix, value);
        renderEngineStatus(prefix, key);
        if (onChange) onChange(value);
        // A preset is checked as soon as it is picked; a command of one's own
        // is checked once it has been typed in.
        if (value !== ENGINE_BUILTIN && value !== ENGINE_CUSTOM) checkEngine(prefix, key);
    };
    const fill = catalog => initDropdown(presetEl, enginePresetOptions(catalog, isNew || withBuiltin), selected, choose);
    fill(engineCatalog);
    ['permission', 'share'].forEach(name => {
        const seg = document.getElementById(`${prefix}-engine-${name}`);
        seg?.querySelectorAll('.agent-seg-btn').forEach(btn => btn.addEventListener('click', () => {
            seg.dataset.value = btn.dataset.mode;
            seg.querySelectorAll('.agent-seg-btn').forEach(b => b.classList.toggle('active', b === btn));
        }));
    });
    renderEngineEnv(prefix, engine.env, (enginePreset(selected)?.env_keys || [])[0]);
    renderEngineStatus(prefix, key);
    // The "not installed" marks and the settings to link arrive with the catalog.
    return loadEngineCatalog().then(catalog => {
        fill(catalog);
        showEngineEnvLink(prefix, selected);
        // A new Agent, or one with no env yet, gets CowAgent's settings linked.
        if (!engine.env || !Object.keys(engine.env).length) {
            linkDefaultEngineEnv(prefix, selected);
            if (selected !== ENGINE_BUILTIN && selected !== ENGINE_CUSTOM) checkEngine(prefix, key);
        }
    }).catch(() => {});
}

// The engine a form describes, on top of ``base`` so settings the form does
// not show (timeouts, the agent's own mode, ...) survive an edit.
function readEngineForm(prefix, base) {
    const engine = Object.assign({}, base || {}, { protocol: 'acp' });
    const preset = getDropdownValue(document.getElementById(`${prefix}-engine-preset`));
    delete engine.preset;
    delete engine.command;
    delete engine.args;
    if (preset === ENGINE_CUSTOM) {
        engine.command = (document.getElementById(`${prefix}-engine-command`)?.value || '').trim();
    } else {
        engine.preset = preset || (base && base.preset) || 'claude-code';
    }
    const perm = document.getElementById(`${prefix}-engine-permission`)?.dataset.value;
    if (perm && perm !== 'workspace-write') engine.permission_mode = perm; else delete engine.permission_mode;
    if (document.getElementById(`${prefix}-engine-share`)?.dataset.value === 'off') engine.share_assets = false;
    else delete engine.share_assets;
    const env = readEngineEnv(prefix);
    if (Object.keys(env).length) engine.env = env; else delete engine.env;
    return engine;
}

function waitEngineJob(job) {
    if (!job || job.state === 'done') return Promise.resolve(job ? job.result : null);
    return new Promise(resolve => setTimeout(resolve, 1500))
        .then(() => engineApi({ action: 'engine_job', job_id: job.id }))
        .then(waitEngineJob);
}

function engineLoginHint(result) {
    const keys = (result.env_keys || []).join(' / ');
    if (result.login && keys) {
        return t('agents_engine_login_hint').replace('{login}', result.login).replace('{keys}', keys);
    }
    if (result.login) return t('agents_engine_login_hint_cmd').replace('{login}', result.login);
    return result.message || '';
}

function engineLoginDocs() {
    const url = docsPage('/multi-agent/external#login');
    if (!url) return '';
    return `<a href="${url}" target="_blank" rel="noopener">${escapeHtml(t('agents_engine_login_docs'))}</a>`;
}

// The device code the user enters on the authorization page.
function engineSignInHtml(s) {
    if (!s.user_code) return '';
    const url = escapeHtml(s.verification_url || '');
    return t('agents_engine_sign_in_code')
        .replace('{url}', `<a href="${url}" target="_blank" rel="noopener">${url}</a>`)
        .replace('{code}', `<code class="agent-engine-code">${escapeHtml(s.user_code)}</code>`);
}

function renderEngineStatus(prefix, key) {
    const box = document.getElementById(`${prefix}-engine-status`);
    if (!box) return;
    const button = (fn, label, icon, primary) =>
        `<button type="button" class="agent-btn ${primary ? 'agent-btn-primary' : 'agent-btn-ghost'} agent-btn-sm"
                 onclick="${fn}('${prefix}','${escapeHtml(key)}')"><i class="fas ${icon} mr-1"></i>${escapeHtml(label)}</button>`;
    const checkBtn = button('checkEngine', t('agents_engine_check'), 'fa-stethoscope');
    const entry = engineChecks[key];
    let dot = '', text = t('agents_engine_status_unknown'), extra = '', extraHtml = '', actions = checkBtn;
    if (entry && entry.state === 'checking') {
        text = t('agents_engine_checking'); actions = '';
    } else if (entry && entry.state === 'installing') {
        text = t('agents_engine_installing'); actions = '';
    } else if (entry && entry.state === 'signing_in') {
        text = t('agents_engine_signing_in');
        extraHtml = entry.canceled ? '' : engineSignInHtml(entry.signIn || {});
        actions = button('cancelEngineSignIn', t('cancel'), 'fa-xmark');
    } else if (entry && entry.result) {
        const r = entry.result;
        if (r.status === 'ready') {
            const info = r.agent || {};
            const who = [info.title || info.name, info.version].filter(Boolean).join(' ');
            dot = 'ok'; text = t('agents_engine_ready') + (who ? ` · ${who}` : '');
        } else if (r.status === 'not_installed') {
            dot = 'bad'; text = t('agents_engine_not_installed').replace('{program}', r.program || '');
            if (r.installable) actions = button('installEngine', t('agents_engine_install'), 'fa-download', true) + checkBtn;
            else if (r.install_hint) extra = t('agents_engine_install_hint').replace('{command}', () => r.install_hint);
            else extra = r.npm ? t('agents_engine_not_on_path') : t('agents_engine_need_npm');
            if (r.fallback) { dot = 'warn'; extra = t('agents_engine_fallback'); }
        } else if (r.status === 'needs_login') {
            dot = 'warn'; text = t('agents_engine_needs_login');
        } else {
            dot = 'bad'; text = r.title || t('agents_engine_error');
            if (!r.login) extra = r.message || '';
        }
        // Not signed in, or its credentials were refused: say how to sign in.
        if (r.login) {
            const why = r.status === 'needs_login' ? '' : `${escapeHtml(r.message || '')}\n`;
            extraHtml = `${why}${escapeHtml(engineLoginHint(r))} ${engineLoginDocs()}`;
            if (r.sign_in === 'chatgpt') {
                actions = button('signInEngine', t('agents_engine_sign_in'), 'fa-right-to-bracket', true) + checkBtn;
            }
        }
    }
    const busy = entry && ['checking', 'installing', 'signing_in'].includes(entry.state);
    const mark = busy
        ? '<i class="fas fa-circle-notch fa-spin agent-engine-spin"></i>'
        : `<span class="agent-engine-dot ${dot}"></span>`;
    if (extra) extraHtml = escapeHtml(extra);
    box.innerHTML = `<div class="agent-engine-status-row">${mark}
            <span class="agent-engine-status-text">${escapeHtml(text)}</span>
            <span class="agent-engine-actions">${actions}</span>
        </div>${extraHtml ? `<div class="agent-engine-status-extra">${extraHtml}</div>` : ''}`;
}

let _engineCheckSeq = 0;

function _engineCheckDone(prefix, key, result, seq) {
    // A check for settings since changed (another engine picked) is dropped.
    if (seq && (engineChecks[key] || {}).seq !== seq) return;
    engineChecks[key] = { state: 'done', result };
    renderEngineStatus(prefix, key);
    renderAgentsGrid();
}

function checkEngine(prefix, key) {
    const agent = key ? findAgent(key) : null;
    const engine = readEngineForm(prefix, agent && agent.engine);
    if (engine.command === '') {
        _engineCheckDone(prefix, key, { status: 'error', message: t('agents_engine_command_required') });
        return;
    }
    const seq = ++_engineCheckSeq;
    engineChecks[key] = { state: 'checking', seq };
    renderEngineStatus(prefix, key);
    const body = { action: 'check_engine', engine };
    if (key) body.id = key;
    engineApi(body)
        .then(waitEngineJob)
        .then(result => _engineCheckDone(prefix, key, result || { status: 'error' }, seq))
        .catch(err => _engineCheckDone(prefix, key, { status: 'error', message: err.message }, seq));
}

function installEngine(prefix, key) {
    const preset = getDropdownValue(document.getElementById(`${prefix}-engine-preset`));
    engineChecks[key] = { state: 'installing' };
    renderEngineStatus(prefix, key);
    engineApi({ action: 'install_engine', preset })
        .then(waitEngineJob)
        .then(result => {
            if (result && result.status === 'installed') {
                // Refresh the "not installed" marks, then confirm it answers.
                return loadEngineCatalog(true).then(() => checkEngine(prefix, key));
            }
            const r = result || {};
            _engineCheckDone(prefix, key, {
                status: 'error',
                title: t('agents_engine_install_failed'),
                message: [r.message, r.output].filter(Boolean).join('\n'),
            });
        })
        .catch(err => _engineCheckDone(prefix, key, {
            status: 'error', title: t('agents_engine_install_failed'), message: err.message,
        }));
}

let _engineSignInTimer = null;

// Signs the engine in with the device-code flow it offers itself; once the
// user authorizes in the browser, the engine is checked again.
function signInEngine(prefix, key) {
    const preset = getDropdownValue(document.getElementById(`${prefix}-engine-preset`));
    const result = (engineChecks[key] || {}).result;
    engineChecks[key] = { state: 'signing_in', preset, result };
    renderEngineStatus(prefix, key);
    _engineSignInStep(prefix, key, 'login');
}

function _engineSignInStep(prefix, key, op) {
    clearTimeout(_engineSignInTimer);
    const entry = engineChecks[key];
    if (!entry || entry.state !== 'signing_in') return;
    const failed = message => _engineCheckDone(prefix, key, {
        status: 'error', title: t('agents_engine_sign_in_failed'), message,
    });
    const cancel = () => engineApi({ action: 'engine_sign_in', preset: entry.preset, op: 'cancel' });
    engineApi({ action: 'engine_sign_in', preset: entry.preset, op }).then(s => {
        // The form closed or another engine was picked: drop the pending code.
        const closed = !document.getElementById(`${prefix}-engine-status`);
        if (engineChecks[key] !== entry || closed) {
            if (closed && engineChecks[key] === entry) delete engineChecks[key];
            if ((engineChecks[key] || {}).state !== 'signing_in') cancel().catch(() => {});
            return;
        }
        // A cancel sent before the code arrived had nothing to stop yet.
        if (entry.canceled && s.phase === 'waiting') cancel().catch(() => {});
        if (s.phase === 'error') return failed(s.message || '');
        if (s.phase === 'idle') {
            if (s.signed_in) checkEngine(prefix, key);
            else _engineCheckDone(prefix, key, entry.result || { status: 'needs_login' });
            return;
        }
        entry.signIn = s;
        renderEngineStatus(prefix, key);
        _engineSignInTimer = setTimeout(() => _engineSignInStep(prefix, key, 'status'), 1500);
    }).catch(err => failed(err.message));
}

function cancelEngineSignIn(prefix, key) {
    const entry = engineChecks[key];
    if (!entry || entry.state !== 'signing_in') return;
    entry.canceled = true;
    engineApi({ action: 'engine_sign_in', preset: entry.preset, op: 'cancel' })
        .then(() => _engineSignInStep(prefix, key, 'status'))
        .catch(() => {});
}

// The status dot a roster card shows for an Agent checked in this page view.
function engineCardDot(agentId) {
    const entry = engineChecks[agentId];
    if (!entry || !entry.result) return '';
    const status = entry.result.status;
    const usable = status === 'needs_login' || (status === 'not_installed' && entry.result.fallback);
    const cls = status === 'ready' ? 'ok' : (usable ? 'warn' : 'bad');
    return `<span class="agent-engine-dot ${cls}"></span>`;
}

let _pendingCreateAvatar = null;
let _createKnowledgeMode = 'shared';
// The name the form filled in from the chosen preset, replaced again on the
// next pick as long as the user has not typed over it.
let _createAutoName = '';

// What the Agent being filled in would look like: no id yet, so the disc is the
// neutral tone and only the initial follows the name.
function createAvatarDraft() {
    const name = document.getElementById('agent-create-name');
    return { id: '', name: (name && name.value) || '', avatar: '' };
}

// Repaint just the preview disc as the name is typed. The whole picker is not
// re-rendered because that would rebind the upload input on every keystroke.
function refreshCreateAvatarPreview() {
    if (_pendingCreateAvatar) return;
    const slot = document.querySelector('#agent-create-avatar .agent-avatar-picker-preview');
    if (slot) slot.innerHTML = agentAvatarHTML(createAvatarDraft(), 56);
}

// The create modal's avatar picker: same look as the edit one, but the upload
// is staged locally (preview from an object URL) instead of POSTed immediately.
function renderCreateAvatarPicker() {
    const box = document.getElementById('agent-create-avatar');
    if (!box) return;
    const preview = _pendingCreateAvatar
        ? `<img class="agent-avatar agent-avatar-56" src="${_pendingCreateAvatar.url}" alt="">`
        : agentAvatarHTML(createAvatarDraft(), 56);
    box.innerHTML = `
        <div class="agent-avatar-picker-preview">${preview}</div>
        <div class="agent-avatar-picker-body">
            <button type="button" class="agent-avatar-upload">
                <i class="fas fa-arrow-up-from-bracket"></i><span>${escapeHtml(t('agents_avatar_upload'))}</span>
                <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden>
            </button>
        </div>`;
    const upload = box.querySelector('.agent-avatar-upload');
    const input = upload.querySelector('input');
    upload.addEventListener('click', () => input.click());
    input.addEventListener('change', () => {
        const file = input.files && input.files[0];
        if (!file) return;
        if (_pendingCreateAvatar && _pendingCreateAvatar.url) URL.revokeObjectURL(_pendingCreateAvatar.url);
        _pendingCreateAvatar = { file, url: URL.createObjectURL(file) };
        renderCreateAvatarPicker();
    });
}

function openAgentCreateForm() {
    const form = document.getElementById('agent-create-form');
    if (!form) return;
    form.classList.remove('hidden');
    const name = document.getElementById('agent-create-name');
    // The id is typed by hand or left blank on purpose; nothing writes to it
    // while the form is open. A blank one is filled in once, at submit.
    const id = document.getElementById('agent-create-id');
    const description = document.getElementById('agent-create-description');
    [name, id, description].forEach(el => { if (el) el.value = ''; });
    document.getElementById('agent-create-status').textContent = '';

    // The Agent has no home to store an avatar in yet, so the upload is held in
    // memory and previewed locally; it is POSTed the moment creation succeeds.
    _pendingCreateAvatar = null;
    renderCreateAvatarPicker();
    if (name && !name.dataset.avatarBound) {
        name.dataset.avatarBound = '1';
        // Without an upload the face is the name's first character, so the
        // preview has to follow what is being typed.
        name.addEventListener('input', refreshCreateAvatarPreview);
    }

    // Knowledge defaults to shared; reset the segmented control on every open.
    _createKnowledgeMode = 'shared';
    document.querySelectorAll('#agent-create-knowledge .agent-seg-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.mode === 'shared');
        if (!b.dataset.bound) {
            b.dataset.bound = '1';
            b.addEventListener('click', () => {
                _createKnowledgeMode = b.dataset.mode;
                document.querySelectorAll('#agent-create-knowledge .agent-seg-btn')
                    .forEach(x => x.classList.toggle('active', x === b));
            });
        }
    });

    const clone = document.getElementById('agent-create-clone');
    if (clone) {
        // Options carry the agent so both the row and the trigger show its
        // avatar + name; "blank" (no clone) has no face. An Agent on an
        // external engine has no persona or skills here to copy.
        const opts = [{ value: '', label: t('agents_clone_none') }].concat(
            enabledAgents().filter(a => !a.engine).map(a => ({
                value: a.id,
                label: a.name || a.id,
                agent: a,
            }))
        );
        initDropdown(clone, opts, '', () => {});
    }

    const settings = document.getElementById('agent-create-engine');
    if (settings) settings.innerHTML = engineFormHTML('agent-create', null);
    delete engineChecks[''];
    _createAutoName = '';
    initEngineForm('agent-create', null, '', onCreateEngineChange, true);
    onCreateEngineChange(ENGINE_BUILTIN);
}

function createEngineChoice() {
    return getDropdownValue(document.getElementById('agent-create-engine-preset')) || ENGINE_BUILTIN;
}

// CowAgent keeps its clone and knowledge options; an external engine swaps
// them for its own settings.
function onCreateEngineChange(value) {
    const builtin = value === ENGINE_BUILTIN;
    document.querySelectorAll('#agent-create-form [data-builtin-only]')
        .forEach(el => el.classList.toggle('hidden', !builtin));
    document.getElementById('agent-create-engine')?.classList.toggle('hidden', builtin);
    fillCreateNameFromPreset(value);
}

function fillCreateNameFromPreset(preset) {
    const name = document.getElementById('agent-create-name');
    if (!name) return;
    const current = name.value.trim();
    if (current && current !== _createAutoName) return;
    _createAutoName = ENGINE_NAMES[preset] || '';
    name.value = _createAutoName;
    refreshCreateAvatarPreview();
}

function closeAgentCreateForm() {
    document.getElementById('agent-create-form')?.classList.add('hidden');
    if (_pendingCreateAvatar && _pendingCreateAvatar.url) URL.revokeObjectURL(_pendingCreateAvatar.url);
    _pendingCreateAvatar = null;
}

document.addEventListener('click', (e) => {
    const menu = document.getElementById('composer-agent-menu');
    const btn = document.getElementById('composer-agent-btn');
    if (menu && !menu.classList.contains('hidden') && !menu.contains(e.target) && btn && !btn.contains(e.target)) {
        menu.classList.add('hidden');
    }
    const modal = document.getElementById('agent-create-form');
    if (modal && !modal.classList.contains('hidden') && e.target === modal) {
        closeAgentCreateForm();
    }
    const newMenu = document.getElementById('new-chat-menu');
    const newWrap = document.querySelector('.session-panel-new-wrap');
    if (newMenu && !newMenu.classList.contains('hidden') && newWrap && !newWrap.contains(e.target)) {
        newMenu.classList.add('hidden');
    }
    const teamModal = document.getElementById('team-chat-modal');
    if (teamModal && !teamModal.classList.contains('hidden') && e.target === teamModal) {
        closeTeamChatModal();
    }
});

function createAgentWorkspace() {
    const name = document.getElementById('agent-create-name').value.trim();
    const status = document.getElementById('agent-create-status');
    if (!name) {
        status.textContent = t('agents_name_required');
        return;
    }
    // A hand-typed id is used as given; blank falls back to the name's slug,
    // and then to a random one when the name has no ascii to slug (e.g. it is
    // written in Chinese). Generated here rather than while typing so the field
    // stays exactly as the user left it.
    const typed = document.getElementById('agent-create-id').value.trim();
    const id = typed || freeAgentId(slugAgentId(name)) || randomAgentId();
    // Mirrors the server's rule, so a bad id is caught before the round trip.
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(id)) {
        status.textContent = t('agents_id_invalid');
        return;
    }
    const body = {
        action: 'create',
        id,
        name,
        description: document.getElementById('agent-create-description')?.value.trim() || '',
        revision: rosterRevision,
    };
    if (createEngineChoice() !== ENGINE_BUILTIN) {
        body.engine = readEngineForm('agent-create');
        if (body.engine.command === '') {
            status.textContent = t('agents_engine_command_required');
            return;
        }
    } else {
        body.clone_from = getDropdownValue(document.getElementById('agent-create-clone')) || null;
        body.knowledge_mode = _createKnowledgeMode;
    }
    // A check run in the form belongs to the Agent once it exists.
    const formCheck = engineChecks[''];
    fetch('/api/agents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') {
            throw new Error(data.code === 'stale_roster' ? t('agents_stale') : (data.message || 'Create failed'));
        }
        if (data.revision) rosterRevision = data.revision;
        if (body.engine && formCheck && formCheck.result) engineChecks[id] = formCheck;
        // Now that the workspace exists, push the staged avatar (if any) before
        // reloading, so the roster arrives already carrying the new image.
        const avatarStep = _pendingCreateAvatar
            ? uploadAgentAvatar(id, _pendingCreateAvatar.file).catch(() => {})
            : Promise.resolve();
        closeAgentCreateForm();
        return avatarStep.then(() => loadAgentCatalog()).then(() => openAgentDetail(id));
    }).catch(err => { status.textContent = err.message; });
}

// An Agent on an external engine moving to CowAgent drops the engine settings.
function onEditEngineChange(value) {
    const builtin = value === ENGINE_BUILTIN;
    document.getElementById('agent-edit-engine-settings')?.classList.toggle('hidden', builtin);
    document.getElementById('agent-edit-builtin-hint')?.classList.toggle('hidden', !builtin);
}

function saveAgentProfile(confirmed) {
    const agent = findAgent(selectedAdminAgentId);
    if (!agent) return;
    const payload = {
        name: document.getElementById('agent-edit-name')?.value.trim(),
        description: document.getElementById('agent-edit-description')?.value.trim() || '',
    };
    const toBuiltin = agent.engine
        && getDropdownValue(document.getElementById('agent-edit-engine-preset')) === ENGINE_BUILTIN;
    if (toBuiltin) {
        if (confirmed !== true) {
            showConfirmDialog({
                title: t('agents_engine_to_builtin_title'),
                message: t('agents_engine_to_builtin_confirm').replace('{name}', agent.name || agent.id),
                okText: t('agents_engine_to_builtin_ok'),
                cancelText: t('cancel'),
                onConfirm: () => saveAgentProfile(true),
            });
            return;
        }
        payload.engine = null;
    } else if (agent.engine) {
        payload.engine = readEngineForm('agent-edit', agent.engine);
        if (payload.engine.command === '') {
            const status = document.getElementById('agent-profile-status');
            if (status) status.textContent = t('agents_engine_command_required');
            return;
        }
    }
    // Absent for the default Agent, which follows the configured model.
    const picker = document.getElementById('agent-edit-model');
    if (picker) {
        const [provider, model] = (getDropdownValue(picker) || '').split('|');
        payload.model = model || '';
        payload.bot_type = provider || '';
    }
    // The write itself is quick; the follow-up catalog reload is what's slow
    // (the default Agent carries a large skill list). Confirm optimistically so
    // the feedback is instant, and only override it if the save actually fails.
    flashAgentProfileStatus();
    updateAgentWorkspace(agent.id, payload).then(ok => {
        if (!ok) {
            _agentSavedFlashUntil = 0;
            const status = document.getElementById('agent-profile-status');
            if (status) {
                status.textContent = t('agents_save_failed');
                status.classList.remove('agent-status-ok');
            }
        }
    });
}

/* A brief inline confirmation on the detail pane's status line. A save reloads
   the catalog and can re-render this pane more than once (the model catalog
   arrives async), so the confirmation is kept as a deadline that every render
   re-applies, rather than a one-shot write a later render would wipe. */
let _agentSavedFlashUntil = 0;

function paintAgentSavedFlash() {
    const status = document.getElementById('agent-profile-status');
    if (!status) return;
    if (Date.now() < _agentSavedFlashUntil) {
        status.textContent = t('agents_saved');
        status.classList.add('agent-status-ok');
    }
}

function flashAgentProfileStatus() {
    _agentSavedFlashUntil = Date.now() + 2200;
    paintAgentSavedFlash();
    clearTimeout(flashAgentProfileStatus._t);
    flashAgentProfileStatus._t = setTimeout(() => {
        _agentSavedFlashUntil = 0;
        const status = document.getElementById('agent-profile-status');
        if (!status) return;
        status.textContent = '';
        status.classList.remove('agent-status-ok');
    }, 2200);
}

function uploadAgentAvatar(agentId, file) {
    if (!file) return;
    const picker = document.getElementById('agent-edit-avatar');
    if (picker) picker.classList.add('is-uploading');
    const status = document.getElementById('agent-profile-status');
    if (status) { status.classList.remove('agent-status-ok'); status.textContent = ''; }
    const form = new FormData();
    form.append('avatar', file);
    return fetch(`/api/agents/${encodeURIComponent(agentId)}/avatar`, { method: 'POST', body: form })
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') throw new Error(data.message || 'Upload failed');
            // The image already persisted server-side. Patch the local catalog in
            // place and repaint just the affected surfaces, rather than reloading
            // the whole roster (slow when the default Agent carries many skills).
            avatarVersions[agentId] = String(Date.now());
            if (data.revision) rosterRevision = data.revision;
            const agent = findAgent(agentId);
            if (agent) agent.avatar = 'image';
            renderAgentsGrid();
            if (selectedAdminAgentId === agentId) renderAgentDetail();
            renderComposerIdentity();
            refreshBubbleAvatars();
            flashAgentProfileStatus();
        })
        .catch(err => {
            const s = document.getElementById('agent-profile-status');
            if (s) { s.classList.remove('agent-status-ok'); s.textContent = err.message; }
        })
        .then(() => {
            const p = document.getElementById('agent-edit-avatar');
            if (p) p.classList.remove('is-uploading');
        });
}

function updateAgentWorkspace(agentId, updates, _retried) {
    return fetch('/api/agents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'update', id: agentId, revision: rosterRevision, ...updates }),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') {
            // Two quick edits race: the second still carried the revision from
            // before the first landed. Re-sync and retry once, silently, so a
            // fast click just works instead of showing a lock error.
            if (data.code === 'stale_roster' && !_retried) {
                return loadAgentCatalog().then(() => updateAgentWorkspace(agentId, updates, true));
            }
            throw new Error(data.code === 'stale_roster' ? t('agents_stale') : (data.message || 'Update failed'));
        }
        return loadAgentCatalog().then(() => true);
    }).catch(err => {
        const status = document.getElementById('agent-profile-status') || document.getElementById('agent-editor-status');
        if (status) status.textContent = err.message;
        return false;
    });
}

function deleteAgent(agentId) {
    const agent = findAgent(agentId);
    if (!agent) return;
    if (agentId === defaultAgentId) return; // the default Agent is the instance
    showConfirmDialog({
        title: t('agents_delete_title'),
        message: t('agents_delete_confirm').replace('{name}', agent.name || agentId),
        okText: t('agents_delete'),
        cancelText: t('cancel'),
        onConfirm: () => _performAgentDelete(agentId),
    });
}

function _performAgentDelete(agentId, _retried) {
    return fetch('/api/agents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'delete', id: agentId, revision: rosterRevision }),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') {
            if (data.code === 'stale_roster' && !_retried) {
                return loadAgentCatalog().then(() => _performAgentDelete(agentId, true));
            }
            throw new Error(data.code === 'stale_roster' ? t('agents_stale') : (data.message || 'Delete failed'));
        }
        // Leaving the detail open on a now-deleted Agent would show a ghost.
        if (selectedAdminAgentId === agentId) closeAgentDetail();
        // A conversation owned by the deleted Agent falls back to the default.
        if (activeAgentId === agentId) {
            activeAgentId = defaultAgentId;
            localStorage.setItem('cow_active_agent', activeAgentId);
        }
        // Drop the deleted Agent's remembered session id — its conversations
        // went with the workspace, so the pinned id would only re-pin a ghost.
        localStorage.removeItem(`${SESSION_ID_KEY}:${agentId}`);
        return loadAgentCatalog().then(() => {
            renderComposerIdentity();
            // The Agent's sessions were removed server-side; refresh the open
            // list so its rows don't linger until the next unrelated reload.
            if (typeof loadSessionList === 'function') loadSessionList();
            return true;
        });
    }).catch(err => {
        const status = document.getElementById('agent-profile-status');
        if (status) status.textContent = err.message;
        else alert(err.message);
        return false;
    });
}

// The four core files an Agent can be edited through. BOOTSTRAP.md exists on
// disk for internal use but isn't meant for hand-editing, so it's left out of
// the picker entirely. Each option carries a short hint (rendered on the
// right of the dropdown row) so the raw filename isn't the only clue to what
// it holds.
function _agentCoreFileOptions() {
    const options = [
        { value: 'AGENT.md', label: 'AGENT.md', hint: t('agents_core_file_agent') },
        { value: 'USER.md', label: 'USER.md', hint: t('agents_core_file_user') },
        { value: 'RULE.md', label: 'RULE.md', hint: t('agents_core_file_rule') },
        { value: 'MEMORY.md', label: 'MEMORY.md', hint: t('agents_core_file_memory') },
    ];
    // An external engine works from the shared memory, not a MEMORY.md of its own.
    const agent = findAgent(selectedAdminAgentId);
    return agent && agent.engine ? options.filter(o => o.value !== 'MEMORY.md') : options;
}

let agentCoreViewMode = 'edit';

function initAgentCoreFileDropdown() {
    const el = document.getElementById('agent-core-file');
    if (!el) return;
    const options = _agentCoreFileOptions();
    const current = options.some(o => o.value === el._ddValue) ? el._ddValue : 'AGENT.md';
    initDropdown(el, options, current, () => loadAgentCoreFile());
}

function currentAgentCoreFile() {
    const el = document.getElementById('agent-core-file');
    return (el && el._ddValue) || 'AGENT.md';
}

function setAgentCoreViewMode(mode) {
    agentCoreViewMode = mode;
    document.querySelectorAll('#agent-core-mode .agent-seg-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.mode === mode);
    });
    const editor = document.getElementById('agent-core-editor');
    const preview = document.getElementById('agent-core-preview');
    if (!editor || !preview) return;
    if (mode === 'preview') {
        preview.innerHTML = renderMarkdown(editor.value || '');
        // Same post-processing chat messages get: syntax highlighting plus the
        // language label + copy button on each code block (renderMarkdown only
        // produces the raw <pre>; the headers are added to the live DOM after).
        if (typeof applyHighlighting === 'function') applyHighlighting(preview);
        editor.classList.add('hidden');
        preview.classList.remove('hidden');
    } else {
        preview.classList.add('hidden');
        editor.classList.remove('hidden');
    }
}

function loadAgentCoreFile() {
    if (!selectedAdminAgentId) return;
    initAgentCoreFileDropdown();
    const filename = currentAgentCoreFile();
    if (!filename) return;
    _paintCoreFileStatus('pending', '…');
    fetch(`/api/agents/${encodeURIComponent(selectedAdminAgentId)}/files/${encodeURIComponent(filename)}`)
        .then(r => r.json()).then(data => {
            if (data.status !== 'success') throw new Error(data.message || t('agents_save_failed'));
            selectedCoreRevision = data.revision;
            document.getElementById('agent-core-editor').value = data.content || '';
            document.getElementById('agent-editor-label').textContent = `${selectedAdminAgentId} / ${filename}`;
            // The revision hash meant nothing to a human reader; a blank status
            // (nothing to report) reads better than a stray hex fragment.
            _paintCoreFileStatus('pending', '');
            // Refresh the preview in place if that's the active view, so
            // switching files while in preview mode doesn't show stale content.
            if (agentCoreViewMode === 'preview') setAgentCoreViewMode('preview');
        }).catch(err => { _paintCoreFileStatus('error', err.message); });
}

// Paint the save status with a colour + icon, not just bare text, so success
// and failure actually read differently at a glance. Success fades back to
// blank after a bit; failure stays until the next attempt so it isn't missed.
//
// Every other `*-status` element in this console is hidden via the shared
// `opacity-0` convention (see navigateTo/setLanguage, which blanket-fade any
// `[id$="-status"]` element on navigation). This one has the same id suffix
// so it gets caught by that same sweep — it must toggle `opacity-0` itself
// too, or a stray earlier sweep leaves it permanently invisible no matter
// what innerHTML is painted into it afterwards.
function _paintCoreFileStatus(kind, text) {
    const status = document.getElementById('agent-editor-status');
    if (!status) return;
    clearTimeout(_paintCoreFileStatus._t);
    status.classList.remove('agent-status-ok', 'agent-status-error');
    if (kind === 'ok') {
        status.innerHTML = `<i class="fas fa-check mr-1"></i>${escapeHtml(text)}`;
        status.classList.add('agent-status-ok');
        status.classList.remove('opacity-0');
        _paintCoreFileStatus._t = setTimeout(() => {
            status.textContent = '';
            status.classList.remove('agent-status-ok');
            status.classList.add('opacity-0');
        }, 2200);
    } else if (kind === 'error') {
        status.innerHTML = `<i class="fas fa-triangle-exclamation mr-1"></i>${escapeHtml(text)}`;
        status.classList.add('agent-status-error');
        status.classList.remove('opacity-0');
    } else {
        status.textContent = text || '';
        if (text) status.classList.remove('opacity-0');
    }
}

function saveAgentCoreFile() {
    if (!selectedAdminAgentId) return;
    const filename = currentAgentCoreFile();
    const btn = document.querySelector('#agent-detail-files button[onclick="saveAgentCoreFile()"]');
    _paintCoreFileStatus('pending', '…');
    if (btn) btn.disabled = true;
    fetch(`/api/agents/${encodeURIComponent(selectedAdminAgentId)}/files/${encodeURIComponent(filename)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: document.getElementById('agent-core-editor').value, revision: selectedCoreRevision }),
    }).then(async r => ({ ok: r.ok, data: await r.json() })).then(({ ok, data }) => {
        if (!ok || data.status !== 'success') throw new Error(data.message || t('agents_save_failed'));
        selectedCoreRevision = data.revision;
        _paintCoreFileStatus('ok', t('agents_saved'));
    }).catch(err => {
        _paintCoreFileStatus('error', err.message);
    }).finally(() => {
        if (btn) btn.disabled = false;
    });
}

function startChatWithAgent(agentId) {
    if (!agentId) return;
    // Settled here, not in newChat: a refused switch must not change the Agent.
    if (typeof wsGuardUnsaved === 'function'
        && !wsGuardUnsaved(() => startChatWithAgent(agentId))) return;
    activeAgentId = agentId;
    localStorage.setItem('cow_active_agent', activeAgentId);
    newChat(true);
    navigateTo('chat');
    renderComposerIdentity();
}

function conversationHasMessages() {
    return !!document.querySelector('#chat-messages .user-message-group, #chat-messages .bot-message-group');
}

/** A roster of one behaves exactly like the console did before Agents existed:
 *  no face on the composer, no faces in the session list, no @ mentions. */
function multiAgentMode() {
    return enabledAgents().length > 1;
}

/** True once this conversation holds more than its owner. Until then it is an
 *  ordinary chat and is drawn like one. */
function sharedConversation() {
    return multiAgentMode() && currentTeamIds().length > 0;
}

// Who is answering each in-flight request, as reported when it was accepted.
// Lets a streaming bubble carry the right name before anything is persisted.
const _liveSpeakers = {};

function rememberLiveSpeaker(data) {
    if (data && data.request_id && data.speaker) {
        _liveSpeakers[data.request_id] = data.speaker;
    }
}

/** Repaint a still-visible loading indicator with the resolved speaker's face,
 *  once /message has said who took the turn. No-op if streaming already
 *  replaced the dots with a bubble. */
function setLoadingSpeaker(loadingEl, requestId) {
    if (!loadingEl || !loadingEl.isConnected) return;
    const face = loadingEl.querySelector('.bot-face');
    if (face) face.innerHTML = agentAvatarHTML(liveSpeakerAgent(requestId), 32);
}

/** The Agent to draw on a reply, or null to keep the product's own face. */
function botSpeakerAgent(msg, requestId) {
    if (!sharedConversation()) return null;
    const id = (msg && msg.extras && msg.extras.agent_id)
        || (requestId && _liveSpeakers[requestId])
        || activeAgentId;
    return findAgent(id) || null;
}

/** The Agent answering a live request, for the streaming bubble and the loading
 *  dots. Unlike botSpeakerAgent this also resolves in a solo chat, so a single
 *  Agent's own uploaded avatar shows while it streams instead of the logo. */
function liveSpeakerAgent(requestId) {
    const id = (requestId && _liveSpeakers[requestId]) || activeAgentId;
    return findAgent(id) || null;
}

/** Turn every leading mention that hands a message over into a chip: the
 *  teammate's face, then their name. Any other "@name" in `text` stays as
 *  typed, because nobody receives it and a chip would say otherwise. Runs on
 *  the rendered bubble rather than on the markdown source. */
function highlightMentions(root, text) {
    if (!root || sessionRoster().length < 2) return;
    const mentions = addressedMentions(text);
    if (!mentions.length) return;
    // Attachment names come before the text in the same bubble.
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
        acceptNode: node => !node.nodeValue.trim()
            || node.parentElement.closest('.user-msg-attachments')
            ? NodeFilter.FILTER_REJECT
            : NodeFilter.FILTER_ACCEPT,
    });
    const textNodes = [];
    let current;
    while ((current = walker.nextNode())) textNodes.push(current);
    if (!textNodes.length) return;

    // Walk through the leading mentions in order across leading text nodes
    // (multiple nodes when newlines split the address list across <br>/blocks).
    let nodeIdx = 0;
    let nodeText = textNodes[0].nodeValue.trimStart();
    let offset = 0;
    const ops = new Map();
    for (let i = 0; i < mentions.length; i++) {
        const mention = mentions[i];
        if (i > 0) {
            while (nodeIdx < textNodes.length) {
                const sepMatch = nodeText.slice(offset).match(MENTION_CHAIN_SEP);
                if (sepMatch) offset += sepMatch[0].length;
                if (offset < nodeText.length) break;
                nodeIdx++;
                if (nodeIdx >= textNodes.length) break;
                nodeText = textNodes[nodeIdx].nodeValue;
                offset = 0;
            }
        }
        if (nodeIdx >= textNodes.length) break;
        if (!nodeText.slice(offset).startsWith(mention.written)) break;
        if (!ops.has(nodeIdx)) ops.set(nodeIdx, { text: nodeText, spans: [] });
        ops.get(nodeIdx).spans.push({
            start: offset,
            end: offset + mention.written.length,
            agent: mention.agent,
        });
        offset += mention.written.length;
    }

    ops.forEach(({ text: src, spans }, idx) => {
        const node = textNodes[idx];
        const frag = document.createDocumentFragment();
        let cursor = 0;
        for (const { start, end, agent } of spans) {
            if (start > cursor) frag.appendChild(document.createTextNode(src.slice(cursor, start)));
            const tag = document.createElement('span');
            tag.className = 'mention-tag';
            tag.innerHTML = `<span class="mention-tag-face">${agentAvatarHTML(agent, 16)}</span><span class="mention-tag-name">${escapeHtml(agent.name || agent.id)}</span>`;
            frag.appendChild(tag);
            cursor = end;
        }
        if (cursor < src.length) frag.appendChild(document.createTextNode(src.slice(cursor)));
        node.parentNode.replaceChild(frag, node);
    });
}

function renderComposerIdentity() {
    const wrap = document.getElementById('composer-identity');
    const btn = document.getElementById('composer-agent-btn');
    if (!wrap || !btn) return;
    // A single-Agent install keeps the composer exactly as it always was: no
    // avatar, no menu. The identity chip only appears once there is more than
    // one Agent and thus an actual choice to make.
    if (!multiAgentMode()) {
        wrap.classList.add('hidden');
        document.getElementById('composer-agent-menu')?.classList.add('hidden');
        return;
    }
    wrap.classList.remove('hidden');
    const agent = findAgent(activeAgentId) || { id: activeAgentId || defaultAgentId, name: activeAgentId || 'Agent' };
    const others = currentTeamIds().length;
    btn.innerHTML = agentAvatarHTML(agent, 22)
        + (others ? `<span class="composer-agent-count">${others + 1}</span>` : '');
    const face = btn.querySelector('.agent-avatar');
    if (face) face.id = 'composer-agent-avatar';
    // The owner can only be swapped before the first turn, but joining is
    // allowed at any point, so the button itself never goes dead.
    btn.classList.toggle('locked', conversationHasMessages());
    btn.dataset.tooltip = agent.name || agent.id;
}

function toggleComposerAgentMenu(event) {
    event.stopPropagation();
    const menu = document.getElementById('composer-agent-menu');
    if (!menu) return;
    if (!menu.classList.contains('hidden')) {
        menu.classList.add('hidden');
        return;
    }
    _closeComposerMenus(menu);
    renderComposerAgentMenu();
    menu.classList.remove('hidden');
}

/** Paint the agent menu's body from the current roster / team. Kept separate
 *  from the open/close toggle so an invite or removal can refresh the list in
 *  place — the menu stays open, the +/× flips, and the user can keep going. */
function renderComposerAgentMenu() {
    const menu = document.getElementById('composer-agent-menu');
    if (!menu) return;
    const taken = new Set(currentTeamIds());
    const members = (_sessCfg && _sessCfg.team && _sessCfg.team.members) || [];
    const sections = [];

    // A solo chat only shows who it is talking to right now — the current
    // Agent, and just that one. Switching to a different Agent (which would
    // silently start a fresh conversation) was more confusing than useful, so
    // the roster is gone; adding teammates below is how you bring others in.
    if (!sharedConversation()) {
        const current = findAgent(activeAgentId)
            || { id: activeAgentId, name: activeAgentId };
        sections.push(
            `<div class="composer-menu-title">${escapeHtml(t('composer_current_agent'))}</div>`
            + `<div class="composer-menu-item agent-row current">
                    ${agentAvatarHTML(current, 24)}
                    <span>${escapeHtml(current.name || current.id)}</span>
                    <i class="fas fa-check ml-auto text-[11px]"></i>
                </div>`
        );
    }

    const candidates = enabledAgents().filter(a => a.id !== activeAgentId && !taken.has(a.id));

    // A group chat lists everyone in the conversation, host first. The host is
    // the main Agent (owner) and is shown with a "main Agent" badge and no
    // remove control — it cannot be dropped from its own conversation. The
    // teammates below it are removable. A separate section further down offers
    // who can still be pulled in.
    if (sharedConversation()) {
        const owner = findAgent(activeAgentId)
            || { id: activeAgentId, name: activeAgentId };
        const ownerRow = `
            <div class="composer-menu-item agent-row joined is-owner">
                ${agentAvatarHTML(owner, 24)}
                <span>${escapeHtml(owner.name || owner.id)}</span>
                <span class="composer-menu-badge owner-badge ml-auto">${escapeHtml(t('composer_agent_owner'))}</span>
            </div>`;
        const joined = members.filter(m => m.id !== activeAgentId).map(m => `
            <button type="button" class="composer-menu-item agent-row joined"
                    onclick="removeTeamMember('${escapeHtml(m.id)}')" title="${escapeHtml(t('team_remove'))}">
                ${agentAvatarHTML(m, 24)}
                <span>${escapeHtml(m.name || m.id)}</span>
                <i class="fas fa-check ml-auto text-[11px] joined-check"></i>
                <i class="fas fa-xmark ml-auto text-[11px] joined-remove"></i>
            </button>`).join('');
        sections.push(
            `<div class="composer-menu-title">${escapeHtml(t('team_members'))}</div>${ownerRow}${joined}`
        );
    }

    const invitable = candidates.map(agent => `
        <button type="button" class="composer-menu-item agent-row"
                onclick="inviteTeamMember('${escapeHtml(agent.id)}')">
            ${agentAvatarHTML(agent, 24)}
            <span>${escapeHtml(agent.name)}</span>
            <i class="fas fa-plus ml-auto text-[11px] text-slate-400"></i>
        </button>`).join('');
    if (invitable) {
        sections.push(
            `<div class="composer-menu-title">${escapeHtml(t('team_invite'))}</div>${invitable}`
        );
    }

    // Always offer a way to make a new Agent, so a single-Agent user discovers
    // the team feature straight from the composer.
    sections.push(
        `<button type="button" class="composer-menu-item agent-row composer-menu-create"
                onclick="openAgentCreateFromComposer()">
            <span class="composer-menu-create-icon"><i class="fas fa-plus"></i></span>
            <span>${escapeHtml(t('agents_create'))}</span>
        </button>`
    );

    menu.innerHTML = sections.join('<div class="composer-menu-sep"></div>');
}

/** Jump from the composer straight into agent creation: close the menu, land on
 *  the team tab, and open the create form. */
function openAgentCreateFromComposer() {
    document.getElementById('composer-agent-menu')?.classList.add('hidden');
    navigateTo('agents');
    if (typeof openAgentCreateForm === 'function') openAgentCreateForm();
}

function inviteTeamMember(agentId) {
    // Keep the menu open so the invited Agent visibly moves from "+ add" to the
    // "× remove" list, and the user can invite several in a row without having
    // to reopen it each time.
    addTeamMember(agentId).then(refreshComposerAgentMenuIfOpen);
}

/** Everyone addressable in this conversation, owner first. */
function sessionRoster() {
    const owner = findAgent(activeAgentId);
    const members = (_sessCfg && _sessCfg.team && _sessCfg.team.members) || [];
    const roster = owner ? [owner] : [];
    members.forEach(m => {
        if (!roster.some(a => a.id === m.id)) roster.push(findAgent(m.id) || m);
    });
    return roster;
}

/** Every leading mention that hands a message to a teammate, as
 *  `{ agent, written, start, end }` in order. Mirrors the server's rule in
 *  agent/team_addressing.py: leading mentions only, separated by chain
 *  separators (whitespace, commas, enumeration commas, semicolons). */
function addressedMentions(text) {
    const raw = String(text || '');
    const stripped = raw.replace(/^\s+/, '');
    if (!stripped.startsWith('@')) return [];
    const labels = [];
    sessionRoster().forEach(agent => {
        [agent.name, agent.id].forEach(label => {
            if (label) labels.push([String(label), agent]);
        });
    });
    labels.sort((a, b) => b[0].length - a[0].length);
    const patterns = labels.map(([label, agent]) => ([
        new RegExp('^@' + label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + MENTION_BOUNDARY, 'i'),
        agent,
    ]));

    let pos = raw.length - stripped.length;
    const results = [];
    while (pos < raw.length && raw[pos] === '@') {
        const rest = raw.slice(pos);
        let hit = null;
        for (const [re, agent] of patterns) {
            const match = rest.match(re);
            if (match) {
                hit = { agent, written: match[0], start: pos, end: pos + match[0].length };
                break;
            }
        }
        if (!hit) break;
        results.push(hit);
        pos = hit.end;
        const sep = raw.slice(pos).match(MENTION_CHAIN_SEP);
        if (!sep) break;
        pos += sep[0].length;
    }
    return results;
}

/** The first leading mention that hands a message to a teammate, as
 *  `{ agent, written }`, or null for nobody. */
function addressedMention(text) {
    const mentions = addressedMentions(text);
    return mentions.length ? mentions[0] : null;
}

/** Distinct teammate ids addressed at the start of `text`, preserving order. */
function addressedAgentIds(text) {
    const seen = new Set();
    const ids = [];
    for (const mention of addressedMentions(text)) {
        const id = mention.agent && mention.agent.id;
        if (id && !seen.has(id)) {
            seen.add(id);
            ids.push(id);
        }
    }
    return ids;
}

function addressedAgentId(text) {
    const ids = addressedAgentIds(text);
    return ids.length ? ids[0] : '';
}

function mentionedAgentIds(text) {
    return addressedAgentIds(text);
}

function currentTeamIds() {
    return ((_sessCfg && _sessCfg.team && _sessCfg.team.members) || []).map(m => m.id);
}

function setTeamMembers(ids) {
    const unique = Array.from(new Set(ids.filter(id => id && id !== activeAgentId)));
    return fetch(`/api/sessions/${encodeURIComponent(sessionId)}/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ members: unique.length ? unique : null }),
    }).then(r => r.json()).then(data => {
        if (data.status === 'success') {
            _sessCfg = { model: data.model, permission: data.permission, team: data.team };
            renderComposerIdentity();
            // Inviting or removing someone changes whether one model can speak
            // for this conversation, and whether @ can address an Agent.
            _renderModelChip();
            _renderInputPlaceholder();
            // Keep the session list's faces in step with the roster we just
            // changed, which it cannot read from the API until the first message.
            if (typeof setSessionParticipants === 'function') {
                setSessionParticipants(sessionId, data.team);
            }
        }
    });
}

function addTeamMember(agentId) {
    if (!agentId || agentId === activeAgentId) return Promise.resolve();
    const ids = currentTeamIds();
    if (ids.includes(agentId)) return Promise.resolve();
    return setTeamMembers([...ids, agentId]);
}

function removeTeamMember(agentId) {
    return setTeamMembers(currentTeamIds().filter(id => id !== agentId))
        .then(refreshComposerAgentMenuIfOpen);
}

/** Repaint the agent menu if it is still open, so add/remove show immediately. */
function refreshComposerAgentMenuIfOpen() {
    const menu = document.getElementById('composer-agent-menu');
    if (menu && !menu.classList.contains('hidden')) renderComposerAgentMenu();
}

async function syncTeamFromText(text) {
    const extra = mentionedAgentIds(text);
    if (!extra.length) return;
    await setTeamMembers([...currentTeamIds(), ...extra]);
}

// Point a channel instance at an Agent. Binding lives on the instance itself
// (channel_instances[].agent_id); an empty agentId means "follow the default
// Agent". instanceId defaults to the channel type for a single-instance channel.
function bindChannelAgent(channelType, agentId, instanceId, members) {
    const defaultId = defaultAgentId;
    const bound = (agentId && agentId !== defaultId) ? agentId : '';
    const iid = instanceId || channelType;
    const payload = {
        action: 'bind_channel_instance',
        channel_type: channelType,
        instance_id: iid,
        agent_id: bound,
    };
    // Only send members when we mean to set the team; omitting it leaves the
    // stored roster untouched (a plain owner-only rebind).
    if (Array.isArray(members)) payload.members = members;
    return fetch('/api/agents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || 'Save failed');
        // Rebinding is a hot swap on the server (no channel restart), and the
        // dropdown already reflects the new value locally, so only the roster
        // catalog needs refreshing. Re-rendering the channels view here would
        // rebuild the cards and reset the scan/manual tab state for no reason.
        if (Array.isArray(channelInstancesView)) {
            const rec = channelInstancesView.find(i => i.instance_id === iid);
            if (rec) {
                rec.agent_id = bound;
                if (data.result && Array.isArray(data.result.members)) {
                    rec.members = data.result.members.slice();
                }
            }
        }
        return loadAgentCatalog();
    }).catch(err => _wsToast(err.message));
}

function channelBoundAgentId(channelType) {
    const inst = channelInstances.find(i =>
        (i.channel_type || '').toLowerCase() === channelType
    );
    return inst ? (inst.agent_id || '') : '';
}

let memoryAgentId = localStorage.getItem('cow_memory_agent') || '';

function viewingMemoryAgentId() {
    return memoryAgentId || activeAgentId || defaultAgentId;
}

function renderMemoryAgentSelect() {
    const el = document.getElementById('memory-agent-select');
    if (!el) return;
    const current = viewingMemoryAgentId();
    const list = agentCatalog.length ? agentCatalog : enabledAgents();
    const options = list.map(a => ({ value: a.id, label: a.name || a.id, agent: a }));
    initDropdown(el, options, current, (value) => selectMemoryAgent(value), { withAvatar: true });
}

function selectMemoryAgent(agentId) {
    memoryAgentId = agentId;
    localStorage.setItem('cow_memory_agent', agentId);
    closeMemoryViewer();
    loadMemoryView(1);
}

