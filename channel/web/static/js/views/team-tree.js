/* The list on the team page: members and Agents as one tree. "Members" and
   "Agents" are always there and hold whoever is in no folder; admins add
   folders of their own, which take both. Talks to /api/team.
   Classic script sharing the global scope; the rows open the details of
   views/members.js and views/agents.js. */

let teamOrg = { folders: [], places: [] };
let _teamDrag = null;           // { kind, id }, or { folder }
let _teamMenuEl = null;
const _teamClosed = new Set(JSON.parse(localStorage.getItem('cow_team_closed') || '[]'));

function _teamFetch(path, method, body) {
    return fetch(`/api/team${path}`, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || t('members_failed'));
        teamOrg = data.org;
        renderTeam();
        return data;
    }).catch(err => _wsToast(err.message));
}

// ---------------------------------------------------------------------------
// Drawing
// ---------------------------------------------------------------------------

function renderTeam() {
    const box = document.getElementById('team-tree');
    if (!box) return;
    _bindTeamTree(box);
    // Kept once the instance has members.
    document.getElementById('team-env-button')?.classList.toggle('hidden', !accountShared);
    const at = {};
    teamOrg.places.forEach(p => { at[`${p.kind}:${p.id}`] = p.folder_id; });
    const members = folder => membersList.filter(m => (at[`member:${m.id}`] || '') === folder);
    const agents = folder => agentCatalog.filter(a => (at[`agent:${a.id}`] || '') === folder);
    const row = (depth, list, draw) => list.map(x => draw(x, depth)).join('');

    const folderHTML = (folder, depth) => {
        const children = teamOrg.folders.filter(f => f.parent_id === folder.id);
        const people = members(folder.id), bots = agents(folder.id);
        return _teamGroupHTML({
            key: folder.id, folder: folder.id, name: folder.name, depth, count: people.length + bots.length,
            body: children.map(f => folderHTML(f, depth + 1)).join('')
                + row(depth + 1, people, _teamMemberHTML) + row(depth + 1, bots, _teamAgentHTML),
        });
    };
    const loose = { member: members(''), agent: agents('') };
    box.innerHTML = _teamGroupHTML({ key: 'members', name: t('members_title'), depth: 0, count: loose.member.length,
            body: row(1, loose.member, _teamMemberHTML) })
        + _teamGroupHTML({ key: 'agents', name: t('agents_section'), depth: 0, count: loose.agent.length,
            body: row(1, loose.agent, _teamAgentHTML) })
        + teamOrg.folders.filter(f => !f.parent_id).map(f => folderHTML(f, 0)).join('');
}

function _teamGroupHTML({ key, folder, name, depth, count, body }) {
    const closed = _teamClosed.has(key);
    const more = folder && accountIsAdmin()
        ? `<button type="button" class="team-row-more" data-more aria-label="${escapeHtml(t('team_more'))}"><i class="fas fa-ellipsis"></i></button>` : '';
    return `<div class="team-group" data-drop="${folder || ''}">
        <div class="team-row team-row-folder" style="--depth:${depth}" data-group="${key}"${folder ? ` data-folder="${folder}" draggable="${accountIsAdmin()}"` : ''}>
            <i class="fas fa-chevron-right team-row-caret${closed ? '' : ' open'}"></i>
            <span class="team-row-name">${escapeHtml(name)}</span>
            <span class="team-row-count">${count || ''}</span>${more}
        </div>
        ${closed ? '' : body || `<div class="team-row-empty" style="--depth:${depth + 1}">${escapeHtml(t('team_empty'))}</div>`}
    </div>`;
}

function _teamItemHTML({ kind, id, depth, selected, dim, avatar, name, note, badge, mark }) {
    const admin = accountIsAdmin();
    return `<div class="team-row${selected ? ' selected' : ''}${dim ? ' dim' : ''}" style="--depth:${depth}"
                 data-kind="${kind}" data-id="${escapeHtml(id)}" draggable="${admin}">
        ${avatar}
        <span class="team-row-name">${escapeHtml(name)}</span>${mark || ''}
        <span class="team-row-note">${escapeHtml(note)}</span>
        ${badge ? `<span class="team-row-badge">${escapeHtml(badge)}</span>` : ''}
        ${admin ? `<button type="button" class="team-row-more" data-more aria-label="${escapeHtml(t('team_more'))}"><i class="fas fa-ellipsis"></i></button>` : ''}
    </div>`;
}

function _teamMemberHTML(m, depth) {
    return _teamItemHTML({
        kind: 'member', id: m.id, depth, selected: m.id === selectedMemberId, dim: m.disabled,
        avatar: memberAvatarHTML(m, 24), name: m.name, note: m.is_self ? t('members_you') : '',
        badge: m.disabled ? t('members_disabled') : m.role === 'owner' ? accountRoleLabel(m.role) : '',
    });
}

function _teamAgentHTML(a, depth) {
    return _teamItemHTML({
        kind: 'agent', id: a.id, depth, selected: a.id === selectedAdminAgentId, dim: !a.enabled,
        avatar: agentAvatarHTML(a, 24), name: a.name, note: (a.description || '').trim(),
        badge: a.id === defaultAgentId ? t('agents_default') : a.enabled ? '' : t('agents_archived'),
        mark: a.engine ? `<span class="agent-engine-tag" data-tooltip="${escapeHtml(t('agents_engine_external'))}">${engineCardDot(a.id)}${escapeHtml(engineLabel(a.engine))}</span>` : '',
    });
}

// ---------------------------------------------------------------------------
// Clicks and dragging
// ---------------------------------------------------------------------------

function _bindTeamTree(box) {
    if (box._bound) return;
    box._bound = true;
    box.addEventListener('click', e => {
        const row = e.target.closest('.team-row');
        if (!row) return;
        const more = e.target.closest('[data-more]');
        if (more) {
            e.stopPropagation();
            return row.dataset.folder ? openTeamFolderMenu(more, row.dataset.folder)
                : openTeamMoveMenu(more, { kind: row.dataset.kind, id: row.dataset.id });
        }
        if (row.dataset.group) return toggleTeamGroup(row.dataset.group);
        if (row.dataset.kind === 'member') openMemberDetail(row.dataset.id);
        else openAgentDetail(row.dataset.id);
    });
    box.addEventListener('dragstart', e => {
        const row = e.target.closest('.team-row');
        if (!row) return;
        _teamDrag = row.dataset.folder ? { folder: row.dataset.folder } : { kind: row.dataset.kind, id: row.dataset.id };
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', '');
    });
    const mark = group => box.querySelectorAll('.team-group.drop').forEach(g => { if (g !== group) g.classList.remove('drop'); });
    box.addEventListener('dragover', e => {
        const group = _teamDrag && e.target.closest('.team-group');
        mark(group);
        if (!group) return;
        e.preventDefault();
        group.classList.add('drop');
    });
    box.addEventListener('dragleave', e => { if (!box.contains(e.relatedTarget)) mark(null); });
    box.addEventListener('dragend', () => { _teamDrag = null; mark(null); });
    box.addEventListener('drop', e => {
        const group = e.target.closest('.team-group');
        if (!_teamDrag || !group) return;
        e.preventDefault();
        moveInTeam(_teamDrag, group.dataset.drop);
        _teamDrag = null;
    });
}

function toggleTeamGroup(key) {
    if (!_teamClosed.delete(key)) _teamClosed.add(key);
    localStorage.setItem('cow_team_closed', JSON.stringify([..._teamClosed]));
    renderTeam();
}

/** Where a row is now: a folder id, or "" for none. */
function _teamParent(what) {
    if (what.folder) return (teamOrg.folders.find(f => f.id === what.folder) || {}).parent_id || '';
    return (teamOrg.places.find(p => p.kind === what.kind && p.id === what.id) || {}).folder_id || '';
}

function moveInTeam(what, folderId) {
    if (what.folder === folderId || _teamParent(what) === folderId) return renderTeam();
    if (folderId && _teamClosed.has(folderId)) toggleTeamGroup(folderId);
    if (what.folder) return _teamFetch(`/folders/${what.folder}`, 'PATCH', { parent_id: folderId });
    return _teamFetch('/place', 'POST', { kind: what.kind, id: what.id, folder_id: folderId });
}

// ---------------------------------------------------------------------------
// Menus
// ---------------------------------------------------------------------------

/** items: { label, icon, depth, checked, danger, run }; `title` heads the list. */
function _openTeamMenu(anchor, items, title) {
    closeTeamMenu();
    const el = document.createElement('div');
    el.className = 'team-menu';
    el.innerHTML = (title ? `<div class="team-menu-title">${escapeHtml(title)}</div>` : '') + items.map((it, i) =>
        `<button type="button" class="team-menu-item${it.danger ? ' danger' : ''}" data-i="${i}" style="--depth:${it.depth || 0}">
            ${it.icon ? `<i class="fas ${it.icon}"></i>` : ''}<span>${escapeHtml(it.label)}</span>${it.checked ? '<i class="fas fa-check"></i>' : ''}
        </button>`).join('');
    el.addEventListener('click', e => {
        e.stopPropagation();
        const item = e.target.closest('[data-i]');
        if (!item) return;
        closeTeamMenu();
        items[Number(item.dataset.i)].run();
    });
    document.body.appendChild(el);
    const a = anchor.getBoundingClientRect();
    const left = Math.max(8, Math.min(a.right - el.offsetWidth, window.innerWidth - el.offsetWidth - 8));
    const below = a.bottom + 4;
    el.style.left = `${left}px`;
    el.style.top = `${below + el.offsetHeight > window.innerHeight - 8 ? Math.max(8, a.top - el.offsetHeight - 4) : below}px`;
    _teamMenuEl = el;
}

function closeTeamMenu() {
    _teamMenuEl?.remove();
    _teamMenuEl = null;
}

document.addEventListener('click', closeTeamMenu);
document.addEventListener('scroll', closeTeamMenu, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeTeamMenu(); });

function openTeamAddMenu(e) {
    e.stopPropagation();
    if (_teamMenuEl) return closeTeamMenu();
    _openTeamMenu(e.currentTarget, [
        { label: t('members_add'), icon: 'fa-user-plus', run: () => openMemberCreateForm() },
        { label: t('agents_create'), icon: 'fa-robot', run: openAgentCreateForm },
        { label: t('team_folder_new'), icon: 'fa-folder-plus', run: () => _askTeamFolder('') },
    ]);
}

function openTeamFolderMenu(anchor, id) {
    const folder = teamOrg.folders.find(f => f.id === id);
    _openTeamMenu(anchor, [
        { label: t('team_folder_rename'), icon: 'fa-pen', run: () => _askTeamFolder('', folder) },
        { label: t('team_folder_sub'), icon: 'fa-folder-plus', run: () => _askTeamFolder(id) },
        { label: t('team_move'), icon: 'fa-arrow-right', run: () => openTeamMoveMenu(anchor, { folder: id }) },
        { label: t('team_folder_delete'), icon: 'fa-trash', danger: true, run: () => showConfirmDialog({
            title: t('team_folder_delete_title').replace('{name}', folder.name),
            message: t('team_folder_delete_message'),
            okText: t('team_folder_delete'),
            onConfirm: () => _teamFetch(`/folders/${id}`, 'DELETE'),
        }) },
    ]);
}

function openTeamMoveMenu(anchor, what) {
    const now = _teamParent(what);
    const items = [];
    const walk = (parent, depth) => teamOrg.folders.filter(f => f.parent_id === parent && f.id !== what.folder).forEach(f => {
        items.push({ label: f.name, depth, checked: f.id === now, run: () => moveInTeam(what, f.id) });
        walk(f.id, depth + 1);
    });
    const top = what.folder ? t('team_move_top') : t(what.kind === 'member' ? 'members_title' : 'agents_section');
    items.push({ label: top, checked: !now, run: () => moveInTeam(what, '') });
    walk('', 0);
    if (!what.folder) {
        items.push({ label: t('team_folder_new'), icon: 'fa-folder-plus', run: () => _askTeamFolder('', null, what) });
    }
    _openTeamMenu(anchor, items, t('team_move'));
}

/** Name a new folder, or an existing one again. `what` moves in once it exists. */
function _askTeamFolder(parentId, folder, what) {
    showRenameDialog({
        title: t(folder ? 'team_folder_rename' : 'team_folder_new'),
        value: folder ? folder.name : '',
        onConfirm: name => {
            if (!name) return;
            if (folder) return _teamFetch(`/folders/${folder.id}`, 'PATCH', { name });
            if (parentId) _teamClosed.delete(parentId);
            _teamFetch('/folders', 'POST', { name, parent_id: parentId })
                .then(data => { if (data && what) moveInTeam(what, data.id); });
        },
    });
}
